"""An image's type comes from its bytes, not its name."""

from agent.tools.vision.vision import Vision
from channel.feishu.feishu_message import _with_real_suffix

_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 32
_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def test_a_jpeg_named_png_is_sent_and_saved_as_jpeg(tmp_path):
    path = tmp_path / "a.png"
    path.write_bytes(_JPEG)
    url = Vision()._build_image_content(str(path))["image_url"]["url"]
    assert url.startswith("data:image/jpeg;")
    assert _with_real_suffix(str(path)) == str(tmp_path / "a.jpg") and not path.exists()


def test_a_png_keeps_its_name(tmp_path):
    path = tmp_path / "b.png"
    path.write_bytes(_PNG)
    assert _with_real_suffix(str(path)) == str(path) and path.exists()
