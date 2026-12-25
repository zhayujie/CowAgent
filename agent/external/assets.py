"""What CowAgent's own data does for an Agent on an external engine.

Its core files (persona, user profile, rules) open each of its sessions. When
it shares CowAgent's data, it also works from the default Agent's memory, the
user's one long-term memory: its turns are summarized into that daily memory,
which Deep Dream distills into MEMORY.md; MEMORY.md and the knowledge index
open its sessions; and memory and knowledge search are served to it as tools
(see :mod:`agent.external.tools`).
"""

from __future__ import annotations

import os
import threading
from typing import Dict, Iterable, List

from common.log import logger
from common.timezone import now_in_timezone

_managers: Dict[str, object] = {}
_lock = threading.Lock()


def memory_manager(workspace: str):
    """The memory of an external Agent's workspace, or None when unavailable."""
    if not workspace:
        return None
    key = os.path.realpath(workspace)
    with _lock:
        manager = _managers.get(key)
        if manager is not None:
            return manager
        try:
            from agent.memory import MemoryConfig, MemoryManager, create_default_embedding_provider
            from bridge.agent_bridge import AgentLLMModel
            from bridge.bridge import Bridge

            manager = MemoryManager(
                MemoryConfig(workspace_root=key),
                embedding_provider=create_default_embedding_provider(),
                llm_model=AgentLLMModel(Bridge()),
            )
            manager.mark_dirty()
        except Exception as e:
            logger.warning(f"[ExternalAgent] memory unavailable for {key}: {e}")
            return None
        _managers[key] = manager
        return manager


def _default_workspace() -> str:
    try:
        from agent.registry import get_agent_registry

        return str(get_agent_registry().get(require_enabled=False).workspace_path)
    except Exception as e:
        logger.debug(f"[ExternalAgent] default workspace unavailable: {e}")
        return ""


def memory_root(spec) -> str:
    """The workspace whose memory an external Agent reads and adds to: the
    default Agent's when it shares CowAgent's data, else none."""
    return _default_workspace() if spec.share_assets else ""


def write_back(workspace: str, exchanges: List[dict], reason: str = "session_end") -> bool:
    """Summarize finished turns into the workspace's daily memory, in the background."""
    if not exchanges:
        return False
    manager = memory_manager(workspace)
    if manager is None:
        return False
    return manager.flush_memory(list(exchanges), reason=reason, max_messages=0)


def daily(sessions: Iterable, workspaces: Iterable[str]) -> None:
    """The nightly pass: summarize live sessions' turns, then distill each
    memory workspace that gained daily memory today."""
    threads = []
    for session in sessions:
        exchanges = session.exchanges()
        root = memory_root(session.spec) if exchanges else ""
        manager = memory_manager(root) if root else None
        if manager is None:
            continue
        try:
            if manager.flush_manager.create_daily_summary(exchanges):
                manager.mark_dirty()
                if manager.flush_manager._last_flush_thread:
                    threads.append(manager.flush_manager._last_flush_thread)
        except Exception as e:
            logger.warning(f"[ExternalAgent] daily summary failed for {session.spec.id}: {e}")
    for thread in threads:
        thread.join(timeout=60)

    # The date write_daily_summary named the file with.
    today = now_in_timezone().strftime("%Y-%m-%d")
    for workspace in {os.path.realpath(w) for w in workspaces if w}:
        if not os.path.isfile(os.path.join(workspace, "memory", f"{today}.md")):
            continue
        manager = memory_manager(workspace)
        if manager is None:
            continue
        try:
            if manager.flush_manager.deep_dream():
                manager.mark_dirty()
                logger.info(f"[DeepDream] Memory distillation completed for {workspace}")
        except Exception as e:
            logger.warning(f"[DeepDream] Failed for {workspace}: {e}")


def publish_dir(spec) -> str:
    """The Agent's websites/ dir when it is served at a public address, else
    "". Web pages and shared files belong there, the same as for an Agent
    CowAgent runs itself."""
    if not spec.workspace:
        return ""
    try:
        from common.publish import get_publish_base_url, get_publish_dir

        if not get_publish_base_url(spec.workspace):
            return ""
        return os.path.realpath(get_publish_dir(spec.workspace, ensure=True))
    except Exception as e:
        logger.debug(f"[ExternalAgent] websites dir unavailable for {spec.id}: {e}")
        return ""


def _publish_rules(spec) -> str:
    try:
        from common.publish import build_publish_prompt

        return "\n".join(build_publish_prompt(spec.workspace)).strip() if spec.workspace else ""
    except Exception as e:
        logger.debug(f"[ExternalAgent] publish rules unavailable for {spec.id}: {e}")
        return ""


def session_context(spec, user_id: str = "") -> str:
    """What opens a session: the Agent's core files, the shared long-term
    memory and knowledge index when it shares CowAgent's data, the skills
    picked for it, and where its web pages and shared files go. In a member's
    conversation the profile is that member's."""
    parts = _core_files(spec.workspace, user_id)
    root = memory_root(spec)
    if root:
        parts += _shared_memory(root)
    skills = _skills_context(spec.id)
    if skills:
        parts.append(skills)
    rules = _publish_rules(spec)
    if rules:
        parts.append(rules)
    if not parts:
        return ""
    return "Context from CowAgent, as of the start of this session:\n\n" + "\n\n".join(parts)


def _core_files(workspace: str, user_id: str = "") -> List[str]:
    from agent.prompt.workspace import (
        DEFAULT_AGENT_FILENAME, DEFAULT_RULE_FILENAME, DEFAULT_USER_FILENAME, load_context_files,
    )

    if not workspace:
        return []
    names = [DEFAULT_AGENT_FILENAME, DEFAULT_USER_FILENAME, DEFAULT_RULE_FILENAME]
    files = {os.path.basename(f.path): f.content for f in load_context_files(workspace, names, user_id=user_id)}
    if DEFAULT_USER_FILENAME not in files:
        # Created before it had a profile of its own: the operator's.
        default_ws = _default_workspace()
        if default_ws:
            files.update({DEFAULT_USER_FILENAME: f.content
                          for f in load_context_files(default_ws, [DEFAULT_USER_FILENAME], user_id=user_id)})
    return [files[name] for name in names if name in files]


def _shared_memory(root: str) -> List[str]:
    from agent.prompt.workspace import DEFAULT_MEMORY_FILENAME, load_context_files

    parts = [f.content for f in load_context_files(root, [DEFAULT_MEMORY_FILENAME])]
    try:
        from agent.prompt.builder import _compact_knowledge_index
        from common import state_dir
        from config import conf

        if conf().get("knowledge", True):
            kdir = state_dir.knowledge_dir(base=root)
            index = kdir / "index.md"
            if index.is_file():
                text = _compact_knowledge_index(index.read_text(encoding="utf-8"))[0].strip()
                if text:
                    parts.append(f"Knowledge base index (pages under {kdir}):\n\n{text}")
    except Exception as e:
        logger.debug(f"[ExternalAgent] knowledge index unavailable: {e}")
    return parts


def _skills_context(agent_id: str) -> str:
    """The Agent's skills that are ready to use, listed for it to read on demand."""
    try:
        from agent.skills.formatter import format_skill_entries_for_prompt
        from agent.skills.manager import build_skill_manager

        listing = format_skill_entries_for_prompt(build_skill_manager(agent_id=agent_id).filter_skills()).strip()
    except Exception as e:
        logger.debug(f"[ExternalAgent] skills unavailable for {agent_id}: {e}")
        return ""
    if not listing:
        return ""
    return ("Skills: when a skill's description matches the task, read the SKILL.md at its "
            "<location> and follow it.\n" + listing)
