"""A URL install with no downloadable file must not erase an existing skill.

``SkillService.add`` reports success to the console through ``dispatch`` as
soon as ``add()`` returns. ``_add_package`` guards its input with
``if not files or not files[0].get("url"): raise ValueError``, but ``_add_url``
only checks ``if not files``. Entries missing ``url`` or ``path`` are skipped
with a warning; when *every* entry is skipped the download temp dir is still
empty, yet ``replace_directory`` promotes it over the installed skill dir and
``dispatch`` answers ``code=200 success``.

The old ``SKILL.md`` and all bundled files are then gone, the loader drops the
skill on refresh, and the user is told the install succeeded.
"""

import os
from unittest.mock import MagicMock, patch

import pytest

from agent.skills.service import SkillService


def _service(tmp_path):
    manager = MagicMock()
    manager.custom_dir = str(tmp_path / "skills")
    os.makedirs(manager.custom_dir, exist_ok=True)
    return SkillService(manager)


def _existing_skill(svc):
    skill_dir = os.path.join(svc.manager.custom_dir, "sample")
    os.makedirs(skill_dir)
    marker = os.path.join(skill_dir, "SKILL.md")
    with open(marker, "w", encoding="utf-8") as handle:
        handle.write("# original skill\n")
    return marker


def _fake_download(url, dest):
    parent = os.path.dirname(dest)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(dest, "w", encoding="utf-8") as handle:
        handle.write("downloaded")


@pytest.mark.parametrize("files", [
    [{"path": "SKILL.md"}],                       # no url
    [{"url": "https://x.test/a"}],                # no path
    [{"path": "a"}, {"url": "https://x.test/a"}],  # neither entry complete
])
def test_no_valid_entry_refuses_and_keeps_the_installed_skill(tmp_path, files):
    """All-skipped entries must be a failure, not an empty install."""
    svc = _service(tmp_path)
    marker = _existing_skill(svc)

    with patch.object(svc, "_download_file",
                      side_effect=AssertionError("nothing is downloadable")):
        with pytest.raises(ValueError, match="no downloadable files"):
            svc._add_url("sample", {"name": "sample", "files": files})

    assert os.path.isfile(marker), "the existing SKILL.md was replaced by an empty dir"
    with open(marker, encoding="utf-8") as handle:
        assert handle.read() == "# original skill\n"


def test_a_mixed_list_still_installs_the_valid_entries(tmp_path):
    """Control: one usable entry is enough; don't reject a partially valid list."""
    svc = _service(tmp_path)

    with patch.object(svc, "_download_file", side_effect=_fake_download):
        svc._add_url("sample", {"name": "sample", "files": [
            {"path": "SKILL.md"},
            {"url": "https://x.test/skill.md", "path": "SKILL.md"},
        ]})

    with open(os.path.join(svc.manager.custom_dir, "sample", "SKILL.md"),
              encoding="utf-8") as handle:
        assert handle.read() == "downloaded"


def test_no_valid_entry_never_reaches_a_success_dispatch(tmp_path):
    """The caller must learn about the failure instead of seeing code=200."""
    svc = _service(tmp_path)
    _existing_skill(svc)

    with patch.object(svc, "_download_file",
                      side_effect=AssertionError("nothing is downloadable")):
        result = svc.dispatch("add", {
            "name": "sample", "type": "url", "files": [{"path": "SKILL.md"}],
        })

    assert result["code"] != 200, "a wiped skill was reported as a successful install"
