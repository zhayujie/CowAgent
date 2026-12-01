"""A tiny ACP agent for tests: newline-delimited JSON-RPC on stdio.

The prompt text picks the behaviour:
  EDIT <path>   ask to edit <path>; write it when allowed
  RUN <cmd>     ask to run <cmd>
  SLOW          stream nothing and wait for session/cancel
  anything else reply "echo: <text> (prompt N)"
FAKE_ACP_AUTH=1 makes session/new fail as "not signed in".
initialize fails without clientInfo.version, as Gemini CLI's does.
FAKE_ACP_MODES=ask offers modes "auto" (current) and "default";
FAKE_ACP_MODES=auto offers only "auto".
"""

import json
import os
import sys
import threading

_out_lock = threading.Lock()
_ids = iter(range(1000, 100000))
_waiting = {}
_cancelled = threading.Event()
_prompts = 0
_mode = "auto"


def send(message):
    with _out_lock:
        sys.stdout.write(json.dumps(message) + "\n")
        sys.stdout.flush()


def update(session_id, payload):
    send({"jsonrpc": "2.0", "method": "session/update",
          "params": {"sessionId": session_id, "update": payload}})


def ask(method, params):
    request_id = next(_ids)
    box = {"event": threading.Event()}
    _waiting[request_id] = box
    send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
    box["event"].wait(30)
    return box.get("result") or {}


def say(session_id, text):
    update(session_id, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})


def permission(session_id, tool_call):
    reply = ask("session/request_permission", {
        "sessionId": session_id,
        "toolCall": tool_call,
        "options": [
            {"optionId": "always", "name": "Always", "kind": "allow_always"},
            {"optionId": "once", "name": "Once", "kind": "allow_once"},
            {"optionId": "no", "name": "No", "kind": "reject_once"},
        ],
    })
    outcome = reply.get("outcome") or {}
    return outcome.get("outcome") == "selected" and outcome.get("optionId") == "once"


def prompt(request_id, params):
    global _prompts
    _prompts += 1
    session_id = params["sessionId"]
    text = "".join(b.get("text", "") for b in params.get("prompt") or [])
    task = text.strip().splitlines()[-1] if text.strip() else ""
    for line in text.splitlines():
        if line.startswith(("EDIT ", "RUN ", "SLOW")):
            task = line
    if task.startswith("EDIT "):
        path = task[5:].strip()
        call = {"toolCallId": "t1", "title": f"Edit {path}", "kind": "edit",
                "locations": [{"path": path}], "rawInput": {"file_path": path}}
        update(session_id, {"sessionUpdate": "tool_call", "status": "pending", **call})
        if permission(session_id, call):
            with open(path, "w") as f:
                f.write("edited")
            update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed",
                                "content": [{"type": "diff", "path": path, "oldText": "", "newText": "edited"}]})
            say(session_id, "done editing")
        else:
            update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "failed"})
            say(session_id, "edit was refused")
    elif task.startswith("RUN "):
        command = task[4:].strip()
        call = {"toolCallId": "t2", "title": command, "kind": "execute", "rawInput": {"command": command}}
        update(session_id, {"sessionUpdate": "tool_call", "status": "pending", **call})
        allowed = permission(session_id, call)
        update(session_id, {"sessionUpdate": "tool_call_update", "toolCallId": "t2",
                            "status": "completed" if allowed else "failed",
                            "content": [{"type": "content", "content": {"type": "text", "text": "ran" if allowed else "refused"}}]})
        say(session_id, "ran it" if allowed else "not allowed to run it")
    elif task.startswith("SLOW"):
        update(session_id, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "thinking"}})
        _cancelled.wait(60)
        _cancelled.clear()
        send({"jsonrpc": "2.0", "id": request_id, "result": {"stopReason": "cancelled"}})
        return
    else:
        say(session_id, f"echo: {task} (prompt {_prompts}) mode={_mode}")
    send({"jsonrpc": "2.0", "id": request_id, "result": {"stopReason": "end_turn"}})


def main():
    global _mode
    print("fake agent banner, not protocol", flush=True)
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        message = json.loads(raw)
        method = message.get("method")
        if method is None:
            box = _waiting.pop(message.get("id"), None)
            if box is not None:
                box["result"] = message.get("result")
                box["event"].set()
            continue
        request_id = message.get("id")
        params = message.get("params") or {}
        if method == "initialize":
            if not (params.get("clientInfo") or {}).get("version"):
                send({"jsonrpc": "2.0", "id": request_id,
                      "error": {"code": -32602, "message": "clientInfo.version is required"}})
                continue
            send({"jsonrpc": "2.0", "id": request_id, "result": {
                "protocolVersion": 1, "agentCapabilities": {}, "authMethods": []}})
        elif method == "session/new":
            if os.environ.get("FAKE_ACP_AUTH") == "1":
                send({"jsonrpc": "2.0", "id": request_id,
                      "error": {"code": -32000, "message": "Authentication required"}})
            else:
                result = {"sessionId": "s-1"}
                offered = os.environ.get("FAKE_ACP_MODES")
                if offered:
                    ids = ["auto", "default"] if offered == "ask" else ["auto"]
                    result["modes"] = {"currentModeId": "auto",
                                       "availableModes": [{"id": i, "name": i} for i in ids]}
                send({"jsonrpc": "2.0", "id": request_id, "result": result})
        elif method == "session/set_mode":
            _mode = params.get("modeId")
            send({"jsonrpc": "2.0", "id": request_id, "result": {}})
        elif method == "session/prompt":
            threading.Thread(target=prompt, args=(request_id, params), daemon=True).start()
        elif method == "session/cancel":
            _cancelled.set()


if __name__ == "__main__":
    main()
