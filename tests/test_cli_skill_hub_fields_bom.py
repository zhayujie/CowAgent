import json

from cli.commands import skill


def test_record_hub_fields_reads_bom_skills_config(tmp_path, monkeypatch):
    monkeypatch.setattr(skill, "_target_skills_dir", lambda agent_id=None: str(tmp_path))
    path = tmp_path / "skills_config.json"
    path.write_text(
        '﻿{"demo":{"source":"cowhub","enabled":false}}',
        encoding="utf-8",
    )

    skill._record_hub_fields(
        ["demo"],
        {"category": "tools", "display_name": "Demo"},
    )

    config = json.loads(path.read_text(encoding="utf-8-sig"))
    assert config["demo"]["enabled"] is False
    assert config["demo"]["category"] == "tools"
    assert config["demo"]["display_name"] == "Demo"


def test_read_staged_config_accepts_bom(tmp_path):
    path = tmp_path / "skills_config.json"
    path.write_text(
        '﻿{"demo":{"source":"local","display_name":"Demo"}}',
        encoding="utf-8",
    )

    assert skill._read_staged_config(str(tmp_path)) == {
        "demo": {"source": "local", "display_name": "Demo"}
    }
