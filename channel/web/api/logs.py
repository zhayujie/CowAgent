"""The logs view's endpoints: /api/logs.

Tails the log file for the terminal view and serves the whole file for
download.
"""

import json
import os
import time

import web

from channel.web.core._common import _require_auth
from common.log import logger
from common.utils import tail_lines
from config import get_data_root

_TAIL_LINE_LIMIT = 200


def _follow_replaced(path: str, handle):
    """Return a handle on whatever *path* points at right now.

    The tail holds the inode it opened. A restart recreates ``run.log`` (and an
    operator can rotate it by hand), after which that inode is a file nobody
    appends to any more — the stream just goes quiet, with no error to show for
    it. Comparing device and inode is what tells the two apart.
    """
    try:
        current = os.fstat(handle.fileno())
        stat = os.stat(path)
        if (stat.st_dev, stat.st_ino) == (current.st_dev, current.st_ino):
            return handle
        reopened = open(path, 'r', encoding='utf-8', errors='replace')
    except OSError:
        # The new file is not readable (yet); keep following the old handle.
        return handle
    handle.close()
    return reopened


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
            handle = None
            try:
                handle = open(log_path, 'r', encoding='utf-8', errors='replace')
                handle.seek(0, 2)
                try:
                    chunk = ''.join(tail_lines(log_path, _TAIL_LINE_LIMIT, end_offset=handle.tell()))
                    payload = json.dumps({"type": "init", "content": chunk}, ensure_ascii=False)
                    initialized = True
                    yield f"data: {payload}\n\n".encode('utf-8')
                except Exception as e:
                    payload = json.dumps({"type": "error", "message": str(e)}, ensure_ascii=False)
                    yield f"data: {payload}\n\n".encode('utf-8')
                    return

                deadline = time.monotonic() + 600  # 10 min max
                while time.monotonic() < deadline:
                    handle = _follow_replaced(log_path, handle)
                    if os.fstat(handle.fileno()).st_size < handle.tell():
                        handle.seek(0)
                    line = handle.readline()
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
            finally:
                if handle is not None:
                    handle.close()

        return generate()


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
            with open(log_path, 'rb') as f:
                data = f.read()
        except Exception as e:
            logger.error(f"[WebChannel] Log download error: {e}")
            raise web.internalerror()

        # Timestamped name so multiple downloads don't overwrite each other.
        fname = f"cowagent-{time.strftime('%Y%m%d-%H%M%S')}.log"
        web.header('Content-Type', 'text/plain; charset=utf-8')
        web.header('Content-Disposition', f'attachment; filename="{fname}"')
        web.header('Content-Length', str(len(data)))
        web.header('Cache-Control', 'no-store')
        return data
