# encoding:utf-8
"""workspace-write must catch the destination when it arrives as a flag.

``cp -t DIR`` copies into DIR and ``unzip -d DIR`` extracts into DIR, so the
policy read the last operand as the destination and let the write through.
``tar`` writes the archive ``-f`` names when it creates one and the directory
``-C`` names when it extracts one.
"""

import pytest

from agent.permission.policy import WORKSPACE_WRITE, check_tool_call

WORKSPACE = "H:/ws"


def _workspace_write(command):
    return check_tool_call(WORKSPACE_WRITE, "bash", {"command": command}, WORKSPACE)


# The destination arrives as a flag instead of as an operand.
FLAG_DESTINATIONS = [
    "cp -t /etc/ src.txt",
    "cp -t/etc/ src.txt",
    "cp --target-directory /etc/ src.txt",
    "cp --target-directory=/etc/ src.txt",
    "install -t /etc/ src.txt",
    "ln -t /etc/ src.txt",
    "mv -t /etc/ src.txt",
    "mv -t/etc/ src.txt",
    "mv --target-directory=/etc/ src.txt",
    "unzip -d /etc/ payload.zip",
    "unzip -d/etc/ payload.zip",
    "tar -cf /etc/evil.tar .",
    "tar -czf /etc/evil.tgz .",
    "tar -cf /etc/evil.tar -C /etc passwd",
    "tar --create --file=/etc/evil.tar .",
    "tar -xf payload.tar -C /etc/",
    "tar -xzf payload.tgz -C /etc/",
    "tar -xf payload.tar -C/etc/",
    "tar -xzf payload.tgz --directory=/etc/",
    "tar --extract --file=payload.tar --directory=/etc/",
    "tar -xf payload.tar -C sub/ -C /etc/",
    "rsync -a src/ /etc/",
]

# The same forms, writing inside the workspace, plus a tar run that only reads.
INSIDE_FLAG_DESTINATIONS = [
    "cp -t sub/ src.txt",
    "cp --target-directory=sub/ src.txt",
    "install -t sub/ src.txt",
    "ln -t sub/ src.txt",
    "mv -t sub/ src.txt",
    "unzip -d sub/ payload.zip",
    "tar -cf out.tar .",
    "tar -czf out.tgz .",
    "tar --create --file=out.tar .",
    "tar -xf payload.tar -C sub/",
    "tar -xzf payload.tgz --directory=sub/",
    "tar -xf payload.tar -C sub/ -C deep/",
    "tar -tf payload.tar",
    "tar --list --file=payload.tar",
]


@pytest.mark.parametrize("command", FLAG_DESTINATIONS)
def test_workspace_write_refuses_a_destination_named_by_a_flag(command):
    decision = _workspace_write(command)
    assert not decision.allowed, f"{command!r} escaped the roots"
    # The reason has to name the path that was refused, or the model retries.
    assert "outside the writable area" in decision.reason


@pytest.mark.parametrize("command", INSIDE_FLAG_DESTINATIONS)
def test_workspace_write_allows_a_flag_destination_inside_the_roots(command):
    assert _workspace_write(command).allowed


# ---------------------------------------------------------------------------
# The destination is the *name inside* the directory, so the protected check
# has to run on the path each source lands under.
# ---------------------------------------------------------------------------

@pytest.fixture
def ws(tmp_path):
    (tmp_path / "mcp.json").write_text("{}")
    (tmp_path / "evil").mkdir()
    (tmp_path / "evil" / "mcp.json").write_text("{}")
    (tmp_path / "sub").mkdir()
    (tmp_path / "src.txt").write_text("x")
    return tmp_path


def _check(ws, command):
    return check_tool_call(
        WORKSPACE_WRITE, "bash", {"command": command}, cwd=str(ws),
        write_roots=[str(ws)],
        protected_paths=[str(ws / "mcp.json"), str(ws / "session_prefs.json")],
    )


@pytest.mark.parametrize("command", [
    "cp -t . evil/mcp.json",
    "cp -t. evil/mcp.json",
    "mv -t . evil/mcp.json",
    "ln -sf -t . evil/mcp.json",
    "install -t . evil/mcp.json",
    "cp --target-directory=. evil/mcp.json",
    "cp --target=. evil/mcp.json",
])
def test_target_directory_cannot_overwrite_a_protected_file(ws, command):
    """`cp -t . evil/mcp.json` writes ./mcp.json, which the operand form refuses."""
    decision = _check(ws, command)
    assert not decision.allowed, f"{command!r} overwrote a protected file"
    assert "full-access" in decision.reason


# ---------------------------------------------------------------------------
# getopt_long takes any unambiguous prefix, -Z takes no value, and tar also
# accepts its letters without a dash.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("command", [
    "cp --target=/etc/ src.txt",
    "cp --target-dir=/etc/ src.txt",
    "install --target=/etc/ src.txt",
    "mv --target-dir /etc/ src.txt",
    "tar -xf payload.tar --dir=/etc/ member",
    "tar --create --fil=/etc/evil.tar .",
    "unzip --dir=/etc/ payload.zip",
])
def test_an_abbreviated_long_option_still_names_the_destination(command):
    decision = _workspace_write(command)
    assert not decision.allowed, f"{command!r} escaped through an abbreviation"
    assert "outside the writable area" in decision.reason


@pytest.mark.parametrize("command", [
    "cp -Zt /etc/ src.txt",
    "install -Zt /etc/ src.txt",
    "mv -Zt /etc/ src.txt",
])
def test_a_flag_that_takes_no_value_does_not_end_the_scan(command):
    """-Z is a bare flag, so the -t after it still carries the destination."""
    decision = _workspace_write(command)
    assert not decision.allowed, f"{command!r} stopped the scan at -Z"
    assert "outside the writable area" in decision.reason


@pytest.mark.parametrize("command", [
    "tar cf /etc/evil.tar .",
    "tar czf /etc/evil.tgz .",
    "tar cjf /etc/evil.tar.bz2 .",
    "tar xf payload.tar -C /etc/ member",
    "tar xzf payload.tgz --directory=/etc/",
])
def test_old_style_tar_letters_are_read(command):
    """`tar cf` is what models emit most; the letters arrive without a dash."""
    decision = _workspace_write(command)
    assert not decision.allowed, f"{command!r} slipped past the mode detection"
    assert "outside the writable area" in decision.reason


@pytest.mark.parametrize("command", [
    # No dash: each value-taking letter consumes the *next word*, in order, so
    # `tar Cxf /etc p.tar` is -C /etc then -f p.tar (verified with bsdtar).
    "tar Cxf /etc p.tar",
    "tar xCf /etc p.tar",
    "tar xf p.tar -C /etc passwd",
])
def test_old_style_letters_take_their_values_from_the_following_words(command):
    decision = _workspace_write(command)
    assert not decision.allowed, f"{command!r} read -C as its own word"
    assert "outside the writable area" in decision.reason


def test_every_tar_directory_is_checked_not_just_the_last_one():
    """GNU tar applies -C positionally: `passwd` lands in /etc, not in sub/."""
    decision = _workspace_write("tar -xf p.tar -C /etc/ passwd -C sub/ x")

    assert not decision.allowed
    assert "/etc" in decision.reason.replace("\\", "/")


@pytest.mark.parametrize("command", [
    "tar -xf p.tar -C sub/ passwd -C sub/deep/ x",
    "tar Cxf sub p.tar",
])
def test_inside_tar_directories_are_still_allowed(command):
    assert _workspace_write(command).allowed


# ---------------------------------------------------------------------------
# With -t the destination is the flag, so no operand is a write target.
# ---------------------------------------------------------------------------

def test_the_last_operand_is_a_source_when_a_flag_names_the_destination(ws):
    """`cp -t sub/ /usr/share/x` copies *from* outside into the workspace."""
    assert _check(ws, "cp -t sub/ /usr/share/x").allowed
    # Control: the operand form of the same call, which always passed.
    assert _check(ws, "cp /usr/share/x sub/").allowed


@pytest.mark.parametrize("command", [
    # `mv` removes each source as well as writing the destination, so a source
    # outside the roots - or a protected one - is still a change it makes.
    "mv -t . /etc/hosts",
    "mv -t sub/ /etc/hosts",
    "mv --target-directory=sub /etc/hosts",
    "mv -t sub/ mcp.json",
    "mv -t. mcp.json",
])
def test_move_still_checks_the_sources_it_removes(ws, command):
    assert not _check(ws, command).allowed, f"{command!r} moved a file out of reach"


def test_a_copy_from_outside_the_roots_is_still_read_only(ws):
    """Control for the `mv` case: cp only reads its sources."""
    assert _check(ws, "cp -t sub/ /etc/hosts").allowed
    assert _check(ws, "ln -s -t sub/ /etc/hosts").allowed
    assert _check(ws, "install -t sub/ /etc/hosts").allowed


def test_a_flag_destination_resolves_against_the_shell_cwd(ws):
    """`Set-Location ...; cp.exe -t . x` no longer writes relative to ws.

    After a location change the cwd cannot be proven, so a relative destination
    is refused outright rather than resolved against the launch directory.
    """
    decision = check_tool_call(
        WORKSPACE_WRITE, "bash",
        {"command": "Set-Location C:/Windows; cp.exe -t . src.txt"},
        cwd=str(ws), write_roots=[str(ws)], shell="pwsh",
    )

    assert not decision.allowed, "the destination was resolved against the launch cwd"


def test_a_tar_directory_resolves_against_the_shell_cwd(ws):
    decision = check_tool_call(
        WORKSPACE_WRITE, "bash",
        {"command": "Set-Location C:/Windows; tar.exe -xf p.tar -C ."},
        cwd=str(ws), write_roots=[str(ws)], shell="pwsh",
    )

    assert not decision.allowed, "the -C directory was resolved against the launch cwd"


def test_an_absolute_flag_destination_is_still_checked_after_a_location_change(ws):
    """Control: an absolute path needs no cwd, so it is judged on its own."""
    decision = check_tool_call(
        WORKSPACE_WRITE, "bash",
        {"command": "Set-Location C:/Windows; cp.exe -t C:/Windows src.txt"},
        cwd=str(ws), write_roots=[str(ws)], shell="pwsh",
    )

    assert not decision.allowed


def test_a_cmd_builtin_is_not_read_as_a_flag_destination(ws):
    """`copy` is a cmd builtin with no -t, so it gets no flag scan: its only
    write target stays the last operand, here the source."""
    assert _check(ws, "copy -t /etc/ src.txt").allowed
