"""Data files written under the old OCCM name are carried over."""

import pytest

from configcode_core.config_paths import ConfigPaths


@pytest.fixture
def base_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(ConfigPaths, "_custom_base_dir", tmp_path)
    return tmp_path


def test_copies_legacy_file_and_keeps_original(base_dir):
    (base_dir / "occm-web.json").write_text('{"a": 1}', encoding="utf-8")

    path = ConfigPaths.get_app_file("web")

    assert path == base_dir / "configcode-web.json"
    assert path.read_text(encoding="utf-8") == '{"a": 1}'
    assert (base_dir / "occm-web.json").is_file()


def test_never_overwrites_new_file(base_dir):
    (base_dir / "occm-ui.json").write_text("old", encoding="utf-8")
    (base_dir / "configcode-ui.json").write_text("new", encoding="utf-8")

    assert ConfigPaths.get_app_file("ui").read_text(encoding="utf-8") == "new"


def test_fresh_install_creates_nothing(base_dir):
    path = ConfigPaths.get_app_file("servers")

    assert path == base_dir / "configcode-servers.json"
    assert not path.exists()


def test_desktop_app_config_paths_migrates_too(tmp_path, monkeypatch):
    fluent = pytest.importorskip("configcode_fluent")
    monkeypatch.setattr(fluent.ConfigPaths, "_custom_base_dir", tmp_path)
    (tmp_path / "occm-ui.json").write_text('{"theme": "light"}', encoding="utf-8")

    path = fluent.ConfigPaths.get_app_file("ui")

    assert path.read_text(encoding="utf-8") == '{"theme": "light"}'
