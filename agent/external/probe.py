"""Checking and installing an engine from the console.

Both run as background jobs the console polls: starting an agent the first
time, or installing its adapter, can take a minute or more.

A check answers what the user needs to know before talking to the agent:
is the program there (``not_installed``), does it start and speak ACP, and
does it actually answer a one-line prompt (``needs_login`` when it reports
that it is not signed in). Only an answered prompt counts as ``ready``:
most adapters accept a session without credentials and only refuse on the
first prompt.

Installing only ever runs the fixed command of a preset, never one taken
from the request.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from typing import Dict, Mapping, Optional

from common.log import logger

from agent.external.acp import AUTH_REQUIRED, AcpError
from agent.external.spec import find_program, get_preset, parse_spec

NOT_INSTALLED = "not_installed"
NEEDS_LOGIN = "needs_login"
READY = "ready"
ERROR = "error"

PROBE_TIMEOUT = 90.0
INSTALL_TIMEOUT = 600.0
_PROBE_PROMPT = "This is a connectivity check. Reply with the single word: OK"
_OK_RE = re.compile(r"\bok\b", re.IGNORECASE)
_ERROR_RE = re.compile(
    r"error|unauthori[sz]ed|forbidden|not found|invalid|denied|quota|rate.?limit|\b[45]\d\d\b",
    re.IGNORECASE,
)
_JOB_TTL = 3600.0
_OUTPUT_CHARS = 4000

_jobs: Dict[str, dict] = {}
_jobs_lock = threading.Lock()


def _missing_program(spec) -> Optional[str]:
    """The program a check would have to start but cannot find, if any.

    A preset run through ``npx`` is reported missing too: it would download
    the adapter on first use, which is what installing does up front.
    """
    exe = spec.command[0] if spec.command else ""
    preset = get_preset(spec.preset)
    primary = (preset.get("command") or [""])[0]
    if preset and exe != primary and not find_program(primary, preset):
        return primary
    return None if find_program(exe, preset) else exe


def _failed_reply(reply: str) -> Optional[str]:
    """Why a finished probe turn still did not answer, if it did not.

    Some adapters end the turn normally and pass the model API's error on as
    the reply text (a bad key, an unknown model), so a finished turn alone
    is not an answer.
    """
    if not reply:
        return "the agent finished without a reply"
    if _OK_RE.search(reply):
        return None
    if _ERROR_RE.search(reply):
        return reply
    return None


def _readable(message: str):
    """An API error a program passed on as raw JSON, often nested one in
    another, as its innermost message and HTTP code (0 when none)."""
    text, code = message, 0
    decoder = json.JSONDecoder()
    while "{" in text:
        try:
            data, _ = decoder.raw_decode(text, text.index("{"))
        except ValueError:
            break
        error = data.get("error", data) if isinstance(data, dict) else None
        if not isinstance(error, dict) or not isinstance(error.get("message"), str):
            break
        if isinstance(error.get("code"), int):
            code = error["code"]
        text = error["message"]
    lines = [line.strip() for line in text.strip().splitlines() if line.strip()]
    text = (lines[0] if lines else message.strip())[:300]
    return (f"{text} (HTTP {code})" if code else text), code


def _failure(spec, status: str, message: str, agent_info) -> dict:
    """A failed check; a sign-in problem carries how to sign the engine in."""
    message, code = _readable(message)
    detail = {"status": status, "message": message, "agent": agent_info}
    if (status == NEEDS_LOGIN or code in (401, 403)) and spec.preset:
        preset = get_preset(spec.preset)
        detail.update(login=preset.get("login", ""), env_keys=list(preset.get("env_keys") or []),
                      sign_in=preset.get("sign_in", ""))
    return detail


def check(engine: Mapping, agent_id: str = "probe") -> dict:
    """What state ``engine`` is in; one of the status constants plus detail."""
    from agent.external.session import ExternalSession, Stopped, Turn
    from agent.external.transport import child_env, protected_paths
    from agent.permission import READ_ONLY

    raw = dict(engine)
    raw.setdefault("id", agent_id)
    spec = parse_spec(raw)
    if spec is None:
        return {"status": ERROR, "message": "the engine settings are incomplete"}
    if spec.name == spec.id and spec.command:
        spec = dataclasses.replace(spec, name=os.path.basename(spec.command[0]))
    missing = _missing_program(spec)
    if missing:
        preset = get_preset(spec.preset)
        fallback = list(preset.get("fallback") or [])
        return {
            "status": NOT_INSTALLED,
            "program": missing,
            "installable": bool(preset.get("install")) and bool(shutil.which("npm")),
            "npm": bool(shutil.which("npm")),
            # For a program only its vendor's installer provides.
            "install_hint": (preset.get("install_hint") or {}).get(os.name, ""),
            # Still usable: fetched on first use, which makes that start slow.
            "fallback": bool(fallback) and bool(shutil.which(fallback[0])),
        }

    cwd = tempfile.mkdtemp(prefix="cow-engine-check-")
    session = ExternalSession(spec, READ_ONLY, cwd, child_env(spec), protected_paths())
    started = time.monotonic()
    try:
        turn = Turn(speak=False)
        session.run(_PROBE_PROMPT, turn, PROBE_TIMEOUT)
        reply = turn.content().strip()
        failure = _failed_reply(reply)
        if failure:
            return _failure(spec, ERROR, failure, session.agent_info)
        return {
            "status": READY,
            "agent": session.agent_info,
            "reply": reply[:200],
            "seconds": round(time.monotonic() - started, 1),
        }
    except Stopped:
        return {"status": ERROR, "message": f"no answer within {int(PROBE_TIMEOUT)}s",
                "agent": session.agent_info}
    except AcpError as e:
        status = NEEDS_LOGIN if e.code == AUTH_REQUIRED or "not signed in" in str(e) else ERROR
        return _failure(spec, status, str(e), session.agent_info)
    except Exception as e:
        return _failure(spec, ERROR, str(e), None)
    finally:
        session.close()
        shutil.rmtree(cwd, ignore_errors=True)


def install(preset_name: str) -> dict:
    """Run a preset's install command and report how it went."""
    preset = get_preset(preset_name)
    argv = list(preset.get("install") or [])
    if not argv:
        return {"status": ERROR, "message": f"no installer for '{preset_name}'"}
    exe = shutil.which(argv[0])
    if exe is None:
        return {"status": ERROR, "message": f"'{argv[0]}' was not found; install Node.js first"}
    try:
        proc = subprocess.run(
            [exe, *argv[1:]], capture_output=True, text=True, timeout=INSTALL_TIMEOUT,
            stdin=subprocess.DEVNULL, env=dict(os.environ),
        )
    except subprocess.TimeoutExpired:
        return {"status": ERROR, "message": f"install did not finish within {int(INSTALL_TIMEOUT)}s"}
    except OSError as e:
        return {"status": ERROR, "message": str(e)}
    output = ((proc.stdout or "") + (proc.stderr or ""))[-_OUTPUT_CHARS:]
    if proc.returncode != 0:
        return {"status": ERROR, "message": f"install exited with {proc.returncode}", "output": output}
    return {"status": "installed", "output": output}


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

def _prune(now: float) -> None:
    for job_id in [k for k, j in _jobs.items() if j.get("finished") and now - j["finished"] > _JOB_TTL]:
        _jobs.pop(job_id, None)


def start(kind: str, key: str, work) -> dict:
    """Run ``work`` in the background; a job of the same kind and key already
    running is returned instead of starting a second one."""
    now = time.time()
    with _jobs_lock:
        _prune(now)
        for job in _jobs.values():
            if job["kind"] == kind and job["key"] == key and job["state"] == "running":
                return dict(job)
        job = {"id": uuid.uuid4().hex[:12], "kind": kind, "key": key,
               "state": "running", "started": now, "finished": 0, "result": None}
        _jobs[job["id"]] = job

    def run():
        try:
            result = work()
        except Exception as e:
            logger.warning(f"[ExternalAgent] {kind} job failed: {e}")
            result = {"status": ERROR, "message": str(e)}
        with _jobs_lock:
            job.update(state="done", result=result, finished=time.time())

    threading.Thread(target=run, name=f"engine-{kind}", daemon=True).start()
    return dict(job)


def job(job_id: str) -> Optional[dict]:
    with _jobs_lock:
        found = _jobs.get(job_id)
        return dict(found) if found else None


def start_check(engine: Mapping, agent_id: str = "") -> dict:
    # Keyed by the settings too: a check still running for the engine the
    # Agent had before must not answer for the one it has now.
    key = f"{agent_id}|{json.dumps(dict(engine), sort_keys=True, default=str)}"
    return start("check", key, lambda: check(engine, agent_id or "probe"))


def start_install(preset_name: str) -> dict:
    if not get_preset(preset_name).get("install"):
        raise ValueError(f"no installer for '{preset_name}'")

    def work():
        result = install(preset_name)
        if result.get("status") == "installed":
            from agent.external import spec as spec_module

            spec_module.clear_cache()
        return result

    return start("install", preset_name, work)
