from __future__ import annotations

import locale

import pytest

from configcode_core.i18n import LanguageManager
from configcode_web.i18n_web import WebI18N


def _desktop_manager(translations: dict, language: str) -> LanguageManager:
    manager = object.__new__(LanguageManager)
    manager._translations = translations
    manager._current_language = language
    return manager


def _web_i18n(translations: dict, language: str) -> WebI18N:
    i18n = object.__new__(WebI18N)
    i18n._translations = translations
    i18n._language = language
    return i18n


def test_tr_formats_placeholders() -> None:
    manager = _desktop_manager({"en_US": {"greeting": "Hello {name}"}}, "en_US")
    assert manager.tr("greeting", name="World") == "Hello World"


def test_tr_falls_back_to_english_when_key_missing() -> None:
    manager = _desktop_manager(
        {
            "zh_CN": {"only_zh": "中文"},
            "en_US": {"only_zh": "English", "only_en": "English only"},
        },
        "zh_CN",
    )
    assert manager.tr("only_en") == "English only"
    assert manager.tr("only_zh") == "中文"


def test_tr_returns_key_when_missing_everywhere() -> None:
    manager = _desktop_manager({"en_US": {}}, "en_US")
    assert manager.tr("missing.key") == "missing.key"


def test_desktop_detects_chinese_locale(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = object.__new__(LanguageManager)
    monkeypatch.setattr(locale, "getlocale", lambda: ("zh_CN", "UTF-8"))
    monkeypatch.setenv("LC_ALL", "")
    monkeypatch.setenv("LC_MESSAGES", "")
    monkeypatch.setenv("LANG", "")
    assert manager._detect_system_language() == "zh_CN"


def test_desktop_detects_chinese_from_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = object.__new__(LanguageManager)
    monkeypatch.setattr(locale, "getlocale", lambda: (None, None))
    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.setenv("LC_MESSAGES", "")
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")
    assert manager._detect_system_language() == "zh_CN"


def test_desktop_detects_english_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    manager = object.__new__(LanguageManager)
    monkeypatch.setattr(locale, "getlocale", lambda: ("en_US", "UTF-8"))
    monkeypatch.setenv("LC_ALL", "")
    monkeypatch.setenv("LC_MESSAGES", "")
    monkeypatch.setenv("LANG", "en_US.UTF-8")
    assert manager._detect_system_language() == "en_US"


def test_web_tr_falls_back_to_other_language() -> None:
    i18n = _web_i18n(
        {
            "zh_CN": {"title": "标题"},
            "en_US": {"title": "Title", "only_en": "English only"},
        },
        "zh_CN",
    )
    assert i18n.tr("title") == "标题"
    assert i18n.tr("only_en") == "English only"
    assert i18n.tr("missing.key") == "missing.key"


def test_web_tr_formats_placeholders() -> None:
    i18n = _web_i18n({"en_US": {"greeting": "Hello {name}"}}, "en_US")
    assert i18n.tr("greeting", name="Web") == "Hello Web"