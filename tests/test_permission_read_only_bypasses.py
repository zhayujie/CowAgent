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


# --- tools that write or run a program through an option ----------------------

FLAG_WRITES = [
    # sed: `w`/`W`/`e` after any address, the `e` flag, abbreviated long options
    "sed -n '1w F' in",
    "sed -n '/x/w F' in",
    "sed '$w F' in",
    "sed '/a/,/b/w F' in",
    "sed '\\%x%w F' in",
    "sed 'W F' in",
    "sed '1e touch P' in",
    "sed 's/.*/CMD/e' in",
    "sed -l 5 '1w F' in",
    "sed -l '1w F' in",
    "sed --expr='1w F' in",
    "sed --in-pl s/a/b/ f",
    "sed -I '' s/a/b/ f",
    "sed -f script.sed in",
    # awk: redirects to any target, pipes either way, in-place and profile files
    "awk '{print > f}' f=F",
    "awk 'BEGIN{printf(\"%s\", 1) > \"F\"}'",
    "awk '{print | \"cmd\"}'",
    "awk 'BEGIN{\"date\" | getline d}'",
    "awk -i inplace '{}' f",
    "awk '@include \"inplace\"; {}' f",
    "awk -p '{}'",
    "awk --profile=x '{}'",
    "awk -f prog.awk f",
    'awk \'BEGIN { x = /a"b/; system("id") }\'',
    'awk \'BEGIN { if (1) /a"b/; system("id") }\'',
    'awk \'BEGIN { x = 1 + /a"b/; system("id") }\'',
    'awk \'BEGIN { x = /[]/"]/; system("id") }\'',
    'awk \'BEGIN { x = /[[:alpha:]/"]/; system("id") }\'',
    'awk \'BEGIN { x = /[[:a]/; system("id") # :] ]/\n}\'',
    'awk --posix \'BEGIN { x = case / 1; system("id") # / }\'',
    'awk \'BEGIN { switch ($0) { case /a"b/: system("id") } }\'',
    'awk \'BEGIN { x = /a\\\r\n"b/; system("id") # " }\'',
    'awk \'BEGIN { x = 2 \\\n/ 1; system("id") # /\n}\'',
    'awk \'BEGIN { x = "a\\\r\n"; system("id") }\'',
    'awk \'BEGIN { system \\\n ("id") }\'',
    'awk \'BEGIN { print 1 \\\n > "/etc/passwd" }\'',
    'awk \'BEGIN { print 1,\n 2 > "/etc/passwd" }\'',
    'awk \'BEGIN { print 1, \\\n\n 2 > "/etc/passwd" }\'',
    'awk \'BEGIN { print 1 > "/dev/null" ".pwn" }\'',
    'awk \'BEGIN { print 1 > "/dev/null" var }\'',
    # the rest
    "find . -fprint0 F",
    "sort --compress-program=P f",
    "sort --out=F f",
    "yq -i . f",
    "tree -o F",
    "tree -R",
    "rg --pre P x",
    "rg --hostname-bin P x",
    "uniq a b",
    "uniq - b",
    "less -o out file",
    "file -C -m m",
    # bat runs its --pager command once paging is on
    "bat --paging=always --pager P f",
    "bat --pager=P f",
    # bat writes its config file and its syntax/theme cache
    "bat --generate-config-file",
    "bat cache --build",
    "bat cache --build --source src --target out",
    "bat cache -b",
    "bat cache --clear",
    "bat cache -c",
]


@pytest.mark.parametrize("command", FLAG_WRITES)
def test_read_only_refuses_a_write_or_exec_through_an_option(command):
    decision = _read_only(command)
    assert not decision.allowed, f"{command!r} was allowed"
    assert command.split()[0] in decision.reason


FLAG_READS = [
    "sed -n '1,10p' f",
    "sed 's/a/b/g;s/c/d/' f",
    "sed ':a;N;$!ba;s/\\n/ /g' f",
    "sed '/^$/d' f",
    "sed -n '/foo/,/bar/p' f",
    "sed 'y/abc/xyz/' f",
    "sed -E 's/(a|b)/x/' f",
    "sed -n '1~2p' f",
    "sed 's#a#b#g' f",
    "sed -n '/x/{s/a/b/;p}' f",
    "sed -e 's/a/b/' -e 's/c/d/' f",
    "sed 's/[/]/x/' f",
    "sed '1i\\\nhello' f",
    "sed '$a end' f",
    "sed -n 's/x/y/gp' f",
    "sed '0,/re/s//x/' f",
    "awk '{print $1}' f",
    "awk '/a|b/ {print}' f",
    "awk -F: '{print $1 > \"/dev/stderr\"}' f",
    "awk '{ if ($1 > 5) print }' f",
    "awk '{print ($1 > 5)}' f",
    "awk '{print $1 >= 5}' f",
    "awk '{ if (1) /a|b/; print $1 }' f",
    "awk '{ print 1 + /a|b/ }' f",
    "awk '/[]/|]/ { print }' f",
    'awk \'BEGIN { switch ($1) { case /a|b/: print "hit" } }\'',
    'awk \'BEGIN { x = /a\\\r\n|b/; print x }\'',
    'awk \'BEGIN { for (i=0; i<1; print "ok" > "/dev/stderr") i++ }\'',
    'awk \'BEGIN { print 1 > ("/dev/stderr") }\'',
    "awk '$0 ~ /x|y/' f",
    "awk '{printf \"%s|%s\\n\", $1, $2}' f",
    "awk 'BEGIN{FS=\"|\"} {print $2}' f",
    "tree -L 2",
    "rg --pre-glob '*.gz' foo",
    "uniq -c f",
    "yq '.a' f.yaml",
    "bat --paging=never f",
    "bat -p f",
    "bat cache",
    "bat ./cache --plain",
    "bat f cache --plain",
    "bat --config-file",
]


@pytest.mark.parametrize("command", FLAG_READS)
def test_read_only_still_allows_the_reading_forms(command):
    assert _read_only(command).allowed


# --- inline environment and wrappers ------------------------------------------

@pytest.mark.parametrize("command", [
    "GIT_EXTERNAL_DIFF=x git diff",
    "GIT_CONFIG_COUNT=1 git status",
    "env GIT_CONFIG_COUNT=1 git status",
    "LD_PRELOAD=x cat f",
    "PAGER=vim git log",
    "PATH=/tmp/x:$PATH; ls",
    "HOME=/tmp/x git log",
    "XDG_CONFIG_HOME=/tmp/x git log",
    "RIPGREP_CONFIG_PATH=x rg foo",
    "MANPAGER=vim git log",
    "env -S'rm -rf x'",
    "env -S 'rm -rf x'",
    "exec -a cat rm x",
])
def test_environment_and_wrappers_cannot_smuggle_a_program(command):
    assert not _read_only(command).allowed


@pytest.mark.parametrize("command", [
    "LC_ALL=C sort f",
    "LANG=C grep x f",
    "TZ=UTC date",
    "GIT_PAGER=cat git log",
    "GIT_TERMINAL_PROMPT=0 git ls-remote origin",
    "MANPAGER=cat git log",
    "NODE_ENV=production ls",
    "DEBUG=1 cat f",
    "env",
    "nohup cat f",
])
def test_harmless_environment_still_runs(command):
    assert _read_only(command).allowed


@pytest.mark.parametrize("command", [
    "[ -f README.md ] && cat README.md",
    "[[ -d src ]] && ls src",
    "[ -n \"$HOME\" ] || echo unset",
])
def test_bracket_tests_are_read_only_like_test(command):
    assert _read_only(command).allowed, f"{command!r} was refused"


@pytest.mark.parametrize("command", [
    "[ -f x ] && rm x",
    "[ \"$(touch x)\" ]",
    "[[ -f x ]] > out.txt",
])
def test_bracket_tests_do_not_hide_a_write(command):
    assert not _read_only(command).allowed, f"{command!r} ran a write"


@pytest.mark.parametrize("shell", ["pwsh", "cmd"])
def test_a_leading_bracket_is_not_test_on_windows_shells(shell):
    assert not _read_only("[ x ]::y", shell=shell).allowed
