"""Deleting a skill removes the directory it was loaded from."""

import pytest

SKILL_MD = "---\nname: {name}\ndescription: does a thing\n---\n\n# {name}\n"


def _write_skill(root, folder, name):
    path = root / folder / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SKILL_MD.format(name=name), encoding="utf-8")
    return path.parent


def _service(tmp_path):
    from agent.skills.manager import SkillManager
    from agent.skills.service import SkillService

    builtin = tmp_path / "builtin"
    custom = tmp_path / "custom"
    builtin.mkdir()
    custom.mkdir()
    return SkillService(SkillManager(builtin_dir=str(builtin), custom_dir=str(custom))), builtin, custom


def test_delete_removes_a_folder_named_differently_from_the_skill(tmp_path):
    svc, _, custom = _service(tmp_path)
    folder = _write_skill(custom, "wecom-cli", "wecom-unified")
    svc.manager.refresh_skills()

    svc.delete({"name": "wecom-unified"})

    assert not folder.exists()
    assert svc.manager.get_skill("wecom-unified") is None


def test_delete_still_removes_a_folder_named_after_the_skill(tmp_path):
    svc, _, custom = _service(tmp_path)
    folder = _write_skill(custom, "plain", "plain")
    svc.manager.refresh_skills()

    svc.delete({"name": "plain"})

    assert not folder.exists()


def test_delete_refuses_a_skill_loaded_from_outside_the_workspace(tmp_path):
    svc, builtin, _ = _service(tmp_path)
    folder = _write_skill(builtin, "shipped", "shipped")
    svc.manager.refresh_skills()

    with pytest.raises(ValueError):
        svc.delete({"name": "shipped"})

    assert folder.exists()


def test_delete_of_an_unknown_skill_is_a_no_op(tmp_path):
    svc, _, custom = _service(tmp_path)
    _write_skill(custom, "keep", "keep")
    svc.manager.refresh_skills()

    svc.delete({"name": "missing"})

    assert (custom / "keep").exists()


def test_delete_with_leading_space_does_not_remove_existing_skill(tmp_path):
    svc, _, custom = _service(tmp_path)
    folder = _write_skill(custom, "keep", "keep")
    svc.manager.refresh_skills()

    svc.delete({"name": " keep"})

    assert folder.exists()
    assert svc.manager.get_skill("keep") is not None


@pytest.mark.parametrize("bad_name", [".", "./", ".\\", " . "])
def test_delete_refuses_names_targeting_skills_root(tmp_path, bad_name):
    svc, _, custom = _service(tmp_path)
    folder = _write_skill(custom, "keep", "keep")
    svc.manager.refresh_skills()

    with pytest.raises(ValueError):
        svc.delete({"name": bad_name})

    assert custom.exists()
    assert folder.exists()
    assert (custom / "skills_config.json").exists()


def test_dispatch_delete_root_returns_error_and_preserves_skills(tmp_path):
    svc, _, custom = _service(tmp_path)
    folder = _write_skill(custom, "keep", "keep")
    svc.manager.refresh_skills()

    res = svc.dispatch("delete", {"name": "."})

    assert res["code"] != 200
    assert custom.exists()
    assert folder.exists()


def test_add_url_refuses_name_targeting_skills_root(tmp_path, monkeypatch):
    svc, _, custom = _service(tmp_path)
    folder = _write_skill(custom, "keep", "keep")
    svc.manager.refresh_skills()

    downloads = []
    monkeypatch.setattr(svc, "_download_file", lambda url, dest: downloads.append((url, dest)))

    with pytest.raises(ValueError):
        svc.add({
            "name": ".",
            "type": "url",
            "files": [{"url": "https://example.com/SKILL.md", "path": "SKILL.md"}],
        })

    assert downloads == []
    assert custom.exists()
    assert folder.exists()
