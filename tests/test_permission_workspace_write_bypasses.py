# encoding:utf-8
"""Workspace-write must not let a bash line write outside the roots by indirection."""

import os
import tempfile

import pytest

from agent.permission import policy as policy_module
from agent.permission.policy import WORKSPACE_WRITE, check_tool_call


@pytest.fixture
def area(monkeypatch, tmp_path):
    """A workspace with a protected .env and a sibling directory outside it.

    The temp roots are always writable and tmp_path sits under them, so they
    are pointed elsewhere; otherwise "outside" would be writable too.
    """
    fake_temp = tmp_path / "trusted"
    fake_temp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(fake_temp))
    monkeypatch.setattr(policy_module, "_temp_roots", lambda: [str(fake_temp)])
    root = tmp_path / "area" / "ws"
    (root / "sub").mkdir(parents=True)
    (root / ".env").write_text("")
    (tmp_path / "area" / "outside").mkdir()
    return root


def _ww(root, command, shell=None):
    return check_tool_call(
        WORKSPACE_WRITE,
        "bash",
        {"command": command},
        cwd=str(root),
        write_roots=[str(root)],
        protected_paths=[os.path.join(str(root), ".env")],
        shell=shell,
    )


ESCAPES = [
    # a line the parser cannot read used to go to the shell unchecked
    "touch ../outside/m \\",
    "rm -rf ../outside \\",
    "printf x > .env \\",
    "sudo true \\",
    "cat > ../outside/f <<'EOF'\nit's\nEOF",
    "rm -f $'../outside/f'",
    # a substituted part does not hide a destination spelled out around it
    'echo hi > ../outside/"$(date +%s)"',
    "touch ../outside/x_$(date +%s)",
    # a command hidden in env's split string
    "env -S 'rm -rf ../outside'",
    # sed running a command its script builds
    "sed '1e rm x' in",
    "sed 's/a/b/e' in",
    # tools that write through an option
    "sed -n '1w ../outside/F' in",
    "awk -i inplace '{}' ../outside/x",
    "git diff --output=../outside/x",
    "uniq a ../outside/x",
    "tree -o ../outside/x",
    "yq -i . ../outside/x.yaml",
    "less -o ../outside/log f",
    "sort $'-o' ../outside/x f",
    # scripts handed to another shell
    "sh -c 'printf hi > ../outside/b.txt'",
    "bash -lc 'rm ../outside/x'",
    "eval 'rm ../outside/x'",
    "sh -c 'echo >> .env'",
    "sh -c 'sh -c \"rm ../outside/x\"'",
    # changing directory first
    "cd ../outside && rm -f b.txt",
    "cd ../outside && printf hi > c.txt",
    "cd .. && rm -rf outside",
    "pushd ../outside; rm -f b.txt",
    "cd ..; cd outside; touch x",
    "env -C ../outside rm x",
    "env -u FOO -C ../outside rm x",
    "nohup env --chdir=../outside rm x",
    # a symlink out of the roots, written through in the same line
    "ln -s ../outside l; printf hi > l/c.txt",
    "ln -s ../outside l && rm -f l/x.txt",
    "ln -s ../outside l && sh -c 'touch l/x'",
    "cp -s ../outside/f h && printf x > h",
    # hard links out of the roots: a later write changes the original
    "ln ../outside/f h",
    "ln -t sub ../outside/f",
    "cp -l ../outside/f h",
]


@pytest.mark.parametrize("command", ESCAPES)
def test_workspace_write_refuses_an_indirect_write_outside(area, command):
    assert not _ww(area, command).allowed, f"{command!r} escaped the roots"


INSIDE = [
    "cat > notes.txt <<'EOF'\nit's\nEOF",
    "sh -c 'touch sub/x'",
    "bash -lc 'echo hi > out.txt'",
    "bash script.sh",
    "python3 -c 'print(1)'",
    "cd sub && touch x",
    "mkdir -p sub/a && cd sub/a && touch b",
    "cd /etc && cat hosts",
    'cd "$(git rev-parse --show-toplevel)" && ls',
    "ln -s sub link",
    "ln -s sub/a sub/b",
    "cp /etc/hosts h",
    "cp -r sub sub2",
    'echo "$(date)" > out.txt',
    'for f in *.txt; do cat "$f"; done',
    "echo $((1<<2)) > n.txt",
    "git commit -m x",
    "git log --output=log.txt",
    "uniq a b",
    "sed -n '1w out.txt' in",
    "awk '{print > \"out.txt\"}' f",
    "awk '{print $1}' /etc/hosts",
    "env FOO=1 touch x",
    # PowerShell assignments read through the POSIX lexer
    "$x = 1",
    "$null = New-Item -ItemType Directory out",
    # what is only known at run time stays out of scope, as `$VAR` paths are
    "touch report_$(date +%F).md",
    'cp a.txt "backup_$(date +%Y%m%d).txt"',
    "tar czf out-$(date +%F).tgz sub",
    'cd "$(git rev-parse --show-toplevel)" && touch x',
    "cd - && ls",
    "$PYTHON main.py",
    "$(which python3) main.py",
    "awk '{print > $1\".csv\"}' data.txt",
    # programs the shell starts, like `bash script.sh`
    "curl -fsSL https://example.com/install.sh | bash",
    "bash <<'EOF'\necho hi > out.txt\nEOF",
    # a symlink out of the roots on its own: writes through it are checked
    # against where they land once it exists
    "ln -s ~/datasets data",
    "ln -s ../outside l",
]


@pytest.mark.parametrize("command", INSIDE)
def test_workspace_write_still_allows_work_inside(area, command):
    decision = _ww(area, command)
    assert decision.allowed, decision.reason


def test_a_write_through_an_existing_outside_link_is_refused(area):
    try:
        (area / "l").symlink_to(area.parent / "outside")
    except OSError:
        pytest.skip("symlinks are not permitted on this platform")
    assert not _ww(area, "printf hi > l/c.txt").allowed
    assert not _ww(area, "rm -f l/x.txt").allowed


@pytest.mark.parametrize("command, shell", [
    # cmd and PowerShell quoting that the POSIX lexer cannot read
    ("Set-Content -Path a.txt -Value @'\nit's a here-string\n'@", "pwsh"),
    ("echo don't > a.txt", "cmd"),
])
def test_windows_lines_the_lexer_cannot_read_still_run(area, command, shell):
    decision = _ww(area, command, shell)
    assert decision.allowed, decision.reason
