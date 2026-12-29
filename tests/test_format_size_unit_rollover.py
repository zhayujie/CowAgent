"""Size labels move to the next unit when the rounded value reaches 1024.

Both formatters compared the raw value with 1024 and rounded afterwards, so a
size just under 1 MB (1048575 bytes is 1023.999 KB) was shown as 1024.0KB.
"""
import pytest

from agent.tools.send.send import Send
from agent.tools.utils.truncate import format_size


@pytest.mark.parametrize(
    ("size", "label"),
    [
        (512, "512B"),
        (1536, "1.5KB"),
        (1024 * 1024 - 52, "1023.9KB"),
        (1024 * 1024 - 1, "1.0MB"),
        (5 * 1024 * 1024, "5.0MB"),
    ],
)
def test_format_size(size, label):
    assert format_size(size) == label


@pytest.mark.parametrize(
    ("size", "label"),
    [
        (512, "512.0B"),
        (1023.96, "1.0KB"),
        (1024 * 1024 - 1, "1.0MB"),
        (1024 ** 3 - 1, "1.0GB"),
        (1024 ** 4 - 1, "1.0TB"),
    ],
)
def test_send_format_size(size, label):
    assert Send()._format_size(size) == label
