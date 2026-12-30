"""One line that is not valid YAML must not cost a skill its other fields."""
import pytest

from agent.skills.frontmatter import parse_frontmatter, parse_metadata

HEADER = """---
name: demo
{bad}
tags:
- one
- two
description: >
  Folded
  text
metadata:
  requires:
    bins: ["git"]
    env: [DEMO_KEY]
---
body
"""


@pytest.mark.parametrize("bad, key, value", [
    ("argument-hint: [a] [b]: x", "argument-hint", "[a] [b]: x"),
    ("when: Use it for: reviews", "when", "Use it for: reviews"),
    ("when: Use it for: reviews\n  and: audits", "when", "Use it for: reviews and: audits"),
    ("when: Use it for: reviews\n# a: comment", "when", "Use it for: reviews"),
    ("何时: a: b", "何时", "a: b"),
    ('config: {"a":\t1}', "config", {"a": 1}),
])
def test_other_fields_survive_a_bad_line(bad, key, value):
    fields = parse_frontmatter(HEADER.replace("{bad}", bad))
    assert fields == {
        "name": "demo",
        key: value,
        "tags": ["one", "two"],
        "description": "Folded text\n",
        "metadata": {"requires": {"bins": ["git"], "env": ["DEMO_KEY"]}},
    }
    assert parse_metadata(fields).requires == {"bins": ["git"], "env": ["DEMO_KEY"]}


def test_an_indented_header_is_still_read():
    fields = parse_frontmatter("---\n  name: demo\n  when: a: b\n---\n")
    assert fields == {"name": "demo", "when": "a: b"}


def test_a_bad_nested_line_stays_in_its_own_field():
    fields = parse_frontmatter("---\nname: demo\nmetadata:\n  name: [a] [b]\nversion: 2\n---\n")
    assert fields["name"] == "demo" and fields["version"] == 2
    assert parse_metadata(fields) is None
