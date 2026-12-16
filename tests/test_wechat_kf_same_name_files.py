"""Same-named inbound attachments keep their separate payloads."""
from pathlib import Path

from channel.wechat_kf import wechat_kf_message as mod
from channel.wechat_kf.wechat_kf_message import WechatKfMessage


class _FakeResponse:
    """Payload plus the streaming API ``common.media_download`` needs."""

    def __init__(self, headers, payload):
        self.status_code = 200
        self.headers = headers
        self.content = payload

    def iter_content(self, chunk_size=8192):
        yield self.content

    def close(self):
        pass


class _FakeMedia:
    def __init__(self, disposition, payload):
        self._disposition = disposition
        self._payload = payload

    def download(self, media_id):
        return _FakeResponse({"Content-Disposition": self._disposition}, self._payload)


class _FakeClient:
    def __init__(self, disposition, payload):
        self.media = _FakeMedia(disposition, payload)


def test_same_named_files_keep_both_payloads(tmp_path, monkeypatch):
    monkeypatch.setattr(mod, "_get_tmp_dir", lambda: str(tmp_path))
    messages = []
    payloads = [b"first report", b"second report"]
    for index, payload in enumerate(payloads):
        raw = {
            "msgid": f"kfmsg{index}",
            "send_time": 1700000000,
            "origin": 3,
            "msgtype": "file",
            "open_kfid": "wk_open_kfid",
            "external_userid": "wm_external_userid",
            "file": {"media_id": f"media{index}"},
        }
        msg = WechatKfMessage(
            msg=raw,
            client=_FakeClient('attachment; filename="report.pdf"', payload),
        )
        msg.prepare()
        messages.append(msg)

    first, second = [Path(msg.content) for msg in messages]
    assert first != second
    assert first.parent == second.parent == tmp_path
    assert first.name == "report.pdf"
    assert second.stem.startswith("report_")
    assert second.suffix == ".pdf"
    assert first.read_bytes() == payloads[0]
    assert second.read_bytes() == payloads[1]
