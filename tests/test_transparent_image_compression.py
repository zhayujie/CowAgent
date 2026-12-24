"""Images re-encoded as JPEG for a channel keep transparent areas white.

JPEG has no transparency. A plain convert("RGB") shows whatever color lies
under the transparent pixels, usually black, so dark text on a transparent
background disappears. A palette PNG could not be saved as JPEG at all.
"""

import io

import pytest

from agent.registry import AgentProfile, AgentRegistry, set_agent_registry
from channel.wecom_bot import wecom_bot_channel as mod
from common.utils import compress_imgfile

Image = pytest.importorskip("PIL.Image")

_ensure_image_format = mod.WecomBotChannel.__wrapped__._ensure_image_format
_compress_image = mod.WecomBotChannel.__wrapped__._compress_image


@pytest.fixture
def agent_workspace(tmp_path):
    set_agent_registry(
        AgentRegistry([AgentProfile(id="w1", name="W", workspace=str(tmp_path))], "w1")
    )
    yield tmp_path
    set_agent_registry(None)


def encoded(mode, fmt="PNG"):
    """A black square in the middle of a transparent 120x120 image."""
    image = Image.new("RGBA", (120, 120), (0, 0, 0, 0))
    image.paste((0, 0, 0, 255), (40, 40, 80, 80))
    if mode == "P":
        # Index 0 is transparent and black, index 1 is opaque and black.
        palette = Image.new("P", image.size, 0)
        palette.putpalette([0, 0, 0, 0, 0, 0])
        palette.paste(1, (40, 40, 80, 80))
        image = palette
        options = {"transparency": 0}
    else:
        image = image.convert(mode)
        options = {}
    output = io.BytesIO()
    image.save(output, fmt, **options)
    return output.getvalue()


def assert_black_square_on_white(source):
    with Image.open(source) as image:
        assert image.format == "JPEG"
        rgb = image.convert("RGB")
        assert min(rgb.getpixel((10, 10))) > 240
        assert max(rgb.getpixel((60, 60))) < 15


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_wecom_compression_puts_transparent_areas_on_white(agent_workspace, mode):
    source = agent_workspace / "src.png"
    source.write_bytes(encoded(mode))
    result = _compress_image(str(source), 1024 * 1024)
    assert result, "compression must produce an output file"
    assert_black_square_on_white(result)


def test_wecom_gif_conversion_puts_transparent_areas_on_white(agent_workspace):
    source = agent_workspace / "src.gif"
    source.write_bytes(encoded("P", "GIF"))
    result = _ensure_image_format(str(source))
    assert result, "conversion must produce an output file"
    assert_black_square_on_white(result)


@pytest.mark.parametrize("mode", ["RGBA", "LA", "P"])
def test_compress_imgfile_puts_transparent_areas_on_white(mode):
    # A budget of 10 bytes forces a real JPEG re-encode.
    result = compress_imgfile(io.BytesIO(encoded(mode)), 10)
    result.seek(0)
    assert_black_square_on_white(result)


def test_16_bit_grayscale_keeps_its_brightness(agent_workspace):
    source = agent_workspace / "src.png"
    Image.new("I;16", (120, 120), 0x8000).save(source)
    compressed = compress_imgfile(io.BytesIO(source.read_bytes()), 10)
    compressed.seek(0)
    for result in (_compress_image(str(source), 1024 * 1024), compressed):
        assert result, "compression must produce an output file"
        with Image.open(result) as image:
            assert 120 < image.convert("L").getpixel((60, 60)) < 136
