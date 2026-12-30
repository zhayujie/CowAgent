"""Long-lived CowAgent process driven by run.py over JSON lines on stdin / stdout.

  {"cmd": "init", "workspace": "...", "model": "...", "snippet_chars": 0, "reindex": false}
  {"cmd": "ingest", "session": "...", "message": "...", "clock": "<iso time>"?}
  {"cmd": "ask", "session": "...", "message": "...", "clock": "<iso time>"?}
  -> {"ok": true, "text": "...", "tools": [...]} | {"ok": false, "error": "..."}

Every request is one real agent turn (AgentBridge.agent_reply): the product's
system prompt, tools and memory. After each ingested session the nightly job
runs for it, as it would in the product: daily summary, then Deep Dream.

Env: COWAGENT_DIR, COW_DATA_DIR (holds the generated config.json), OPENAI_API_KEY, OPENAI_BASE_URL.
"""
import asyncio
import contextlib
import json
import os
import sys
import time
import traceback
from datetime import datetime

INGEST_TOOLS = {"memory_search", "memory_get", "read", "write", "edit", "ls", "current_time"}
ASK_TOOLS = {"memory_search", "memory_get", "read", "ls", "current_time"}


def send(obj):
    sys.__stdout__.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.__stdout__.flush()


def setup(req):
    data_dir = os.environ["COW_DATA_DIR"]
    os.makedirs(data_dir, exist_ok=True)
    os.chdir(data_dir)
    sys.path.insert(0, os.environ["COWAGENT_DIR"])
    ws = req["workspace"]
    os.makedirs(ws, exist_ok=True)
    api_key = os.environ.get("OPENAI_API_KEY", "")
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    cfg = {
        "channel_type": "web",
        "model": req["model"],
        "bot_type": "custom",
        "custom_api_base": base_url,
        "open_ai_api_base": base_url,
        "agent": True,
        "agent_workspace": ws,
        "agent_permission_mode": "workspace-write",
        "agent_max_steps": 20,
        "self_evolution_enabled": False,
        "deep_dream_enabled": False,
        "web_password": "",
        "cow_lang": "en",
    }
    if req.get("snippet_chars"):
        cfg["memory"] = {"snippet_max_chars": req["snippet_chars"]}
    with open(os.path.join(data_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    import config as cow_config
    cow_config.load_config()
    from config import conf
    # Keys stay in memory only; the embedding key enables vector search for memory.
    conf()["custom_api_key"] = api_key
    conf()["open_ai_api_key"] = api_key

    if req.get("reindex"):
        from common import state_dir
        db = state_dir.memory_index_db(base=ws)
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(f"{db}{suffix}"):
                os.remove(f"{db}{suffix}")

    from agent.prompt.workspace import ensure_workspace
    ensure_workspace(ws, create_templates=True)
    bootstrap = os.path.join(ws, "BOOTSTRAP.md")
    if os.path.exists(bootstrap):
        os.remove(bootstrap)

    from bridge.bridge import Bridge
    bridge = Bridge().get_agent_bridge()
    if req.get("reindex"):
        # Build the whole index before the first question rather than on the background sync thread.
        from bridge import agent_initializer
        mm = bridge.get_agent(session_id="warmup").memory_manager
        while agent_initializer._memory_sync_inflight:
            time.sleep(1)
        asyncio.run(mm.sync())
    return bridge


def reply(bridge, session, message, allowed):
    from bridge.context import Context, ContextType
    agent = bridge.get_agent(session_id=session)
    agent.tools = [t for t in agent.tools if t.name in allowed]
    ctx = Context(ContextType.TEXT, message, kwargs={
        "session_id": session, "receiver": session, "channel_type": "web", "request_id": session + "-0",
    })
    result = bridge.agent_reply(message, ctx, clear_history=True)
    text = getattr(result, "content", None) or str(result)
    used = []
    for m in getattr(agent, "messages", []) or []:
        content = m.get("content") if isinstance(m, dict) else None
        if isinstance(content, list):
            used += [c.get("name") for c in content if isinstance(c, dict) and c.get("type") == "tool_use"]
    return agent, result, text, [u for u in used if u]


def ask(bridge, req):
    from bridge.reply import ReplyType
    _, result, text, used = reply(bridge, req["session"], req["message"], ASK_TOOLS)
    if getattr(result, "type", None) == ReplyType.ERROR:
        # A model outage comes back as a reply; its text is not an answer.
        raise RuntimeError(text)
    return text, used


def ingest(bridge, req):
    agent, _, text, used = reply(bridge, req["session"], req["message"], INGEST_TOOLS)
    mm = agent.memory_manager
    if mm:
        with agent.messages_lock:
            messages = list(agent.messages)
        fm = mm.flush_manager
        if messages and fm.create_daily_summary(messages):
            t = getattr(fm, "_last_flush_thread", None)
            if t:
                t.join(timeout=600)
        fm.deep_dream(lookback_days=1, force=True)
    return text, used


def clock(req):
    """Run the request at the conversation's own time: daily files, Deep Dream and current_time all read now()."""
    if not req.get("clock"):
        return contextlib.nullcontext()
    import time_machine
    return time_machine.travel(datetime.fromisoformat(req["clock"]).astimezone(), tick=True)


def main():
    # stdout carries the protocol; library logs go to stderr.
    sys.stdout = sys.stderr
    bridge = None
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        try:
            if req["cmd"] == "init":
                bridge = setup(req)
                send({"ok": True})
            elif req["cmd"] == "ingest":
                with clock(req):
                    text, used = ingest(bridge, req)
                send({"ok": True, "text": text, "tools": used})
            elif req["cmd"] == "ask":
                with clock(req):
                    text, used = ask(bridge, req)
                send({"ok": True, "text": text, "tools": used})
        except Exception as e:
            send({"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]})


if __name__ == "__main__":
    main()
