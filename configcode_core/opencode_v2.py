"""Translate between OpenCode 2's native config shape and the one ConfigCode edits.

OpenCode 2 still accepts the version 1 keys (``provider``, ``plugin``, ``agent``,
``permission`` and a flat ``mcp`` map) but also has native ones. ``to_app`` turns
native keys into the version 1 shape; ``from_app`` turns an edited result back,
keeping every entry that was not changed exactly as it was written.
"""

from __future__ import annotations

import copy
from typing import Any, Callable, Dict, List

_ACTIONS = {"bash": "shell", "task": "subagent", "write": "edit", "patch": "edit"}
_APP_ACTIONS = {"shell": "bash", "subagent": "task"}


def is_native(raw: Any) -> bool:
    if not isinstance(raw, dict):
        return False
    mcp = raw.get("mcp")
    return any(k in raw for k in ("providers", "plugins", "agents", "permissions")) or (
        isinstance(mcp, dict) and isinstance(mcp.get("servers"), dict)
    )


def _rename(data: Dict, old: str, new: str) -> None:
    if old in data:
        data[new] = data.pop(old)


# ---- permissions -----------------------------------------------------------
def _rules_to_app(rules: List) -> Dict:
    result: Dict[str, Any] = {}
    for rule in rules:
        action = _APP_ACTIONS.get(rule.get("action"), rule.get("action"))
        result.setdefault(action, {})[rule.get("resource", "*")] = rule.get("effect")
    return {a: r["*"] if list(r) == ["*"] else r for a, r in result.items()}


def _rules_from_app(permission: Dict) -> List:
    rules = []
    for action, value in permission.items():
        entries = value if isinstance(value, dict) else {"*": value}
        for resource, effect in entries.items():
            rules.append(
                {
                    "action": _ACTIONS.get(action, action),
                    "resource": resource,
                    "effect": effect,
                }
            )
    return rules


# ---- single entries --------------------------------------------------------
def _server_to_app(server: Dict) -> Dict:
    out = copy.deepcopy(server)
    out["enabled"] = not out.pop("disabled", False)
    return out


def _server_from_app(server: Dict) -> Dict:
    out = copy.deepcopy(server)
    if not out.pop("enabled", True):
        out["disabled"] = True
    else:
        out.pop("disabled", None)
    if isinstance(out.get("timeout"), int):
        out["timeout"] = {"catalog": out["timeout"], "execution": out["timeout"]}
    return out


def _provider_to_app(provider: Dict) -> Dict:
    out = copy.deepcopy(provider)
    package = out.pop("package", None)
    if package is not None:
        out["npm"] = package.removeprefix("aisdk:")
    _rename(out, "settings", "options")
    for model in (out.get("models") or {}).values():
        if isinstance(model, dict):
            _rename(model, "settings", "options")
            if isinstance(model.get("variants"), list):
                model["variants"] = {
                    v["id"]: {
                        **v.get("settings", {}),
                        **{k: x for k, x in v.items() if k not in ("id", "settings")},
                    }
                    for v in model["variants"]
                }
    return out


def _provider_from_app(provider: Dict, original: Dict) -> Dict:
    out = copy.deepcopy(provider)
    npm = out.pop("npm", None)
    if npm:
        was_aisdk = str(original.get("package", "aisdk:")).startswith("aisdk:")
        out["package"] = f"aisdk:{npm}" if was_aisdk else npm
    _rename(out, "options", "settings")
    for model in (out.get("models") or {}).values():
        if isinstance(model, dict):
            _rename(model, "options", "settings")
            if isinstance(model.get("variants"), dict):
                model["variants"] = [
                    {"id": key, "settings": value}
                    for key, value in model["variants"].items()
                ]
    return out


def _agent_to_app(agent: Dict) -> Dict:
    out = copy.deepcopy(agent)
    _rename(out, "system", "prompt")
    _rename(out, "disabled", "disable")
    _rename(out, "steps", "maxSteps")
    if isinstance(out.get("permissions"), list):
        out["permission"] = _rules_to_app(out.pop("permissions"))
    return out


def _agent_from_app(agent: Dict, original: Dict) -> Dict:
    out = copy.deepcopy(agent)
    _rename(out, "prompt", "system")
    _rename(out, "disable", "disabled")
    _rename(out, "maxSteps", "steps")
    if isinstance(out.get("permission"), dict):
        out["permissions"] = _rules_from_app(out.pop("permission"))
    return out


def _plugin_to_app(plugin: Any) -> Any:
    if isinstance(plugin, dict):
        return [plugin.get("package"), plugin.get("options", {})]
    return plugin


def _plugin_from_app(plugin: Any) -> Any:
    if isinstance(plugin, (list, tuple)):
        options = plugin[1] if len(plugin) > 1 else {}
        return {"package": plugin[0], "options": options}
    return plugin


# ---- whole document --------------------------------------------------------
def to_app(raw: Any) -> Any:
    """Return ``raw`` with native version 2 keys expressed the version 1 way."""
    if not is_native(raw):
        return raw
    out = copy.deepcopy(raw)
    for native, legacy, convert in (
        ("providers", "provider", _provider_to_app),
        ("agents", "agent", _agent_to_app),
    ):
        if native in out:
            entries = {k: convert(v) for k, v in out.pop(native).items()}
            out[legacy] = {**out.get(legacy, {}), **entries}
    if "plugins" in out:
        out["plugin"] = [_plugin_to_app(p) for p in out.pop("plugins")]
    if "permissions" in out:
        out["permission"] = _rules_to_app(out.pop("permissions"))
    mcp = out.get("mcp")
    if isinstance(mcp, dict) and isinstance(mcp.get("servers"), dict):
        flat = {k: v for k, v in mcp.items() if k not in ("servers", "timeout")}
        flat.update({k: _server_to_app(v) for k, v in mcp["servers"].items()})
        out["mcp"] = flat
    return out


def _restore_entries(
    edited: Dict, before: Dict, originals: Dict, convert: Callable[[Dict, Dict], Dict]
) -> Dict:
    """Unchanged entries come back verbatim; changed ones are converted."""
    result = {}
    for key, value in edited.items():
        original = originals.get(key)
        if original is not None and before.get(key) == value:
            result[key] = copy.deepcopy(original)
        else:
            result[key] = convert(value, original or {})
    return result


def from_app(data: Any, raw: Any) -> Any:
    """Express the edited ``data`` in the same shape as the file ``raw`` came from."""
    if not is_native(raw) or not isinstance(data, dict):
        return data
    before = to_app(raw)
    out = copy.deepcopy(data)

    for native, legacy, convert in (
        ("providers", "provider", _provider_from_app),
        ("agents", "agent", _agent_from_app),
    ):
        if legacy in out:
            out[native] = _restore_entries(
                out.pop(legacy),
                before.get(legacy, {}),
                raw.get(native, {}),
                convert,
            )

    if "plugin" in out:
        originals = [(_plugin_to_app(p), p) for p in raw.get("plugins", [])]
        out["plugins"] = [
            copy.deepcopy(
                next((o for view, o in originals if view == p), _plugin_from_app(p))
            )
            for p in out.pop("plugin")
        ]

    if "permission" in out:
        permission = out.pop("permission")
        if "permissions" in raw and permission == before.get("permission"):
            out["permissions"] = copy.deepcopy(raw["permissions"])
        else:
            out["permissions"] = _rules_from_app(permission)

    if "mcp" in out:
        raw_mcp = raw.get("mcp") or {}
        servers = _restore_entries(
            out["mcp"],
            before.get("mcp", {}),
            raw_mcp.get("servers", {}),
            lambda value, _original: _server_from_app(value),
        )
        settings = {k: v for k, v in raw_mcp.items() if k == "timeout"}
        out["mcp"] = {**settings, "servers": servers}

    # keep the file's own key order
    order = [k for k in raw if k in out]
    return {k: out[k] for k in order + [k for k in out if k not in order]}
