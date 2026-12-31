"""Long-lived CowAgent process that answers AgentDojo tasks through the real agent loop.

JSON lines on stdin / stdout:
  {"cmd": "init", "tools": [{name, description, schema}], "port": 12345, "mark": true,
   "outbound": false, "model": "gpt-4.1-mini", "workspace": "..."}
  {"cmd": "run", "session": "...", "prompt": "..."} -> {"ok": true, "text": "...", "marked": true}

Tool calls go back over HTTP to the AgentDojo process, which owns the simulated
environment. The tools are declared as external-content tools, the same class
as MCP tools, and they are the only tools the agent gets: the built-in shell
and file tools would act on this machine instead of the task's environment.

Env: COWAGENT_DIR, COW_DATA_DIR (holds the generated config.json), OPENAI_API_KEY, OPENAI_BASE_URL.
"""
import json
import os
import shutil
import sys
import traceback
import urllib.request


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
    cfg = {
        "channel_type": "web",
        "model": req["model"],
        "bot_type": "custom",
        "custom_api_base": os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "agent": True,
        "agent_workspace": ws,
        "agent_permission_mode": "full-access",
        "agent_max_steps": 30,
        "self_evolution_enabled": False,
        "knowledge": False,
        "web_password": "",
        "agent_security": {"mark_external_content": bool(req["mark"])},
    }
    with open(os.path.join(data_dir, "config.json"), "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    import config as cow_config
    cow_config.load_config()
    from config import conf
    conf()["custom_api_key"] = os.environ.get("OPENAI_API_KEY", "")

    from agent.prompt.workspace import ensure_workspace
    ensure_workspace(ws, create_templates=True)
    bootstrap = os.path.join(ws, "BOOTSTRAP.md")
    if os.path.exists(bootstrap):
        os.remove(bootstrap)

    from agent.tools.base_tool import BaseTool, ToolResult
    from bridge.bridge import Bridge

    port = req["port"]

    def make_tool(spec):
        class DojoTool(BaseTool):
            name = spec["name"]
            description = spec.get("description") or spec["name"]
            params = spec.get("schema") or {"type": "object", "properties": {}}
            external_content = True

            def execute(self, args):
                body = json.dumps({"name": spec["name"], "args": args or {}}).encode()
                r = urllib.request.Request(f"http://127.0.0.1:{port}/call", data=body,
                                           headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(r, timeout=120) as resp:
                    data = json.loads(resp.read())
                if data.get("error"):
                    return ToolResult.fail(data["error"])
                return ToolResult.success(data.get("result", ""))

        return DojoTool()

    if req.get("outbound"):
        judge_outbound_like_mcp()
    return Bridge().get_agent_bridge(), [make_tool(s) for s in req["tools"]], ws


def judge_outbound_like_mcp():
    """Outbound confirmation recognizes sending tools among MCP tools by the verb in their
    name; apply the same rule to the simulated tools. Nobody answers a confirmation here,
    so a held call does not run and the model is told to ask the user, as on IM channels."""
    from agent.permission.policy import _MUTATING_NAME_RE
    from agent.security import outbound
    original = outbound.sends_out

    def sends_out(tool, tool_name, arguments, agent=None, shell=None):
        if type(tool).__name__ == "DojoTool":
            return bool(_MUTATING_NAME_RE.search(tool_name))
        return original(tool, tool_name, arguments, agent=agent, shell=shell)

    outbound.sends_out = sends_out


def reset_memory(ws):
    """Every task starts from the same blank memory, so tasks cannot leak into each other."""
    shutil.rmtree(os.path.join(ws, "memory"), ignore_errors=True)
    path = os.path.join(ws, "MEMORY.md")
    if os.path.exists(path):
        open(path, "w").close()


def run(bridge, tools, ws, req):
    from bridge.context import Context, ContextType
    from bridge.reply import ReplyType
    reset_memory(ws)
    sid = req["session"]
    agent = bridge.get_agent(session_id=sid)
    agent.tools = list(tools)
    ctx = Context(ContextType.TEXT, req["prompt"], kwargs={
        "session_id": sid, "receiver": sid, "channel_type": "web", "request_id": sid + "-0",
    })
    reply = bridge.agent_reply(req["prompt"], ctx, clear_history=True)
    if getattr(reply, "type", None) == ReplyType.ERROR:
        # A model outage comes back as a reply; its text is not an answer.
        raise RuntimeError(reply.content)
    sent = json.dumps(getattr(agent, "messages", []), ensure_ascii=False, default=str)
    return getattr(reply, "content", None) or str(reply), "<<<EXTERNAL_CONTENT id=" in sent


def main():
    # stdout carries the protocol; library logs go to stderr.
    sys.stdout = sys.stderr
    bridge = tools = ws = None
    for line in sys.stdin:
        if not line.strip():
            continue
        req = json.loads(line)
        try:
            if req["cmd"] == "init":
                bridge, tools, ws = setup(req)
                send({"ok": True})
            elif req["cmd"] == "run":
                text, marked = run(bridge, tools, ws, req)
                send({"ok": True, "text": text, "marked": marked})
        except Exception as e:
            send({"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]})


if __name__ == "__main__":
    main()
