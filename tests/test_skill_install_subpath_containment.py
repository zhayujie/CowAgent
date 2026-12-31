"""A GitHub/GitLab skill install subpath must stay inside the extracted repo.

`owner/repo#../outside` must not copy an arbitrary local directory into the
Agent's skills directory.
"""

import os
from unittest.mock import patch

import pytest

import cli.commands.skill as skill_mod


def _setup(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text(
        "---\nname: victim\ndescription: outside the repo\n---\n", encoding="utf-8"
    )
    skills = tmp_path / "skills"
    skills.mkdir()
    return str(repo), str(outside), str(skills)


@pytest.mark.parametrize("subpath", ["../outside", "../../outside", "skills/../../../outside"])
def test_subpath_escaping_repo_is_refused(tmp_path, subpath):
    repo, _, skills = _setup(tmp_path)
    result = skill_mod.InstallResult()
    with patch.object(skill_mod, "_register_installed_skill"):
        with pytest.raises(skill_mod.SkillInstallError, match="escapes the repository"):
            skill_mod._install_from_repo_root(
                repo, "owner/repo", subpath, None, skills, "github", result
            )
    assert list(os.listdir(skills)) == []


def test_subpath_inside_repo_still_installs(tmp_path):
    repo, _, skills = _setup(tmp_path)
    inner = os.path.join(repo, "skills", "demo")
    os.makedirs(inner)
    with open(os.path.join(inner, "SKILL.md"), "w", encoding="utf-8") as f:
        f.write("---\nname: demo\ndescription: inside the repo\n---\n")
    result = skill_mod.InstallResult()
    with patch.object(skill_mod, "_register_installed_skill"):
        skill_mod._install_from_repo_root(
            repo, "owner/repo", "skills/demo", None, skills, "github", result
        )
    assert "demo" in result.installed
    assert os.path.isfile(os.path.join(skills, "demo", "SKILL.md"))
