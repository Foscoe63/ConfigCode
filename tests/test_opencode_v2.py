"""OpenCode 2 config files are read correctly and written back without damage."""

import copy
import json

import pytest

from configcode_core.config_manager import ConfigManager
from configcode_core.opencode_v2 import from_app, to_app
from configcode_core.plugin_manager import PluginManager
from configcode_core.skill_files import iter_skill_files

NATIVE = {
    "$schema": "https://opencode.ai/config.json",
    "mcp": {
        "timeout": {"catalog": 5000},
        "servers": {
            "local": {"type": "local", "command": ["x"], "environment": {"A": "1"}},
            "remote": {"type": "remote", "url": "http://h", "disabled": True},
        },
    },
    "plugins": ["a@1", {"package": "@scope/b", "options": {"on": True}}],
    "providers": {
        "acme": {
            "package": "aisdk:@ai-sdk/openai-compatible",
            "settings": {"baseURL": "http://h/v1"},
            "models": {"m": {"variants": [{"id": "high", "settings": {"e": "h"}}]}},
        }
    },
    "agents": {"r": {"system": "s", "steps": 3}},
    "permissions": [{"action": "shell", "resource": "git *", "effect": "ask"}],
}


def test_app_sees_version_1_keys():
    view = to_app(NATIVE)

    assert sorted(view["mcp"]) == ["local", "remote"]
    assert view["mcp"]["remote"]["enabled"] is False
    assert view["provider"]["acme"]["options"] == {"baseURL": "http://h/v1"}
    assert view["plugin"][1] == ["@scope/b", {"on": True}]
    assert view["agent"]["r"]["prompt"] == "s"
    assert view["permission"] == {"bash": {"git *": "ask"}}


def test_unedited_file_round_trips_exactly():
    assert from_app(to_app(NATIVE), NATIVE) == NATIVE


def test_edit_touches_only_the_edited_entry():
    view = to_app(NATIVE)
    view["mcp"]["local"]["enabled"] = False

    expected = copy.deepcopy(NATIVE)
    expected["mcp"]["servers"]["local"]["disabled"] = True
    assert from_app(view, NATIVE) == expected


def test_version_1_file_is_left_alone():
    old = {"mcp": {"a": {"type": "local", "enabled": True}}, "plugin": ["p"]}

    assert to_app(old) == old
    assert from_app(old, old) == old


def test_save_keeps_native_shape_on_disk(tmp_path):
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps(NATIVE), encoding="utf-8")
    data = ConfigManager.load_json(path)
    del data["mcp"]["remote"]

    ConfigManager.save_json(path, data)

    saved = json.loads(path.read_text(encoding="utf-8"))
    assert list(saved["mcp"]["servers"]) == ["local"]
    assert "plugin" not in saved and "provider" not in saved


def test_desktop_app_reads_and_saves_the_same_way(tmp_path):
    fluent = pytest.importorskip("configcode_fluent")
    path = tmp_path / "opencode.json"
    path.write_text(json.dumps(NATIVE), encoding="utf-8")
    data = fluent.ConfigManager.load_json(path)
    assert sorted(data["mcp"]) == ["local", "remote"]

    fluent.ConfigManager.save_json(path, data)

    assert json.loads(path.read_text(encoding="utf-8")) == NATIVE


def test_object_plugins_are_listed_and_scoped_uninstall_is_exact():
    config = {"plugin": [["@scope/b", {}], "@scope/c@2", "a@1"]}
    found = PluginManager.get_installed_plugins(config)
    assert [p.name for p in found] == ["@scope/b", "@scope/c", "a"]

    PluginManager.uninstall_plugin(config, found[0])

    assert config["plugin"] == ["@scope/c@2", "a@1"]


def test_skills_are_found_in_grouping_folders(tmp_path):
    for folder in ("a", "group/b", "a/nested", ".hidden/c", "node_modules/d"):
        (tmp_path / folder).mkdir(parents=True, exist_ok=True)
        (tmp_path / folder / "SKILL.md").write_text("x", encoding="utf-8")

    found = [p.parent.relative_to(tmp_path).as_posix() for p in iter_skill_files(tmp_path)]

    assert sorted(found) == ["a", "group/b"]
