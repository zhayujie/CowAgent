"""Fuzzy edits re-anchor lines indented less than the first line of newText."""

import pytest

from agent.tools.edit.edit import Edit
from agent.tools.utils.diff import reindent_replacement

LOOP = "class A:\n    def f(self):\n        for x in self.items:\n            use(x)\n        old()\n"
BRACE = "function f(ok, x) {\n    if (ok) {\n        use(x);\n    }\n}\n"
ADDED = "class A:\n    def f(self, items):\n        for x in items:\n            step(x)\n            use(x)\n"
TABS = "func f(items []int) {\n\tfor _, x := range items {\n\t\tuse(x)\n\t}\n}\n"
TWO = "def f(items):\n  for x in items:\n    use(x)\n  old()\n"
RAW = "class A:\n    def f(self):\n        msg = '''hello\nworld'''\n        old()\n"
TWICE = (
    "def f(a):\n    for x in a:\n        use(x)\n    old()\n\n"
    "class C:\n    def g(self, b):\n        for x in b:\n            use(x)\n        old()\n"
)

# source, oldText, newText, expected file
CASES = {
    "after_loop": (LOOP, "        use(x)\n    old()", "        use(x)\n    new()",
                   LOOP.replace("old", "new")),
    "crlf": (LOOP.replace("\n", "\r\n"), "        use(x)\n    old()", "        use(x)\n    new()",
             LOOP.replace("old", "new").replace("\n", "\r\n")),
    "over_indented": (LOOP, "                use(x)\n            old()",
                      "                use(x)\n            new()", LOOP.replace("old", "new")),
    "closing_brace": (BRACE, "    use(x);\n}", "    use(x);\n    log(x);\n\n}",
                      BRACE.replace("use(x);\n", "use(x);\n        log(x);\n\n")),
    "added_line": (ADDED, "        step(x)\n        use(x)", "        step(x)\n        use(x)\n    done()",
                   ADDED + "        done()\n"),
    "tabs": (TABS, "        use(x)\n    }", "        use(x)\n        log(x)\n    }",
             TABS.replace("use(x)\n", "use(x)\n\t\tlog(x)\n")),
    "indent_width": (TWO, "        use(x)\n    old()", "        use(x)\n    new()",
                     TWO.replace("old", "new")),
    "multiline_string": (RAW, "    msg = '''hello\nworld'''\n    old()",
                         "    msg = '''hello\nworld'''\n    new()", RAW.replace("old", "new")),
    "replace_all": (TWICE, "    use(x)\nold()", "    use(x)\nnew()", TWICE.replace("old", "new")),
}


@pytest.mark.parametrize("source, old, new, expected", CASES.values(), ids=CASES.keys())
def test_fuzzy_edit_keeps_block_levels(tmp_path, source, old, new, expected):
    path = tmp_path / "f.txt"
    path.write_bytes(source.encode())

    result = Edit({"cwd": str(tmp_path)}).execute(
        {"path": path.name, "oldText": old, "newText": new, "replaceAll": source.count("old()") > 1}
    )

    assert result.status == "success", result.result
    assert path.read_bytes() == expected.encode()


@pytest.mark.parametrize("matched, old, new, expected", [
    # A level between two observed ones, and an unshifted column-0 line.
    ("                use(x)\n        old()\nraw", "            use(x)\n    old()\nraw",
     "            use(x)\n        step()\n    new()\nraw",
     "                use(x)\n            step()\n        new()\nraw"),
    # A shallower level that maps to two file indents is left as sent.
    ("            use(x)\n        mid()\n    outer()", "        use(x)\n    mid()\n    outer()",
     "        use(x)\n    mid()\n    outer2()", "            use(x)\n    mid()\n    outer2()"),
], ids=["between_levels", "ambiguous_level"])
def test_reindent_non_uniform_indent(matched, old, new, expected):
    assert reindent_replacement(matched, old, new) == expected
