"""Keyword file replies must carry the decoded file name, not the URL-encoded one."""
import importlib
from pathlib import Path
from types import SimpleNamespace

import plugins
from bridge.context import Context, ContextType
from bridge.reply import ReplyType
from plugins import Event, EventContext

plugins.instance.current_plugin_path = "./plugins/keyword"
keyword_module = importlib.import_module("plugins.keyword.keyword")
plugins.instance.current_plugin_path = None
Keyword = plugins.instance.plugins["KEYWORD"]


def handle(url):
    plugin = Keyword.__new__(Keyword)
    plugin.keyword = {"download": url}
    event = EventContext(Event.ON_HANDLE_CONTEXT, {"context": Context(ContextType.TEXT, "download"), "reply": None})
    plugin.on_handle_context(event)
    return event["reply"]


def _fake_get(url, **kwargs):
    return SimpleNamespace(status_code=200, content=b"data")


def test_percent_encoded_file_name_is_decoded(monkeypatch, tmp_path):
    monkeypatch.setattr(keyword_module.state_dir, "tmp_dir", lambda: tmp_path)
    monkeypatch.setattr(keyword_module.requests, "get", _fake_get)
    reply = handle("https://files.invalid/docs/%E4%BA%A7%E5%93%81%E6%89%8B%E5%86%8C.pdf")
    assert reply.type is ReplyType.FILE
    assert Path(reply.content).name == "产品手册.pdf"
    assert Path(reply.content).read_bytes() == b"data"


def test_space_in_file_name_is_decoded(monkeypatch, tmp_path):
    monkeypatch.setattr(keyword_module.state_dir, "tmp_dir", lambda: tmp_path)
    monkeypatch.setattr(keyword_module.requests, "get", _fake_get)
    reply = handle("https://files.invalid/price%20list.xlsx")
    assert Path(reply.content).name == "price list.xlsx"


def test_encoded_separator_stays_inside_download_dir(monkeypatch, tmp_path):
    monkeypatch.setattr(keyword_module.state_dir, "tmp_dir", lambda: tmp_path)
    monkeypatch.setattr(keyword_module.requests, "get", _fake_get)
    reply = handle("https://files.invalid/..%2F..%2Freport.pdf")
    path = Path(reply.content)
    assert path.name == "report.pdf"
    assert path.parent.parent == tmp_path
    assert path.read_bytes() == b"data"
