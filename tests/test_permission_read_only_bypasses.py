# encoding:utf-8
"""Read-only must not run a write or another program however the line is spelled."""

import pytest

from agent.permission.policy import READ_ONLY, _parse_segments, check_tool_call


def _read_only(command, shell=None):
    return check_tool_call(READ_ONLY, "bash", {"command": command}, shell=shell)


# --- substitutions the lexer used to keep as one opaque word ----------------

QUOTED_SUBSTITUTIONS = [
    'echo "$(touch x)"',
    'echo "`touch x`"',
    'echo ok"$(touch x)"',
    'echo "${x:-$(touch x)}"',
    'cat "$(rm -rf x)"',
    'echo "$(echo "$(touch x)")"',
    # A `)` the body did not open cuts the body short; it must not hide the rest.
    'echo "$(case a in a) touch x;; esac)"',
    "cat <<EOF\n$(touch x)\nEOF",
    "cat <<EOF\n`touch x`\nEOF",
    "echo $(( $(touch x) ))",
    "(( $(rm x) ))",
    # A comment's apostrophe must not make the next line look quoted.
    "ls # it's\necho \"$(touch x)\"",
]


@pytest.mark.parametrize("command", QUOTED_SUBSTITUTIONS)
def test_a_substitution_inside_double_quotes_is_still_classified(command):
    assert not _read_only(command).allowed, f"{command!r} ran a write"


def test_a_powershell_subexpression_in_a_string_is_classified():
    assert not _read_only('echo "$(Remove-Item x)"', shell="pwsh").allowed


@pytest.mark.parametrize("command", [
    "Write-Output ((Remove-Item x))",
    'Write-Output "$((Remove-Item x))"',
])
def test_powershell_grouping_is_not_read_as_arithmetic(command):
    assert not _read_only(command, shell="pwsh").allowed


def test_cmd_has_no_comments_to_hide_a_command_behind():
    assert not _read_only("echo # & del x", shell="cmd").allowed


@pytest.mark.parametrize("command", [
    "echo '$(touch x)'",
    'echo "\\$(touch x)"',
    'echo "$(date)"',
    "echo $((1+2))",
    "echo $(( $(date +%s) + 1 ))",
    "cat <<'EOF'\nit's $(not run)\nEOF",
    "cat <<EOF\n$(date)\nEOF",
    "cat <<-EOF\n\tx\n\tEOF",
    "ls # it's fine",
])
def test_literal_or_read_only_substitutions_still_run(command):
    assert _read_only(command).allowed


def test_a_quoted_substitution_becomes_its_own_segment():
    assert ["touch", "x"] in _parse_segments('echo "$(touch x)"')


# --- operators the lexer glued together ---------------------------------------

@pytest.mark.parametrize("command", [
    "(ls); rm x",
    "(ls);rm x",
    "(ls)&& rm x",
    "(ls)|rm x",
    "ls;(rm x)",
    "true&&(rm x)",
])
def test_a_command_after_a_glued_operator_is_classified(command):
    assert not _read_only(command).allowed


def test_glued_operators_split_into_segments():
    assert _parse_segments("(ls); rm x") == [["ls"], ["rm", "x"]]
    assert _parse_segments("true&&(rm x)") == [["true"], ["rm", "x"]]


# --- quoting the lexer read differently from bash ------------------------------

@pytest.mark.parametrize("command", [
    "sort $'-o' x",
    "find . $'-delete'",
    "sort $'\\x2do' x",
    "touch x \\",
])
def test_ansi_c_quoting_and_dangling_escapes_do_not_hide_a_write(command):
    assert not _read_only(command).allowed


def test_ansi_c_quoting_still_reads():
    assert _read_only("echo $'a\\nb'").allowed
    # A backslash-newline joins the lines, as in the shell.
    assert _read_only("echo x \\\nrm -rf y").allowed
