from __future__ import annotations

import json
import locale
import os
from pathlib import Path
from typing import Callable, Dict, List

from .config_paths import ConfigPaths


class LanguageManager:
    """Multilingual Manager (Pure Python version)"""

    _instance = None
    _current_language = "zh_CN"
    _translations: Dict[str, Dict] = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._callbacks: List[Callable[[str], None]] = []
        return cls._instance

    def __init__(self):
        if not self._translations:
            self._load_translations()
            self._current_language = self._load_language_preference()

    def _load_translations(self):
        """Load all language files"""
        # Locales live at the repository root next to the package (or inside it when packaged)
        base = Path(__file__).resolve().parent.parent
        locales_dir = base / "locales"
        if not locales_dir.exists():
            locales_dir = Path(__file__).resolve().parent / "locales"
        if not locales_dir.exists():
            return

        for lang_file in locales_dir.glob("*.json"):
            lang_code = lang_file.stem
            try:
                with open(lang_file, "r", encoding="utf-8") as f:
                    self._translations[lang_code] = json.load(f)
            except Exception as e:
                print(f"Failed to load language file {lang_file}: {e}")

    def add_callback(self, fn: Callable[[str], None]) -> None:
        """Add language switch callback"""
        if fn not in self._callbacks:
            self._callbacks.append(fn)

    def remove_callback(self, fn: Callable[[str], None]) -> None:
        """Remove language switch callback"""
        if fn in self._callbacks:
            self._callbacks.remove(fn)

    def notify(self) -> None:
        """Notify all callbacks"""
        for cb in list(self._callbacks):
            try:
                cb(self._current_language)
            except Exception:
                pass

    def set_language(self, lang_code: str):
        """Set current language"""
        if lang_code in self._translations:
            self._current_language = lang_code
            self._save_language_preference(lang_code)
            self.notify()

    def get_current_language(self) -> str:
        """Get current language"""
        return self._current_language

    def get_available_languages(self) -> List[str]:
        """Get available language list"""
        return list(self._translations.keys())

    def _lookup(self, lang_code: str, key: str):
        """Look up a dotted translation key in one language."""
        value = self._translations.get(lang_code, {})
        for part in key.split("."):
            if not isinstance(value, dict):
                return None
            value = value.get(part)
        return value

    def tr(self, key: str, **kwargs) -> str:
        """Translate text, falling back to English and then the raw key."""
        value = self._lookup(self._current_language, key)
        if value is None:
            value = self._lookup("en_US", key)

        if value is None:
            return key

        if kwargs and isinstance(value, str):
            try:
                return value.format(**kwargs)
            except KeyError:
                return value

        return str(value)

    def _save_language_preference(self, lang_code: str):
        """Save language preference to config file"""
        config_file = ConfigPaths.get_config_base_dir() / "ui_config.json"
        config_file.parent.mkdir(parents=True, exist_ok=True)

        config = {}
        if config_file.exists():
            try:
                with open(config_file, "r", encoding="utf-8") as f:
                    config = json.load(f)
            except Exception:
                pass

        config["language"] = lang_code

        try:
            with open(config_file, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Failed to save language preference: {e}")

    def _load_language_preference(self) -> str:
        """Load language preference from config file; if not found, automatically detect system language"""
        config_file = ConfigPaths.get_config_base_dir() / "ui_config.json"
        if config_file.exists():
            try:
                with open(config_file, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    saved_lang = config.get("language")
                    if saved_lang in self._translations:
                        return saved_lang
            except Exception:
                pass
        return self._detect_system_language()

    def _detect_system_language(self) -> str:
        """Automatically detect system language"""
        candidates = []
        try:
            candidates.append(locale.getlocale()[0])
        except Exception:
            pass
        for env_var in ("LC_ALL", "LC_MESSAGES", "LANG"):
            candidates.append(os.environ.get(env_var))
        for candidate in candidates:
            if candidate and candidate.lower().startswith("zh"):
                return "zh_CN"
        return "en_US"


_lang_manager = LanguageManager()


def tr(key: str, **kwargs) -> str:
    """Global translation function"""
    return _lang_manager.tr(key, **kwargs)
