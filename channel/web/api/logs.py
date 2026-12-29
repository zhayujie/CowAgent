"""The logs view's endpoints: /api/logs.

Tails the log file for the terminal view and serves the whole file for
download.
"""

import json
import os
import time

import web

from channel.web.api.files import _reveal_path
from channel.web.core._common import _can_reveal_in_file_manager, _require_auth
from common.log import logger
from common.utils import tail_lines
from config import get_data_root

_TAIL_LINE_LIMIT = 200


class LogsHandler:
    def GET(self):
        _require_auth()
        web.header('Content-Type', 'text/event-stream; charset=utf-8')
        web.header('Cache-Control', 'no-cache')
        web.header('X-Accel-Buffering', 'no')

        log_path = os.path.join(get_data_root(), "run.log")

        def generate():
            if not os.path.isfile(log_path):
                yield b"data: {\"type\": \"error\", \"message\": \"run.log not found\"}\n\n"
                return

            # Replay and live tail share one boundary so lines appended while
            # the client consumes the initial event are not skipped.
            initialized = False
            try:
                with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
                    f.seek(0, 2)
                    try:
                        chunk = ''.join(tail_lines(log_path, _TAIL_LINE_LIMIT, end_offset=f.tell()))
                        payload = json.dumps({"type": "init", "content": chunk}, ensure_ascii=False)
                        initialized = True
                        yield f"data: {payload}\n\n".encode('utf-8')
                    except Exception as e:
                        payload = json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)
                        yield f"data: {payload}\n\n".encode('utf-8')
                        return

                    deadline = time.monotonic() + 600  # 10 min max
                    while time.monotonic() < deadline:
                        if os.fstat(f.fileno()).st_size < f.tell():
                            f.seek(0)
                        line = f.readline()
                        if line:
                            payload = json.dumps({"type": "line", "content": line}, ensure_ascii=False)
                            yield f"data: {payload}\n\n".encode('utf-8')
                        else:
                            yield b": keepalive\n\n"
                            time.sleep(1)
            except GeneratorExit:
                return
            except Exception as e:
                if not initialized:
                    payload = json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)
                    yield f"data: {payload}\n\n".encode('utf-8')
                return

        return generate()


_DOWNLOAD_CHUNK_BYTES = 64 * 1024


def _stream_file(handle, chunk_size=_DOWNLOAD_CHUNK_BYTES):
    """Yield a file in chunks and always close it."""
    try:
        while True:
            block = handle.read(chunk_size)
            if not block:
                return
            yield block
    finally:
        handle.close()


class LogsDownloadHandler:
    """Serve the full run.log as a file download for offline troubleshooting.

    The /api/logs stream only replays the last 200 lines; this returns the whole
    file so users can attach it to a bug report.
    """

    def GET(self):
        _require_auth()
        log_path = os.path.join(get_data_root(), "run.log")
        if not os.path.isfile(log_path):
            raise web.notfound()

        try:
            # Open before streaming so a missing file fails before the response starts.
            handle = open(log_path, 'rb')
        except Exception as e:
            logger.error(f"[WebChannel] Log download error: {e}")
            raise web.internalerror()

        # Timestamped name so multiple downloads don't overwrite each other.
        fname = f"cowagent-{time.strftime('%Y%m%d-%H%M%S')}.log"
        web.header('Content-Type', 'text/plain; charset=utf-8')
        web.header('Content-Disposition', f'attachment; filename="{fname}"')
        web.header('Cache-Control', 'no-store')
        # No Content-Length: the app keeps appending to run.log while it streams.
        return _stream_file(handle)


class LogsRevealHandler:
    """POST /api/logs/reveal: show run.log in the system file manager."""

    def POST(self):
        _require_auth()
        web.header('Content-Type', 'application/json; charset=utf-8')
        if not _can_reveal_in_file_manager():
            return json.dumps({"status": "error", "message": "Only available on this machine"})
        log_path = os.path.join(get_data_root(), "run.log")
        if not os.path.isfile(log_path):
            return json.dumps({"status": "error", "message": "run.log not found"})
        try:
            _reveal_path(os.path.realpath(log_path))
        except OSError as e:
            logger.error(f"[WebChannel] Reveal log failed: {e}")
            return json.dumps({"status": "error", "message": str(e)})
        return json.dumps({"status": "success"})
