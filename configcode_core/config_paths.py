from __future__ import annotations

import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional, Tuple


def resolve_app_file(base_dir: Path, name: str) -> Path:
    """Return ``base_dir/configcode-<name>.json``.

    The app was previously named OCCM. If only ``occm-<name>.json`` exists, it
    is copied to the new name and the original is kept.
    """
    path = base_dir / f"configcode-{name}.json"
    legacy = base_dir / f"occm-{name}.json"
    if not path.exists() and legacy.is_file():
        try:
            shutil.copy2(legacy, path)
        except OSError:
            return legacy
    return path


class ConfigPaths:
    """
    Configuration file path management — cross-platform support (Windows/Linux/macOS)

    Default paths:
    - Windows: C:/Users/<user>/.config/opencode/
    - Linux: /home/<user>/.config/opencode/
    - macOS: /Users/<user>/.config/opencode/

    Supports .json and .jsonc extensions; custom paths supported.
    The base directory can be overridden programmatically with
    ``set_config_base_dir()`` or via the ``OPENCODE_CONFIG_DIR`` env var.
    """

    # Custom path storage (None means use default path)
    _custom_base_dir: Optional[Path] = None
    _custom_opencode_path: Optional[Path] = None
    _custom_ohmyopencode_path: Optional[Path] = None
    _custom_backup_path: Optional[Path] = None
    _custom_import_paths: Optional[Dict[str, Path]] = None

    @staticmethod
    def get_user_home() -> Path:
        """Get user home directory (cross-platform)"""
        return Path.home()

    @staticmethod
    def get_platform() -> str:
        """Get current platform: windows, linux, macos"""
        import platform

        system = platform.system().lower()
        if system == "darwin":
            return "macos"
        return system

    @classmethod
    def get_config_base_dir(cls) -> Path:
        """
        Get configuration file base directory (cross-platform)

        Precedence: explicit custom base dir > OPENCODE_CONFIG_DIR env var >
        ~/.config/opencode/
        """
        if cls._custom_base_dir is not None:
            return cls._custom_base_dir
        env_dir = os.environ.get("OPENCODE_CONFIG_DIR", "").strip()
        if env_dir:
            return Path(env_dir).expanduser().resolve()
        return cls.get_user_home() / ".config" / "opencode"

    @classmethod
    def get_app_file(cls, name: str) -> Path:
        """Path of one of ConfigCode's own data files."""
        return resolve_app_file(cls.get_config_base_dir(), name)

    @classmethod
    def set_config_base_dir(cls, path: Optional[Path]) -> None:
        """Set a custom base directory for all config-related files.

        Passing ``None`` restores the default base directory. This also clears
        any per-file overrides so they do not shadow the new base directory.
        """
        if path is None:
            cls._custom_base_dir = None
            return
        cls._custom_base_dir = Path(path).expanduser().resolve()
        cls._custom_opencode_path = None
        cls._custom_ohmyopencode_path = None
        cls._custom_backup_path = None

    @classmethod
    def _get_config_path(cls, base_dir: Path, base_name: str) -> Path:
        """Get configuration file path, prioritizing .jsonc, then .json"""
        jsonc_path = base_dir / f"{base_name}.jsonc"
        json_path = base_dir / f"{base_name}.json"

        # Prefer returning existing .jsonc file
        if jsonc_path.exists():
            return jsonc_path
        # Then return existing .json file
        if json_path.exists():
            return json_path
        # If neither exists, default to .json path (for creating new files)
        return json_path

    @classmethod
    def check_config_conflict(cls, base_name: str) -> Optional[Tuple[Path, Path]]:
        """
        Check if both .json and .jsonc config files exist simultaneously

        Args:
            base_name: Base name of the config file (e.g., "opencode" or "oh-my-opencode")

        Returns:
            If conflict exists, returns (json_path, jsonc_path); otherwise returns None
        """
        base_dir = cls.get_config_base_dir()
        jsonc_path = base_dir / f"{base_name}.jsonc"
        json_path = base_dir / f"{base_name}.json"

        if jsonc_path.exists() and json_path.exists():
            return (json_path, jsonc_path)
        return None

    @classmethod
    def get_config_file_info(cls, path: Path) -> Dict:
        """Get configuration file info (size, modification time)"""
        import os

        if not path.exists():
            return {"exists": False}

        stat = os.stat(path)
        return {
            "exists": True,
            "size": stat.st_size,
            "size_str": f"{stat.st_size:,} bytes",
            "mtime": datetime.fromtimestamp(stat.st_mtime),
            "mtime_str": datetime.fromtimestamp(stat.st_mtime).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
        }

    @classmethod
    def get_opencode_config(cls) -> Path:
        """Get OpenCode config path (custom path takes precedence)"""
        if cls._custom_opencode_path is not None:
            return cls._custom_opencode_path
        return cls._get_config_path(cls.get_config_base_dir(), "opencode")

    @classmethod
    def set_opencode_config(cls, path: Optional[Path]) -> None:
        """Set custom OpenCode config path"""
        cls._custom_opencode_path = path

    @classmethod
    def get_ohmyopencode_config(cls) -> Path:
        """Get Oh My OpenCode config path (custom path takes precedence)"""
        if cls._custom_ohmyopencode_path is not None:
            return cls._custom_ohmyopencode_path
        return cls._get_config_path(cls.get_config_base_dir(), "oh-my-opencode")

    @classmethod
    def set_ohmyopencode_config(cls, path: Optional[Path]) -> None:
        """Set custom Oh My OpenCode config path"""
        cls._custom_ohmyopencode_path = path

    @classmethod
    def is_custom_path(cls, config_type: str) -> bool:
        """Check if custom path is used"""
        if config_type == "base":
            return cls._custom_base_dir is not None
        elif config_type == "opencode":
            return cls._custom_opencode_path is not None
        elif config_type == "ohmyopencode":
            return cls._custom_ohmyopencode_path is not None
        elif config_type == "backup":
            return cls._custom_backup_path is not None
        return False

    @classmethod
    def reset_to_default(cls, config_type: str) -> None:
        """Reset to default path"""
        if config_type == "base":
            cls._custom_base_dir = None
        elif config_type == "opencode":
            cls._custom_opencode_path = None
        elif config_type == "ohmyopencode":
            cls._custom_ohmyopencode_path = None
        elif config_type == "backup":
            cls._custom_backup_path = None

    @classmethod
    def get_claude_settings(cls) -> Path:
        """Get Claude Code settings path"""
        base_dir = cls.get_user_home() / ".claude"
        return cls._get_config_path(base_dir, "settings")

    @classmethod
    def get_claude_providers(cls) -> Path:
        """Get Claude Code providers path"""
        base_dir = cls.get_user_home() / ".claude"
        return cls._get_config_path(base_dir, "providers")

    @classmethod
    def get_backup_dir(cls) -> Path:
        """Get backup directory (custom path takes precedence)"""
        if cls._custom_backup_path is not None:
            return cls._custom_backup_path
        return cls.get_config_base_dir() / "backups"

    @classmethod
    def set_backup_dir(cls, path: Optional[Path]) -> None:
        """Set custom backup directory"""
        cls._custom_backup_path = path

    @classmethod
    def get_import_path(cls, source_type: str) -> Optional[Path]:
        """Get custom import path"""
        if cls._custom_import_paths is None:
            return None
        return cls._custom_import_paths.get(source_type)

    @classmethod
    def set_import_path(cls, source_type: str, path: Optional[Path]) -> None:
        """Set custom import path"""
        if cls._custom_import_paths is None:
            cls._custom_import_paths = {}
        if path is None:
            cls._custom_import_paths.pop(source_type, None)
            return
        cls._custom_import_paths[source_type] = path
