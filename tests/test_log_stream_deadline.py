"""The log tail stream's ten minute cap is a duration, so it must not follow the wall clock."""

import time as real_time

from channel.web.api import logs as logs_module


class ForwardJumpClock:
    """Wall clock jumping an hour forward per read; monotonic advancing a millisecond per read."""

    def __init__(self):
        self._wall = 1_000.0
        self._monotonic = 0.0

    def time(self):
        self._wall += 3_600.0
        return self._wall

    def monotonic(self):
        self._monotonic += 0.001
        return self._monotonic

    def sleep(self, seconds):
        pass

    def __getattr__(self, name):
        return getattr(real_time, name)


def test_the_log_stream_keeps_tailing_after_a_clock_jump(tmp_path, monkeypatch):
    """A forward wall-clock step ended the terminal's log stream on its first pass.

    ``LogsHandler.GET`` streams ``run.log`` and stops after ten minutes:
    ``deadline = time.time() + 600`` with ``while time.time() < deadline``. A clock
    correction makes the very first check fail, so the browser's terminal view gets
    the initial tail and then nothing - no new lines and no keepalive.
    """
    log_path = tmp_path / "run.log"
    log_path.write_text("first line\n", encoding="utf-8")

    monkeypatch.setattr(logs_module, "_require_auth", lambda: None)
    monkeypatch.setattr(logs_module.web, "header", lambda *args, **kwargs: None)
    monkeypatch.setattr(logs_module, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(logs_module, "time", ForwardJumpClock())

    stream = logs_module.LogsHandler().GET()

    init = next(stream)
    assert b'"type": "init"' in init
    second = next(stream)
    stream.close()

    assert b"keepalive" in second, second
