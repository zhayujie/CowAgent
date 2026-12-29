import logging
import os
import sys

from cli.data_root import data_root


class _Utf8ConsoleStream:
    """Write UTF-8 to a borrowed buffer without owning or closing it."""

    def __init__(self, buffer):
        self.buffer = buffer

    def write(self, text):
        self.buffer.write(text.encode("utf-8", errors="replace"))
        return len(text)

    def flush(self):
        self.buffer.flush()


def _log_path():
    # Same place as config.get_data_root(); config imports this module.
    path = data_root(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    os.makedirs(path, exist_ok=True)
    return os.path.join(path, "run.log")


def _reset_logger(log):
    for handler in list(log.handlers):
        handler.close()
        log.removeHandler(handler)
        del handler
    log.handlers.clear()
    log.propagate = False
    stdout = sys.stdout
    if hasattr(stdout, "buffer"):
        stdout = _Utf8ConsoleStream(stdout.buffer)
    console_handle = logging.StreamHandler(stdout)
    console_handle.setFormatter(
        logging.Formatter(
            "[%(levelname)s][%(asctime)s][%(filename)s:%(lineno)d] - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    log.addHandler(console_handle)
    # File logging is best-effort: if the log path isn't writable (e.g. a
    # packaged app installed under Program Files run by a non-admin user, with
    # an unwritable CWD), fall back to console-only instead of crashing the
    # whole process at import time.
    try:
        file_handle = logging.FileHandler(_log_path(), encoding="utf-8")
        file_handle.setFormatter(
            logging.Formatter(
                "[%(levelname)s][%(asctime)s][%(filename)s:%(lineno)d] - %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
            )
        )
        log.addHandler(file_handle)
    except OSError as exc:
        console_handle.handle(
            logging.LogRecord(
                "log", logging.WARNING, __file__, 0,
                "[log] file logging disabled (log path not writable): %s",
                (str(exc),), None,
            )
        )


def _get_logger():
    log = logging.getLogger("log")
    _reset_logger(log)
    log.setLevel(logging.INFO)
    return log


# 日志句柄
logger = _get_logger()
