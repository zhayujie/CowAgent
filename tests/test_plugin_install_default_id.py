"""Plugin installs infer omitted IDs from the source directory name."""

import pytest

from agent.plugin.host import PluginHost


@pytest.fixture
def host(tmp_path):
    h = PluginHost(
        builtin_dir=tmp_path / "builtin",
        user_dir=tmp_path / "user",
        state_file=tmp_path / "plugins.json",
    )
    yield h
    h._pool.shutdown(wait=False)


@pytest.mark.parametrize("filename, manifest", [
    ("plugin.yaml", "name: Demo\n"),
    ("plugin.json", '{"name": "Demo"}'),
])
def test_install_defaults_to_source_name(host, tmp_path, filename, manifest):
    source = tmp_path / "My-Plugin"
    source.mkdir()
    (source / filename).write_text(manifest, encoding="utf-8")

    result = host.install(str(source))

    assert list(host.user_dir.glob(".install-*")) == []
    assert result == (True, "my-plugin")
    assert (host.user_dir / "my-plugin" / filename).is_file()


def test_install_explicit_id_wins_and_duplicate_cleans_up(host, tmp_path):
    source = tmp_path / "My-Plugin"
    source.mkdir()
    (source / "plugin.yaml").write_text("id: custom-id\n", encoding="utf-8")

    assert host.install(str(source)) == (True, "custom-id")
    assert (host.user_dir / "custom-id" / "plugin.yaml").is_file()
    assert list(host.user_dir.glob(".install-*")) == []

    assert host.install(str(source)) == (
        False, "plugin 'custom-id' is already installed; remove it first",
    )
    assert (host.user_dir / "custom-id" / "plugin.yaml").is_file()
    assert list(host.user_dir.glob(".install-*")) == []


def test_install_invalid_manifest_cleans_up(host, tmp_path):
    source = tmp_path / "My-Plugin"
    source.mkdir()
    (source / "plugin.yaml").write_text("id: Bad Id!\n", encoding="utf-8")

    ok, error = host.install(str(source))

    assert not ok
    assert error.startswith("install failed: invalid plugin id 'bad id!'")
    assert list(host.user_dir.iterdir()) == []
