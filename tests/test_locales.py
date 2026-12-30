from __future__ import annotations

import ast
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCALES_DIR = ROOT / "locales"
PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")


def _flatten(data: dict, prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(_flatten(value, full_key))
        else:
            result[full_key] = value
    return result


def _load_locale(lang: str) -> dict[str, str]:
    path = LOCALES_DIR / f"{lang}.json"
    return _flatten(json.loads(path.read_text(encoding="utf-8")))


def _source_files() -> list[Path]:
    return [
        ROOT / "opencode_config_manager_fluent.py",
        *sorted((ROOT / "occm_core").glob("*.py")),
        *sorted((ROOT / "occm_web").rglob("*.py")),
    ]


def _literal_tr_keys() -> dict[str, list[str]]:
    used: dict[str, list[str]] = {}
    for path in _source_files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            else:
                continue
            if name != "tr":
                continue
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                used.setdefault(arg.value, []).append(
                    f"{path.relative_to(ROOT)}:{node.lineno}"
                )
    return used


def test_locale_files_have_matching_keys() -> None:
    en = _load_locale("en_US")
    zh = _load_locale("zh_CN")
    only_en = sorted(set(en) - set(zh))
    only_zh = sorted(set(zh) - set(en))
    assert set(en) == set(zh), f"Only in en_US: {only_en}; only in zh_CN: {only_zh}"


def test_all_literal_tr_keys_exist_in_both_locales() -> None:
    en = _load_locale("en_US")
    zh = _load_locale("zh_CN")
    used = _literal_tr_keys()
    missing_en = {key: used[key][:3] for key in used if key not in en}
    missing_zh = {key: used[key][:3] for key in used if key not in zh}
    assert not missing_en, f"Missing en_US keys: {missing_en}"
    assert not missing_zh, f"Missing zh_CN keys: {missing_zh}"


def test_placeholders_match_between_locales() -> None:
    en = _load_locale("en_US")
    zh = _load_locale("zh_CN")
    mismatches = {}
    for key in sorted(set(en) & set(zh)):
        en_placeholders = sorted(PLACEHOLDER_RE.findall(str(en[key])))
        zh_placeholders = sorted(PLACEHOLDER_RE.findall(str(zh[key])))
        if en_placeholders != zh_placeholders:
            mismatches[key] = (en_placeholders, zh_placeholders)
    assert not mismatches, f"Placeholder mismatches: {mismatches}"


def test_english_locale_contains_no_untranslated_chinese() -> None:
    en = _load_locale("en_US")
    allowed = {"settings.language_zh"}
    chinese_keys = {
        key: value
        for key, value in en.items()
        if key not in allowed and re.search(r"[\u4e00-\u9fff]", str(value))
    }
    assert not chinese_keys, f"Untranslated Chinese in en_US: {chinese_keys}"