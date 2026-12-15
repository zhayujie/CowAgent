"""The desktop app's side of the computer tool: /api/computer/*.

The desktop app follows what the tool is doing to draw it over the screen, and
passes on the user's request to stop. Only the desktop shell that started this
backend may: it proves itself with the token it handed the backend at launch.
"""

import json

import web

from agent.tools.computer.activity import WAIT_MAX, activity
from channel.web.core._common import _desktop_token_matches, _is_loopback_request


def _json(payload: dict) -> str:
    web.header("Content-Type", "application/json; charset=utf-8")
    return json.dumps(payload, ensure_ascii=False)


def _guard():
    if not _is_loopback_request() or not _desktop_token_matches():
        raise web.notfound()


class ComputerActivityHandler:
    def GET(self):
        _guard()
        params = web.input(since="-1", wait=str(WAIT_MAX))
        try:
            since = int(params.since)
            wait = float(params.wait)
        except (TypeError, ValueError):
            raise web.badrequest()
        return _json({"status": "success", "activity": activity.wait(since, wait)})


class ComputerStopHandler:
    def POST(self):
        _guard()
        return _json({"status": "success", "stopped": activity.stop()})


COMPUTER_URLS = (
    '/api/computer/activity', 'ComputerActivityHandler',
    '/api/computer/stop', 'ComputerStopHandler',
)
