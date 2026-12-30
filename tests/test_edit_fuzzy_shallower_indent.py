"""Fuzzy edits re-anchor lines indented less than the first line of newText."""

import pytest

from agent.tools.edit.edit import Edit
from agent.tools.utils.diff import reindent_replacement


@pytest.mark.parametrize("ending", ["\n", "\r\n"], ids=["lf", "crlf"])
def test_fuzzy_edit_preserves_shallower_line_indent_after_loop(tmp_path, ending):
    source = (
        "class A:\n"
        "    def f(self):\n"
        "        for x in self.items:\n"
        "            use(x)\n"
        "        old()\n"
    )
    path = tmp_path / "a.py"
    path.write_bytes(source.replace("\n", ending).encode())

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "        use(x)\n    old()",
        "newText": "        use(x)\n    new()",
    })

    assert result.status == "success", result.result
    expected = source.replace("old()", "new()").replace("\n", ending).encode()
    assert path.read_bytes() == expected


def test_fuzzy_edit_over_indented_old_text_shifts_shallower_line(tmp_path):
    source = (
        "def f(items):\n"
        "    for x in items:\n"
        "        use(x)\n"
        "    old()\n"
    )
    path = tmp_path / "over.py"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "            use(x)\n        old()",
        "newText": "            use(x)\n        new()",
    })

    assert result.status == "success", result.result
    assert path.read_text() == source.replace("old()", "new()")


def test_fuzzy_edit_closing_brace_at_column_zero_reindents(tmp_path):
    source = (
        "function f(ok, x) {\n"
        "    if (ok) {\n"
        "        use(x);\n"
        "    }\n"
        "}\n"
    )
    path = tmp_path / "brace.js"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "    use(x);\n}",
        "newText": "    use(x);\n    log(x);\n\n}",
    })

    assert result.status == "success", result.result
    assert path.read_text() == (
        "function f(ok, x) {\n"
        "    if (ok) {\n"
        "        use(x);\n"
        "        log(x);\n"
        "\n"
        "    }\n"
        "}\n"
    )


def test_fuzzy_edit_new_shallower_line_not_in_old_text(tmp_path):
    source = (
        "class A:\n"
        "    def f(self, items):\n"
        "        for x in items:\n"
        "            step(x)\n"
        "            use(x)\n"
    )
    path = tmp_path / "added.py"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "        step(x)\n        use(x)",
        "newText": "        step(x)\n        use(x)\n    done()",
    })

    assert result.status == "success", result.result
    assert path.read_text() == (
        "class A:\n"
        "    def f(self, items):\n"
        "        for x in items:\n"
        "            step(x)\n"
        "            use(x)\n"
        "        done()\n"
    )


def test_fuzzy_edit_tabs_in_file_spaces_in_edit_with_shallower_line(tmp_path):
    source = (
        "func f(items []int) {\n"
        "\tfor _, x := range items {\n"
        "\t\tuse(x)\n"
        "\t}\n"
        "}\n"
    )
    path = tmp_path / "tabs.go"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "        use(x)\n    }",
        "newText": "        use(x)\n        log(x)\n    }",
    })

    assert result.status == "success", result.result
    assert path.read_text() == (
        "func f(items []int) {\n"
        "\tfor _, x := range items {\n"
        "\t\tuse(x)\n"
        "\t\tlog(x)\n"
        "\t}\n"
        "}\n"
    )


def test_fuzzy_edit_two_space_file_four_space_edit_with_shallower_line(tmp_path):
    source = (
        "def f(items):\n"
        "  for x in items:\n"
        "    use(x)\n"
        "  old()\n"
    )
    path = tmp_path / "two.py"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "        use(x)\n    old()",
        "newText": "        use(x)\n    new()",
    })

    assert result.status == "success", result.result
    assert path.read_text() == source.replace("old()", "new()")


def test_fuzzy_edit_keeps_already_aligned_shallower_line_and_multiline_string(tmp_path):
    source = (
        "class A:\n"
        "    def f(self):\n"
        "        msg = '''hello\n"
        "world'''\n"
        "        old()\n"
    )
    path = tmp_path / "raw.py"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "    msg = '''hello\nworld'''\n    old()",
        "newText": "    msg = '''hello\nworld'''\n    new()",
    })

    assert result.status == "success", result.result
    assert path.read_text() == source.replace("old()", "new()")


def test_fuzzy_edit_replace_all_shallower_lines_at_different_depths(tmp_path):
    source = (
        "def f(a):\n"
        "    for x in a:\n"
        "        use(x)\n"
        "    old()\n"
        "\n"
        "class C:\n"
        "    def g(self, b):\n"
        "        for x in b:\n"
        "            use(x)\n"
        "        old()\n"
    )
    path = tmp_path / "multi.py"
    path.write_text(source)

    result = Edit({"cwd": str(tmp_path)}).execute({
        "path": path.name,
        "oldText": "    use(x)\nold()",
        "newText": "    use(x)\nnew()",
        "replaceAll": True,
    })

    assert result.status == "success", result.result
    assert path.read_text() == source.replace("old()", "new()")


def test_reindent_non_uniform_intermediate_indent_and_ambiguous_level():
    # Intermediate indent (8 spaces) between observed 4->8 and 12->16 levels,
    # with an unshifted column-0 line preventing a uniform shift.
    matched = "                use(x)\n        old()\nraw"
    old = "            use(x)\n    old()\nraw"
    new = "            use(x)\n        step()\n    new()\nraw"
    assert reindent_replacement(matched, old, new) == (
        "                use(x)\n            step()\n        new()\nraw"
    )

    # Ambiguous shallower indent ("    " mapped to both 8 and 4 spaces in file):
    # first-line indent still re-anchors while ambiguous shallower level stays intact.
    matched_ambig = "            use(x)\n        mid()\n    outer()"
    old_ambig = "        use(x)\n    mid()\n    outer()"
    new_ambig = "        use(x)\n    mid()\n    outer2()"
    assert reindent_replacement(matched_ambig, old_ambig, new_ambig) == (
        "            use(x)\n    mid()\n    outer2()"
    )
