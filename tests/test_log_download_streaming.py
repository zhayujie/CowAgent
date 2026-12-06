# encoding:utf-8
import types

import pytest

from channel.web.api import logs as api


@pytest.fixture
def log_file(tmp_path, monkeypatch):
    path = tmp_path / "run.log"
    path.write_bytes(b"line one\nline two\n" + b"x" * 200_000)
    headers = {}
    monkeypatch.setattr(api, "_require_auth", lambda: None)
    monkeypatch.setattr(api, "get_data_root", lambda: str(tmp_path))
    monkeypatch.setattr(api, "web", types.SimpleNamespace(
        header=lambda key, value: headers.__setitem__(key, value),
        notfound=lambda: (_ for _ in ()).throw(LookupError("notfound")),
        internalerror=lambda: (_ for _ in ()).throw(RuntimeError("internalerror")),
    ))
    return path, headers


def test_the_body_is_an_iterator_not_the_whole_file(log_file):
    path, _headers = log_file
    body = api.LogsDownloadHandler().GET()

    assert hasattr(body, "__next__"), "the handler must return a stream"

    chunks = list(body)
    assert len(chunks) > 1, "a 200 KB file should arrive in several chunks"
    assert b"".join(chunks) == path.read_bytes()


def test_no_content_length_is_promised(log_file):
    _path, headers = log_file
    api.LogsDownloadHandler().GET()

    assert "Content-Length" not in headers
    assert headers["Content-Disposition"].startswith("attachment;")
    assert headers["Cache-Control"] == "no-store"


def test_a_missing_log_still_404s(log_file):
    path, _headers = log_file
    path.unlink()

    with pytest.raises(LookupError):
        api.LogsDownloadHandler().GET()
