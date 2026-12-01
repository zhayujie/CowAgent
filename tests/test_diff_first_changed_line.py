from agent.tools.utils.diff import generate_diff_string


def test_first_changed_line_skips_leading_context():
    old = "\n".join(f"line {i}" for i in range(1, 21))
    new = old.replace("line 10", "line ten")
    assert generate_diff_string(old, new)["first_changed_line"] == 10


def test_first_changed_line_for_pure_deletion():
    old = "\n".join(f"line {i}" for i in range(1, 21))
    new = old.replace("line 10\n", "")
    assert generate_diff_string(old, new)["first_changed_line"] == 10


def test_first_changed_line_at_start():
    assert generate_diff_string("a\nb", "x\nb")["first_changed_line"] == 1
