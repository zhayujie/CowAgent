"""A fuzzy edit must not match the inside of a longer word or number."""

import pytest

from agent.tools.edit.edit import Edit


def _edit(tmp_path, content, old, new, **extra):
    path = tmp_path / "sample.py"
    path.write_bytes(content.encode("utf-8"))
    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name, "oldText": old, "newText": new, **extra,
    })
    return result, path.read_bytes().decode("utf-8")


@pytest.mark.parametrize("content, old, new", [
    # The word and the number both go on.
    ("class A:\n    discount = 10\n", "\tcount = 1", "\tcount = 2"),
    # Only the end is inside a number.
    ("timeout = 300\n", "timeout  = 30", "timeout  = 60"),
    # Only the start is inside a name.
    ("    user_id = 1\n", "\tid = 1", "\tid = 2"),
    # The edges of a block of several lines.
    ("    preload()\n    run()\n", "\tload()\n\trun()", "\tload()\n\tstop()"),
    ("    load()\n    x = 15\n", "\tload()\n\tx = 1", "\tload()\n\tx = 2"),
])
def test_part_of_a_word_is_not_a_match(tmp_path, content, old, new):
    result, after = _edit(tmp_path, content, old, new)

    assert result.status == "error"
    assert "Could not find the exact text" in result.result
    assert after == content


def test_longer_names_do_not_make_the_text_ambiguous(tmp_path):
    result, after = _edit(
        tmp_path,
        "class A:\n    count = 1\n    max_count = 1\n    count = 10\n",
        "\tcount = 1", "\tcount = 2",
    )

    assert result.status == "success", result.result
    assert after == "class A:\n    count = 2\n    max_count = 1\n    count = 10\n"


def test_decimals_do_not_make_an_ambiguous_edit_unique(tmp_path):
    content = "a { size: 11px; }\nb { size: 11px; }\nc { size: 11.5px; }\n"
    result, after = _edit(tmp_path, content, "size:  11", "size: 12")

    assert result.status == "error"
    assert after == content


def test_replace_all_leaves_longer_names_alone(tmp_path):
    result, after = _edit(
        tmp_path,
        "if x:\n    id = 1\n    user_id = 15\nelse:\n    id = 1\n",
        "\tid = 1", "\tid = 2", replaceAll=True,
    )

    assert result.status == "success", result.result
    assert result.result["replacements"] == 2
    assert after == "if x:\n    id = 2\n    user_id = 15\nelse:\n    id = 2\n"


@pytest.mark.parametrize("content, old, new, expected", [
    # Punctuation next to the match does not continue a word.
    ("call(a = 1, b = 2)\n", "a  = 1", "a = 3", "call(a = 3, b = 2)\n"),
    # An edge that is punctuation has no word to continue.
    ("x = get(a, b)[0]\n", "(a,  b)", "(c)", "x = get(c)[0]\n"),
    # The "n" of an escaped newline is not part of the word after it.
    ('print("\\nDone: all files")\n', "Done:  all files", "Done", 'print("\\nDone")\n'),
    # Chinese has no blanks between words.
    ("# 请使用 Python 版本运行\n", "使用  Python  版本", "使用 Go 版本", "# 请使用 Go 版本运行\n"),
    ("# 默认timeout = 30秒\n", "timeout  = 30", "timeout = 60", "# 默认timeout = 60秒\n"),
])
def test_part_of_a_line_still_matches(tmp_path, content, old, new, expected):
    result, after = _edit(tmp_path, content, old, new)

    assert result.status == "success", result.result
    assert after == expected


def test_exact_text_inside_a_word_is_still_replaced(tmp_path):
    result, after = _edit(tmp_path, "discount = 10\n", "count = 1", "count = 2")

    assert result.status == "success", result.result
    assert after == "discount = 20\n"
