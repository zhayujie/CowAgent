"""Truncation metadata for oversized tool output.

`truncate_tail` relabelled a byte cut as `"lines"` whenever the kept output
happened to fill `max_lines`, so one over-long line reported
`truncated_by == "lines"` while also reporting `last_line_partial=True` and
`output_bytes == max_bytes`. Callers pick their notice off `truncated_by`
(agent/tools/bash/bash.py), so the model was told "showing lines X-Y" for
output that had actually been cut in the middle of a line.
"""

import pytest

from agent.tools.utils.truncate import DEFAULT_MAX_BYTES, truncate_head, truncate_tail


@pytest.mark.parametrize("trailing", ["", "\n"])
def test_byte_limited_head_and_tail_keep_complete_lines_and_full_counts(trailing):
    content = "猫\n" + "middle\n" * 10000 + "end" + trailing
    head = truncate_head(content, max_bytes=5)
    tail = truncate_tail(content, max_bytes=5)

    assert head.content == "猫"
    assert tail.content == "end" + trailing
    for result in (head, tail):
        assert result.truncated_by == "bytes"
        assert result.total_lines == 10002
        assert result.total_bytes == len(content.encode("utf-8"))
        assert result.output_bytes == len(result.content.encode("utf-8"))


def test_a_partial_line_filling_max_lines_is_reported_as_byte_truncation():
    result = truncate_tail("first\n" + "x" * 300, max_lines=1, max_bytes=100)

    assert result.truncated_by == "bytes"
    assert result.last_line_partial is True
    assert result.output_lines == 1
    assert result.output_bytes == 100


def test_byte_limit_across_whole_lines_is_reported_as_byte_truncation():
    result = truncate_tail("ab\ncd\nef", max_lines=10, max_bytes=4)

    assert result.truncated_by == "bytes"
    assert result.last_line_partial is False
    assert result.output_lines == 1


def test_the_line_limit_is_still_reported_as_line_truncation():
    result = truncate_tail("\n".join(str(i) for i in range(10)), max_lines=3)

    assert result.truncated_by == "lines"
    assert result.last_line_partial is False
    assert result.output_lines == 3


def test_a_whole_line_filling_max_lines_is_reported_as_line_truncation():
    result = truncate_tail("first\nsecond", max_lines=1, max_bytes=100)

    assert result.truncated_by == "lines"
    assert result.last_line_partial is False
    assert result.content == "second"


@pytest.mark.parametrize("prefix", ["", "first\n"])
@pytest.mark.parametrize("character", ["x", "€"])
@pytest.mark.parametrize("max_lines", [1, 2000])
def test_oversized_last_line_with_trailing_newline_keeps_a_partial_tail(prefix, character, max_lines):
    line = character * (DEFAULT_MAX_BYTES + 1)
    result = truncate_tail(prefix + line + "\n", max_lines=max_lines)
    expected = character * (DEFAULT_MAX_BYTES // len(character.encode("utf-8")))

    assert result.content == expected
    assert result.truncated_by == "bytes"
    assert result.last_line_partial is True
    assert result.output_lines == 1
    assert result.output_bytes == len(expected.encode("utf-8"))


def test_whole_lines_with_trailing_newline_keep_existing_behavior():
    result = truncate_tail("first\nlast\n", max_bytes=5)

    assert result.content == "last\n"
    assert result.last_line_partial is False
    assert result.output_lines == 2


def test_output_ending_in_newline_that_fills_max_lines_is_not_truncated():
    content = "a\nb\nc\n"
    result = truncate_tail(content, max_lines=3)

    assert result.truncated is False
    assert result.content == content
    assert result.total_lines == 3


def test_line_truncation_keeps_max_lines_when_output_ends_in_newline():
    result = truncate_tail("a\nb\nc\nd\n", max_lines=3)

    assert result.truncated_by == "lines"
    assert result.content == "b\nc\nd\n"
    assert result.total_lines == 4


def test_head_content_ending_in_newline_that_fills_max_lines_is_not_truncated():
    content = "a\nb\nc\n"
    result = truncate_head(content, max_lines=3)

    assert result.truncated is False
    assert result.content == content
    assert result.total_lines == 3


@pytest.mark.parametrize("prefix", ["", "first\n"])
@pytest.mark.parametrize("line,max_bytes", [("12345", 5), ("€€", 6)])
@pytest.mark.parametrize("max_lines", [1, 2000])
def test_final_line_exact_max_bytes_with_trailing_newline_is_not_dropped(
    prefix, line, max_bytes, max_lines
):
    result = truncate_tail(prefix + line + "\n", max_lines=max_lines, max_bytes=max_bytes)

    assert result.truncated is True
    assert result.content == line
    assert result.output_bytes == max_bytes
    assert result.output_lines == 1
    assert result.last_line_partial is False
    assert result.truncated_by == "bytes"


def test_trailing_newline_byte_cut_is_not_relabelled_as_line_truncation():
    # Output has 4 lines with trailing newline; max_lines=2 allows 2 lines, but
    # max_bytes=3 can only fit "d\n" (2 bytes), so truncation was by bytes.
    result = truncate_tail("a\nb\nc\nd\n", max_lines=2, max_bytes=3)

    assert result.truncated is True
    assert result.content == "d\n"
    assert result.truncated_by == "bytes"
    assert result.last_line_partial is False

