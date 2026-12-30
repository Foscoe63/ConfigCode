from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from .config_paths import ConfigPaths


class BackupManager:
    """Backup Manager"""

    def __init__(self):
        self.backup_dir = ConfigPaths.get_backup_dir()
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def backup(self, config_path: Path, tag: str = "auto") -> Optional[Path]:
        """Create a backup of the config file, supporting custom tags"""
        try:
            if not config_path.exists():
                return None
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_name = f"{config_path.stem}.{timestamp}.{tag}.bak"
            backup_path = self.backup_dir / backup_name
            shutil.copy2(config_path, backup_path)
            return backup_path
        except Exception as e:
            print(f"Backup failed: {e}")
            return None

    def create_backup(self) -> Optional[Path]:
        """Create backup of OpenCode main config (entry point for UI pages)"""
        return self.backup(ConfigPaths.get_opencode_config(), tag="manual")

    def backup_data(
        self, config_path: Path, data: Dict, tag: str = "memory"
    ) -> Optional[Path]:
        """Backup current in-memory config (independent of disk content)"""
        try:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_name = f"{config_path.stem}.{timestamp}.{tag}.bak"
            backup_path = self.backup_dir / backup_name
            with open(backup_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            return backup_path
        except Exception as e:
            print(f"Backup data failed: {e}")
            return None

    @staticmethod
    def file_hash(path: Path) -> Optional[str]:
        """Compute file hash for detecting external modifications"""
        try:
            if not path.exists():
                return None
            with open(path, "rb") as f:
                data = f.read()
            return hashlib.md5(data).hexdigest()
        except Exception as e:
            print(f"Hash failed: {e}")
            return None

    @staticmethod
    def parse_backup_name(backup_path: Path) -> Optional[Dict[str, str]]:
        """Parse a backup filename into config name, timestamp and tag."""
        parts = Path(backup_path).stem.split(".")
        if len(parts) < 3:
            return None
        return {
            "name": parts[0],
            "timestamp": parts[1],
            "tag": ".".join(parts[2:]),
        }

    @staticmethod
    def get_restore_target(config_name: str) -> Optional[Path]:
        """Resolve a backup's config name to the live config file path."""
        key = (config_name or "").strip().lower()
        if key in {"opencode", "opencode.json", "opencode.jsonc"}:
            return ConfigPaths.get_opencode_config()
        if key in {
            "oh-my-opencode",
            "oh-my-opencode.json",
            "oh-my-opencode.jsonc",
            "ohmyopencode",
        }:
            return ConfigPaths.get_ohmyopencode_config()
        if key in {"auth", "auth.json"}:
            from .auth_manager import AuthManager

            return AuthManager().auth_path
        return None

    def list_backups(self, config_name: Optional[str] = None) -> List[Dict]:
        """List all backup files, sorted by time in descending order"""
        try:
            backups = []
            for f in self.backup_dir.glob("*.bak"):
                parsed = BackupManager.parse_backup_name(f)
                if parsed is None:
                    continue
                name = parsed["name"]
                timestamp = parsed["timestamp"]
                tag = parsed["tag"]
                if config_name is None or name == config_name:
                    backups.append(
                        {
                            "path": f,
                            "name": name,
                            "timestamp": timestamp,
                            "tag": tag,
                            "display": f"{name} - {timestamp} ({tag})",
                        }
                    )
            backups.sort(key=lambda x: x["timestamp"], reverse=True)
            return backups
        except Exception as e:
            print(f"List backups failed: {e}")
            return []

    def restore(self, backup_path: Path, target_path: Path) -> bool:
        """Restore config from backup"""
        try:
            if not backup_path.exists():
                return False
            self.backup(target_path, tag="before_restore")
            shutil.copy2(backup_path, target_path)
            return True
        except Exception as e:
            print(f"Restore failed: {e}")
            return False

    def delete_backup(self, backup_path: Path) -> bool:
        """Delete specified backup"""
        try:
            if backup_path.exists():
                backup_path.unlink()
                return True
            return False
        except Exception as e:
            print(f"Delete backup failed: {e}")
            return False
