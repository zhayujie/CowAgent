"""
Agent Initializer - Handles agent initialization logic
"""

import os
import asyncio
import datetime
import json
import re
import threading
import time
from typing import Dict, List, Optional, Tuple

from agent.protocol import Agent
from agent.tools import ToolManager
from common.log import logger
from common.utils import expand_path

# Module-level lock to serialize scheduler init across concurrent sessions
_scheduler_init_lock = threading.Lock()

# Guards the in-flight memory-sync set below so concurrent session inits for
# the same workspace don't each dispatch a redundant background sync thread.
_memory_sync_lock = threading.Lock()
# Workspaces with a memory sync currently running in the background. A new
# request for the same workspace is dropped instead of forking another thread,
# so a burst of messages can't stack up dozens of embedding HTTP calls.
_memory_sync_inflight: set = set()

# How much of a teammate's delegated reply is replayed in later turns. The
# whole exchange is already summarised by the Agent that handed the work out,
# so the reply only has to show who actually said it; a long report would cost
# more context than that is worth.
_DELEGATED_REPLY_MAX_CHARS = 1200

# Restored history keeps the tool calls of its most recent turns. A history of
# replies with no trace of the work behind them teaches the model to answer
# without doing the work. Older turns stay text-only, and what the kept calls
# carry is clipped: they show that and how the work was done, while the files
# and systems they touched remain the source of truth.
_RESTORE_TOOL_TURNS = 3
_RESTORE_TOOL_RESULT_MAX_CHARS = 2000
_RESTORE_TOOL_ARG_MAX_CHARS = 1000
# The strictest provider's rule for a tool call id. A call recorded under one
# model may be replayed to another, so its id is rewritten to fit.
_UNSAFE_TOOL_ID_CHARS = re.compile(r"[^A-Za-z0-9_-]")

# How many of an interrupted turn's tool calls its restored note lists.
_INTERRUPTED_TOOLS_LISTED = 12


def _interruption_note(tool_uses: List[dict]) -> str:
    """Note closing a restored turn that stopped before its answer."""
    note = "_(Interrupted: this reply stopped before it finished, and no answer was given.)_"
    if not tool_uses:
        return note
    calls = []
    for block in tool_uses[-_INTERRUPTED_TOOLS_LISTED:]:
        args = block.get("input") if isinstance(block.get("input"), dict) else {}
        shown = ", ".join(
            f"{key}={str(value)[:80]}" for key, value in list(args.items())[:3]
            if isinstance(value, (str, int, float, bool))
        )
        calls.append(f"- {block.get('name', 'tool')}({shown})")
    skipped = len(tool_uses) - len(calls)
    head = f"Tool calls already made ({skipped} earlier ones not listed):" if skipped else "Tool calls already made:"
    return (
        note + "\n" + head + "\n" + "\n".join(calls)
        + "\nThese calls really ran; pick up from where they left off instead of starting over."
    )


def configured_runtime_limits() -> Tuple[int, Optional[int]]:
    """Read (max_steps, max_context_tokens) from config.

    The context budget is normally derived from the effective model's context
    window (see Agent._get_model_context_window). agent_max_context_tokens is
    an optional manual override: 0/unset means "derive from the model", a
    positive value forces that input ceiling (still clamped below the model
    window in _trim_messages) for gateways / self-hosted models whose real
    window we can't infer.
    """
    from config import conf
    max_steps = conf().get("agent_max_steps", 100)
    try:
        max_context_tokens = int(conf().get("agent_max_context_tokens", 0) or 0)
    except (TypeError, ValueError):
        max_context_tokens = 0
    return max_steps, (max_context_tokens if max_context_tokens > 0 else None)


class AgentInitializer:
    """
    Handles agent initialization including:
    - Workspace setup
    - Memory system initialization  
    - Tool loading
    - System prompt building
    """
    
    _daily_flush_lock = threading.Lock()
    _daily_flush_started = False
    _daily_flush_initializer = None

    def __init__(self, bridge, agent_bridge):
        """
        Initialize agent initializer
        
        Args:
            bridge: COW bridge instance
            agent_bridge: AgentBridge instance (for create_agent method)
        """
        self.bridge = bridge
        self.agent_bridge = agent_bridge
    
    def initialize_agent(
        self,
        session_id: Optional[str] = None,
        agent_id: Optional[str] = None,
        host_agent_id: Optional[str] = None,
    ) -> Agent:
        """
        Initialize agent for a session
        
        Args:
            session_id: Session ID (None for default agent)
            agent_id: Agent profile identifier. Omit for the configured default.
            host_agent_id: Agent that owns this conversation, when it is not
                ``agent_id``. A conversation belongs to the session rather than
                to whoever happens to be answering, so a guest reads the host's
                transcript and roster instead of starting a private one.
        
        Returns:
            Initialized agent instance
        """
        from agent.registry import get_agent_registry
        from common.runtime_identity import current_identity

        # An explicit agent_id wins (admin, warmup, tests); otherwise follow
        # the identity routing established for this message.
        identity = current_identity()
        registry = get_agent_registry()
        profile = registry.get(agent_id or identity.agent_id)
        workspace_root = profile.workspace
        host_profile = profile
        if host_agent_id and host_agent_id != profile.id:
            try:
                host_profile = registry.get(host_agent_id, require_enabled=False)
            except Exception as e:
                logger.warning(
                    f"[AgentInitializer] Unknown conversation host "
                    f"'{host_agent_id}', falling back to {profile.id}: {e}"
                )
        
        # Migrate API keys
        self._migrate_config_to_env(workspace_root)
        
        # Load environment variables
        self._load_env_file()
        
        # Initialize workspace
        from agent.prompt import ensure_workspace, load_context_files, PromptBuilder
        ensure_workspace(workspace_root, create_templates=True)
        
        if session_id is None:
            logger.info(f"[AgentInitializer] Workspace initialized at: {workspace_root}")
        
        # Setup memory system
        memory_manager, memory_tools = self._setup_memory_system(workspace_root, session_id)
        
        # Load tools
        tools = self._load_tools(
            workspace_root, memory_manager, memory_tools, session_id, host_profile.id
        )
        
        # Initialize scheduler if needed
        self._initialize_scheduler(
            tools, session_id, workspace_root=workspace_root, agent_id=profile.id
        )
        
        # Load context files
        context_files = load_context_files(workspace_root)
        
        # Initialize skill manager
        skill_manager = self._initialize_skill_manager(
            workspace_root, session_id, agent_id=profile.id
        )
        
        # Build system prompt
        prompt_builder = PromptBuilder(workspace_dir=workspace_root, language="zh")
        runtime_info = self._get_runtime_info(workspace_root)
        runtime_info["agent_id"] = profile.id
        runtime_info["agent_name"] = profile.name
        runtime_info["_get_teammates"] = self._teammates_getter(
            session_id, profile.id, host_profile.id
        )
        
        system_prompt = prompt_builder.build(
            tools=tools,
            context_files=context_files,
            skill_manager=skill_manager,
            memory_manager=memory_manager,
            runtime_info=runtime_info,
        )
        
        from config import conf
        max_steps, max_context_tokens = configured_runtime_limits()

        # Create agent
        agent = self.agent_bridge.create_agent(
            system_prompt=system_prompt,
            tools=tools,
            max_steps=max_steps,
            max_context_tokens=max_context_tokens,
            output_mode="logger",
            workspace_dir=workspace_root,
            skill_manager=skill_manager,
            enable_skills=True,
            runtime_info=runtime_info  # Pass runtime_info for dynamic time updates
        )
        
        # Attach memory manager and share LLM model for summarization
        if memory_manager:
            agent.memory_manager = memory_manager
            if hasattr(agent, 'model') and agent.model:
                memory_manager.flush_manager.llm_model = agent.model

        agent.agent_id = profile.id
        agent.agent_profile = profile
        agent.workspace_dir = workspace_root

        # Bind the system-prompt model line to the agent's *effective* model so a
        # per-session override (see AgentLLMModel.set_session_override) shows up
        # there too. Without this the prompt keeps reporting the global config
        # model, and the LLM — which reads that line — answers with the wrong
        # model name even though the actual API call used the session's model.
        llm = getattr(agent, "model", None)
        # The default Agent has no model of its own: it answers on whatever the
        # console's model setting says, so that setting stays the one place to
        # change it. Everyone else may be picked precisely for a model.
        if llm is not None and hasattr(llm, "set_agent_default"):
            is_default = profile.id == self.agent_bridge.agent_registry.default_agent_id
            llm.set_agent_default(
                None if is_default else profile.bot_type,
                None if is_default else profile.model,
            )
        if llm is not None and hasattr(llm, "model"):
            runtime_info["_get_model"] = lambda: getattr(llm, "model", None) or conf().get("model", "unknown")

        # Restore persisted conversation history for this session
        if session_id:
            self._restore_conversation_history(
                agent, session_id, host_profile.workspace, host_profile.id
            )

        # Start daily memory flush timer (once, on first agent init regardless of session)
        self._start_daily_flush_timer()

        return agent

    def _restore_conversation_history(
        self,
        agent,
        session_id: str,
        transcript_workspace: Optional[str] = None,
        host_agent_id: Optional[str] = None,
    ) -> None:
        """
        Load persisted conversation messages from SQLite and inject them
        into the agent's in-memory message list.

        The most recent turns keep their tool calls, clipped; older turns are
        reduced to user text and the final assistant text (see
        _restored_history). A shared conversation is reread before every turn
        and applies the same rule to the reader's own turns (see
        _shared_history).
        """
        from config import conf
        if not conf().get("conversation_persistence", True):
            return

        reader = getattr(agent, "agent_id", "") or ""
        shared = self._is_shared_conversation(session_id, host_agent_id or reader)

        try:
            from agent.memory import get_conversation_store
            store = get_conversation_store(
                transcript_workspace or agent.workspace_dir
            )
            max_turns = conf().get("agent_max_context_turns", 30)
            # Restore honours the session's context boundary (cleared history is
            # never brought back). Regular chats restore about a third of the
            # runtime budget so a dialogue feels continuous after a restart
            # without opening on a long run of replayed history. A shared
            # conversation is reread before every turn, so its window is the
            # live context each speaker gets and stays at half.
            # A scheduler session only holds earlier runs of one task, and each
            # run starts without them, so it keeps a small window.
            if session_id.startswith("scheduler_"):
                restore_turns = max(1, max_turns // 4)
            elif shared:
                restore_turns = max(3, max_turns // 2)
            else:
                restore_turns = max(3, max_turns // 3)
            saved = store.load_messages(
                session_id, max_turns=restore_turns, with_authors=shared
            )
            if saved:
                # Nothing of a solo session is running while its agent is being
                # built, so a turn there without an answer was cut off.
                try:
                    if shared:
                        filtered = self._shared_history(saved, reader)
                    else:
                        filtered = self._restored_history(saved, cut_off=True)
                except Exception as e:
                    logger.warning(
                        f"[AgentInitializer] Replaying tool calls failed for "
                        f"session={session_id}, restoring text only: {e}"
                    )
                    filtered = self._filter_text_only_messages(saved)
                    if shared:
                        filtered = self._attribute_history(filtered, reader)
                if filtered:
                    with agent.messages_lock:
                        agent.messages = filtered
                    logger.debug(
                        f"[AgentInitializer] Restored {len(filtered)} messages "
                        f"(from {len(saved)} total, {restore_turns} turns cap) "
                        f"for session={session_id}"
                    )
        except Exception as e:
            logger.warning(
                f"[AgentInitializer] Failed to restore conversation history for "
                f"session={session_id}: {e}"
            )

    @staticmethod
    def _is_shared_conversation(session_id: str, host_agent_id: str) -> bool:
        """Whether anyone besides the owner was invited into this conversation.

        A stored id only counts when it still resolves to a configured Agent,
        or to a teammate the installed transport can reach. A roster made
        entirely of deleted Agents, with no such peer, is not a team
        conversation: treating it as one rereads history from the store on
        every turn and flattens each turn the reader did not answer to text.
        """
        if not session_id:
            return False
        try:
            from agent.workspace import session_prefs

            members = session_prefs.get_prefs(session_id, host_agent_id).get("members")
            if not members:
                return False
            return AgentInitializer._any_member_exists(members)
        except Exception:
            return False

    @staticmethod
    def _any_member_exists(members: list) -> bool:
        """Whether at least one id names a local Agent or a transport peer.

        Local lookup stays ``require_enabled=False`` so a disabled teammate
        and the reserved ``"default"`` alias still count. ``resolve_teammate``
        is not used: it looks up with ``require_enabled=True`` and would drop
        a disabled local teammate. An id this process does not host counts
        when ``peer`` knows it, the same rule as ``_clean_team_members``.
        """
        try:
            from agent.multiagent import peer as peer_of
            from agent.registry import get_agent_registry

            registry = get_agent_registry()
        except Exception:
            # Cannot judge resolvability; fall back to the roster's own word
            # rather than turning every team conversation into a solo one.
            # Both lookups are needed to call an id a ghost, so a failure to
            # reach either one has to fail open here: _is_shared_conversation
            # turns anything raised out of this into "not shared", which is
            # the downgrade this guard exists to avoid.
            return True

        for member in members:
            if not isinstance(member, str) or not member.strip():
                continue
            try:
                # "default" is a reserved alias, not a stored id. Disabled is
                # not deleted: a teammate who is off still makes this a team.
                registry.get_addressed(member, require_enabled=False)
                return True
            except Exception:
                # Remote-only teammates are real. A single-agent deployment
                # stores hosted peer ids and has no local profile for them.
                if peer_of(member) is not None:
                    return True
                continue
        return False

    @staticmethod
    def _attribute_history(messages: list, reader_agent_id: str) -> list:
        """Name the author of replies this Agent did not write.

        A shared transcript replays every earlier reply in the same
        ``assistant`` role. Prefixing that role with ``[Name]`` teaches the
        model to open its own answer the same way. Replay a colleague's turn
        as a user message instead (``Name(@id)：…``): ``assistant`` stays
        "mine", so the model has nothing to copy into the reply.
        """
        from agent.registry import get_agent_registry

        registry = get_agent_registry()
        prefixes: Dict[str, str] = {}

        def prefix_of(agent_id: str) -> str:
            if agent_id not in prefixes:
                try:
                    name = registry.get(agent_id, require_enabled=False).name
                except Exception:
                    from agent.multiagent import peer as peer_of

                    found = peer_of(agent_id)
                    name = found.name if found is not None else agent_id
                prefixes[agent_id] = f"{name}(@{agent_id})："
            return prefixes[agent_id]

        attributed = []
        for message in messages:
            author = message.get("agent_id") or ""
            plain = {"role": message["role"], "content": message["content"]}
            if author and author != reader_agent_id and plain["role"] == "assistant":
                prefix = prefix_of(author)
                blocks = plain["content"]
                if isinstance(blocks, list) and blocks and blocks[0].get("type") == "text":
                    text = blocks[0].get("text", "")
                    if not text.startswith(prefix):
                        text = prefix + text
                    plain = {
                        "role": "user",
                        "content": [{**blocks[0], "text": text}, *blocks[1:]],
                    }
                elif isinstance(blocks, str):
                    plain = {
                        "role": "user",
                        "content": blocks if blocks.startswith(prefix) else prefix + blocks,
                    }
            attributed.append(plain)
        return attributed

    @staticmethod
    def _shared_history(messages: list, reader_agent_id: str) -> list:
        """Rebuild a shared transcript for the Agent about to speak.

        The reader's most recent turns (those every reply of which it wrote)
        keep their tool calls and results, clipped. Flattened to its final
        text, the reader's own history shows it announcing work with no trace
        of doing it, and it goes on to announce the next piece of work without
        doing that either. Every other turn is reduced to text and attributed.
        """
        from agent.protocol.message_utils import identify_complete_turns

        turns = identify_complete_turns(messages)

        def own(turn) -> bool:
            replies = turn["messages"][1:]
            return bool(reader_agent_id) and bool(replies) and all(
                message.get("agent_id") == reader_agent_id for message in replies
            )

        own_indices = [index for index, turn in enumerate(turns) if own(turn)]
        recent = set(own_indices[-_RESTORE_TOOL_TURNS:])
        return AgentInitializer._rebuild_turns(
            turns,
            recent,
            lambda flat: AgentInitializer._attribute_history(
                AgentInitializer._filter_text_only_messages(flat), reader_agent_id
            ),
        )

    @staticmethod
    def _restored_history(messages: list, cut_off: bool = False) -> list:
        """Rebuild a solo conversation's stored history for a fresh runtime.

        The most recent turns keep their tool calls and results, clipped (see
        _restorable_turn); older turns are reduced to user text and the final
        assistant text.

        With ``cut_off`` a turn that stops short of its answer is closed right
        after its last answered step, with a note naming the tool calls it
        made. A recent one then keeps its steps like any other and the work can
        be picked up where it stopped; an older one flattens to that note. Only
        for callers that know no turn of the session is still running.
        """
        from agent.protocol.message_utils import identify_complete_turns

        turns = identify_complete_turns(messages)
        if cut_off:
            turns = [{"messages": AgentInitializer._closed_turn(t["messages"])} for t in turns]
        recent = set(range(max(0, len(turns) - _RESTORE_TOOL_TURNS), len(turns)))
        return AgentInitializer._rebuild_turns(
            turns, recent, AgentInitializer._filter_text_only_messages
        )

    @staticmethod
    def _closed_turn(messages: list) -> list:
        """A turn cut off before its answer, closed after its last answered step."""

        def calls(message) -> list:
            content = message.get("content")
            if message.get("role") != "assistant" or not isinstance(content, list):
                return []
            return [b for b in content if isinstance(b, dict) and b.get("type") == "tool_use"]

        if not messages or (messages[-1].get("role") == "assistant" and not calls(messages[-1])):
            return messages
        kept = list(messages)
        # A call whose result never came is dropped: nothing says it finished.
        while len(kept) > 1 and kept[-1].get("role") == "assistant":
            kept.pop()
        made = [block for message in kept for block in calls(message)]
        return kept + [{
            "role": "assistant",
            "content": [{"type": "text", "text": _interruption_note(made)}],
        }]

    @staticmethod
    def _rebuild_turns(turns: list, recent: set, flatten) -> list:
        """Keep the tool calls of the turns in *recent*, flatten the rest.

        A recent turn whose tool calls cannot be replayed intact is flattened
        like any other. Consecutive flattened turns go through *flatten*
        together so it sees them in order.
        """
        from agent.protocol.message_utils import sanitize_claude_messages

        rebuilt: list = []
        flat: list = []
        for index, turn in enumerate(turns):
            kept = (
                AgentInitializer._restorable_turn(turn["messages"])
                if index in recent else None
            )
            if kept is None:
                flat.extend(turn["messages"])
                continue
            if flat:
                rebuilt.extend(flatten(flat))
                flat = []
            rebuilt.extend(kept)
        if flat:
            rebuilt.extend(flatten(flat))
        sanitize_claude_messages(rebuilt)
        return rebuilt

    @staticmethod
    def _restorable_turn(messages: list) -> Optional[list]:
        """A stored turn, clipped for replay, or None when it cannot be replayed.

        Only text, tool_use and tool_result blocks are kept. A turn is replayed
        only when it opens with the user's query, closes on an assistant reply,
        and every tool call is answered in the very next message — anything
        else (a run cut off mid-call, a partial write) would be rejected by the
        provider, so the caller falls back to the turn's text.
        """
        kept = []
        for message in messages:
            role = message.get("role")
            if role not in ("user", "assistant"):
                return None
            content = message.get("content")
            if isinstance(content, str):
                if content.strip():
                    kept.append({"role": role, "content": content})
                continue
            if not isinstance(content, list):
                return None
            blocks = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                kind = block.get("type")
                if kind == "text":
                    if block.get("text"):
                        blocks.append({"type": "text", "text": block["text"]})
                elif kind == "tool_use":
                    if not block.get("id") or not block.get("name"):
                        return None
                    blocks.append({
                        **block,
                        "id": _UNSAFE_TOOL_ID_CHARS.sub("_", str(block["id"])),
                        "input": AgentInitializer._clip_tool_input(block.get("input")),
                    })
                elif kind == "tool_result":
                    if not block.get("tool_use_id"):
                        return None
                    blocks.append({
                        **block,
                        "tool_use_id": _UNSAFE_TOOL_ID_CHARS.sub("_", str(block["tool_use_id"])),
                        "content": AgentInitializer._clip_tool_result(block.get("content")),
                    })
            if blocks:
                kept.append({"role": role, "content": blocks})

        if len(kept) < 2 or kept[0]["role"] != "user" or kept[-1]["role"] != "assistant":
            return None

        def block_ids(message, kind, key):
            content = message["content"]
            if not isinstance(content, list):
                return []
            return [b[key] for b in content if b.get("type") == kind]

        if block_ids(kept[0], "tool_result", "tool_use_id"):
            return None
        for index, message in enumerate(kept):
            if message["role"] == "user":
                results = block_ids(message, "tool_result", "tool_use_id")
                calls = block_ids(kept[index - 1], "tool_use", "id") if index else []
                if results and set(results) != set(calls):
                    return None
                if len(results) != len(set(results)):
                    return None
                continue
            calls = block_ids(message, "tool_use", "id")
            if not calls:
                continue
            if len(calls) != len(set(calls)):
                return None
            following = kept[index + 1] if index + 1 < len(kept) else None
            if following is None or following["role"] != "user":
                return None
            if set(block_ids(following, "tool_result", "tool_use_id")) != set(calls):
                return None
        return kept

    @staticmethod
    def _clip_tool_result(content) -> str:
        """A tool result as plain text, cut to the restore limit."""
        if isinstance(content, list):
            parts = []
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    parts.append(block.get("text", ""))
                elif block.get("type") in ("image", "image_url"):
                    parts.append("[image]")
            text = "\n".join(p for p in parts if p)
        elif isinstance(content, str):
            text = content
        elif content is None:
            text = ""
        else:
            text = json.dumps(content, ensure_ascii=False)
        if len(text) > _RESTORE_TOOL_RESULT_MAX_CHARS:
            text = (
                text[:_RESTORE_TOOL_RESULT_MAX_CHARS]
                + f"\n\n[Historical output truncated: {len(text)} -> "
                f"{_RESTORE_TOOL_RESULT_MAX_CHARS} chars]"
            )
        return text

    @staticmethod
    def _clip_tool_input(value, depth: int = 0):
        """Tool call arguments with every long string cut to the restore limit.

        The structure is left as it was so the call still parses as arguments.
        """
        if value is None and depth == 0:
            return {}
        if isinstance(value, str):
            if len(value) > _RESTORE_TOOL_ARG_MAX_CHARS:
                return value[:_RESTORE_TOOL_ARG_MAX_CHARS] + f"…[{len(value)} chars]"
            return value
        if depth >= 8:
            return value
        if isinstance(value, dict):
            return {k: AgentInitializer._clip_tool_input(v, depth + 1) for k, v in value.items()}
        if isinstance(value, list):
            return [AgentInitializer._clip_tool_input(v, depth + 1) for v in value]
        return value

    @staticmethod
    def _filter_text_only_messages(messages: list) -> list:
        """
        Extract clean user/assistant turn pairs from raw message history.

        Groups messages into turns (each starting with a real user query),
        then keeps only:
        - The first user text in each turn (the actual user input)
        - The last assistant text in each turn (the final answer)
        - Any teammate turn inside it (see below)

        All tool_use, tool_result, intermediate assistant thoughts, and
        internal hint messages injected by the agent loop are discarded.

        Work handed to a teammate is the exception. It arrives as an
        ``agent_delegate`` result, and dropping it with the rest of the tool
        chain leaves the teammate's answer looking like something the speaker
        knew by itself — which is what teaches it to answer in a teammate's
        place instead of asking. So the reply is lifted back out as a turn of
        its own, attributed to whoever wrote it.
        """

        def _extract_text(content) -> str:
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                parts = [
                    b.get("text", "")
                    for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                ]
                return "\n".join(p for p in parts if p).strip()
            return ""

        def _is_real_user_msg(msg: dict) -> bool:
            """True for actual user input, False for tool_result or internal hints."""
            if msg.get("role") != "user":
                return False
            content = msg.get("content")
            if isinstance(content, list):
                has_tool_result = any(
                    isinstance(b, dict) and b.get("type") == "tool_result"
                    for b in content
                )
                if has_tool_result:
                    return False
            text = _extract_text(content)
            return bool(text)

        def _delegated_turn(block: dict):
            """The teammate's reply carried by an ``agent_delegate`` result."""
            raw = block.get("content")
            if isinstance(raw, list):
                raw = _extract_text(raw)
            if not isinstance(raw, str) or not raw.strip():
                return None
            try:
                payload = json.loads(raw)
            except ValueError:
                return None
            if not isinstance(payload, dict):
                return None
            author = payload.get("agent_id") or ""
            said = payload.get("content")
            if not author or not isinstance(said, str) or not said.strip():
                return None
            said = said.strip()
            if len(said) > _DELEGATED_REPLY_MAX_CHARS:
                said = said[:_DELEGATED_REPLY_MAX_CHARS] + "…"
            return said, author, True

        # Group into turns: each turn starts with a real user message
        turns = []
        current_turn = None
        handed_off = set()
        for msg in messages:
            if _is_real_user_msg(msg):
                if current_turn is not None:
                    turns.append(current_turn)
                current_turn = {"user": msg, "assistants": []}
                continue
            if current_turn is None:
                continue
            content = msg.get("content")
            blocks = content if isinstance(content, list) else []
            if msg.get("role") == "assistant":
                for block in blocks:
                    if (
                        isinstance(block, dict)
                        and block.get("type") == "tool_use"
                        and block.get("name") == "agent_delegate"
                    ):
                        handed_off.add(block.get("id"))
                text = _extract_text(content)
                if text:
                    current_turn["assistants"].append(
                        (text, msg.get("agent_id") or "", False)
                    )
                continue
            # A tool_result rides on a ``user`` message. Only a hand-off is
            # lifted out of one; every other result stays discarded.
            for block in blocks:
                if (
                    isinstance(block, dict)
                    and block.get("type") == "tool_result"
                    and block.get("tool_use_id") in handed_off
                ):
                    spoke = _delegated_turn(block)
                    if spoke:
                        current_turn["assistants"].append(spoke)
        if current_turn is not None:
            turns.append(current_turn)

        # Build result: one user msg + one assistant msg per turn
        filtered = []
        for turn in turns:
            user_text = _extract_text(turn["user"].get("content"))
            if not user_text:
                continue
            filtered.append({
                "role": "user",
                "content": [{"type": "text", "text": user_text}]
            })
            if not turn["assistants"]:
                continue
            # The speaker's intermediate thoughts are still dropped — only its
            # last text is the answer. A teammate's turn is another voice, so
            # it is kept where it happened rather than folded into that answer.
            spoken = [said for said in turn["assistants"][:-1] if said[2]]
            spoken.append(turn["assistants"][-1])
            for text, author, _handed_off in spoken:
                reply = {
                    "role": "assistant",
                    "content": [{"type": "text", "text": text}],
                }
                if author:
                    reply["agent_id"] = author
                filtered.append(reply)

        return filtered
    
    def _load_env_file(self):
        """Load environment variables from .env file"""
        env_file = expand_path("~/.cow/.env")
        if os.path.exists(env_file):
            try:
                from dotenv import load_dotenv
                load_dotenv(env_file, override=True)
            except ImportError:
                logger.warning("[AgentInitializer] python-dotenv not installed")
            except Exception as e:
                logger.warning(f"[AgentInitializer] Failed to load .env file: {e}")
    
    def _setup_memory_system(self, workspace_root: str, session_id: Optional[str] = None):
        """
        Setup memory system
        
        Returns:
            (memory_manager, memory_tools) tuple
        """
        memory_manager = None
        memory_tools = []
        
        try:
            from agent.memory import MemoryManager, MemoryConfig, register_memory_config
            from agent.tools import MemorySearchTool, MemoryGetTool
            from config import conf

            # Opt-in via config.json: memory.hit_boost turns the retrieval-hit
            # boost on, hit_boost_weight / hit_boost_max tune it. Off, ranking
            # is unchanged and searches write nothing.
            memory_settings = conf().get("memory")
            if not isinstance(memory_settings, dict):
                memory_settings = {}
            enabled = bool(memory_settings.get("hit_boost"))
            try:
                weight = float(memory_settings.get("hit_boost_weight", 0.05 if enabled else 0.0))
                cap = float(memory_settings.get("hit_boost_max", 1.25))
            except (TypeError, ValueError):
                logger.warning("[AgentInitializer] Invalid memory.hit_boost_* values, boost disabled")
                weight, cap = 0.0, 1.25
            snippet_chars = memory_settings.get("snippet_max_chars", 500)
            if not isinstance(snippet_chars, int) or isinstance(snippet_chars, bool) or snippet_chars < 1:
                logger.warning("[AgentInitializer] Invalid memory.snippet_max_chars, using 500")
                snippet_chars = 500
            memory_config = MemoryConfig(
                workspace_root=workspace_root,
                hit_boost_weight=weight,
                hit_boost_max=cap,
                snippet_max_chars=snippet_chars,
            )
            # Publish per workspace, not process-wide: this runs once per Agent,
            # and a single global slot would leave the last one to initialize
            # owning where every Agent's memory is written.
            register_memory_config(memory_config)

            embedding_provider = self._init_embedding_provider(
                memory_config, session_id=session_id
            )

            reranker = self._init_reranker()

            memory_manager = MemoryManager(
                memory_config, embedding_provider=embedding_provider, reranker=reranker
            )
            self._sync_memory(memory_manager, session_id)

            memory_tools = [
                MemorySearchTool(memory_manager),
                MemoryGetTool(memory_manager)
            ]
            
            if session_id is None:
                logger.info("[AgentInitializer] Memory system initialized")
        
        except Exception as e:
            logger.warning(f"[AgentInitializer] Memory system not available: {e}")
        
        return memory_manager, memory_tools

    def _init_embedding_provider(self, memory_config, session_id: Optional[str] = None):
        """
        Initialize the embedding provider for memory.

        Delegates to the shared factory so agent init, knowledge sync and
        index rebuild all select the same provider:
          A. Default (no `embedding_provider` in config.json):
             Auto-init OpenAI -> LinkAI fallback.
          B. Explicit (`embedding_provider` is set):
             Initialize the requested vendor.
        """
        from agent.memory import create_default_embedding_provider
        return create_default_embedding_provider()

    def _init_reranker(self):
        """Return the reranker selected by ``rerank_provider``, or None.

        Off by default. The instance is shared across sessions and loads
        nothing until the first memory search, so this stays cheap on the
        session init path.
        """
        from agent.memory.reranker import create_default_reranker
        return create_default_reranker()

    def _sync_memory(self, memory_manager, session_id: Optional[str] = None):
        """Bring the memory index up to date with the workspace files.

        Runs entirely on a background daemon thread. sync() re-embeds any file
        whose hash changed (MEMORY.md / memory/*.md / knowledge/*.md), and each
        embed_batch is a blocking HTTP call that can take 20-50s from China-side
        networks. Daily memory files change on nearly every session, so keeping
        this on the init path made every user's first message wait for that
        round-trip. The index is only read on the *next* memory search, so a
        slightly stale index for the current turn is an acceptable trade-off —
        the same design MCP tool loading already uses.

        Idempotent per workspace: a burst of concurrent session inits dispatches
        at most one sync thread, so messages can't stack up embedding calls.
        """
        if memory_manager.background_indexing:
            memory_manager.sync_files()
            return
        workspace_key = None
        try:
            workspace_key = str(memory_manager.config.get_workspace())
        except Exception:
            workspace_key = None

        with _memory_sync_lock:
            if workspace_key is not None and workspace_key in _memory_sync_inflight:
                return
            if workspace_key is not None:
                _memory_sync_inflight.add(workspace_key)

        def _run():
            try:
                loop = asyncio.new_event_loop()
                try:
                    asyncio.set_event_loop(loop)
                    loop.run_until_complete(memory_manager.sync())
                finally:
                    loop.close()
            except Exception as e:
                logger.warning(f"[AgentInitializer] Memory sync failed: {e}")
            finally:
                if workspace_key is not None:
                    with _memory_sync_lock:
                        _memory_sync_inflight.discard(workspace_key)

        threading.Thread(
            target=_run, daemon=True, name="memory-sync"
        ).start()
    
    def _load_tools(self, workspace_root: str, memory_manager, memory_tools: List, session_id: Optional[str] = None, host_agent_id: Optional[str] = None):
        """Load all tools"""
        from config import conf

        tool_manager = ToolManager()
        tool_manager.load_tools()
        
        tools = []
        file_config = {
            "cwd": workspace_root,
            "memory_manager": memory_manager
        } if memory_manager else {"cwd": workspace_root}
        
        for tool_name in tool_manager.tool_classes.keys():
            try:
                # Skip web_search if no API key is available
                if tool_name == "web_search":
                    from agent.tools.web_search.web_search import WebSearch
                    if not WebSearch.is_available():
                        logger.debug("[AgentInitializer] WebSearch skipped - no search provider configured")
                        continue

                # Skip evolution_undo when self-evolution is disabled: with no
                # evolution there is nothing to roll back, so the tool is dead weight.
                if tool_name == "evolution_undo":
                    from agent.evolution.config import get_evolution_config
                    if not get_evolution_config().enabled:
                        logger.debug("[AgentInitializer] evolution_undo skipped - self-evolution disabled")
                        continue

                if tool_name == "agent_delegate":
                    delegation = conf().get("agent_delegation", {})
                    enabled = delegation is not False and (
                        not isinstance(delegation, dict)
                        or delegation.get("enabled", True)
                    )
                    # Delegation only makes sense once a conversation actually has
                    # teammates in it, so it is the conversation's roster that
                    # decides — not how many Agents this instance defines, which
                    # says nothing about teammates reached over the transport.
                    shared = self._is_shared_conversation(
                        session_id or "", host_agent_id or ""
                    )
                    if not enabled or not shared:
                        logger.debug(
                            "[AgentInitializer] agent_delegate skipped - "
                            "needs a conversation with teammates"
                        )
                        continue

                # Special handling for EnvConfig tool
                if tool_name == "env_config":
                    from agent.tools import EnvConfig
                    tool = EnvConfig({"agent_bridge": self.agent_bridge})
                else:
                    tool = tool_manager.create_tool(tool_name)

                if tool:
                    # Apply workspace config to file operation tools.
                    # Merge into the existing tool.config (set by ToolManager from
                    # config.json's `tools.<name>` section) instead of replacing
                    # it, otherwise per-tool user configs (e.g. browser.cdp_endpoint)
                    # would be silently dropped.
                    if tool_name in ['read', 'write', 'edit', 'bash', 'python', 'search_files', 'ls', 'web_fetch', 'send', 'browser']:
                        merged_config = dict(getattr(tool, 'config', None) or {})
                        merged_config.update(file_config)
                        tool.config = merged_config
                        tool.cwd = merged_config.get("cwd", getattr(tool, 'cwd', None))
                        if hasattr(tool, 'timeout'):
                            # create_tool() builds the instance before tool_configs is
                            # merged in, so a config-derived .timeout is frozen at its
                            # __init__-time default; re-derive it here like cwd above,
                            # for any tool that has one (not name-gated to grep,
                            # so a future tool with a .timeout attribute isn't missed).
                            tool.timeout = merged_config.get("timeout", getattr(tool, 'timeout', None))
                        if 'memory_manager' in merged_config:
                            tool.memory_manager = merged_config['memory_manager']
                        # Re-derive config-derived attributes that were set during
                        # __init__ (before tool.config was populated from user config).
                        # bash is the only tool with such attributes (default_timeout,
                        # safety_mode); the general pattern works for any tool.
                        if hasattr(tool, 'default_timeout'):
                            tool.default_timeout = merged_config.get(
                                "timeout", tool.default_timeout
                            )
                        if hasattr(tool, 'safety_mode'):
                            tool.safety_mode = merged_config.get(
                                "safety_mode", tool.safety_mode
                            )
                    tools.append(tool)
            except Exception as e:
                logger.warning(f"[AgentInitializer] Failed to load tool {tool_name}: {e}")

        # Add MCP tools (snapshot to avoid races with the background loader)
        mcp_tools_snapshot = list(tool_manager._mcp_tool_instances.items())
        if mcp_tools_snapshot:
            for _, mcp_tool in mcp_tools_snapshot:
                tools.append(mcp_tool)
            if session_id is None:
                names = [name for name, _ in mcp_tools_snapshot]
                logger.info(
                    f"[AgentInitializer] Added {len(names)} MCP tool(s): {names}"
                )

        # Add tools provided by enabled plugins
        from agent import plugin
        plugin_tools = plugin.plugin_tools()
        if plugin_tools:
            known = {t.name for t in tools}
            tools.extend(t for t in plugin_tools if t.name not in known)

        # Add memory tools
        if memory_tools:
            tools.extend(memory_tools)
            if session_id is None:
                logger.info(f"[AgentInitializer] Added {len(memory_tools)} memory tools")
        
        if session_id is None:
            logger.info(f"[AgentInitializer] Loaded {len(tools)} tools: {[t.name for t in tools]}")
        
        return tools
    
    def _initialize_scheduler(
        self,
        tools: List,
        session_id: Optional[str] = None,
        workspace_root: str = None,
        agent_id: str = None,
    ):
        """Initialize scheduler service if needed.

        Serialize the check-and-set under a module-level lock so concurrent
        first-time session inits cannot each create a new SchedulerService
        (which would leak background scanning threads).
        """
        if agent_id not in self.agent_bridge.scheduler_agent_ids:
            with _scheduler_init_lock:
                if agent_id not in self.agent_bridge.scheduler_agent_ids:
                    try:
                        from agent.tools.scheduler.integration import init_scheduler
                        if init_scheduler(
                            self.agent_bridge,
                            workspace_root=workspace_root,
                            agent_id=agent_id,
                        ):
                            self.agent_bridge.scheduler_agent_ids.add(agent_id)
                            self.agent_bridge.scheduler_initialized = True
                            if session_id is None:
                                logger.info(
                                    f"[AgentInitializer] Scheduler initialized "
                                    f"for agent={agent_id}"
                                )
                    except Exception as e:
                        logger.warning(f"[AgentInitializer] Failed to initialize scheduler: {e}")
        
        # Inject scheduler dependencies
        if agent_id in self.agent_bridge.scheduler_agent_ids:
            try:
                from agent.tools.scheduler.integration import get_task_store, get_scheduler_service
                from agent.tools import SchedulerTool
                from config import conf
                
                task_store = get_task_store(
                    workspace_root=workspace_root, agent_id=agent_id
                )
                scheduler_service = get_scheduler_service(
                    workspace_root=workspace_root, agent_id=agent_id
                )
                
                for tool in tools:
                    if isinstance(tool, SchedulerTool):
                        tool.task_store = task_store
                        tool.scheduler_service = scheduler_service
                        if not tool.config:
                            tool.config = {}
                        raw_ct = conf().get("channel_type", "unknown")
                        if isinstance(raw_ct, list):
                            ct = raw_ct[0] if raw_ct else "unknown"
                        elif isinstance(raw_ct, str) and "," in raw_ct:
                            ct = raw_ct.split(",")[0].strip()
                        else:
                            ct = raw_ct
                        tool.config["channel_type"] = ct
                        tool.config["agent_id"] = agent_id
            except Exception as e:
                logger.warning(f"[AgentInitializer] Failed to inject scheduler dependencies: {e}")
    
    def _initialize_skill_manager(
        self, workspace_root: str, session_id: Optional[str] = None, agent_id: Optional[str] = None
    ):
        """Initialize skill manager"""
        try:
            from agent.skills import build_skill_manager
            return build_skill_manager(workspace_dir=workspace_root, agent_id=agent_id)
        except Exception as e:
            logger.warning(f"[AgentInitializer] Failed to initialize SkillManager: {e}")
            return None

    @staticmethod
    def _teammates_getter(
        session_id: Optional[str], agent_id: str, host_agent_id: Optional[str] = None
    ):
        """Resolve this conversation's roster lazily, on each prompt build.

        A closure rather than a resolved list: the Agent instance is cached per
        session, so a roster resolved once here would stay stale until the
        session was evicted, and inviting somebody would not take effect.

        The roster is stored against the conversation's host, who is in the
        room too, so a guest sees the host plus the other members, never itself.
        """
        host_id = host_agent_id or agent_id

        def resolve():
            if not session_id:
                return []
            try:
                from agent.registry import get_agent_registry
                from agent.workspace import session_prefs

                members = session_prefs.get_prefs(session_id, host_id).get("members")
                if not members:
                    return []
                from agent.multiagent import resolve_teammate

                registry = get_agent_registry()
                roster = []
                for member_id in [host_id, *members]:
                    if member_id == agent_id or any(
                        item["id"] == member_id for item in roster
                    ):
                        continue
                    # Local Agent or one reached over the installed transport;
                    # a member that was archived since is simply no longer on
                    # the team, and naming it would invite a failed handover.
                    entry = resolve_teammate(member_id, registry)
                    if entry is not None:
                        roster.append(entry)
                return roster
            except Exception as e:
                logger.warning(f"[AgentInitializer] Failed to resolve teammates: {e}")
                return []

        return resolve
    
    def _get_runtime_info(self, workspace_root: str):
        """Get runtime information with dynamic time support"""
        from config import conf
        from agent.tools.current_time.current_time import current_time_info

        def get_model():
            """Get current model name dynamically from config"""
            return conf().get("model", "unknown")

        def get_device():
            import platform
            from channel.web.core import identity

            system = {"Darwin": "macOS"}.get(platform.system(), platform.system())
            return f"{identity.device_name()} ({system})" if system else identity.device_name()

        return {
            "_get_model": get_model,
            "_get_device": get_device,
            "workspace": workspace_root,
            "channel": ", ".join(conf().get("channel_type")) if isinstance(conf().get("channel_type"), list) else conf().get("channel_type", "unknown"),
            "_get_current_time": current_time_info  # Dynamic time function
        }
    
    def _migrate_config_to_env(self, workspace_root: str):
        """Migrate API keys from config.json to .env file"""
        from agent.tools.env_config.env_config import ENV_FILE_LOCK

        with ENV_FILE_LOCK:
            self._sync_config_keys_to_env()

    def _sync_config_keys_to_env(self):
        from config import conf
        from common.atomic_write import write_text_atomic

        key_mapping = {
            "open_ai_api_key": "OPENAI_API_KEY",
            "open_ai_api_base": "OPENAI_API_BASE",
            "gemini_api_key": "GEMINI_API_KEY",
            "claude_api_key": "CLAUDE_API_KEY",
            "linkai_api_key": "LINKAI_API_KEY",
        }
        
        env_file = expand_path("~/.cow/.env")
        
        # Read existing env vars (key -> value)
        existing_env_vars = {}
        if os.path.exists(env_file):
            try:
                with open(env_file, 'r', encoding='utf-8') as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith('#') and '=' in line:
                            key, val = line.split('=', 1)
                            existing_env_vars[key.strip()] = val.strip()
            except Exception as e:
                logger.warning(f"[AgentInitializer] Failed to read .env file: {e}")
        
        # Sync config.json values into .env (add/update/remove)
        updated = False
        for config_key, env_key in key_mapping.items():
            raw = conf().get(config_key, "")
            value = raw.strip() if raw else ""
            old_value = existing_env_vars.get(env_key)

            if value:
                if old_value == value:
                    continue
                existing_env_vars[env_key] = value
                os.environ[env_key] = value
                updated = True
            else:
                if old_value is None:
                    continue
                existing_env_vars.pop(env_key, None)
                os.environ.pop(env_key, None)
                updated = True

        if updated:
            try:
                env_dir = os.path.dirname(env_file)
                os.makedirs(env_dir, exist_ok=True)

                # Readers run concurrently (every bash call loads this file), so
                # it must never be seen truncated or half-written.
                lines = [
                    '# Environment variables for agent',
                    '# Auto-managed - synced from config.json on startup',
                    '',
                ]
                lines.extend(f'{key}={value}' for key, value in sorted(existing_env_vars.items()))
                write_text_atomic(env_file, '\n'.join(lines) + '\n')
                try:
                    os.chmod(env_file, 0o600)
                except OSError:
                    pass

                logger.info("[AgentInitializer] Synced API keys from config.json to .env")
            except Exception as e:
                logger.warning(f"[AgentInitializer] Failed to sync API keys: {e}")

    @staticmethod
    def _next_daily_flush_target(
        now: datetime.datetime,
        last_run_date,
        jitter_min: int,
        jitter_sec: int,
    ):
        """Return ``(target, wait_seconds)`` for the next 23:50-23:55 flush in *now*'s zone."""
        target = now.replace(hour=23, minute=jitter_min, second=jitter_sec, microsecond=0)
        # Always schedule for tomorrow if we already ran today, or if target time has passed
        if target <= now or (last_run_date == now.date()):
            target += datetime.timedelta(days=1)
        # Convert to UTC before subtracting so DST transitions sleep the real
        # elapsed duration rather than naive wall-clock seconds.
        wait_seconds = (
            target.astimezone(datetime.timezone.utc) - now.astimezone(datetime.timezone.utc)
        ).total_seconds()
        return target, max(0.0, wait_seconds)

    def _start_daily_flush_timer(self):
        """Start a background thread that flushes all agents' memory daily at 23:55."""
        # One loop per process: reset_bot() creates a new initializer, and the
        # running loop must flush through it instead of a second loop starting.
        with AgentInitializer._daily_flush_lock:
            AgentInitializer._daily_flush_initializer = self
            if AgentInitializer._daily_flush_started:
                return
            AgentInitializer._daily_flush_started = True

        import threading
        from common.timezone import now_in_timezone

        def _daily_flush_loop():
            import random
            last_run_date = None  # Track last successful run date to prevent same-day re-trigger
            while True:
                try:
                    now = now_in_timezone()
                    jitter_min = random.randint(50, 55)
                    jitter_sec = random.randint(0, 59)
                    target, wait_seconds = AgentInitializer._next_daily_flush_target(
                        now, last_run_date, jitter_min, jitter_sec
                    )
                    logger.info(f"[DailyFlush] Next flush at {target.strftime('%Y-%m-%d %H:%M:%S')} (in {wait_seconds/3600:.1f}h)")
                    time.sleep(wait_seconds)

                    AgentInitializer._daily_flush_initializer._flush_all_agents()
                    # Record the scheduled date: a run that crosses midnight must
                    # not mark the new day as already done.
                    last_run_date = target.date()
                except Exception as e:
                    logger.warning(f"[DailyFlush] Error in daily flush loop: {e}")
                    time.sleep(3600)

        t = threading.Thread(target=_daily_flush_loop, daemon=True)
        t.start()

    def _flush_all_agents(self):
        """Flush memory for all active agent sessions, then run Deep Dream."""
        try:
            from agent import external

            external.flush_daily()
        except Exception as e:
            logger.warning(f"[DailyFlush] External agents failed: {e}")

        agents = [
            (f"{agent_id}:{session_id or 'default'}", agent)
            for agent_id, session_id, agent in self.agent_bridge.iter_agent_instances()
        ]

        if not agents:
            return

        # Phase 1: flush daily summaries
        flushed = 0
        flush_threads = []
        dream_candidates = {}
        for label, agent in agents:
            try:
                if not agent.memory_manager:
                    continue
                dream_candidates.setdefault(
                    agent.agent_id, agent.memory_manager.flush_manager
                )
                with agent.messages_lock:
                    messages = list(agent.messages)
                if not messages:
                    continue
                result = agent.memory_manager.flush_manager.create_daily_summary(messages)
                if result:
                    flushed += 1
                    t = agent.memory_manager.flush_manager._last_flush_thread
                    if t:
                        flush_threads.append(t)
            except Exception as e:
                logger.warning(f"[DailyFlush] Failed for session {label}: {e}")

        if flushed:
            logger.info(f"[DailyFlush] Flushed {flushed}/{len(agents)} agent session(s)")

        # Wait for all flush threads to finish before dreaming
        for t in flush_threads:
            t.join(timeout=60)

        # Phase 2: Deep Dream — distill daily memories → MEMORY.md + dream diary
        for agent_id, dream_candidate in dream_candidates.items():
            try:
                result = dream_candidate.deep_dream()
                if result:
                    logger.info(
                        f"[DeepDream] Memory distillation completed for "
                        f"agent={agent_id}"
                    )
            except Exception as e:
                logger.warning(f"[DeepDream] Failed for agent={agent_id}: {e}")
