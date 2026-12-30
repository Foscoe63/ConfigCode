#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ConfigCode - configuration manager for OpenCode & Oh My OpenCode v1.7.2 (QFluentWidgets Edition)
A visual GUI tool for managing OpenCode and Oh My OpenCode configuration files.

Rewritten using PyQt5 + QFluentWidgets for a modern Fluent Design interface.
"""

# Fix DLL loading issue caused by Chinese usernames after PyInstaller packaging
# Must be executed before all other imports
import os
import sys
import platform
import traceback
import time


def _resolve_config_base_dir():
    """Resolve the config base directory (env override or default)."""
    from pathlib import Path

    base = os.environ.get("OPENCODE_CONFIG_DIR", "").strip()
    if base:
        return Path(base).expanduser().resolve()
    return Path.home() / ".config" / "opencode"


# Global crash handler (must be set before importing PyQt5)
def setup_global_crash_handler():
    """Set global exception handler to prevent uncaught exceptions from terminating the program directly"""
    import threading as _threading

    def exception_handler(exc_type, exc_value, exc_traceback):
        """Catch unhandled exceptions"""
        from pathlib import Path

        # Keep default behavior for keyboard interrupts
        if exc_type is KeyboardInterrupt:
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return

        # Write crash log (cross-platform)
        if platform.system() == "Darwin":
            crash_log_dir = Path.home() / "Library" / "Logs" / "ConfigCode"
        else:
            crash_log_dir = _resolve_config_base_dir() / "logs"
        crash_log_dir.mkdir(parents=True, exist_ok=True)

        crash_log_file = crash_log_dir / f"crash_{int(time.time())}.log"

        with open(crash_log_file, "w", encoding="utf-8") as f:
            f.write(f"ConfigCode Crash Report\n")
            f.write(f"=" * 80 + "\n")
            f.write(f"Time: {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"System: {platform.platform()}\n")
            f.write(f"Python: {sys.version}\n")
            f.write(f"Architecture: {platform.machine()}\n")
            f.write(f"macOS Version: {platform.mac_ver()[0]}\n")
            f.write(f"\nException:\n")
            f.write("=" * 80 + "\n")
            traceback.print_exception(exc_type, exc_value, exc_traceback, file=f)

        # Attempt to show error dialog
        try:
            from PyQt5.QtWidgets import QMessageBox, QApplication

            app = QApplication.instance() or QApplication(sys.argv)
            QMessageBox.critical(
                None,
                "ConfigCode Crash",
                f"The application encountered an error and needs to close.\n\n"
                f"Error log saved to:\n{crash_log_file}\n\n"
                f"Please send this log file to the developer to help fix the issue.\n\n"
                f"GitHub: https://github.com/Foscoe63/OpenCodeConfig/issues",
            )
        except:
            # If GUI fails to display, at least print to console
            print(f"\n{'=' * 80}")
            print(f"ConfigCode Crash - Log saved to: {crash_log_file}")
            print(f"{'=' * 80}\n")

        # Do not invoke the default handler anymore to prevent GUI process from exiting directly

    sys.excepthook = exception_handler

    # Handle uncaught exceptions in background threads
    def thread_exception_handler(args):
        exception_handler(args.exc_type, args.exc_value, args.exc_traceback)

    _threading.excepthook = thread_exception_handler


# Immediately set crash handler
setup_global_crash_handler()

if sys.platform == "win32" and getattr(sys, "frozen", False):
    # Check if temporary directory path contains non-ASCII characters
    temp_dir = os.environ.get("TEMP", "")
    try:
        temp_dir.encode("ascii")
    except UnicodeEncodeError:
        # Path contains non-ASCII characters; use safe temporary directory
        safe_temp = "C:\\Temp"
        if not os.path.exists(safe_temp):
            try:
                os.makedirs(safe_temp)
            except OSError:
                pass
        if os.path.exists(safe_temp):
            os.environ["TEMP"] = safe_temp
            os.environ["TMP"] = safe_temp

import sys
import json
import re
import shutil
import webbrowser
import threading
import urllib.request
import urllib.error
import hashlib
import copy
from pathlib import Path
from datetime import datetime
from typing import Dict, List, Optional, Any, Tuple, Deque
from functools import partial
from dataclasses import dataclass
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import os
import time
import socket
from urllib.parse import urlparse

from configcode_core.config_paths import resolve_app_file
from configcode_core import opencode_live
from configcode_core.opencode_v2 import from_app, to_app
from configcode_core.skill_files import iter_skill_files
from configcode_core.model_fetch_utils import (
    build_models_fetch_error_message,
    decode_http_error_body,
    extract_model_ids_from_opencode_models_output,
)


def _resolve_env_value(value: str) -> str:
    """Parse environment variable references in {env:VAR} format"""
    if not value:
        return ""
    match = re.match(r"^\{env:([A-Z0-9_]+)\}$", value.strip())
    if not match:
        return value
    return os.environ.get(match.group(1), "")


def _safe_base_url(value: str) -> str:
    """Normalize baseURL string"""
    return (value or "").strip().rstrip("/")


def _build_chat_url(base_url: str) -> str:
    """Generate chat/completions URL from baseURL"""
    value = (base_url or "").strip()
    if not value:
        return ""
    if value.endswith("/v1") or value.endswith("/v1/"):
        return value.rstrip("/") + "/chat/completions"
    if value.endswith("/"):
        return value + "v1/chat/completions"
    return value + "/v1/chat/completions"


def _extract_origin(base_url: str) -> str:
    """Extract origin suitable for Ping from baseURL"""
    if not base_url:
        return ""
    parsed = urlparse(base_url)
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme}://{parsed.netloc}"
    return base_url


@dataclass
class MonitorTarget:
    provider_key: str
    provider_name: str
    base_url: str
    api_key: str
    model_id: str
    model_name: str

    @property
    def target_id(self) -> str:
        return f"{self.provider_key}/{self.model_id}"


@dataclass
class MonitorResult:
    target_id: str
    status: str
    latency_ms: Optional[int]
    ping_ms: Optional[int]
    checked_at: datetime
    message: str


# ==================== CLI Export Module Data Classes ====================
@dataclass
class CLIToolStatus:
    """CLI tool installation status"""

    cli_type: str  # "claude" | "codex" | "gemini"
    installed: bool  # Whether installed (configuration directory exists)
    config_dir: Optional[Path]  # Configuration directory path
    has_config: bool  # Whether a configuration file already exists
    version: Optional[str] = None  # CLI version (if detectable)


@dataclass
class ValidationResult:
    """Provider configuration validation result"""

    valid: bool
    errors: List[str]  # List of error messages
    warnings: List[str]  # List of warning messages

    @staticmethod
    def success() -> "ValidationResult":
        """Create a successful validation result"""
        return ValidationResult(valid=True, errors=[], warnings=[])

    @staticmethod
    def failure(
        errors: List[str], warnings: Optional[List[str]] = None
    ) -> "ValidationResult":
        """Create a failed validation result"""
        return ValidationResult(valid=False, errors=errors, warnings=warnings or [])


@dataclass
class ExportResult:
    """Single CLI tool export result"""

    success: bool
    cli_type: str
    backup_path: Optional[Path]
    error_message: Optional[str]
    files_written: List[Path]

    @staticmethod
    def ok(
        cli_type: str, files_written: List[Path], backup_path: Optional[Path] = None
    ) -> "ExportResult":
        """Create a successful export result"""
        return ExportResult(
            success=True,
            cli_type=cli_type,
            backup_path=backup_path,
            error_message=None,
            files_written=files_written,
        )

    @staticmethod
    def fail(
        cli_type: str, error_message: str, backup_path: Optional[Path] = None
    ) -> "ExportResult":
        """Create a failed export result"""
        return ExportResult(
            success=False,
            cli_type=cli_type,
            backup_path=backup_path,
            error_message=error_message,
            files_written=[],
        )


@dataclass
class BatchExportResult:
    """Batch export result"""

    total: int
    successful: int
    failed: int
    results: List[ExportResult]

    @property
    def all_success(self) -> bool:
        """Whether all exports succeeded"""
        return self.failed == 0

    @property
    def partial_success(self) -> bool:
        """Whether partially successful"""
        return self.successful > 0 and self.failed > 0


@dataclass
class BackupInfo:
    """Backup information"""

    path: Path
    cli_type: str
    created_at: datetime
    files: List[str]


# ==================== CLI Export Module Exception Classes ====================
class CLIExportError(Exception):
    """Base class for CLI Export errors"""

    pass


class ProviderValidationError(CLIExportError):
    """Provider configuration validation error"""

    def __init__(self, missing_fields: List[str]):
        self.missing_fields = missing_fields
        super().__init__(f"Provider configuration incomplete: missing {', '.join(missing_fields)}")


class ConfigWriteError(CLIExportError):
    """Configuration write error"""

    def __init__(self, path: Path, reason: str):
        self.path = path
        self.reason = reason
        super().__init__(f"Failed to write config ({path}): {reason}")


class ConfigParseError(CLIExportError):
    """Configuration parsing error"""

    def __init__(self, path: Path, format_type: str, reason: str):
        self.path = path
        self.format_type = format_type
        self.reason = reason
        super().__init__(f"Failed to parse {format_type} configuration ({path}): {reason}")


class BackupError(CLIExportError):
    """Backup operation error"""

    def __init__(self, cli_type: str, reason: str):
        self.cli_type = cli_type
        self.reason = reason
        super().__init__(f"Failed to backup {cli_type} configuration: {reason}")


class RestoreError(CLIExportError):
    """Restore operation error"""

    def __init__(self, backup_path: Path, reason: str):
        self.backup_path = backup_path
        self.reason = reason
        super().__init__(f"Failed to restore backup ({backup_path}): {reason}")


# ==================== Agent Group Management ====================
class AgentGroupManager:
    """Agent Group Manager

    Manages Agent group configurations for OpenCode and Oh My OpenCode, supporting:
    - Creating, editing, and deleting custom groups
    - Quick application of presets or custom groups
    - Importing/exporting group configurations
    - Usage statistics tracking
    """

    # Preset templates definition
    PRESETS = [
        {
            "id": "preset-minimal",
            "name": "Minimal Configuration",
            "name_en": "Minimal",
            "description": "Core agents only, for simple tasks",
            "description_en": "Core agents only, for simple tasks",
            "icon": "Fast",
            "agents": {
                "opencode": [{"agent_id": "build", "enabled": True, "config": {}}],
                "oh_my_opencode": [{"agent_id": "sisyphus-junior", "enabled": True}],
            },
        },
        {
            "id": "preset-standard",
            "name": "Standard Configuration",
            "name_en": "Standard",
            "description": "Balanced agent combination for most tasks",
            "description_en": "Balanced agent combination for most tasks",
            "icon": "Standard",
            "agents": {
                "opencode": [
                    {"agent_id": "build", "enabled": True, "config": {}},
                    {"agent_id": "plan", "enabled": True, "config": {}},
                ],
                "oh_my_opencode": [
                    {"agent_id": "prometheus", "enabled": True},
                    {"agent_id": "sisyphus-junior", "enabled": True},
                    {"agent_id": "oracle", "enabled": True},
                ],
            },
        },
        {
            "id": "preset-full",
            "name": "Common Configuration",
            "name_en": "Common",
            "description": "Common agent combination for most complex projects",
            "description_en": "Common agent combination for most complex projects",
            "icon": "Advanced",
            "agents": {
                "opencode": [
                    {"agent_id": "build", "enabled": True, "config": {}},
                    {"agent_id": "plan", "enabled": True, "config": {}},
                    {"agent_id": "explore", "enabled": True, "config": {}},
                    {"agent_id": "code-reviewer", "enabled": True, "config": {}},
                ],
                "oh_my_opencode": [
                    {"agent_id": "prometheus", "enabled": True},
                    {"agent_id": "sisyphus-junior", "enabled": True},
                    {"agent_id": "oracle", "enabled": True},
                    {"agent_id": "librarian", "enabled": True},
                    {"agent_id": "explore", "enabled": True},
                ],
            },
        },
        {
            "id": "preset-complete",
            "name": "Complete Configuration",
            "name_en": "Complete",
            "description": "All agents enabled, maximum functionality",
            "description_en": "All agents enabled, maximum functionality",
            "icon": "Complete",
            "agents": {
                "opencode": [
                    {"agent_id": "build", "enabled": True, "config": {}},
                    {"agent_id": "plan", "enabled": True, "config": {}},
                    {"agent_id": "explore", "enabled": True, "config": {}},
                    {"agent_id": "code-reviewer", "enabled": True, "config": {}},
                    {"agent_id": "oracle", "enabled": True, "config": {}},
                    {"agent_id": "librarian", "enabled": True, "config": {}},
                    {"agent_id": "prometheus", "enabled": True, "config": {}},
                ],
                "oh_my_opencode": [
                    {"agent_id": "prometheus", "enabled": True},
                    {"agent_id": "sisyphus-junior", "enabled": True},
                    {"agent_id": "oracle", "enabled": True},
                    {"agent_id": "librarian", "enabled": True},
                    {"agent_id": "explore", "enabled": True},
                    {"agent_id": "atlas", "enabled": True},
                    {"agent_id": "metis", "enabled": True},
                ],
            },
        },
        {
            "id": "preset-frontend",
            "name": "Frontend Development",
            "name_en": "Frontend",
            "description": "Optimized for frontend UI/UX development",
            "description_en": "Optimized for frontend UI/UX development",
            "icon": "Creative",
            "agents": {
                "opencode": [
                    {"agent_id": "build", "enabled": True, "config": {}},
                    {"agent_id": "plan", "enabled": True, "config": {}},
                ],
                "oh_my_opencode": [
                    {"agent_id": "prometheus", "enabled": True},
                    {"agent_id": "sisyphus-junior", "enabled": True},
                ],
            },
        },
        {
            "id": "preset-backend",
            "name": "Backend Development",
            "name_en": "Backend",
            "description": "Optimized for backend API/database development",
            "description_en": "Optimized for backend API/database development",
            "icon": "Dev",
            "agents": {
                "opencode": [
                    {"agent_id": "build", "enabled": True, "config": {}},
                    {"agent_id": "plan", "enabled": True, "config": {}},
                    {"agent_id": "explore", "enabled": True, "config": {}},
                ],
                "oh_my_opencode": [
                    {"agent_id": "prometheus", "enabled": True},
                    {"agent_id": "sisyphus-junior", "enabled": True},
                    {"agent_id": "oracle", "enabled": True},
                ],
            },
        },
    ]

    def __init__(self, config_dir: Path):
        """Initialize the group manager

        Args:
            config_dir: Configuration directory (~/.config/opencode)
        """
        self.config_dir = config_dir
        self.groups_file = config_dir / "agent-groups.json"
        self.backup_dir = config_dir / "backups"
        self.groups_data = {}
        self.load_groups()

    # ========== Data Loading/Saving ==========

    def load_groups(self) -> None:
        """Load group configuration from file"""
        if not self.groups_file.exists():
            # Initialize default configuration
            self.groups_data = {
                "version": "1.0.0",
                "groups": [],
                "settings": {
                    "auto_backup": True,
                    "show_usage_stats": True,
                    "default_group_id": None,
                },
            }
            self.save_groups()
            return

        try:
            with open(self.groups_file, "r", encoding="utf-8") as f:
                self.groups_data = json.load(f)

            # Ensure required fields exist
            if "groups" not in self.groups_data:
                self.groups_data["groups"] = []
            if "settings" not in self.groups_data:
                self.groups_data["settings"] = {
                    "auto_backup": True,
                    "show_usage_stats": True,
                    "default_group_id": None,
                }
        except Exception as e:
            print(f"Failed to load group configuration: {e}")
            self.groups_data = {
                "version": "1.0.0",
                "groups": [],
                "settings": {
                    "auto_backup": True,
                    "show_usage_stats": True,
                    "default_group_id": None,
                },
            }

    def save_groups(self) -> None:
        """Save group configuration to file"""
        try:
            # Ensure directory exists
            self.config_dir.mkdir(parents=True, exist_ok=True)

            # Backup before saving
            if self.groups_data.get("settings", {}).get("auto_backup", True):
                if self.groups_file.exists():
                    self.backup_groups()

            # Save configuration
            with open(self.groups_file, "w", encoding="utf-8") as f:
                json.dump(self.groups_data, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Failed to save group configuration: {e}")
            raise

    def backup_groups(self) -> Optional[Path]:
        """Backup current group configuration

        Returns:
            Path: Backup file path, or None on failure
        """
        try:
            # Ensure backup directory exists
            self.backup_dir.mkdir(parents=True, exist_ok=True)

            # Generate backup filename
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_file = self.backup_dir / f"agent-groups-backup-{timestamp}.json"

            # Copy current configuration
            if self.groups_file.exists():
                import shutil

                shutil.copy2(self.groups_file, backup_file)

                # Clean up old backups (keep the latest 10)
                self._cleanup_old_backups()

                return backup_file
        except Exception as e:
            print(f"Failed to backup group configuration: {e}")
            return None

    def _cleanup_old_backups(self, keep_count: int = 10) -> None:
        """Clean up old backup files

        Args:
            keep_count: Number of backups to retain
        """
        try:
            # Get all backup files
            backup_files = sorted(
                self.backup_dir.glob("agent-groups-backup-*.json"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )

            # Delete excess backups
            for backup_file in backup_files[keep_count:]:
                backup_file.unlink()
        except Exception as e:
            print(f"Failed to clean up old backups: {e}")

    # ========== Group CRUD operations ==========

    def create_group(
        self, name: str, description: str, agents: Dict, icon: str = "Folder"
    ) -> str:
        """Create a new group

        Args:
            name: Group name
            description: Group description
            agents: Agent configuration dictionary
            icon: Group icon

        Returns:
            str: Group ID (UUID)
        """
        import uuid

        group_id = f"group-{uuid.uuid4().hex[:8]}"
        now = datetime.now().isoformat()

        group = {
            "id": group_id,
            "name": name,
            "description": description,
            "type": "custom",
            "icon": icon,
            "created_at": now,
            "updated_at": now,
            "agents": agents,
            "statistics": {"usage_count": 0, "last_used": None},
        }

        self.groups_data["groups"].append(group)
        self.save_groups()

        return group_id

    def update_group(self, group_id: str, **kwargs) -> bool:
        """Update group configuration

        Args:
            group_id: Group ID
            **kwargs: Fields to update

        Returns:
            bool: Whether the update succeeded
        """
        group = self.get_group(group_id)
        if not group:
            return False

        # Update fields
        for key, value in kwargs.items():
            if key in ["name", "description", "icon", "agents"]:
                group[key] = value

        # Update timestamp
        group["updated_at"] = datetime.now().isoformat()

        self.save_groups()
        return True

    def delete_group(self, group_id: str) -> bool:
        """Delete a group

        Args:
            group_id: Group ID

        Returns:
            bool: Whether the deletion succeeded
        """
        groups = self.groups_data["groups"]
        original_len = len(groups)

        self.groups_data["groups"] = [g for g in groups if g["id"] != group_id]

        if len(self.groups_data["groups"]) < original_len:
            self.save_groups()
            return True

        return False

    def get_group(self, group_id: str) -> Optional[Dict]:
        """Retrieve group configuration

        Args:
            group_id: Group ID

        Returns:
            Optional[Dict]: Group configuration, or None if not found
        """
        for group in self.groups_data["groups"]:
            if group["id"] == group_id:
                return group
        return None

    def list_groups(self, include_presets: bool = False) -> List[Dict]:
        """List all groups

        Args:
            include_presets: Whether to include preset templates

        Returns:
            List[Dict]: List of groups
        """
        groups = self.groups_data["groups"].copy()

        if include_presets:
            # Add preset templates (marked as 'preset' type)
            for preset in self.PRESETS:
                preset_copy = preset.copy()
                preset_copy["type"] = "preset"
                groups.append(preset_copy)

        return groups

    # ========== Group application ==========

    def apply_group(
        self, group_id: str, opencode_config: Dict, omo_config: Dict
    ) -> Tuple[Dict, Dict]:
        """Apply group configuration to OpenCode and Oh My OpenCode

        Args:
            group_id: Group ID
            opencode_config: Current OpenCode configuration
            omo_config: Current Oh My OpenCode configuration

        Returns:
            Tuple[Dict, Dict]: Updated (opencode_config, omo_config)
        """
        # Retrieve group configuration (supports preset templates)
        group = self.get_group(group_id)
        if not group:
            # Attempt to look up from preset templates
            for preset in self.PRESETS:
                if preset["id"] == group_id:
                    group = preset
                    break

        if not group:
            return opencode_config, omo_config

        # 1. Update OpenCode Agent configuration
        if "agent" not in opencode_config:
            opencode_config["agent"] = {}

        # Get all OpenCode Agent IDs
        all_opencode_agents = set()
        for agent_cfg in group["agents"].get("opencode", []):
            all_opencode_agents.add(agent_cfg["agent_id"])

        # Apply group configuration
        for agent_cfg in group["agents"].get("opencode", []):
            agent_id = agent_cfg["agent_id"]
            if agent_cfg["enabled"]:
                # Enable Agent and apply configuration
                if agent_id not in opencode_config["agent"]:
                    opencode_config["agent"][agent_id] = {}

                # Merge configuration
                config = agent_cfg.get("config", {})
                opencode_config["agent"][agent_id].update(config)

                # Ensure 'disable' field is False or absent
                if "disable" in opencode_config["agent"][agent_id]:
                    opencode_config["agent"][agent_id]["disable"] = False
            else:
                # Disable Agent
                if agent_id in opencode_config["agent"]:
                    opencode_config["agent"][agent_id]["disable"] = True

        # 2. Update Oh My OpenCode Agent configuration
        if "agents" not in omo_config:
            omo_config["agents"] = {}

        # Get all Oh My OpenCode Agent IDs
        all_omo_agents = set()
        for agent_cfg in group["agents"].get("oh_my_opencode", []):
            all_omo_agents.add(agent_cfg["agent_id"])

        # Apply group configuration
        for agent_cfg in group["agents"].get("oh_my_opencode", []):
            agent_id = agent_cfg["agent_id"]
            if agent_cfg["enabled"]:
                # Enable Agent and apply configuration
                omo_config["agents"][agent_id] = {
                    "provider": agent_cfg.get("provider", ""),
                    "model": agent_cfg.get("model", ""),
                }
            else:
                # Disable Agent (remove from configuration)
                if agent_id in omo_config["agents"]:
                    del omo_config["agents"][agent_id]

        # 3. Update usage statistics (custom groups only)
        if group.get("type") == "custom":
            self.update_usage_stats(group_id)

        return opencode_config, omo_config

    def get_current_group_match(
        self, opencode_config: Dict, omo_config: Dict
    ) -> Optional[str]:
        """Detect whether the current configuration matches a group.

        Args:
            opencode_config: Current OpenCode configuration
            omo_config: Current Oh My OpenCode configuration

        Returns:
            Optional[str]: Matching group ID, or None if no match
        """
        # Get currently enabled Agents
        current_opencode_agents = set()
        for agent_id, config in opencode_config.get("agent", {}).items():
            if not config.get("disable", False):
                current_opencode_agents.add(agent_id)

        current_omo_agents = set(omo_config.get("agents", {}).keys())

        # Check all groups (including presets)
        all_groups = self.list_groups(include_presets=True)

        for group in all_groups:
            # Get enabled Agents in the group
            group_opencode_agents = set()
            for agent_cfg in group["agents"].get("opencode", []):
                if agent_cfg["enabled"]:
                    group_opencode_agents.add(agent_cfg["agent_id"])

            group_omo_agents = set()
            for agent_cfg in group["agents"].get("oh_my_opencode", []):
                if agent_cfg["enabled"]:
                    group_omo_agents.add(agent_cfg["agent_id"])

            # Check for match
            if (
                current_opencode_agents == group_opencode_agents
                and current_omo_agents == group_omo_agents
            ):
                return group["id"]

        return None

    # ========== Preset Templates ==========

    def get_presets(self) -> List[Dict]:
        """Get all preset templates.

        Returns:
            List[Dict]: List of preset templates
        """
        return self.PRESETS.copy()

    def create_from_preset(
        self, preset_id: str, name: str, description: Optional[str] = None
    ) -> Optional[str]:
        """Create a group from a preset template.

        Args:
            preset_id: Preset template ID
            name: New group name
            description: New group description (optional)

        Returns:
            Optional[str]: New group ID, or None on failure
        """
        # Find preset template
        preset = None
        for p in self.PRESETS:
            if p["id"] == preset_id:
                preset = p
                break

        if not preset:
            return None

        # Use preset description if none provided
        if description is None:
            description = preset["description"]

        # Create new group
        return self.create_group(
            name=name,
            description=description,
            agents=preset["agents"],
            icon=preset["icon"],
        )

    # ========== Import/Export ==========

    def export_group(self, group_id: str, file_path: Path) -> bool:
        """Export a group to a file.

        Args:
            group_id: Group ID
            file_path: Export file path

        Returns:
            bool: Whether the export succeeded
        """
        group = self.get_group(group_id)
        if not group:
            return False

        try:
            # Create exported data
            export_data = {
                "version": "1.0.0",
                "exported_at": datetime.now().isoformat(),
                "group": group,
            }

            # Write to file
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(export_data, f, indent=2, ensure_ascii=False)

            return True
        except Exception as e:
            print(f"Failed to export group: {e}")
            return False

    def import_group(self, file_path: Path, overwrite: bool = False) -> Optional[str]:
        """Import group from file

        Args:
            file_path: Path to the import file
            overwrite: Whether to overwrite existing groups with the same name

        Returns:
            Optional[str]: ID of imported group, or None on failure
        """
        try:
            # Read file
            with open(file_path, "r", encoding="utf-8") as f:
                import_data = json.load(f)

            # Validate format
            if "group" not in import_data:
                print("Import file format error: missing 'group' field")
                return None

            group = import_data["group"]

            # Check for existing group with same name
            existing_group = None
            for g in self.groups_data["groups"]:
                if g["name"] == group["name"]:
                    existing_group = g
                    break

            if existing_group and not overwrite:
                print(f"Group '{group['name']}' already exists")
                return None

            if existing_group and overwrite:
                # Overwrite existing group
                group_id = existing_group["id"]
                self.update_group(
                    group_id,
                    description=group["description"],
                    icon=group.get("icon", "Folder"),
                    agents=group["agents"],
                )
                return group_id
            else:
                # Create new group
                return self.create_group(
                    name=group["name"],
                    description=group["description"],
                    agents=group["agents"],
                    icon=group.get("icon", "Folder"),
                )
        except Exception as e:
            print(f"Failed to import group: {e}")
            return None

    # ========== Usage Statistics ==========

    def update_usage_stats(self, group_id: str) -> None:
        """Update group usage statistics

        Args:
            group_id: Group ID
        """
        group = self.get_group(group_id)
        if not group:
            return

        if "statistics" not in group:
            group["statistics"] = {"usage_count": 0, "last_used": None}

        group["statistics"]["usage_count"] = (
            group["statistics"].get("usage_count", 0) + 1
        )
        group["statistics"]["last_used"] = datetime.now().isoformat()

        self.save_groups()

    def get_usage_stats(self, group_id: str) -> Dict:
        """Retrieve group usage statistics

        Args:
            group_id: Group ID

        Returns:
            Dict: Statistics data
        """
        group = self.get_group(group_id)
        if not group:
            return {"usage_count": 0, "last_used": None}

        return group.get("statistics", {"usage_count": 0, "last_used": None})


# ==================== Native Provider Authentication Management ====================
class AuthManager:
    """Authentication credentials manager — handles reading and writing of auth.json

    auth.json stores native Provider credentials at:
    - Windows: %LOCALAPPDATA%/opencode/auth.json or ~/.local/share/opencode/auth.json
    - macOS/Linux: ~/.local/share/opencode/auth.json
    """

    def __init__(self):
        self._auth_path: Optional[Path] = None

    @property
    def auth_path(self) -> Path:
        """Get auth.json path (lazy initialization)"""
        if self._auth_path is None:
            self._auth_path = self._get_auth_path()
        return self._auth_path

    def _get_auth_path(self) -> Path:
        """Get auth.json path (cross-platform support)

        Windows: Uses %LOCALAPPDATA%/opencode by default, falls back to ~/.local/share/opencode
        Unix: Uses ~/.local/share/opencode
        """
        if sys.platform == "win32":
            # Windows: Prefer LOCALAPPDATA
            local_app_data = os.environ.get("LOCALAPPDATA", "")
            if local_app_data:
                base = Path(local_app_data) / "opencode"
            else:
                # Fall back to Unix-style path
                base = Path.home() / ".local" / "share" / "opencode"
        else:
            # macOS / Linux
            base = Path.home() / ".local" / "share" / "opencode"

        return base / "auth.json"

    def _ensure_parent_dir(self) -> None:
        """Ensure parent directory of auth.json exists"""
        parent = self.auth_path.parent
        if not parent.exists():
            parent.mkdir(parents=True, exist_ok=True)

    def read_auth(self) -> Dict[str, Any]:
        """Read auth.json file

        Returns:
            Authentication config dictionary; empty dict if file does not exist

        Raises:
            json.JSONDecodeError: On malformed file content (to be handled by caller)
        """
        if not self.auth_path.exists():
            return {}

        try:
            with open(self.auth_path, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if not content:
                    return {}
                return json.loads(content)
        except json.JSONDecodeError:
            # Re-raise to let caller decide how to handle
            raise
        except Exception:
            # Other read errors: return empty dict
            return {}

    def write_auth(self, auth_data: Dict[str, Any]) -> None:
        """Write to auth.json file

        Args:
            auth_data: Authentication config dictionary to write
        """
        self._ensure_parent_dir()
        with open(self.auth_path, "w", encoding="utf-8") as f:
            json.dump(auth_data, f, indent=2, ensure_ascii=False)

    def get_provider_auth(self, provider_id: str) -> Optional[Dict[str, Any]]:
        """Get authentication info for a specified Provider

        Args:
            provider_id: Provider identifier (e.g., 'anthropic', 'openai')

        Returns:
            Authentication config dict for the Provider, or None if not found
            Return format is compatible with legacy format: {'apiKey': 'xxx'} for UI display
        """
        auth_data = self.read_auth()
        provider_auth = auth_data.get(provider_id)

        if not provider_auth:
            return None

        # If in new format {"type": "api", "key": "xxx"}, convert to UI-compatible format
        if "key" in provider_auth and "type" in provider_auth:
            return {"apiKey": provider_auth["key"], "type": provider_auth["type"]}

        # Preserve original format (for special Providers or legacy data)
        return provider_auth

    def set_provider_auth(self, provider_id: str, auth_config: Dict[str, Any]) -> None:
        """Set authentication info for a specified Provider

        Args:
            provider_id: Provider identifier
            auth_config: Authentication config dict (e.g., {'apiKey': 'sk-xxx'})
        """
        auth_data = self.read_auth()

        # Convert to OpenCode official format: {"type": "api", "key": "xxx"}
        # Supported input formats: {'apiKey': 'xxx'} or {'key': 'xxx'}
        api_key = auth_config.get("apiKey") or auth_config.get("key")
        auth_type = auth_config.get("type", "api")  # Default type is 'api'

        if api_key:
            auth_data[provider_id] = {"type": auth_type, "key": api_key}
        else:
            # If no 'apiKey'/'key' field exists, preserve as-is (for special Providers like AWS)
            auth_data[provider_id] = auth_config

        self.write_auth(auth_data)

    def delete_provider_auth(self, provider_id: str) -> bool:
        """Delete authentication info for a specified Provider

        Args:
            provider_id: Provider identifier

        Returns:
            Whether deletion succeeded (returns False if Provider does not exist)
        """
        auth_data = self.read_auth()
        if provider_id in auth_data:
            del auth_data[provider_id]
            self.write_auth(auth_data)
            return True
        return False

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        """Mask API Key, showing only first and last 4 characters

        Args:
            api_key: Original API Key

        Returns:
            Masked string:
            - Length > 8: Show first 4 chars + ... + last 4 chars
            - Length <= 8: Show ****
        """
        if not api_key:
            return ""
        if len(api_key) <= 8:
            return "****"
        return f"{api_key[:4]}...{api_key[-4:]}"


# ==================== Native Provider Configuration Data Class ====================
@dataclass
class AuthField:
    """Authentication field definition"""

    key: str  # Field key name (e.g., 'apiKey', 'accessKeyId')
    label: str  # Display label (e.g., 'API Key', 'Access Key ID')
    field_type: str  # Field type: text, password, file
    required: bool  # Required or not
    placeholder: str  # Placeholder text


@dataclass
class OptionField:
    """Option field definition"""

    key: str  # Field key name (e.g., 'baseURL', 'region')
    label: str  # Display label
    field_type: str  # Field type: text, select
    options: List[str]  # Available values (used for select type)
    default: str  # Default value


@dataclass
class NativeProviderConfig:
    """Native Provider configuration definition"""

    id: str  # Provider ID (e.g., 'anthropic', 'openai')
    name: str  # Display name (e.g., 'Anthropic (Claude)')
    sdk: str  # SDK package name (e.g., '@ai-sdk/anthropic')
    auth_fields: List[AuthField]  # List of authentication fields
    option_fields: List[OptionField]  # List of option fields
    env_vars: List[str]  # Related environment variables
    test_endpoint: Optional[str]  # Test endpoint (used for connection testing)


# All supported native Provider configurations
NATIVE_PROVIDERS: List[NativeProviderConfig] = [
    NativeProviderConfig(
        id="anthropic",
        name="Anthropic (Claude)",
        sdk="@ai-sdk/anthropic",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, "sk-ant-..."),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], ""),
        ],
        env_vars=["ANTHROPIC_API_KEY"],
        test_endpoint="/v1/models",
    ),
    NativeProviderConfig(
        id="openai",
        name="OpenAI",
        sdk="@ai-sdk/openai",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, "sk-..."),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], ""),
        ],
        env_vars=["OPENAI_API_KEY"],
        test_endpoint="/v1/models",
    ),
    NativeProviderConfig(
        id="gemini",
        name="Google Gemini",
        sdk="@ai-sdk/google",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], ""),
        ],
        env_vars=["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        test_endpoint="/v1/models",
    ),
    NativeProviderConfig(
        id="amazon-bedrock",
        name="Amazon Bedrock",
        sdk="@ai-sdk/amazon-bedrock",
        auth_fields=[
            AuthField("accessKeyId", "Access Key ID", "password", False, "AKIA..."),
            AuthField("secretAccessKey", "Secret Access Key", "password", False, ""),
            AuthField("profile", "AWS Profile", "text", False, "default"),
        ],
        option_fields=[
            OptionField(
                "region",
                "Region",
                "select",
                ["us-east-1", "us-west-2", "eu-west-1", "ap-northeast-1"],
                "us-east-1",
            ),
            OptionField("endpoint", "VPC Endpoint", "text", [], ""),
        ],
        env_vars=[
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_PROFILE",
            "AWS_REGION",
        ],
        test_endpoint=None,
    ),
    NativeProviderConfig(
        id="azure",
        name="Azure OpenAI",
        sdk="@ai-sdk/azure",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
            AuthField("resourceName", "Resource Name", "text", True, ""),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], ""),
        ],
        env_vars=["AZURE_OPENAI_API_KEY", "AZURE_RESOURCE_NAME"],
        test_endpoint=None,
    ),
    NativeProviderConfig(
        id="github-copilot",
        name="GitHub Copilot",
        sdk="@ai-sdk/openai",
        auth_fields=[
            AuthField("token", "GitHub Token", "password", True, ""),
        ],
        option_fields=[],
        env_vars=[],
        test_endpoint=None,
    ),
    NativeProviderConfig(
        id="xai",
        name="xAI (Grok)",
        sdk="@ai-sdk/xai",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], ""),
        ],
        env_vars=["XAI_API_KEY"],
        test_endpoint="/v1/models",
    ),
    NativeProviderConfig(
        id="groq",
        name="Groq",
        sdk="@ai-sdk/groq",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, "gsk_..."),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], ""),
        ],
        env_vars=["GROQ_API_KEY"],
        test_endpoint="/openai/v1/models",
    ),
    NativeProviderConfig(
        id="openrouter",
        name="OpenRouter",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, "sk-or-..."),
        ],
        option_fields=[
            OptionField(
                "baseURL", "Base URL", "text", [], "https://openrouter.ai/api/v1"
            ),
        ],
        env_vars=["OPENROUTER_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="google-vertex",
        name="Google Vertex AI",
        sdk="@ai-sdk/google-vertex",
        auth_fields=[
            AuthField("credentials", "Service Account JSON", "file", False, ""),
            AuthField("projectId", "Project ID", "text", True, ""),
        ],
        option_fields=[
            OptionField(
                "location",
                "Location",
                "select",
                ["global", "us-central1", "us-east1", "europe-west1", "asia-east1"],
                "global",
            ),
        ],
        env_vars=[
            "GOOGLE_APPLICATION_CREDENTIALS",
            "GOOGLE_CLOUD_PROJECT",
            "VERTEX_LOCATION",
        ],
        test_endpoint=None,
    ),
    NativeProviderConfig(
        id="deepseek",
        name="DeepSeek",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, "sk-..."),
        ],
        option_fields=[
            OptionField("baseURL", "Base URL", "text", [], "https://api.deepseek.com"),
        ],
        env_vars=["DEEPSEEK_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="zhipuai",
        name="Zhipu AI (Zhipu GLM)",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL",
                "Base URL",
                "text",
                [],
                "https://open.bigmodel.cn/api/paas/v4",
            ),
        ],
        env_vars=["ZHIPU_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="zhipuai-coding-plan",
        name="Zhipu AI Coding Plan (Zhipu GLM Coding Plan)",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL",
                "Base URL",
                "text",
                [],
                "https://open.bigmodel.cn/api/coding/paas/v4",
            ),
        ],
        env_vars=["ZHIPU_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="zai",
        name="Z.AI",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL",
                "Base URL",
                "text",
                [],
                "https://api.z.ai/api/paas/v4",
            ),
        ],
        env_vars=["ZHIPU_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="zai-coding-plan",
        name="Z.AI Coding Plan",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL",
                "Base URL",
                "text",
                [],
                "https://api.z.ai/api/coding/paas/v4",
            ),
        ],
        env_vars=["ZHIPU_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="qwen",
        name="Qwen",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, "sk-..."),
        ],
        option_fields=[
            OptionField(
                "baseURL",
                "Base URL",
                "text",
                [],
                "https://dashscope.aliyuncs.com/compatible-mode/v1",
            ),
        ],
        env_vars=["DASHSCOPE_API_KEY", "QWEN_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="moonshot",
        name="Moonshot AI (Kimi)",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL", "Base URL", "text", [], "https://api.moonshot.cn/v1"
            ),
        ],
        env_vars=["MOONSHOT_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="yi",
        name="01.ai Yi",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL", "Base URL", "text", [], "https://api.lingyiwanwu.com/v1"
            ),
        ],
        env_vars=["YI_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="minimax",
        name="MiniMax",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL",
                "Base URL",
                "select",
                [
                    "https://api.minimax.io/v1",
                    "https://api.minimaxi.com/v1",
                ],
                "https://api.minimax.io/v1",
            ),
        ],
        env_vars=["MINIMAX_API_KEY"],
        test_endpoint="/models",
    ),
    NativeProviderConfig(
        id="opencode",
        name="OpenCode Zen",
        sdk="@ai-sdk/openai-compatible",
        auth_fields=[
            AuthField("apiKey", "API Key", "password", True, ""),
        ],
        option_fields=[
            OptionField(
                "baseURL", "Base URL", "text", [], "https://api.opencode.ai/v1"
            ),
        ],
        env_vars=[],
        test_endpoint="/models",
    ),
]


def get_native_provider(provider_id: str) -> Optional[NativeProviderConfig]:
    """Get native Provider config by ID"""
    for provider in NATIVE_PROVIDERS:
        if provider.id == provider_id:
            return provider
    return None


def _get_native_default_base_url(provider_id: str) -> str:
    """Get the default baseURL for the native Provider (if any)"""
    native_provider = get_native_provider(provider_id)
    if not native_provider:
        return ""
    for field in native_provider.option_fields:
        if field.key == "baseURL" and field.default:
            return str(field.default).strip()
    return ""


def _ensure_provider_for_model_operations(config: Dict, provider_name: str) -> Dict:
    """Ensure Provider structure meets model management read/write requirements"""
    if "provider" not in config or not isinstance(config.get("provider"), dict):
        config["provider"] = {}

    provider = config["provider"].get(provider_name)
    if not isinstance(provider, dict):
        provider = {}

    native_provider = get_native_provider(provider_name)

    npm_value = str(provider.get("npm", "")).strip()
    if not npm_value and native_provider:
        provider["npm"] = native_provider.sdk

    options = provider.get("options")
    if not isinstance(options, dict):
        options = {}
    provider["options"] = options

    if "baseURL" not in options or not str(options.get("baseURL", "")).strip():
        default_base_url = _get_native_default_base_url(provider_name)
        if default_base_url:
            options["baseURL"] = default_base_url

    models = provider.get("models")
    if not isinstance(models, dict):
        provider["models"] = {}

    config["provider"][provider_name] = provider
    return provider


# ==================== Environment Variable Detector ====================
class EnvVarDetector:
    """Environment variable detector - detects Provider-related environment variables set in the system"""

    # Mapping between Providers and environment variables
    PROVIDER_ENV_VARS: Dict[str, List[str]] = {
        "anthropic": ["ANTHROPIC_API_KEY"],
        "openai": ["OPENAI_API_KEY"],
        "gemini": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "amazon-bedrock": [
            "AWS_ACCESS_KEY_ID",
            "AWS_SECRET_ACCESS_KEY",
            "AWS_PROFILE",
            "AWS_REGION",
        ],
        "azure": ["AZURE_OPENAI_API_KEY", "AZURE_RESOURCE_NAME"],
        "xai": ["XAI_API_KEY"],
        "groq": ["GROQ_API_KEY"],
        "openrouter": ["OPENROUTER_API_KEY"],
        "google-vertex": [
            "GOOGLE_APPLICATION_CREDENTIALS",
            "GOOGLE_CLOUD_PROJECT",
            "VERTEX_LOCATION",
        ],
        "deepseek": ["DEEPSEEK_API_KEY"],
        "zhipuai": ["ZHIPU_API_KEY"],
        "zhipuai-coding-plan": ["ZHIPU_API_KEY"],
        "zai": ["ZHIPU_API_KEY"],
        "zai-coding-plan": ["ZHIPU_API_KEY"],
        "qwen": ["DASHSCOPE_API_KEY", "QWEN_API_KEY"],
        "moonshot": ["MOONSHOT_API_KEY"],
        "yi": ["YI_API_KEY"],
        "minimax": ["MINIMAX_API_KEY"],
    }

    # Mapping between environment variables and authentication fields
    ENV_TO_AUTH_FIELD: Dict[str, str] = {
        "ANTHROPIC_API_KEY": "apiKey",
        "OPENAI_API_KEY": "apiKey",
        "GEMINI_API_KEY": "apiKey",
        "GOOGLE_API_KEY": "apiKey",
        "AWS_ACCESS_KEY_ID": "accessKeyId",
        "AWS_SECRET_ACCESS_KEY": "secretAccessKey",
        "AWS_PROFILE": "profile",
        "AZURE_OPENAI_API_KEY": "apiKey",
        "AZURE_RESOURCE_NAME": "resourceName",
        "XAI_API_KEY": "apiKey",
        "GROQ_API_KEY": "apiKey",
        "OPENROUTER_API_KEY": "apiKey",
        "GOOGLE_APPLICATION_CREDENTIALS": "credentials",
        "GOOGLE_CLOUD_PROJECT": "projectId",
        "DEEPSEEK_API_KEY": "apiKey",
    }

    def detect_env_vars(self, provider_id: str) -> Dict[str, str]:
        """Detect environment variables for the specified Provider

        Args:
            provider_id: Provider identifier

        Returns:
            Dictionary of detected environment variables {variable_name: value}
        """
        env_vars = self.PROVIDER_ENV_VARS.get(provider_id, [])
        detected = {}
        for var in env_vars:
            value = os.environ.get(var)
            if value:
                detected[var] = value
        return detected

    def detect_all_env_vars(self) -> Dict[str, Dict[str, str]]:
        """Detect environment variables for all Providers

        Returns:
            {provider_id: {variable_name: value}}
        """
        result = {}
        for provider_id in self.PROVIDER_ENV_VARS:
            detected = self.detect_env_vars(provider_id)
            if detected:
                result[provider_id] = detected
        return result


def normalize_model_id(value: Any) -> str:
    """Normalize model ID to support Gemini/Google-style models/* resource names"""
    if value is None:
        return ""

    text = str(value).strip()
    if not text:
        return ""

    # Standardize path separators to handle cases like model\gemini-2.5-pro
    normalized = text.replace("\\", "/").lstrip("/")
    lower = normalized.lower()

    # Common resource name prefixes: models/<id> or model/<id>
    if lower.startswith("models/") and len(normalized) > len("models/"):
        return normalized.split("/", 1)[1]
    if lower.startswith("model/") and len(normalized) > len("model/"):
        return normalized.split("/", 1)[1]

    # Full resource path: .../models/<id>
    marker = "/models/"
    idx = lower.rfind(marker)
    if idx != -1:
        tail = normalized[idx + len(marker) :]
        if tail and "/" not in tail:
            return tail

    return normalized

    @staticmethod
    def format_env_reference(var_name: str) -> str:
        """Format environment variable reference.

        Args:
            var_name: Environment variable name

        Returns:
            Formatted reference string {env:VARIABLE_NAME}
        """
        return f"{{env:{var_name}}}"

    def get_auth_field_for_env(self, env_var: str) -> Optional[str]:
        """Get the corresponding authentication field name for an environment variable.

        Args:
            env_var: Environment variable name

        Returns:
            Corresponding authentication field name, or None if not found.
        """
        return self.ENV_TO_AUTH_FIELD.get(env_var)


STATUS_LABELS = {
    "operational": "monitor.status_operational",
    "degraded": "monitor.status_degraded",
    "failed": "monitor.status_failed",
    "error": "monitor.status_error",
    "no_config": "monitor.status_no_config",
}

# Status colors — consistent with UIConfig color scheme
STATUS_COLORS = {
    "operational": "#4CAF50",  # UIConfig.COLOR_SUCCESS
    "degraded": "#FF9800",  # UIConfig.COLOR_WARNING
    "failed": "#F44336",  # UIConfig.COLOR_ERROR
    "error": "#F44336",  # UIConfig.COLOR_ERROR
    "no_config": "#9E9E9E",  # UIConfig.COLOR_TEXT_SECONDARY
}

STATUS_BG_COLORS = {
    "operational": "#1B3D1B",
    "degraded": "#3D3018",
    "failed": "#3D1B1B",
    "error": "#3D1B1B",
    "no_config": "#0d1117",
}


def _format_latency(value: Optional[int]) -> str:
    return f"{value} ms" if isinstance(value, int) else "—"


def _calc_availability(history: Deque[MonitorResult]) -> Optional[float]:
    if not history:
        return None
    total = len(history)
    ok = sum(1 for item in history if item.status in ("operational", "degraded"))
    if total == 0:
        return None
    return ok * 100.0 / total


def _measure_ping(origin: str, timeout_sec: float = 3.0) -> Optional[int]:
    if not origin:
        return None
    parsed = urlparse(origin)
    host = parsed.hostname
    if not host:
        return None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    start = time.time()
    try:
        sock = socket.create_connection((host, port), timeout=timeout_sec)
        sock.close()
    except Exception:
        return None
    return int((time.time() - start) * 1000)


def _safe_json_load(data: bytes) -> Optional[Dict[str, Any]]:
    try:
        return json.loads(data.decode("utf-8"))
    except Exception:
        return None


from PyQt5.QtCore import (
    Qt,
    QUrl,
    pyqtSignal,
    QTimer,
    QObject,
    QRegularExpression,
    Qt as QtCore,
    QMetaObject,
    Q_ARG,
    pyqtSlot,
    QSize,
    QRect,
)
from PyQt5.QtGui import (
    QIcon,
    QDesktopServices,
    QFont,
    QPixmap,
    QColor,
    QPainter,
    QPen,
    QTextCharFormat,
    QSyntaxHighlighter,
    QTextCursor,
    QFontMetrics,
)
from PyQt5.QtWidgets import (
    QApplication,
    QWidget,
    QFrame,
    QVBoxLayout,
    QHBoxLayout,
    QGridLayout,
    QFormLayout,
    QLabel,
    QStackedWidget,
    QSplitter,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QHeaderView,
    QAbstractItemView,
    QMessageBox,
    QFileDialog,
    QDialog,
    QDialogButtonBox,
    QTextEdit,
    QListWidgetItem,
    QGroupBox,
    QComboBox as QNativeComboBox,
)

from qfluentwidgets import (
    FluentWindow,
    NavigationItemPosition,
    MessageBox as FluentMessageBox,
    MessageBoxBase,
    InfoBar,
    InfoBarPosition,
    InfoBarIcon,
    StateToolTip,
    PushButton,
    PrimaryPushButton,
    TransparentPushButton,
    TransparentToolButton,
    HyperlinkButton,
    HyperlinkLabel,
    ToolButton,
    LineEdit,
    SearchLineEdit,
    TextEdit,
    PlainTextEdit,
    ComboBox,
    CheckBox,
    RadioButton,
    Slider,
    SpinBox,
    SubtitleLabel,
    BodyLabel,
    CaptionLabel,
    StrongBodyLabel,
    TitleLabel,
    SimpleCardWidget,
    ElevatedCardWidget,
    HeaderCardWidget,
    GroupHeaderCardWidget,
    CardWidget,
    TableWidget,
    TreeWidget,
    ListWidget,
    FlowLayout,
    ExpandLayout,
    Pivot,
    SegmentedWidget,
    FluentIcon as FIF,
    setTheme,
    Theme,
    isDarkTheme,
    qconfig,
    setThemeColor,
    setFont,
    SystemThemeListener,
)


def _sanitize_qt_text(text: Any) -> Any:
    """Replace/remove characters that may trigger macOS Qt emoji rendering crashes."""
    if not isinstance(text, str):
        return text

    replacements = {
        "✅": "[OK] ",
        "❌": "[X] ",
        "⚠️": "[!] ",
        "⚠": "[!] ",
        "💡": "[TIP] ",
        "🌐": "[G] ",
        "📁": "[DIR] ",
        "📄": "[FILE] ",
        "🔧": "[DEV] ",
        "🎨": "[UI] ",
        "🚀": "[FAST] ",
        "⚡": "[FAST] ",
        "⚙️": "[CFG] ",
        "⚙": "[CFG] ",
        "💎": "[FULL] ",
        "🔄": "[SYNC] ",
        "🛒": "[SHOP] ",
        "🗑️": "[DEL] ",
        "🗑": "[DEL] ",
        "❓": "[?] ",
        "🔓": "[UNLOCK] ",
        "➕": "[ADD] ",
        "✓": "[OK]",
        "✗": "[X]",
    }

    text = "".join(replacements.get(ch, ch) for ch in text)

    # Final fallback: remove emoji/pictograph Unicode ranges and VS16 to avoid entering CopyEmojiImage path
    out = []
    for ch in text:
        code = ord(ch)
        if (
            code == 0xFE0F
            or 0x1F300 <= code <= 0x1FAFF
            or 0x2600 <= code <= 0x27BF
        ):
            continue
        out.append(ch)
    return "".join(out)


def _patch_qt_label_text_safety() -> None:
    """Global patch: add safe filtering for QLabel text rendering to prevent macOS crashes."""
    original_init = QLabel.__init__
    original_set_text = QLabel.setText

    def safe_init(self, *args, **kwargs):
        if args and isinstance(args[0], str):
            args = (_sanitize_qt_text(args[0]),) + args[1:]
        if isinstance(kwargs.get("text"), str):
            kwargs["text"] = _sanitize_qt_text(kwargs["text"])
        return original_init(self, *args, **kwargs)

    def safe_set_text(self, text):
        return original_set_text(self, _sanitize_qt_text(text))

    QLabel.__init__ = safe_init
    QLabel.setText = safe_set_text


_patch_qt_label_text_safety()


# ==================== Language Manager ====================
class LanguageManager(QObject):
    """Multi-language manager"""

    language_changed = pyqtSignal(str)  # Language change signal

    _instance = None
    _current_language = "zh_CN"
    _translations = {}

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            QObject.__init__(cls._instance)
        return cls._instance

    def __init__(self):
        if not self._translations:
            self._load_translations()

    def _load_translations(self):
        """Load all language files"""
        locales_dir = Path(__file__).parent / "locales"
        if not locales_dir.exists():
            return

        for lang_file in locales_dir.glob("*.json"):
            lang_code = lang_file.stem
            try:
                with open(lang_file, "r", encoding="utf-8") as f:
                    self._translations[lang_code] = json.load(f)
            except Exception as e:
                print(f"Failed to load language file {lang_file}: {e}")

    def set_language(self, lang_code: str):
        """Set current language"""
        if lang_code in self._translations:
            self._current_language = lang_code
            # Save to config file
            self._save_language_preference(lang_code)
            # Emit language change signal
            self.language_changed.emit(lang_code)

    def get_current_language(self) -> str:
        """Get current language"""
        return self._current_language

    def get_available_languages(self) -> List[str]:
        """Get available language list"""
        return list(self._translations.keys())

    def tr(self, key: str, **kwargs) -> str:
        """Translate text

        Args:
            key: Translation key, supports dot-separated paths like "skill.title"
            **kwargs: Format arguments

        Returns:
            Translated text
        """
        keys = key.split(".")
        value = self._translations.get(self._current_language, {})

        for k in keys:
            if isinstance(value, dict):
                value = value.get(k)
            else:
                return key

        if value is None:
            return key

        # Format arguments
        if kwargs and isinstance(value, str):
            try:
                return value.format(**kwargs)
            except KeyError:
                return value

        return str(value)

    def _save_language_preference(self, lang_code: str):
        """Save language preference to config file"""
        config_file = _resolve_config_base_dir() / "ui_config.json"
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
        config_file = _resolve_config_base_dir() / "ui_config.json"
        if config_file.exists():
            try:
                with open(config_file, "r", encoding="utf-8") as f:
                    config = json.load(f)
                    saved_lang = config.get("language")
                    if saved_lang:
                        return saved_lang
            except Exception:
                pass

        # Auto-detect system language
        return self._detect_system_language()

    def _detect_system_language(self) -> str:
        """Auto-detect system language

        Returns:
            Language code, e.g., "zh_CN" or "en_US"
        """
        try:
            # Method 1: Use PyQt5's QLocale
            from PyQt5.QtCore import QLocale

            system_locale = QLocale.system()
            locale_name = system_locale.name()  # E.g., "zh_CN", "en_US", "ja_JP"

            # Check if language is Chinese
            if locale_name.startswith("zh"):
                return "zh_CN"
            else:
                return "en_US"
        except Exception:
            pass

        try:
            # Method 2: Use Python's locale module
            import locale

            system_locale = locale.getdefaultlocale()[0]  # E.g., "zh_CN", "en_US"
            if system_locale and system_locale.startswith("zh"):
                return "zh_CN"
            else:
                return "en_US"
        except Exception:
            pass

        # Default to Chinese
        return "zh_CN"


# Global language manager instance
_lang_manager = LanguageManager()


def tr(key: str, **kwargs) -> str:
    """Global translation function"""
    return _lang_manager.tr(key, **kwargs)


# ==================== UI Style Configuration ====================
class UIConfig:
    """Global UI configuration"""

    # Font configuration — inspired by Any-code project, prioritize native system fonts
    # Sans-serif font stack: prefer system fonts, Chinese fonts as fallback
    FONT_FAMILY_SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Roboto', 'Oxygen', 'Ubuntu', 'Cantarell', 'Fira Sans', 'Droid Sans', 'Helvetica Neue', 'Microsoft YaHei UI', 'Microsoft YaHei UI', 'PingFang SC', 'Hiragino Sans GB', 'SimSun', 'SimSun', 'Arial Unicode MS', sans-serif"

    # Monospace font stack: for code and monospaced text
    FONT_FAMILY_MONO = "'JetBrains Mono', 'Fira Code', 'SF Mono', 'Menlo', 'Monaco', 'Consolas', 'Liberation Mono', 'Courier New', 'Microsoft YaHei Mono', 'Microsoft YaHei Mono', monospace"

    # Font size configuration
    FONT_SIZE_TITLE = 16
    FONT_SIZE_BODY = 14
    FONT_SIZE_SMALL = 12
    FONT_SIZE_NUMBER = 20

    # Status colors (theme-independent)
    COLOR_PRIMARY = "#2196F3"  # Highlight / Primary color
    COLOR_SUCCESS = "#4CAF50"  # Success
    COLOR_WARNING = "#FF9800"  # Warning
    COLOR_ERROR = "#F44336"  # Error

    # Dark theme colors (GitHub Dark style — near-black)
    DARK_BG = "#0d1117"  # Main background
    DARK_CARD = "#161b22"  # Card background
    DARK_BORDER = "#30363d"  # Border

    # Layout
    WINDOW_WIDTH = 1200
    WINDOW_HEIGHT = 870

    @staticmethod
    def get_stylesheet() -> str:
        """Get global QSS stylesheet — optimized font rendering, fixed English display and occlusion issues"""
        # Font stack definitions
        font_sans = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Roboto', 'Oxygen', 'Ubuntu', 'Cantarell', 'Fira Sans', 'Droid Sans', 'Helvetica Neue', 'Microsoft YaHei UI', 'Microsoft YaHei UI', 'PingFang SC', 'Hiragino Sans GB', 'SimSun', 'SimSun', 'Arial Unicode MS', sans-serif"
        font_mono = "'JetBrains Mono', 'Fira Code', 'SF Mono', 'Menlo', 'Monaco', 'Consolas', 'Liberation Mono', 'Courier New', 'Microsoft YaHei Mono', 'Microsoft YaHei Mono', monospace"

        return f"""
            /* ==================== Global Fonts ==================== */
            * {{
                font-family: {font_sans};
            }}
            QWidget {{
                font-family: {font_sans};
                font-size: {UIConfig.FONT_SIZE_BODY}px;
            }}

            /* ==================== Font Size Hierarchy ==================== */
            TitleLabel {{
                font-size: 18px;
                font-weight: bold;
                font-family: {font_sans};
            }}
            SubtitleLabel {{
                font-size: {UIConfig.FONT_SIZE_TITLE}px;
                font-weight: bold;
                font-family: {font_sans};
            }}
            BodyLabel {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
            }}
            CaptionLabel {{
                font-size: {UIConfig.FONT_SIZE_SMALL}px;
                font-family: {font_sans};
            }}
            StrongBodyLabel {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-weight: bold;
                font-family: {font_sans};
            }}

            /* ==================== Button Fonts ==================== */
            QPushButton, PushButton, PrimaryPushButton, TransparentPushButton, ToolButton {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
                padding: 6px 16px;
                min-height: 32px;
            }}

            /* ==================== Input Field Fonts ==================== */
            QLineEdit, LineEdit {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
                padding: 6px 12px;
                min-height: 32px;
            }}
            
            QTextEdit, TextEdit, QPlainTextEdit, PlainTextEdit {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_mono};
                line-height: 1.6;
            }}

            /* ==================== Combo Box Fonts ==================== */
            QComboBox, ComboBox {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
                padding: 6px 12px;
                min-height: 32px;
            }}
            
            QComboBox::drop-down {{
                width: 30px;
            }}
            
            QComboBox QAbstractItemView {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
                padding: 4px;
            }}

            /* ==================== Table Fonts ==================== */
            QTableWidget, TableWidget {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
            }}
            QHeaderView::section {{
                font-weight: 600;
                font-size: 13px;
                font-family: {font_sans};
                padding: 8px 12px;
                min-height: 36px;
            }}
            
            /* ==================== Fix white corner cell in tables ==================== */
            QTableWidget QTableCornerButton::section {{
                background-color: transparent;
                border: none;
            }}

            /* ==================== List Fonts ==================== */
            QListWidget, ListWidget {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
            }}
            
            QListWidget::item {{
                padding: 8px 12px;
                min-height: 36px;
            }}

            /* ==================== Menu Fonts ==================== */
            QMenu {{
                font-size: {UIConfig.FONT_SIZE_BODY}px;
                font-family: {font_sans};
                padding: 4px;
            }}
            
            QMenu::item {{
                padding: 8px 24px 8px 12px;
                min-height: 32px;
            }}

            /* ==================== Scrollbar Styles ==================== */
            QScrollBar:vertical {{
                width: 8px;
            }}
            QScrollBar:horizontal {{
                height: 8px;
            }}

            /* ==================== Tooltip Fonts ==================== */
            QToolTip {{
                font-size: {UIConfig.FONT_SIZE_SMALL}px;
                font-family: {font_sans};
                padding: 6px 10px;
            }}
            
            /* ==================== Code / Monospaced Text ==================== */
            code, pre, .monospace {{
                font-family: {font_mono};
                font-size: {UIConfig.FONT_SIZE_SMALL}px;
            }}
        """


APP_VERSION = "1.8.1"
GITHUB_REPO = "Foscoe63/OpenCodeConfig"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"
GITHUB_RELEASES_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
AUTHOR_NAME = "IcySaint"
AUTHOR_GITHUB = "https://github.com/icysaintdx"

# Monitoring page configuration
MONITOR_POLL_INTERVAL_MS = 60000
MONITOR_HISTORY_LIMIT = 60
DEGRADED_THRESHOLD_MS = 6000

# ==================== Version Check Configuration ====================
STARTUP_VERSION_CHECK_ENABLED = True  # Whether to check version on startup
IMMEDIATE_VERSION_CHECK_MS = 5000  # Delay before first check after launch (5 seconds)
UPDATE_INTERVAL_MS = 60 * 60 * 1000  # Interval for periodic checks (1 hour)


def get_resource_path(relative_path: str) -> Path:
    """Get resource file path — compatible with PyInstaller bundled environment"""
    base_path_value = getattr(sys, "_MEIPASS", None)
    base_path = Path(base_path_value) if base_path_value else Path(__file__).parent
    return base_path / relative_path


# ==================== Parameter Description Hints (for Tooltips) ====================
# According to the OpenCode official documentation, all hints include: keyword + plain-language explanation + usage scenario + example
TOOLTIPS = {
    # ==================== Provider-related ====================
    "provider_name": """Provider Name (provider_name) ⓘ

[Purpose]Unique identifier for the Provider, used to reference it in configuration

[Format Requirements]
• Use lowercase letters and hyphens only
• No spaces or special characters allowed

[Common Examples]
• anthropic — Anthropic official
• openai — OpenAI official
• my-proxy — custom proxy

[Usage Scenario]
Required when configuring models using the provider/model-id format""",
    "provider_display": """Display Name (display name) ⓘ

[Purpose]User-friendly name shown in the UI for easy identification

[Format Requirements]
• Supports Chinese characters and spaces
• Recommended to be concise and clear

[Common Examples]
• Anthropic (Claude)
• OpenAI Official
• My Proxy""",
    "provider_sdk": """SDK Package Name (npm package) ⓘ

[Purpose]Specifies which AI SDK to use for API calls

[Selection Guide]
• Claude series → @ai-sdk/anthropic
• GPT/OpenAI series → @ai-sdk/openai
• Gemini series → @ai-sdk/google
• Azure OpenAI → @ai-sdk/azure
• Other OpenAI-compatible APIs → @ai-sdk/openai-compatible

[Important Note]
The SDK must match the model provider; otherwise, API calls will fail!""",
    "provider_url": """API Endpoint (baseURL) ⓘ

[Purpose]Access URL for the API service

[Usage Scenarios]
• Using official API → leave empty (uses default automatically)
• Using a proxy → enter proxy URL
• Using private deployment → enter private service URL

[Format Examples]
• https://api.openai.com/v1
• https://my-proxy.com/api
• Empty = use SDK default""",
    "provider_apikey": """API Key (apiKey) ⓘ

[Purpose]Key used for authentication

[How to Obtain]
• Anthropic: console.anthropic.com
• OpenAI: platform.openai.com
• Google: aistudio.google.com

[Security Tips]
• Supports environment variable references: {env:ANTHROPIC_API_KEY}
• Never commit keys to code repositories
• Rotate keys regularly""",
    "provider_timeout": """Request Timeout (timeout) ⓘ

[Purpose]Maximum wait time for an API request

[Unit]milliseconds (ms)

[Recommended Settings]
• Default: 300000 (5 minutes)
• Fast-response scenarios: 60000 (1 minute)
• Long-text generation: 600000 (10 minutes)

[Special Values]
• false = disable timeout (not recommended)""",
    # ==================== Model-related ====================
    "model_id": """Model ID (model identifier) ⓘ

[Purpose]Unique identifier for the model; must exactly match the model ID provided by the API provider

[Format Requirements]
• Must be a valid model name supported by the API
• Case-sensitive

[Common Examples]
• Claude: claude-sonnet-4-5-20250929
• GPT: gpt-5, gpt-4o
• Gemini: gemini-3-pro

[Important Note]
An incorrect model ID will cause API call failures!""",
    "model_name": """Display Name (display name) ⓘ

[Purpose]User-friendly name shown in the UI

[Recommendation]
• Use easily recognizable names
• May include version information

[Examples]
• Claude Sonnet 4.5
• GPT-5 Premium
• Gemini 3 Pro""",
    "model_attachment": """Attachment Support (attachment support) ⓘ

[Purpose]Whether file uploads (images, documents, etc.) are supported

[Support Status]
[OK] Multimodal models typically support this (Claude, GPT-4o, Gemini)
[X] Text-only models do not (o1 series)

[Usage Scenarios]
• Image analysis
• Document interpretation
• Code screenshot understanding""",
    "model_context": """Context Window (context window) ⓘ

[Purpose]Maximum input length (in tokens) the model can process

[Unit]tokens (~0.75 English words or ~0.5 Chinese characters)

[Common Sizes]
• 128K = 128,000 tokens ≈ 100,000 Chinese characters
• 200K = 200,000 tokens ≈ 150,000 Chinese characters
• 1M = 1,048,576 tokens ≈ 800,000 Chinese characters
• 2M = 2,097,152 tokens ≈ 1,600,000 Chinese characters

[Impact]
Larger context windows allow more conversation history and files to be processed""",
    "model_output": """Max Output (max output) ⓘ

[Purpose]Maximum length (in tokens) of a single model response

[Common Sizes]
• 8K = 8,192 tokens ≈ 6,000 Chinese characters
• 16K = 16,384 tokens ≈ 12,000 Chinese characters
• 32K = 32,768 tokens ≈ 24,000 Chinese characters
• 64K = 65,536 tokens ≈ 48,000 Chinese characters

[Impact]
Higher output limits allow longer single-turn responses""",
    "model_options": """Model Default Configuration (Options) ⓘ

[Purpose]Parameters automatically applied on every model call

[Key Distinction]
• Options = default configuration, always used
• Variants = switchable presets, used on demand

[Claude Thinking Mode]
thinking.type = "enabled"
thinking.budgetTokens = 16000

[OpenAI Reasoning Mode]
reasoningEffort = "high"
textVerbosity = "low"

[Gemini Thinking Mode]
thinkingConfig.thinkingBudget = 8000

[Tip]Selecting a preset model automatically populates recommended configurations""",
    "model_variants": """Model Variants (Variants) ⓘ

[Purpose]Preset configuration combinations switchable via keyboard shortcuts

[Usage Scenarios]
• Different configurations for the same model
• Quick switching of reasoning intensity
• Toggle thinking mode on/off

[Switching Method]
Use the variant_cycle shortcut to cycle through variants

[Configuration Example]
high: {reasoningEffort: high}
low: {reasoningEffort: low}

[Difference from Options]
Options are defaults; Variants are optional presets""",
    "model_preset_category": """Preset Model Categories ⓘ

[Purpose]Quickly select common model families

[Available Categories]
• Claude Series — Anthropic’s Claude models
• OpenAI/Codex Series — GPT and reasoning models
• Gemini Series — Google’s Gemini models
• Other Models — DeepSeek, Qwen, etc.

[How to Use]
Select a category, then choose a specific model on the right""",
    "model_preset_model": """Preset Model Selection ⓘ

[Purpose]Quickly select a model from a preset list

[Auto-Fill]
After selecting a preset model, the following are auto-filled:
• Model ID
• Display Name
• Context/Output Limits
• Options (default configuration)
• Variants (preset configurations)

[Note]
Any parameter can still be manually adjusted after selection""",
    # ==================== Options Quick Add ====================
    "option_reasoningEffort": """Reasoning Effort (reasoningEffort) — OpenAI Models ⓘ

[Purpose]Controls the depth and duration of model reasoning

[Available Values]
• xhigh — Ultra-high effort, deepest reasoning (GPT-5 exclusive)
• high — High effort, more accurate but slower
• medium — Medium effort, balanced speed and quality
• low — Low effort, faster but potentially less accurate

[Applicable Models]
GPT-5, o1, o3 series

[Usage Tips]
• Complex problems → high/xhigh
• Simple problems → low/medium""",
    "option_textVerbosity": """Text Verbosity (textVerbosity) — OpenAI Models ⓘ

[Purpose]Controls the level of detail in responses

[Available Values]
• low — Concise output, only key information
• high — Detailed output, with more explanations

[Applicable Models]
GPT-5 series

[Usage Tips]
• Code generation → low (reduce filler)
• Learning explanations → high (detailed explanations)""",
    "option_reasoningSummary": """Reasoning Summary (reasoningSummary) — OpenAI Models ⓘ

[Purpose]Whether to generate a summary of the reasoning process

[Available Values]
• auto — Automatically decide whether to generate a summary
• none — Do not generate a summary

[Applicable Models]
GPT-5, o1, o3 series

[Usage Scenarios]
• Need to understand reasoning → auto
• Only need final result → none""",
    "option_thinking_type": """Thinking Mode Type (thinking.type) — Claude Models ⓘ

[Purpose]Whether to enable Claude’s extended thinking feature

[Available Values]
• enabled — Enable thinking mode
• disabled — Disable thinking mode

[What Is Thinking Mode?]
Enables Claude to perform deep reasoning before responding,
similar to human "Let me think..."

[Applicable Models]
Claude Opus 4.5, Claude Sonnet 4.5

[Usage Tips]
• Complex reasoning/programming → enabled
• Simple conversation → disabled""",
    "option_thinking_budget": """Thinking Budget (budgetTokens/thinkingBudget) ⓘ

[Purpose]Controls the number of tokens used for model reasoning

[Unit]tokens

[Recommended Values]
• Claude: 8000–32000
• Gemini: 4000–16000

[Impact]
• Higher budget → deeper reasoning → more accurate responses
• Higher budget → more tokens consumed → higher cost

[Usage Recommendations]
• Simple queries: 4000–8000
• Complex queries: 16000–32000
• Extremely difficult queries: 32000–64000""",
    # ==================== OpenCode Agent Related ====================
    "agent_name": """Agent Name (agent name) ⓘ

[Purpose]Unique identifier for the Agent

[Format Requirements]
• Lowercase letters, digits, hyphens only
• No spaces allowed

[Built-in Agents]
• build — default main Agent
• plan — planning and analysis Agent

[Custom Examples]
• code-reviewer
• docs-writer
• security-auditor""",
    "agent_model": """Bound Model (model) ⓘ

[Purpose]Specifies the model used by the Agent

[Format]
provider/model-id

[Examples]
• anthropic/claude-sonnet-4-5-20250929
• openai/gpt-5
• google/gemini-3-pro

[Leave Empty]
Use the system default model""",
    "agent_description": """Agent Description (description) ⓘ

[Purpose]Describes the Agent’s functionality and purpose

[Requirements]
• Required field
• Concise and clear description of the Agent’s expertise

[Examples]
• Code review specialist, focused on code quality and security analysis
• Technical documentation writer, skilled in README and API documentation
• Fast codebase exploration for searching and pattern discovery""",
    "opencode_agent_mode": """Agent Mode (mode) ⓘ

[Purpose]Defines how the Agent is invoked

[Options]
• primary — main Agent, switchable via Tab key
• subagent — sub-Agent, invoked via @ mention
• all — supports both modes

[Usage Scenarios]
• primary: frequently used primary Agent
• subagent: auxiliary Agent for specialized tasks
• all: flexible, general-purpose Agent""",
    "opencode_agent_temperature": """Generation Temperature (temperature) ⓘ

[Purpose]Controls randomness and creativity of responses

[Range]0.0 – 2.0

[Recommended Settings]
• 0.0–0.2: deterministic, suitable for code/analysis
• 0.3–0.5: balanced creativity and accuracy
• 0.6–1.0: highly creative, suitable for creative tasks
• 1.0–2.0: highly random, may be unstable

[Usage Recommendations]
• Code generation → 0.1–0.3
• Documentation writing → 0.3–0.5
• Creative writing → 0.7–1.0""",
    "opencode_agent_maxSteps": """Maximum Steps (maxSteps) ⓘ

[Purpose]Limits the number of tool calls an Agent can perform

[How It Works]
Each tool invocation counts as one step;
once the limit is reached, the Agent is forced to return a text response

[Recommended Settings]
• Leave empty = no limit
• 10–20: simple tasks
• 50–100: complex tasks

[Usage Scenario]
Prevent the Agent from entering infinite loops""",
    "opencode_agent_prompt": """System Prompt (prompt) ⓘ

[Purpose]Defines the Agent’s behavior and expertise

[Supported Formats]
• Direct prompt text
• File reference: {file:./prompts/agent.txt}

[Writing Tips]
• Clearly define the Agent’s role and expertise
• Explain its working approach and limitations
• Specify output format requirements""",
    "opencode_agent_tools": """Tool Configuration (tools) ⓘ

[Purpose]Configures tools available to the Agent

[Format]JSON object

[Configuration Options]
• true — enable tool
• false — disable tool

[Wildcard Support]
• mcp_* — matches all MCP tools

[Example]
{"write": true, "edit": true, "bash": false}""",
    "opencode_agent_permission": """Permission Configuration (permission) ⓘ

[Purpose]Configures operation permissions for the Agent

[Format]JSON object

[Permission Levels]
• allow — permitted without confirmation
• ask — prompt user for confirmation each time
• deny — prohibited

[Example]
{"edit": "ask", "bash": "deny"}""",
    "opencode_agent_hidden": """Hidden (hidden) ⓘ

[Purpose]Whether to hide this Agent in @ auto-completion

[Applies Only to subagents]

[Usage Scenarios]
• Auxiliary Agents used internally
• Agents not intended for direct user invocation

[Note]
Hidden Agents can still be invoked by other Agents""",
    "opencode_agent_disable": """Disabled (disable) ⓘ

[Purpose]Completely disables this Agent

[Usage Scenarios]
• Temporarily deactivate an Agent
• Retain configuration without loading

[Difference from hidden]
• hidden: visible but invocable
• disable: not loaded at all""",
    # ==================== Oh My OpenCode Agent Related ====================
    "ohmyopencode_agent_name": """Agent Name ⓘ

[Purpose]Unique identifier for the Agent in Oh My OpenCode

[Predefined Agents]
• oracle — architecture design, code review expert
• librarian — document lookup, implementation examples expert
• explore — codebase exploration expert
• frontend-ui-ux-engineer — UI/UX expert
• document-writer — technical documentation expert""",
    "ohmyopencode_agent_model": """Bound Model ⓘ

[Purpose]Specifies the model used by the Agent

[Format]provider/model-id

[Examples]
• anthropic/claude-sonnet-4-5-20250929
• openai/gpt-5

[Note]
Must be a model configured under an existing Provider""",
    "ohmyopencode_agent_description": """Agent Description ⓘ

[Purpose]Describes the Agent’s functionality and applicable scenarios

[Recommendations]
• Specify the Agent’s areas of expertise
• Describe the types of tasks it handles well""",
    "ohmyopencode_preset_agent": """Preset Agent ⓘ

[Purpose]Quickly select a preconfigured Agent template

[Available Presets]
• oracle — complex decision-making and deep analysis
• librarian — external resource and document lookup
• explore — code search and pattern discovery
• code-reviewer — code review tasks
• debugger — debugging and troubleshooting""",
    # ==================== Category Related ====================
    "category_name": """Category Name ⓘ

[Purpose]Unique identifier for task categorization

[Predefined Categories]
• visual — frontend, UI/UX related
• business-logic — backend logic, architecture
• documentation — documentation writing
• code-analysis — code review, refactoring""",
    "category_model": """Bound Model ⓘ

[Purpose]Default model used for this category

[Format]provider/model-id

[Usage Scenario]
Use different models for different task types""",
    "category_temperature": """Temperature ⓘ

[Purpose]Controls response randomness for tasks in this category

[Recommended Settings]
• visual (frontend): 0.7 — requires creativity
• business-logic (backend): 0.1 — requires accuracy
• documentation: 0.3 — balanced
• code-analysis: 0.2 — requires accuracy""",
    "category_description": """Category Description ⓘ

[Purpose]Explains the purpose and applicable scenarios of this category

[Examples]
• Frontend, UI/UX, and design-related tasks
• Backend logic, architecture design, strategic reasoning
• Documentation writing and technical writing tasks""",
    # ==================== Permission Related ====================
    "permission_tool": """Tool Name (tool name) ⓘ

[Purpose]Specify the tool for which to configure permissions

[Built-in Tools]
• Bash — Execute command-line commands
• Read — Read files
• Write — Write files
• Edit — Edit files
• Glob — File search
• Grep — Content search
• WebFetch — Web scraping
• WebSearch — Web search
• Task — Task management

[MCP Tool Format]
mcp_servername_toolname""",
    "permission_level": """Permission Level (permission level) ⓘ

[Purpose]Control tool usage permissions

[Allowed Values]
• allow — Use directly without confirmation
• ask — Prompt user before each use
• deny — Prohibit use

[Security Recommendations]
• Dangerous operations → ask or deny
• Read-only operations → allow
• Network operations → ask""",
    "permission_bash_pattern": """Bash Command Mode ⓘ

[Purpose]Fine-grained control over Bash command permissions

[Wildcard Support]
• * — Match all commands
• git * — Match all git commands
• git push — Match specific command

[Example Configuration]
git *: allow
rm *: ask
sudo *: deny""",
    # ==================== MCP Related ====================
    "mcp_name": """MCP Name (server name) ⓘ

[Purpose]Unique identifier for the MCP server

[Naming Guidelines]
• Concise and clear
• Reflects service functionality

[Common Examples]
• context7 — Context7 documentation service
• sentry — Sentry error tracking
• gh_grep — GitHub code search
• filesystem — Filesystem operations""",
    "mcp_type": """MCP Type (type) ⓘ

[Purpose]Specify how the MCP server runs

[Allowed Values]
• local — Local process
  Started via command, runs on local machine
  
• remote — Remote service
  Connected via URL, runs on remote server

[Selection Guidelines]
• Self-developed MCP → local
• Third-party hosted service → remote""",
    "mcp_enabled": """Enabled Status (enabled) ⓘ

[Purpose]Whether to enable this MCP server

[Usage Scenarios]
• Checked = Load at startup
• Unchecked = Keep config but do not load

[Note]
Can be re-enabled at any time after disabling""",
    "mcp_command": """Start Command (command) — Local Type ⓘ

[Purpose]Startup command for local MCP

[Format]JSON array

[Common Formats]
• npx: ["npx", "-y", "@mcp/server"]
• bun: ["bun", "x", "my-mcp"]
• node: ["node", "./mcp-server.js"]
• python: ["python", "-m", "mcp_server"]""",
    "mcp_url": """Server URL (url) — Remote Type ⓘ

[Purpose]Access URL for remote MCP server

[Format]Full HTTP/HTTPS URL

[Examples]
• https://mcp.context7.com/mcp
• https://api.example.com/mcp/v1

[Note]
Ensure the URL is accessible and supports the MCP protocol""",
    "mcp_headers": """Request Headers (headers) — Remote Type ⓘ

[Purpose]HTTP headers sent with remote MCP requests

[Format]JSON object

[Common Uses]
• Authentication
• API key transmission

[Example]
{"Authorization": "Bearer your-api-key"}""",
    "mcp_environment": """Environment Variables (environment) — Local Type ⓘ

[Purpose]Environment variables for local MCP startup

[Format]JSON object

[Common Uses]
• Passing API keys
• Configuring runtime parameters

[Example]
{"API_KEY": "your-api-key", "DEBUG": "true"}""",
    "mcp_timeout": """Timeout (timeout) ⓘ

[Purpose]Timeout duration for MCP tool retrieval

[Unit]Milliseconds (ms)

[Default]5000 (5 seconds)

[Adjustment Guidelines]
• Slow network → increase timeout
• Local MCP → may reduce timeout""",
    "mcp_oauth": """OAuth Configuration (oauth) ⓘ

[Purpose]OAuth authentication configuration

[Allowed Values]
• Leave empty — Auto-detect
• false — Disable OAuth
• JSON object — Pre-registered credentials""",
    # ==================== Skill Related ====================
    "skill_name": """Skill Name (skill name) ⓘ

[Purpose]Unique identifier for the Skill

[Format Requirements]
• 1–64 characters
• Lowercase letters, digits, hyphens
• Cannot start or end with a hyphen
• No consecutive hyphens

[Examples]
• git-release
• pr-review
• code-format""",
    "skill_permission": """Skill Permission (permission) ⓘ

[Purpose]Control Skill loading permissions

[Allowed Values]
• allow — Load immediately without confirmation
• deny — Hide and block access
• ask — Prompt user before loading

[Security Recommendations]
• Trusted Skills → allow
• Unknown origin → ask
• Unneeded Skills → deny""",
    "skill_pattern": """Permission Pattern (pattern) ⓘ

[Purpose]Bulk configure Skill permissions using wildcards

[Wildcard Support]
• * — Match all Skills
• internal-* — Match Skills starting with "internal-"
• *-review — Match Skills ending with "-review""",
    # ==================== Instructions/Rules Related ====================
    "instructions_path": """Instructions File Path (instructions) ⓘ

[Purpose]Specify additional instruction files

[Supported Formats]
• Relative path: CONTRIBUTING.md
• Absolute path: /path/to/rules.md
• Glob pattern: docs/*.md
• Remote URL: https://example.com/rules.md

[Usage Scenarios]
• Reuse existing documents as instructions
• Team-shared rules
• Project-specific guidelines""",
    "rules_agents_md": """AGENTS.md File ⓘ

[Purpose]Project-level AI instruction file

[File Locations]
• Project-level: project-root/AGENTS.md
• Global-level: ~/.config/opencode/AGENTS.md

[Content Suggestions]
• Project structure overview
• Code style requirements
• Special conventions

[Creation]
Run /init command to auto-generate""",
    # ==================== Compaction Related ====================
    "compaction_auto": """Auto Compaction (auto) ⓘ

[Purpose]Automatically compress sessions when context approaches capacity

[How It Works]
OpenCode automatically monitors context usage and
compresses historical messages when nearing the limit

[Recommendations]
• Long conversations → enable
• Short conversations → may disable

[Default]true (enabled)""",
    "compaction_prune": """Prune Old Outputs (prune) ⓘ

[Purpose]Remove old tool outputs to save tokens

[How It Works]
Retains tool call records but removes detailed output content

[Benefits]
• Saves tokens
• Preserves conversation continuity
• Reduces cost

[Default]true (enabled)""",
}


def get_tooltip(key: str) -> str:
    """Get tooltip text; return empty string if not present"""
    return TOOLTIPS.get(key, "")


# ==================== Preset Common Models (with Full Config) ====================
# Based on OpenCode official docs (https://opencode.ai/docs/models/)
# - options: Default config parameters for the model, applied on every call
# - variants: Switchable variant configurations; users can toggle via variant_cycle shortcut
PRESET_MODEL_CONFIGS = {
    "Claude Series": {
        "sdk": "@ai-sdk/anthropic",
        "models": {
            "claude-opus-4-5-20251101": {
                "name": "Claude Opus 4.5",
                "attachment": True,
                "limit": {"context": 200000, "output": 32000},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {"thinking": {"type": "enabled", "budgetTokens": 16000}},
                "variants": {},
                "description": "Most powerful Claude model, supports extended thinking mode\noptions.thinking.budgetTokens controls thinking budget",
            },
            "claude-sonnet-4-5-20250929": {
                "name": "Claude Sonnet 4.5",
                "attachment": True,
                "limit": {"context": 200000, "output": 16000},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {"thinking": {"type": "enabled", "budgetTokens": 8000}},
                "variants": {},
                "description": "Balanced Claude model for performance and cost, supports thinking mode",
            },
            "claude-sonnet-4-20250514": {
                "name": "Claude Sonnet 4",
                "attachment": True,
                "limit": {"context": 200000, "output": 8192},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "Claude Sonnet 4 base version, does not support thinking",
            },
            "claude-haiku-4-5-20250514": {
                "name": "Claude Haiku 4.5",
                "attachment": True,
                "limit": {"context": 200000, "output": 8192},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "Fast-response lightweight Claude model",
            },
        },
    },
    "OpenAI/Codex Series": {
        "sdk": "@ai-sdk/openai",
        "models": {
            "gpt-5": {
                "name": "GPT-5",
                "attachment": True,
                "limit": {"context": 256000, "output": 32768},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {
                    "reasoningEffort": "high",
                    "textVerbosity": "low",
                    "reasoningSummary": "auto",
                },
                "variants": {
                    "high": {
                        "reasoningEffort": "high",
                        "textVerbosity": "low",
                        "reasoningSummary": "auto",
                    },
                    "medium": {
                        "reasoningEffort": "medium",
                        "textVerbosity": "low",
                        "reasoningSummary": "auto",
                    },
                    "low": {
                        "reasoningEffort": "low",
                        "textVerbosity": "low",
                        "reasoningSummary": "auto",
                    },
                    "xhigh": {
                        "reasoningEffort": "xhigh",
                        "textVerbosity": "low",
                        "reasoningSummary": "auto",
                    },
                },
                "description": "OpenAI's latest flagship model\noptions.reasoningEffort: high/medium/low/xhigh",
            },
            "gpt-5.1-codex": {
                "name": "GPT-5.1 Codex",
                "attachment": True,
                "limit": {"context": 256000, "output": 65536},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {"reasoningEffort": "high", "textVerbosity": "low"},
                "variants": {
                    "high": {"reasoningEffort": "high"},
                    "medium": {"reasoningEffort": "medium"},
                    "low": {"reasoningEffort": "low"},
                },
                "description": "OpenAI code-specialized model, optimized for programming tasks",
            },
            "gpt-4o": {
                "name": "GPT-4o",
                "attachment": True,
                "limit": {"context": 128000, "output": 16384},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "OpenAI multimodal model",
            },
            "o1-preview": {
                "name": "o1 Preview",
                "attachment": False,
                "limit": {"context": 128000, "output": 32768},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {"reasoningEffort": "high"},
                "variants": {
                    "high": {"reasoningEffort": "high"},
                    "medium": {"reasoningEffort": "medium"},
                    "low": {"reasoningEffort": "low"},
                },
                "description": "OpenAI reasoning model, supports reasoningEffort parameter",
            },
            "o3-mini": {
                "name": "o3 Mini",
                "attachment": False,
                "limit": {"context": 200000, "output": 100000},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {"reasoningEffort": "high"},
                "variants": {
                    "high": {"reasoningEffort": "high"},
                    "medium": {"reasoningEffort": "medium"},
                    "low": {"reasoningEffort": "low"},
                },
                "description": "OpenAI's latest reasoning model",
            },
        },
    },
    "Gemini Series": {
        "sdk": "@ai-sdk/google",
        "models": {
            "gemini-3-pro": {
                "name": "Gemini 3 Pro",
                "attachment": True,
                "limit": {"context": 2097152, "output": 65536},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {"thinkingConfig": {"thinkingBudget": 8000}},
                "variants": {
                    "low": {"thinkingConfig": {"thinkingBudget": 4000}},
                    "high": {"thinkingConfig": {"thinkingBudget": 16000}},
                    "max": {"thinkingConfig": {"thinkingBudget": 32000}},
                },
                "description": "Google's latest Pro model, supports thinking mode",
            },
            "gemini-2.0-flash": {
                "name": "Gemini 2.0 Flash",
                "attachment": True,
                "limit": {"context": 1048576, "output": 8192},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {"thinkingConfig": {"thinkingBudget": 4000}},
                "variants": {
                    "low": {"thinkingConfig": {"thinkingBudget": 2000}},
                    "high": {"thinkingConfig": {"thinkingBudget": 8000}},
                },
                "description": "Google Flash model, supports thinking mode",
            },
            "gemini-2.0-flash-thinking-exp": {
                "name": "Gemini 2.0 Flash Thinking",
                "attachment": True,
                "limit": {"context": 1048576, "output": 65536},
                "modalities": {"input": ["text", "image"], "output": ["text"]},
                "options": {"thinkingConfig": {"thinkingBudget": 10000}},
                "variants": {},
                "description": "Gemini-specific thinking experimental model",
            },
            "gemini-1.5-pro": {
                "name": "Gemini 1.5 Pro",
                "attachment": True,
                "limit": {"context": 2097152, "output": 8192},
                "modalities": {
                    "input": ["text", "image", "audio", "video"],
                    "output": ["text"],
                },
                "options": {},
                "variants": {},
                "description": "Gemini Pro model with ultra-long context support",
            },
        },
    },
    "Other Models": {
        "sdk": "@ai-sdk/openai-compatible",
        "models": {
            "minimax-m2.1": {
                "name": "Minimax M2.1",
                "attachment": False,
                "limit": {"context": 128000, "output": 16384},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "Minimax M2.1 model",
            },
            "deepseek-chat": {
                "name": "DeepSeek Chat",
                "attachment": False,
                "limit": {"context": 64000, "output": 8192},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "DeepSeek chat model",
            },
            "deepseek-reasoner": {
                "name": "DeepSeek Reasoner",
                "attachment": False,
                "limit": {"context": 64000, "output": 8192},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "DeepSeek reasoning model",
            },
            "qwen-max": {
                "name": "Qwen Max",
                "attachment": False,
                "limit": {"context": 32000, "output": 8192},
                "modalities": {"input": ["text"], "output": ["text"]},
                "options": {},
                "variants": {},
                "description": "Alibaba Tongyi Qianwen Max Model",
            },
        },
    },
}

# Simplified model list (for dropdown selection)
PRESET_MODELS = {
    category: list(data["models"].keys())
    for category, data in PRESET_MODEL_CONFIGS.items()
}

PRESET_SDKS = [
    "@ai-sdk/anthropic",
    "@ai-sdk/openai",
    "@ai-sdk/google",
    "@ai-sdk/azure",
    "@ai-sdk/openai-compatible",
]

# Model configuration preset packs (for optional templates during batch addition)
MODEL_PRESET_PACKS = {
    "Claude Series": {
        "Default": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"thinking": {"type": "enabled", "budgetTokens": 16000}},
            "variants": {},
        },
        "High Thinking": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"thinking": {"type": "enabled", "budgetTokens": 32000}},
            "variants": {},
        },
        "Maximum Thinking": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"thinking": {"type": "enabled", "budgetTokens": 64000}},
            "variants": {},
        },
        "Lightweight": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"thinking": {"type": "disabled"}},
            "variants": {},
        },
    },
    "OpenAI/Codex Series": {
        "Basic": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {},
            "variants": {},
        },
        "fast": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"reasoningEffort": "low"},
            "variants": {},
        },
        "high": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"reasoningEffort": "high"},
            "variants": {},
        },
        "xhigh": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 200000, "output": 16000},
            "options": {"reasoningEffort": "xhigh"},
            "variants": {},
        },
    },
    "Gemini Series": {
        "Default": {
            "attachment": True,
            "modalities": {"input": ["text", "image"], "output": ["text"]},
            "limit": {"context": 1048576, "output": 8192},
            "options": {"thinkingConfig": {"thinkingBudget": 8000}},
            "variants": {},
        },
        "16k": {
            "attachment": True,
            "modalities": {"input": ["text", "image"], "output": ["text"]},
            "limit": {"context": 1048576, "output": 8192},
            "options": {"thinkingConfig": {"thinkingBudget": 16000}},
            "variants": {},
        },
        "High": {
            "attachment": True,
            "modalities": {"input": ["text", "image"], "output": ["text"]},
            "limit": {"context": 1048576, "output": 8192},
            "options": {"thinkingConfig": {"thinkingBudget": 32000}},
            "variants": {},
        },
    },
    "Other Models": {
        "Basic": {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 64000, "output": 8192},
            "options": {},
            "variants": {},
        }
    },
}

MODEL_PRESET_DEFAULT = {
    "Claude Series": "Default",
    "OpenAI/Codex Series": "Basic",
    "Gemini Series": "Default",
    "Other Models": "Basic",
}

MODEL_PRESET_CUSTOM = {
    "Claude Series": {},
    "OpenAI/Codex Series": {},
    "Gemini Series": {},
    "Other Models": {},
}

# Mapping between SDKs and model providers (for reference)
SDK_MODEL_COMPATIBILITY = {
    "@ai-sdk/anthropic": ["Claude Series"],
    "@ai-sdk/openai": ["OpenAI/Codex Series", "Other Models"],
    "@ai-sdk/google": ["Gemini Series"],
    "@ai-sdk/azure": ["OpenAI/Codex Series"],
    "@ai-sdk/openai-compatible": ["Other Models"],
}

# Oh My OpenCode Agent Presets
PRESET_AGENTS = {
    "sisyphus": "Chief Orchestrator Agent - Handles complex task decomposition, delegation, and workflow progression",
    "hephaestus": "Implementation Agent (Builder) - Focuses on code implementation, modification, and delivery",
    "prometheus": "Planning Agent (Planner) - Responsible for plan generation, task sequencing, and execution strategy design",
    "metis": "Plan Consultant Agent - Used for solution review, enhancement, and optimization",
    "momus": "Creative Agent - Suited for divergent thinking and unconventional solutions",
    "atlas": "Execution Support Agent - Suited for long-process progression and delivery tracking",
    "oracle": "Architecture Design, Code Review, and Strategy Planning Expert - For complex decision-making and deep analysis",
    "librarian": "Multi-Repository Analysis, Documentation Search, and Implementation Example Expert - For locating external resources and documentation",
    "explore": "Fast Codebase Exploration and Pattern Matching Expert - For code search and pattern discovery",
    "multimodal-looker": "Multimodal Analysis Agent - For understanding visual content such as images, screenshots, and documents",
    # Additional preset names for backward compatibility
    "frontend-ui-ux-engineer": "UI/UX Design and Frontend Development Expert - For frontend visual-related tasks",
    "document-writer": "Technical Documentation Writing Expert - For generating READMEs, API docs, etc.",
    "code-reviewer": "Code Quality Review & Security Analysis Expert - for code review tasks",
    "debugger": "Problem Diagnosis & Bug Fixing Expert - for debugging and troubleshooting",
}

# Oh My OpenCode Agent Recommended Models (Source: oh-my-opencode configuration reference)
OHMY_AGENT_MODEL_RECOMMENDATIONS = {
    "sisyphus": {
        "default": "claude-opus-4-6",
        "fallback": ["glm-5", "big-pickle"],
    },
    "hephaestus": {"default": "gpt-5.3-codex", "fallback": ["gpt-5.4"]},
    "prometheus": {
        "default": "claude-opus-4-6",
        "fallback": ["gpt-5.4", "gemini-3.1-pro"],
    },
    "oracle": {
        "default": "gpt-5.4",
        "fallback": ["gemini-3.1-pro", "claude-opus-4-6"],
    },
    "librarian": {
        "default": "gemini-3-flash",
        "fallback": ["minimax-m2.5-free", "big-pickle"],
    },
    "explore": {
        "default": "grok-code-fast-1",
        "fallback": ["minimax-m2.5-free", "claude-haiku-4-5", "gpt-5-nano"],
    },
    "multimodal-looker": {
        "default": "gpt-5.3-codex",
        "fallback": ["k2p5", "gemini-3-flash", "glm-4.6v", "gpt-5-nano"],
    },
    "metis": {
        "default": "claude-opus-4-6",
        "fallback": ["gpt-5.4", "gemini-3.1-pro"],
    },
    "momus": {
        "default": "gpt-5.4",
        "fallback": ["claude-opus-4-6", "gemini-3.1-pro"],
    },
    "atlas": {"default": "claude-sonnet-4-6", "fallback": ["gpt-5.4"]},
}

# OpenCode Native Agent Presets
PRESET_OPENCODE_AGENTS = {
    "build": {
        "mode": "primary",
        "description": "Default primary Agent with full tool permissions, for development work",
        "tools": {"write": True, "edit": True, "bash": True},
    },
    "plan": {
        "mode": "primary",
        "description": "Planning Analysis Agent, with restricted write permissions, for code analysis and planning",
        "permission": {"edit": "ask", "bash": "ask"},
    },
    "general": {
        "mode": "subagent",
        "description": "General-purpose Subagent, for researching complex problems and executing multi-step tasks",
    },
    "explore": {
        "mode": "subagent",
        "description": "Rapid Exploration Agent, for codebase search and pattern discovery",
    },
    "code-reviewer": {
        "mode": "subagent",
        "description": "Code Review Agent, read-only permissions, focused on code quality analysis",
        "tools": {"write": False, "edit": False},
    },
    "docs-writer": {
        "mode": "subagent",
        "description": "Documentation Writer Agent, focused on technical documentation creation",
        "tools": {"bash": False},
    },
    "security-auditor": {
        "mode": "subagent",
        "description": "Security Auditor Agent, read-only permissions, focused on security vulnerability analysis",
        "tools": {"write": False, "edit": False},
    },
}

# Category Presets
PRESET_CATEGORIES = {
    # oh-my-opencode Built-in Categories (Configuration reference: docs/reference/configuration.md)
    "visual-engineering": {
        "temperature": 0.7,
        "description": "Frontend, UI/UX, design, animation, and other visual engineering tasks",
    },
    "ultrabrain": {
        "temperature": 0.2,
        "description": "Deep logical reasoning, complex architecture design, and critical decision-making",
    },
    "deep": {"temperature": 0.3, "description": "Autonomous problem solving and in-depth research analysis tasks"},
    "artistry": {
        "temperature": 0.9,
        "description": "Creative, unconventional approaches and high-freedom expression tasks",
    },
    "quick": {"temperature": 0.1, "description": "Simple tasks, spelling fixes, minor single-file changes"},
    "unspecified-low": {"temperature": 0.2, "description": "General tasks (low complexity, low effort)"},
    "unspecified-high": {
        "temperature": 0.3,
        "description": "General tasks (high complexity, high effort)",
    },
    "writing": {"temperature": 0.4, "description": "Documentation writing, explanatory copy, and technical writing tasks"},
    # Compatibility: Legacy category definitions
    "visual": {"temperature": 0.7, "description": "Frontend, UI/UX, and design-related tasks"},
    "business-logic": {
        "temperature": 0.1,
        "description": "Backend logic, architecture design, and strategic reasoning",
    },
    "documentation": {"temperature": 0.3, "description": "Documentation writing, technical writing tasks"},
    "code-analysis": {"temperature": 0.2, "description": "Code review, refactoring analysis tasks"},
}

# Oh My OpenCode Category Recommended Models (Source: oh-my-opencode configuration reference)
OHMY_CATEGORY_MODEL_RECOMMENDATIONS = {
    "visual-engineering": {
        "default": "gemini-3.1-pro",
        "fallback": ["glm-5", "claude-opus-4-6"],
    },
    "ultrabrain": {
        "default": "gpt-5.4",
        "fallback": ["gemini-3.1-pro", "claude-opus-4-6"],
    },
    "deep": {
        "default": "gpt-5.3-codex",
        "fallback": ["claude-opus-4-6", "gemini-3.1-pro"],
    },
    "artistry": {
        "default": "gemini-3.1-pro",
        "fallback": ["claude-opus-4-6", "gpt-5.4"],
    },
    "quick": {
        "default": "claude-haiku-4-5",
        "fallback": ["gemini-3-flash", "gpt-5-nano"],
    },
    "unspecified-low": {
        "default": "claude-sonnet-4-6",
        "fallback": ["gpt-5.3-codex", "gemini-3-flash"],
    },
    "unspecified-high": {
        "default": "claude-opus-4-6",
        "fallback": ["gpt-5.4(high)", "glm-5", "k2p5", "kimi-k2.5"],
    },
    "writing": {
        "default": "gemini-3-flash",
        "fallback": ["claude-sonnet-4-6"],
    },
}


def format_ohmy_model_recommendation(item_name: str, is_category: bool = False) -> str:
    """Format the recommended model prompt text for Oh My OpenCode Agent/Category."""
    mapping = (
        OHMY_CATEGORY_MODEL_RECOMMENDATIONS
        if is_category
        else OHMY_AGENT_MODEL_RECOMMENDATIONS
    )
    rec = mapping.get(item_name)
    if not rec:
        return ""

    default_model = rec.get("default", "").strip()
    fallback_models = [m for m in rec.get("fallback", []) if str(m).strip()]

    if default_model and fallback_models:
        return (
            f"Recommended model: {default_model}\n"
            f"Fallback chain: {' -> '.join(str(m) for m in fallback_models)}"
        )
    if default_model:
        return f"Recommended model: {default_model}"
    if fallback_models:
        return f"Fallback chain: {' -> '.join(str(m) for m in fallback_models)}"
    return ""


def format_ohmy_reference_text(
    item_name: str, base_description: str, is_category: bool = False
) -> str:
    """Combine base description with recommended model reference text."""
    base_description = (base_description or "").strip()
    recommendation = format_ohmy_model_recommendation(item_name, is_category=is_category)
    if base_description and recommendation:
        return f"{base_description}\n{recommendation}"
    return base_description or recommendation


def format_ohmy_compact_text(
    item_name: str, base_description: str, is_category: bool = False
) -> str:
    """Compact display text for tables/lists to avoid overly long UI text."""
    base_description = (base_description or "").strip()
    if base_description:
        one_line = base_description.replace("\n", " ")
        return one_line[:46] + "..." if len(one_line) > 46 else one_line

    recommendation = format_ohmy_model_recommendation(item_name, is_category=is_category)
    if not recommendation:
        return ""

    first_line = recommendation.splitlines()[0]  # Recommended model: xxx
    first_line = first_line.replace("Recommended model: ", "Recommended: ")
    return first_line[:46] + "..." if len(first_line) > 46 else first_line

# Parameter description hints (for Tooltip) - Based on OpenCode official documentation
TOOLTIPS = {
    # Provider-related
    "provider_name": "Provider name - Unique identifier for the provider, used for reference in configuration\nFormat: lowercase letters and hyphens, e.g., anthropic, openai, my-proxy",
    "provider_display": "Display name - User-friendly name shown in the UI\nExample: Anthropic (Claude), OpenAI Official",
    "provider_sdk": "SDK package name - Specifies which AI SDK to use for API calls\n• Claude series → @ai-sdk/anthropic\n• GPT/OpenAI series → @ai-sdk/openai\n• Gemini series → @ai-sdk/google",
    "provider_url": "API URL (baseURL) - Access address for the API service\n• Official API → Leave empty (uses default address automatically)\n• Proxy/relay → Enter proxy/relay address",
    "provider_apikey": "API key - Secret key for authentication\nSupports environment variables: {env:ANTHROPIC_API_KEY}",
    "provider_timeout": "Request timeout - Unit: milliseconds (ms)\nDefault: 300000 (5 minutes)",
    # Model-related
    "model_id": "Model ID - Unique identifier for the model, must match the API provider\nExample: claude-sonnet-4-5-20250929, gpt-5",
    "model_name": "Display name - User-friendly name shown in the UI",
    "model_attachment": "Supports attachments - Whether file uploads (images, documents, etc.) are supported",
    "model_context": "Context Window - Maximum input length (tokens) the model can handle",
    "model_output": "Max Output - Maximum length (tokens) of a single model response",
    "model_options": "Model Default Config (Options) - Parameters automatically applied on each model invocation\n• Claude thinking: thinking.type, thinking.budgetTokens\n• OpenAI: reasoningEffort, textVerbosity\n• Gemini: thinkingConfig.thinkingBudget",
    "model_variants": "Model Variants - Preset configuration combinations switchable via keyboard shortcuts\nUsed for different configurations of the same model, e.g., varying thinking budgets",
    # Agent-related (Oh My OpenCode)
    "agent_name": "Agent Name - Unique identifier for the Agent\nBuilt-in Agents: oracle, librarian, explore, code-reviewer",
    "agent_model": "Bound Model - Format: provider/model-id\nExample: anthropic/claude-sonnet-4-5-20250929",
    "agent_description": "Agent Description - Description of the Agent's functionality and applicable scenarios",
    # Agent-related (OpenCode Native)
    "opencode_agent_mode": "Agent Mode\n• primary - Primary Agent, switchable via Tab key\n• subagent - Sub-Agent, invoked via @ mention\n• all - Supports both modes",
    "opencode_agent_temperature": "Generation Temperature - Range: 0.0 - 2.0\n• 0.0–0.2: Suitable for code/analysis\n• 0.3–0.5: Balanced creativity and accuracy",
    "opencode_agent_maxSteps": "Max Steps - Limit on the number of tool calls an Agent can execute\nEmpty = no limit",
    "opencode_agent_prompt": "System Prompt - Defines the Agent's behavior and expertise\nSupports file references: {file:./prompts/agent.txt}",
    "opencode_agent_tools": "Tool Configuration - JSON object format\n• true - Enable tools\n• false - Disable tools",
    "opencode_agent_permission": "Permission Configuration\n• allow - Permit without confirmation\n• ask - Prompt user each time\n• deny - Prohibit usage",
    "opencode_agent_hidden": "Hidden - Whether to hide this Agent from @ auto-completion\nApplies only to subagents",
    # Category-related
    "category_name": "Category Name\nBuilt-in categories: visual-engineering, ultrabrain, deep, artistry, quick, unspecified-low, unspecified-high, writing",
    "category_model": "Bound Model - Format: provider/model-id",
    "category_temperature": "Temperature - Recommended settings:\n• visual-engineering: 0.7\n• ultrabrain: 0.2\n• deep: 0.3\n• artistry: 0.9\n• quick: 0.1",
    "category_description": "Category Description - Explanation of the category's purpose and applicable scenarios",
    # Permission-related
    "permission_tool": "Tool Name\nBuilt-in tools: Bash, Read, Write, Edit, Glob, Grep, WebFetch, WebSearch, Task\nMCP tools format: mcp_servername_toolname",
    "permission_level": "Permission Level\n• allow - Use directly without confirmation\n• ask - Prompt user before each use\n• deny - Prohibit usage",
    "permission_bash_pattern": "Bash Command Mode - Supports wildcards\n• * - matches all commands\n• git * - matches all git commands",
    # MCP-related
    "mcp_name": "MCP Name - unique identifier for the MCP server\nExample: context7, sentry, gh_grep",
    "mcp_type": "MCP Type\n• local - local process, started via command\n• remote - remote service, connected via URL",
    "mcp_enabled": "Enabled Status - whether to enable this MCP server\nDisabled servers retain their config but are not loaded",
    "mcp_command": 'Start Command (Local type) - JSON array format\nExample: ["npx", "-y", "@mcp/server"]',
    "mcp_url": "Server URL (Remote type) - full HTTP/HTTPS URL",
    "mcp_headers": 'Request Headers (Remote type) - JSON object format\nExample: {"Authorization": "Bearer your-api-key"}',
    "mcp_environment": 'Environment Variables (Local type) - JSON object format\nExample: {"API_KEY": "xxx"}',
    "mcp_timeout": "Timeout - unit: milliseconds (ms)\nDefault: 5000 (5 seconds)",
    # Skill-related
    "skill_name": "Skill Name - 1–64 characters, lowercase letters, digits, hyphens\nExample: git-release, pr-review",
    "skill_permission": "Skill Permission\n• allow - load immediately without confirmation\n• deny - hide and block access\n• ask - prompt user before loading",
    "skill_pattern": "Permission Mode - supports wildcards\n• * - matches all Skills\n• internal-* - matches Skills starting with 'internal-'",
    "skill_description": "Skill Description - describes the Skill’s functionality to help the Agent select it",
    # Instructions/Rules-related
    "instructions_path": "Instruction File Path - supports relative paths, absolute paths, glob patterns, and remote URLs",
    "rules_agents_md": "AGENTS.md File - project-level or global rules file\nRecommended content: project structure overview, code style requirements",
    # Compaction-related
    "compaction_auto": "Auto Compaction - automatically compresses the session when context approaches capacity\nDefault: true (enabled)",
    "compaction_prune": "Trim Old Outputs - removes old tool outputs to save tokens\nDefault: true (enabled)",
}


# ==================== Core Service Classes ====================
class ConfigPaths:
    """
    Configuration file path management — cross-platform support (Windows/Linux/macOS)

    Default paths:
    - Windows: C:/Users/<user>/.config/opencode/
    - Linux: /home/<user>/.config/opencode/
    - macOS: /Users/<user>/.config/opencode/

    Supports .json and .jsonc extensions; custom paths supported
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
        return _resolve_config_base_dir()

    @classmethod
    def get_app_file(cls, name: str) -> Path:
        """Path of one of ConfigCode's own data files."""
        return resolve_app_file(cls.get_config_base_dir(), name)

    @classmethod
    def set_config_base_dir(cls, path: Optional[Path]) -> None:
        """Set a custom base directory for all config-related files.

        Passing ``None`` restores the default base directory. Also clears
        per-file overrides so they do not shadow the new base directory.
        """
        if path is None:
            if (
                cls._custom_base_dir is not None
                and os.environ.get("OPENCODE_CONFIG_DIR") == str(cls._custom_base_dir)
            ):
                os.environ.pop("OPENCODE_CONFIG_DIR", None)
            cls._custom_base_dir = None
            return
        resolved = Path(path).expanduser().resolve()
        cls._custom_base_dir = resolved
        os.environ["OPENCODE_CONFIG_DIR"] = str(resolved)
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
        from datetime import datetime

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


# ==================== JSON Syntax Highlighter ====================
class JsonSyntaxHighlighter(QSyntaxHighlighter):
    """JSON Syntax Highlighter - supports colored brackets, keyword highlighting, and bracket matching"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._setup_formats()
        self._bracket_level = 0  # Bracket nesting level tracking across lines

    def _setup_formats(self):
        """Set highlight formats"""
        # Key names (property names) - blue
        self.key_format = QTextCharFormat()
        self.key_format.setForeground(QColor("#9CDCFE"))  # Light blue

        # String values - orange
        self.string_format = QTextCharFormat()
        self.string_format.setForeground(QColor("#CE9178"))  # Orange

        # Numbers - light green
        self.number_format = QTextCharFormat()
        self.number_format.setForeground(QColor("#B5CEA8"))  # Light green

        # Booleans and null - purple
        self.keyword_format = QTextCharFormat()
        self.keyword_format.setForeground(QColor("#569CD6"))  # Blue-purple

        # Brackets - rainbow brackets (6 colors cycling)
        self.bracket_colors = [
            QColor("#FFD700"),  # Gold - Level 1
            QColor("#DA70D6"),  # Orchid purple - Level 2
            QColor("#87CEEB"),  # Sky blue - Level 3
            QColor("#FF6347"),  # Tomato red - Level 4
            QColor("#98FB98"),  # Pale green - Level 5
            QColor("#DDA0DD"),  # Magenta - Level 6
        ]

        # Matched bracket highlight format
        self.matched_bracket_format = QTextCharFormat()
        self.matched_bracket_format.setBackground(QColor("#3a3d41"))
        self.matched_bracket_format.setForeground(QColor("#FFFF00"))
        self.matched_bracket_format.setFontWeight(QFont.Bold)

    def highlightBlock(self, text):
        """Highlight current text block"""
        import re

        # Get bracket nesting level state from previous block
        prev_block = self.currentBlock().previous()
        if prev_block.isValid():
            prev_state = prev_block.userState()
            if prev_state >= 0:
                self._bracket_level = prev_state
            else:
                self._bracket_level = 0
        else:
            self._bracket_level = 0

        # Highlight key names ("key":)
        for match in re.finditer(r'"([^"\\]|\\.)*"\s*:', text):
            self.setFormat(
                match.start(), match.end() - match.start() - 1, self.key_format
            )

        # Highlight string values (strings that are not key names)
        i = 0
        while i < len(text):
            if text[i] == '"':
                # Find the end position of the string
                j = i + 1
                while j < len(text):
                    if text[j] == '"' and (j == i + 1 or text[j - 1] != "\\"):
                        break
                    j += 1

                # Check if it's a key name (followed by a colon)
                is_key = False
                k = j + 1
                while k < len(text) and text[k] in " \t":
                    k += 1
                if k < len(text) and text[k] == ":":
                    is_key = True

                if not is_key:
                    self.setFormat(i, j - i + 1, self.string_format)

                i = j + 1
            else:
                i += 1

        # Highlight numbers
        for match in re.finditer(r"\b-?\d+\.?\d*\b", text):
            self.setFormat(
                match.start(), match.end() - match.start(), self.number_format
            )

        # Highlight keywords (true, false, null)
        for match in re.finditer(r"\b(true|false|null)\b", text):
            self.setFormat(
                match.start(), match.end() - match.start(), self.keyword_format
            )

        # Highlight brackets (colored brackets - cross-line level tracking)
        for i, char in enumerate(text):
            if char in "{[":
                level = self._bracket_level % len(self.bracket_colors)
                bracket_format = QTextCharFormat()
                bracket_format.setForeground(self.bracket_colors[level])
                bracket_format.setFontWeight(QFont.Bold)
                self.setFormat(i, 1, bracket_format)
                self._bracket_level += 1
            elif char in "}]":
                self._bracket_level = max(0, self._bracket_level - 1)
                level = self._bracket_level % len(self.bracket_colors)
                bracket_format = QTextCharFormat()
                bracket_format.setForeground(self.bracket_colors[level])
                bracket_format.setFontWeight(QFont.Bold)
                self.setFormat(i, 1, bracket_format)

        # Save the current bracket nesting level state
        self.currentBlock().setUserState(self._bracket_level)


class JsonBracketMatcher:
    """JSON Bracket Matcher - highlights matching bracket pairs"""

    OPEN_BRACKETS = "{["
    CLOSE_BRACKETS = "}]"
    BRACKET_PAIRS = {"{": "}", "[": "]", "}": "{", "]": "["}

    def __init__(self, text_edit: QTextEdit):
        self.text_edit = text_edit
        self.extra_selections = []

    def highlight_matching_bracket(self):
        """Highlight the matching bracket at the current cursor position"""
        self.extra_selections = []

        cursor = self.text_edit.textCursor()
        text = self.text_edit.toPlainText()
        pos = cursor.position()

        if not text or pos < 0 or pos > len(text):
            self.text_edit.setExtraSelections([])
            return

        # Check the character at the cursor position and the preceding position
        char_at_pos = text[pos] if pos < len(text) else ""
        char_before = text[pos - 1] if pos > 0 else ""

        bracket_pos = -1
        bracket_char = ""

        # Prioritize checking the character before the cursor
        if char_before in self.OPEN_BRACKETS + self.CLOSE_BRACKETS:
            bracket_pos = pos - 1
            bracket_char = char_before
        elif char_at_pos in self.OPEN_BRACKETS + self.CLOSE_BRACKETS:
            bracket_pos = pos
            bracket_char = char_at_pos

        if bracket_pos < 0:
            self.text_edit.setExtraSelections([])
            return

        # Find the matching bracket
        match_pos = self._find_matching_bracket(text, bracket_pos, bracket_char)

        if match_pos >= 0:
            # Highlight both brackets
            self._add_bracket_highlight(bracket_pos)
            self._add_bracket_highlight(match_pos)

        self.text_edit.setExtraSelections(self.extra_selections)

    def _find_matching_bracket(self, text: str, pos: int, bracket: str) -> int:
        """Find the position of the matching bracket"""
        if bracket in self.OPEN_BRACKETS:
            # Search forward for the closing bracket
            target = self.BRACKET_PAIRS[bracket]
            direction = 1
            start = pos + 1
            end = len(text)
        else:
            # Search backward for the opening bracket
            target = self.BRACKET_PAIRS[bracket]
            direction = -1
            start = pos - 1
            end = -1

        depth = 1
        i = start

        while (direction == 1 and i < end) or (direction == -1 and i > end):
            char = text[i]

            # Skip brackets inside strings
            if char == '"':
                # Locate the other end of the string
                if direction == 1:
                    i += 1
                    while i < len(text):
                        if text[i] == '"' and text[i - 1] != "\\":
                            break
                        i += 1
                else:
                    i -= 1
                    while i >= 0:
                        if text[i] == '"':
                            # Check whether the quote is escaped
                            escape_count = 0
                            j = i - 1
                            while j >= 0 and text[j] == "\\":
                                escape_count += 1
                                j -= 1
                            if escape_count % 2 == 0:
                                break
                        i -= 1
                i += direction
                continue

            if char == bracket:
                depth += 1
            elif char == target:
                depth -= 1
                if depth == 0:
                    return i

            i += direction

        return -1

    def _add_bracket_highlight(self, pos: int):
        """Add bracket highlighting"""
        selection = QTextEdit.ExtraSelection()

        # Set highlight formatting
        selection.format.setBackground(QColor("#515a6b"))
        selection.format.setForeground(QColor("#FFFF00"))
        selection.format.setFontWeight(QFont.Bold)

        # Set cursor position
        cursor = self.text_edit.textCursor()
        cursor.setPosition(pos)
        cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor)
        selection.cursor = cursor

        self.extra_selections.append(selection)


class ConfigManager:
    """Configuration file read/write management — supports JSON and JSONC (JSON with comments)"""

    @staticmethod
    def strip_jsonc_comments(content: str) -> str:
        """Removes comments from JSONC, supporting both single-line // and multi-line /* */ comments"""
        result = []
        i = 0
        in_string = False
        escape_next = False

        while i < len(content):
            char = content[i]

            # Handle escapes inside strings
            if escape_next:
                result.append(char)
                escape_next = False
                i += 1
                continue

            # Detect escape characters
            if char == "\\" and in_string:
                result.append(char)
                escape_next = True
                i += 1
                continue

            # Detect string boundaries
            if char == '"' and not escape_next:
                in_string = not in_string
                result.append(char)
                i += 1
                continue

            # Handle comments when not inside a string
            if not in_string:
                # Detect single-line comment //
                if char == "/" and i + 1 < len(content) and content[i + 1] == "/":
                    # Skip to end of line
                    while i < len(content) and content[i] != "\n":
                        i += 1
                    # Preserve newline character (if present)
                    if i < len(content) and content[i] == "\n":
                        result.append("\n")
                        i += 1
                    continue

                # Detect multi-line comment /* */
                if char == "/" and i + 1 < len(content) and content[i + 1] == "*":
                    i += 2  # Skip /*
                    # Find */
                    while i < len(content):
                        if (
                            content[i] == "*"
                            and i + 1 < len(content)
                            and content[i + 1] == "/"
                        ):
                            i += 2  # Skip */
                            break
                        i += 1
                    continue

            result.append(char)
            i += 1

        return "".join(result)

    @staticmethod
    def remove_trailing_commas(content: str) -> str:
        """Removes trailing commas after objects or arrays in JSON/JSONC"""
        result = []
        i = 0
        in_string = False
        escape_next = False

        while i < len(content):
            char = content[i]

            if escape_next:
                result.append(char)
                escape_next = False
                i += 1
                continue

            if char == "\\" and in_string:
                result.append(char)
                escape_next = True
                i += 1
                continue

            if char == '"' and not escape_next:
                in_string = not in_string
                result.append(char)
                i += 1
                continue

            if not in_string and char == ",":
                j = i + 1
                while j < len(content) and content[j] in " \t\r\n":
                    j += 1
                if j < len(content) and content[j] in "]}":
                    i += 1
                    continue

            result.append(char)
            i += 1

        return "".join(result)

    @staticmethod
    def load_json(path: Path) -> Optional[Dict]:
        """Load JSON/JSONC file, presenting OpenCode 2 keys the version 1 way"""
        data = ConfigManager._read_json(path)
        return to_app(data) if Path(path).name.startswith("opencode.json") else data

    @staticmethod
    def _read_json(path: Path) -> Optional[Dict]:
        """Load JSON/JSONC file exactly as written"""
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()

                # Attempt direct JSON parsing
                try:
                    return json.loads(content)
                except json.JSONDecodeError as e1:
                    # If that fails, try removing comments first (JSONC)
                    try:
                        stripped_content = ConfigManager.strip_jsonc_comments(content)
                        try:
                            return json.loads(stripped_content)
                        except json.JSONDecodeError:
                            cleaned_content = ConfigManager.remove_trailing_commas(
                                stripped_content
                            )
                            return json.loads(cleaned_content)
                    except json.JSONDecodeError as e2:
                        # Log detailed parsing failure reasons
                        print(f"Load failed {path}:")
                        print(f"  - Standard JSON parsing failed: {e1}")
                        print(f"  - JSONC parsing failed: {e2}")
                        print(f"  - File size: {len(content)} bytes")
                        # Print first 200 characters for debugging
                        preview = content[:200].replace("\n", "\\n")
                        print(f"  - File preview: {preview}...")
                        return None
        except Exception as e:
            print(f"Load failed {path}: {e}")
        return None

    @staticmethod
    def is_jsonc_file(path: Path) -> bool:
        """Check if the file is in JSONC format (contains comments)"""
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()
                # Try direct parsing; if it fails, comments may be present
                try:
                    json.loads(content)
                    return False  # Standard JSON
                except json.JSONDecodeError:
                    return True  # Likely JSONC
        except Exception:
            pass
        return False

    @staticmethod
    def has_jsonc_comments(path: Path) -> bool:
        """Check if the file contains JSONC comments (// or /* */)"""
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()
                # Check for comment markers (simple detection)
                # Exclude // and /* inside strings
                in_string = False
                escape_next = False
                i = 0
                while i < len(content):
                    char = content[i]
                    if escape_next:
                        escape_next = False
                        i += 1
                        continue
                    if char == "\\" and in_string:
                        escape_next = True
                        i += 1
                        continue
                    if char == '"' and not escape_next:
                        in_string = not in_string
                        i += 1
                        continue
                    if not in_string:
                        # Detect // or /*
                        if char == "/" and i + 1 < len(content):
                            next_char = content[i + 1]
                            if next_char == "/" or next_char == "*":
                                return True
                    i += 1
        except Exception:
            pass
        return False

    @staticmethod
    def extract_jsonc_comments(content: str) -> List[str]:
        """Extract JSONC comment content (excluding comment markers inside strings)"""
        comments: List[str] = []
        in_string = False
        escape_next = False
        i = 0
        while i < len(content):
            char = content[i]
            if escape_next:
                escape_next = False
                i += 1
                continue
            if char == "\\" and in_string:
                escape_next = True
                i += 1
                continue
            if char == '"' and not escape_next:
                in_string = not in_string
                i += 1
                continue
            if not in_string and char == "/" and i + 1 < len(content):
                next_char = content[i + 1]
                if next_char == "/":
                    j = i + 2
                    while j < len(content) and content[j] != "\n":
                        j += 1
                    comments.append(content[i:j].strip())
                    i = j
                    continue
                if next_char == "*":
                    j = i + 2
                    while j + 1 < len(content):
                        if content[j] == "*" and content[j + 1] == "/":
                            j += 2
                            break
                        j += 1
                    comments.append(content[i:j].strip())
                    i = j
                    continue
            i += 1
        return comments

    @staticmethod
    def _jsonc_skip_ws_and_comments(content: str, i: int) -> int:
        n = len(content)
        while i < n:
            ch = content[i]
            if ch in " \t\r\n":
                i += 1
                continue
            if ch == "/" and i + 1 < n:
                nxt = content[i + 1]
                if nxt == "/":
                    i += 2
                    while i < n and content[i] != "\n":
                        i += 1
                    continue
                if nxt == "*":
                    i += 2
                    while i + 1 < n:
                        if content[i] == "*" and content[i + 1] == "/":
                            i += 2
                            break
                        i += 1
                    continue
            break
        return i

    @staticmethod
    def _jsonc_parse_string_end(content: str, i: int) -> int:
        # i points to opening quote
        i += 1
        n = len(content)
        while i < n:
            ch = content[i]
            if ch == "\\":
                i += 2
                continue
            if ch == '"':
                return i + 1
            i += 1
        raise ValueError("Unterminated string in JSONC")

    @staticmethod
    def _jsonc_build_value_ranges(content: str) -> Dict[Tuple[Any, ...], Tuple[int, int]]:
        """Build JSONC value range mapping: path(tuple) -> (start, end)"""
        ranges: Dict[Tuple[Any, ...], Tuple[int, int]] = {}
        n = len(content)

        def parse_value(i: int, path: Tuple[Any, ...]) -> int:
            i = ConfigManager._jsonc_skip_ws_and_comments(content, i)
            if i >= n:
                raise ValueError("Unexpected EOF in JSONC")
            start = i
            ch = content[i]
            if ch == "{":
                i += 1
                i = ConfigManager._jsonc_skip_ws_and_comments(content, i)
                if i < n and content[i] == "}":
                    end = i + 1
                    ranges[path] = (start, end)
                    return end
                while True:
                    i = ConfigManager._jsonc_skip_ws_and_comments(content, i)
                    if i >= n or content[i] != '"':
                        raise ValueError("Expected object key string in JSONC")
                    key_end = ConfigManager._jsonc_parse_string_end(content, i)
                    key = json.loads(content[i:key_end])
                    i = ConfigManager._jsonc_skip_ws_and_comments(content, key_end)
                    if i >= n or content[i] != ":":
                        raise ValueError("Expected ':' in JSONC object")
                    i += 1
                    i = parse_value(i, path + (key,))
                    i = ConfigManager._jsonc_skip_ws_and_comments(content, i)
                    if i < n and content[i] == ",":
                        i += 1
                        continue
                    if i < n and content[i] == "}":
                        end = i + 1
                        ranges[path] = (start, end)
                        return end
                    raise ValueError("Expected ',' or '}' in JSONC object")

            if ch == "[":
                i += 1
                idx = 0
                i = ConfigManager._jsonc_skip_ws_and_comments(content, i)
                if i < n and content[i] == "]":
                    end = i + 1
                    ranges[path] = (start, end)
                    return end
                while True:
                    i = parse_value(i, path + (idx,))
                    idx += 1
                    i = ConfigManager._jsonc_skip_ws_and_comments(content, i)
                    if i < n and content[i] == ",":
                        i += 1
                        continue
                    if i < n and content[i] == "]":
                        end = i + 1
                        ranges[path] = (start, end)
                        return end
                    raise ValueError("Expected ',' or ']' in JSONC array")

            if ch == '"':
                end = ConfigManager._jsonc_parse_string_end(content, i)
                ranges[path] = (start, end)
                return end

            # number / true / false / null
            j = i
            while j < n and content[j] not in ",]} \t\r\n":
                j += 1
            ranges[path] = (start, j)
            return j

        end = parse_value(0, tuple())
        end = ConfigManager._jsonc_skip_ws_and_comments(content, end)
        if end != n:
            # Allow trailing whitespace
            tail = content[end:]
            if tail.strip():
                raise ValueError("Trailing non-whitespace content in JSONC")
        return ranges

    @staticmethod
    def _collect_leaf_changes(
        old_value: Any,
        new_value: Any,
        path: Tuple[Any, ...],
        out_changes: List[Tuple[Tuple[Any, ...], Any]],
    ) -> bool:
        """Collect leaf changes; return False if structural changes occur"""
        if isinstance(old_value, dict) and isinstance(new_value, dict):
            if set(old_value.keys()) != set(new_value.keys()):
                return False
            for key in old_value.keys():
                if not ConfigManager._collect_leaf_changes(
                    old_value[key], new_value[key], path + (key,), out_changes
                ):
                    return False
            return True

        if isinstance(old_value, list) and isinstance(new_value, list):
            if len(old_value) != len(new_value):
                return False
            for idx, (ov, nv) in enumerate(zip(old_value, new_value)):
                if not ConfigManager._collect_leaf_changes(
                    ov, nv, path + (idx,), out_changes
                ):
                    return False
            return True

        if old_value != new_value:
            out_changes.append((path, new_value))
        return True

    @staticmethod
    def patch_jsonc_in_place(original_content: str, old_data: Any, new_data: Any) -> Optional[str]:
        """When no structural changes occur, replace leaf values in-place while preserving original comments and formatting as much as possible"""
        if old_data is None:
            return None

        changes: List[Tuple[Tuple[Any, ...], Any]] = []
        if not ConfigManager._collect_leaf_changes(old_data, new_data, tuple(), changes):
            return None
        if not changes:
            return original_content

        try:
            ranges = ConfigManager._jsonc_build_value_ranges(original_content)
        except Exception:
            return None

        replacements: List[Tuple[int, int, str]] = []
        for path, new_value in changes:
            rng = ranges.get(path)
            if not rng:
                return None
            start, end = rng
            new_text = json.dumps(new_value, ensure_ascii=False)
            replacements.append((start, end, new_text))

        # Reverse-order replacement to avoid interval shifting
        patched = original_content
        for start, end, text in sorted(replacements, key=lambda x: x[0], reverse=True):
            patched = patched[:start] + text + patched[end:]
        return patched

    @staticmethod
    def save_json(path: Path, data: Dict, backup_manager=None) -> Tuple[bool, bool]:
        """
        Save in standard JSON format

        Note: If the original file is JSONC (with comments), comments will be lost after saving.
        JSONC files are automatically backed up.

        Args:
            path: Save path
            data: Data to save
            backup_manager: Backup manager instance (used for automatic JSONC backup)

        Returns:
            Tuple[bool, bool]: (save success, is JSONC file with lost comments)
        """
        jsonc_warning = False
        jsonc_comments: List[str] = []
        try:
            # Automatically back up current file before saving
            if backup_manager and path.exists():
                backup_manager.backup(path, tag="before-save")

            # Detect if file is JSONC (contains comments)
            original_content = ""
            original_data = None
            if path.exists() and ConfigManager.has_jsonc_comments(path):
                with open(path, "r", encoding="utf-8") as f:
                    original_content = f.read()
                jsonc_comments = ConfigManager.extract_jsonc_comments(original_content)
                original_data = ConfigManager._read_json(path)
                # Automatically back up JSONC file
                if backup_manager:
                    backup_manager.backup(path, tag="jsonc-auto")

            # Automatically add $schema field for oh-my-opencode config files
            if "oh-my-opencode" in str(path):
                # Create a new data copy to avoid modifying the original
                data_to_save = data.copy()
                # Add $schema field at the beginning
                schema_url = "https://raw.githubusercontent.com/code-yeongyu/oh-my-opencode/master/assets/oh-my-opencode.schema.json"
                # Use OrderedDict to ensure $schema is first
                from collections import OrderedDict

                ordered_data = OrderedDict()
                ordered_data["$schema"] = schema_url
                # Add other fields
                for key, value in data_to_save.items():
                    if key != "$schema":  # Avoid duplicates
                        ordered_data[key] = value
                data_to_save = ordered_data
            else:
                data_to_save = data

            # Write OpenCode 2 files back in their own shape
            if path.name.startswith("opencode.json") and path.exists():
                data_to_save = from_app(data_to_save, ConfigManager._read_json(path))

            path.parent.mkdir(parents=True, exist_ok=True)
            # Prefer in-place patching to preserve comments and original formatting
            if original_content and original_data is not None:
                patched_text = ConfigManager.patch_jsonc_in_place(
                    original_content, original_data, data_to_save
                )
                if patched_text is not None:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(patched_text)
                    return True, False

            # Fall back to full rewrite when in-place patching is impossible
            jsonc_warning = bool(jsonc_comments)
            json_text = json.dumps(data_to_save, indent=2, ensure_ascii=False)
            # Preserve JSONC comments as comment blocks at the top of the file to avoid "complete loss"
            if jsonc_comments:
                header_lines = [
                    "/*",
                    "ConfigCode preserved comments from previous JSONC version.",
                    "Original comment locations may change after save.",
                    "",
                ]
                for idx, comment in enumerate(jsonc_comments, start=1):
                    safe_comment = comment.replace("*/", "* /")
                    header_lines.append(f"[{idx}] {safe_comment}")
                header_lines.extend(["*/", ""])
                output_text = "\n".join(header_lines) + json_text
            else:
                output_text = json_text

            with open(path, "w", encoding="utf-8") as f:
                f.write(output_text)
            return True, jsonc_warning
        except Exception as e:
            print(f"Save failed {path}: {e}")
            return False, jsonc_warning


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

    def list_backups(self, config_name: Optional[str] = None) -> List[Dict]:
        """List all backup files, sorted by time in descending order"""
        try:
            backups = []
            for f in self.backup_dir.glob("*.bak"):
                parts = f.stem.split(".")
                if len(parts) >= 3:
                    name = parts[0]
                    timestamp = parts[1]
                    tag = parts[2] if len(parts) > 2 else "auto"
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


# ==================== CLI Export Module ====================
class CLIConfigWriter:
    """CLI Configuration Writer — Atomic write of configuration files"""

    @staticmethod
    def get_claude_dir() -> Path:
        """Get Claude configuration directory (~/.claude/)"""
        return Path.home() / ".claude"

    @staticmethod
    def get_codex_dir() -> Path:
        """Get Codex configuration directory (~/.codex/)"""
        return Path.home() / ".codex"

    @staticmethod
    def get_gemini_dir() -> Path:
        """Get Gemini configuration directory (~/.gemini/)"""
        return Path.home() / ".gemini"

    @staticmethod
    def get_cli_dir(cli_type: str) -> Path:
        """Get configuration directory based on CLI type"""
        if cli_type == "claude":
            return CLIConfigWriter.get_claude_dir()
        elif cli_type == "codex":
            return CLIConfigWriter.get_codex_dir()
        elif cli_type == "gemini":
            return CLIConfigWriter.get_gemini_dir()
        else:
            raise ValueError(f"Unknown CLI type: {cli_type}")

    def atomic_write_json(self, path: Path, data: Dict) -> None:
        """Atomically write a JSON file

        1. Write to a temporary file (path.tmp.timestamp)
        2. Validate JSON format
        3. Atomically replace the original file via rename

        Raises:
            ConfigWriteError: Raised if writing fails
        """
        # Ensure parent directories exist
        path.parent.mkdir(parents=True, exist_ok=True)

        # Generate temporary file path
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        temp_path = path.parent / f"{path.name}.tmp.{timestamp}"

        try:
            # Write to temporary file
            with open(temp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)

            # Validate written JSON format
            with open(temp_path, "r", encoding="utf-8") as f:
                json.load(f)

            # Atomic replacement (on Windows, delete target file first)
            if sys.platform == "win32" and path.exists():
                path.unlink()
            temp_path.rename(path)

        except json.JSONDecodeError as e:
            if temp_path.exists():
                temp_path.unlink()
            raise ConfigWriteError(path, f"JSON format validation failed: {e}")
        except Exception as e:
            if temp_path.exists():
                temp_path.unlink()
            raise ConfigWriteError(path, str(e))

    def atomic_write_text(self, path: Path, content: str) -> None:
        """Atomically write a text file (for TOML/.env)

        Raises:
            ConfigWriteError: Raised if writing fails
        """
        # Ensure parent directories exist
        path.parent.mkdir(parents=True, exist_ok=True)

        # Generate temporary file path
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        temp_path = path.parent / f"{path.name}.tmp.{timestamp}"

        try:
            # Write to temporary file
            with open(temp_path, "w", encoding="utf-8") as f:
                f.write(content)

            # Atomic replacement
            if sys.platform == "win32" and path.exists():
                path.unlink()
            temp_path.rename(path)

        except Exception as e:
            if temp_path.exists():
                temp_path.unlink()
            raise ConfigWriteError(path, str(e))

    def set_file_permissions(self, path: Path, mode: int = 0o600) -> None:
        """Set file permissions (Unix only)

        Args:
            path: File path
            mode: Permission mode, default 600 (owner read/write only)
        """
        if sys.platform != "win32" and path.exists():
            try:
                path.chmod(mode)
            except Exception as e:
                print(f"Failed to set file permissions ({path}): {e}")

    def write_claude_settings(self, config: Dict, merge: bool = True) -> None:
        """Write to Claude settings.json

        Args:
            config: Configuration to write (must include 'env' field)
            merge: Whether to merge with existing config (preserving non-env fields)
        """
        settings_path = self.get_claude_dir() / "settings.json"

        if merge and settings_path.exists():
            try:
                with open(settings_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                # Merge config: preserve existing fields, update only 'env'
                existing["env"] = config.get("env", {})
                config = existing
            except (json.JSONDecodeError, Exception):
                # Existing file is invalid; overwrite directly
                pass

        self.atomic_write_json(settings_path, config)

    def write_codex_auth(self, auth: Dict) -> None:
        """Write Codex auth.json"""
        auth_path = self.get_codex_dir() / "auth.json"
        self.atomic_write_json(auth_path, auth)

    def write_codex_config(self, config_toml: str, merge: bool = True) -> None:
        """Write Codex config.toml

        Args:
            config_toml: TOML-formatted configuration string
            merge: Whether to retain existing MCP configuration, etc.
        """
        config_path = self.get_codex_dir() / "config.toml"

        if merge and config_path.exists():
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    existing_content = f.read()
                # Simple merge: retain [mcp] section
                mcp_section = self._extract_toml_section(existing_content, "mcp")
                if mcp_section:
                    config_toml = config_toml.rstrip() + "\n\n" + mcp_section
            except Exception:
                pass

        self.atomic_write_text(config_path, config_toml)

    def _extract_toml_section(self, content: str, section_name: str) -> Optional[str]:
        """Extract specified section from TOML content"""
        lines = content.split("\n")
        result = []
        in_section = False

        for line in lines:
            stripped = line.strip()
            if stripped.startswith(f"[{section_name}"):
                in_section = True
                result.append(line)
            elif in_section:
                if stripped.startswith("[") and not stripped.startswith(
                    f"[{section_name}"
                ):
                    break
                result.append(line)

        return "\n".join(result) if result else None

    def write_gemini_env(self, env_map: Dict[str, str]) -> None:
        """Write Gemini .env file

        Format: KEY=VALUE (one per line)
        """
        env_path = self.get_gemini_dir() / ".env"

        # Generate .env content
        lines = [f"{key}={value}" for key, value in env_map.items()]
        content = "\n".join(lines) + "\n"

        self.atomic_write_text(env_path, content)

        # Set file permissions (Unix: 600)
        self.set_file_permissions(env_path, 0o600)

    def write_gemini_settings(self, security_config: Dict, merge: bool = True) -> None:
        """Write Gemini settings.json

        Args:
            security_config: security.auth.selectedType configuration
            merge: Whether to retain existing mcpServers and other fields
        """
        settings_path = self.get_gemini_dir() / "settings.json"

        config = {"security": security_config.get("security", security_config)}

        if merge and settings_path.exists():
            try:
                with open(settings_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                # Merge configuration: retain mcpServers and other fields
                for key, value in existing.items():
                    if key != "security":
                        config[key] = value
                # Deep merge security fields
                if "security" in existing:
                    existing_security = existing["security"]
                    new_security = config.get("security", {})
                    for key, value in existing_security.items():
                        if key not in new_security:
                            new_security[key] = value
                    config["security"] = new_security
            except (json.JSONDecodeError, Exception):
                pass

        self.atomic_write_json(settings_path, config)


class CLIBackupManager:
    """CLI configuration backup manager"""

    BACKUP_DIR = Path.home() / ".opencode-backup"
    MAX_BACKUPS = 5

    def __init__(self):
        self.backup_dir = self.BACKUP_DIR
        self.backup_dir.mkdir(parents=True, exist_ok=True)

    def create_backup(self, cli_type: str) -> Optional[Path]:
        """Create a configuration backup for the specified CLI tool.

        Args:
            cli_type: "claude" | "codex" | "gemini"

        Returns:
            Backup directory path, e.g., ~/.opencode-backup/claude_20250119_143052/

        Raises:
            BackupError: Raised if backup fails.
        """
        try:
            cli_dir = CLIConfigWriter.get_cli_dir(cli_type)
            if not cli_dir.exists():
                return None

            # Create backup directory
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = self.backup_dir / f"{cli_type}_{timestamp}"
            backup_path.mkdir(parents=True, exist_ok=True)

            # Copy all configuration files
            files_backed_up = []
            for item in cli_dir.iterdir():
                if item.is_file():
                    dest = backup_path / item.name
                    shutil.copy2(item, dest)
                    files_backed_up.append(item.name)

            if not files_backed_up:
                # No files need backup; remove empty directory
                backup_path.rmdir()
                return None

            # Clean up old backups
            self.cleanup_old_backups(cli_type)

            return backup_path

        except Exception as e:
            raise BackupError(cli_type, str(e))

    def restore_backup(self, backup_path: Path, cli_type: str) -> bool:
        """Restore configuration from a backup.

        Args:
            backup_path: Backup directory path
            cli_type: CLI type

        Returns:
            Whether restoration succeeded

        Raises:
            RestoreError: Raised if restoration fails.
        """
        try:
            if not backup_path.exists():
                raise RestoreError(backup_path, "Backup directory does not exist")

            cli_dir = CLIConfigWriter.get_cli_dir(cli_type)
            cli_dir.mkdir(parents=True, exist_ok=True)

            # First, back up current configuration
            self.create_backup(cli_type)

            # Restore backup files
            for item in backup_path.iterdir():
                if item.is_file():
                    dest = cli_dir / item.name
                    shutil.copy2(item, dest)

            return True

        except RestoreError:
            raise
        except Exception as e:
            raise RestoreError(backup_path, str(e))

    def list_backups(self, cli_type: str) -> List[BackupInfo]:
        """List all backups for the specified CLI tool.

        Args:
            cli_type: CLI type

        Returns:
            List of backup info, sorted by time in descending order.
        """
        backups = []
        prefix = f"{cli_type}_"

        try:
            for item in self.backup_dir.iterdir():
                if item.is_dir() and item.name.startswith(prefix):
                    # Parse timestamp
                    timestamp_str = item.name[len(prefix) :]
                    try:
                        created_at = datetime.strptime(timestamp_str, "%Y%m%d_%H%M%S")
                    except ValueError:
                        continue

                    # Get backup file list
                    files = [f.name for f in item.iterdir() if f.is_file()]

                    backups.append(
                        BackupInfo(
                            path=item,
                            cli_type=cli_type,
                            created_at=created_at,
                            files=files,
                        )
                    )

            # Sort by time in descending order
            backups.sort(key=lambda x: x.created_at, reverse=True)

        except Exception as e:
            print(f"Failed to list backups: {e}")

        return backups

    def cleanup_old_backups(self, cli_type: str) -> None:
        """Clean up old backups, keeping only the most recent MAX_BACKUPS.

        Args:
            cli_type: CLI type
        """
        backups = self.list_backups(cli_type)

        # Delete old backups exceeding the limit
        for backup in backups[self.MAX_BACKUPS :]:
            try:
                shutil.rmtree(backup.path)
            except Exception as e:
                print(f"Failed to delete old backup ({backup.path}): {e}")


class CLIConfigGenerator:
    """CLI configuration generator - Convert OpenCode configuration to various CLI tool formats"""

    def generate_claude_config(self, provider: Dict, model: str = None) -> Dict:
        """Generate Claude Code settings.json configuration.

        Args:
            provider: OpenCode Provider configuration, containing baseURL and apiKey
            model: Default model ID; if None or empty string, ANTHROPIC_MODEL is omitted

        Returns:
            Claude settings.json configuration dictionary
        """
        base_url = provider.get("baseURL", "") or provider.get("options", {}).get(
            "baseURL", ""
        )
        api_key = provider.get("apiKey", "") or provider.get("options", {}).get(
            "apiKey", ""
        )

        env = {
            "ANTHROPIC_BASE_URL": base_url,
            "ANTHROPIC_AUTH_TOKEN": api_key,
        }

        # Add only when model has a value
        if model:
            env["ANTHROPIC_MODEL"] = model

        # Add model mapping (if available)
        model_mappings = provider.get("modelMappings", {})
        if model_mappings.get("haiku"):
            env["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = model_mappings["haiku"]
        if model_mappings.get("sonnet"):
            env["ANTHROPIC_DEFAULT_SONNET_MODEL"] = model_mappings["sonnet"]
        if model_mappings.get("opus"):
            env["ANTHROPIC_DEFAULT_OPUS_MODEL"] = model_mappings["opus"]

        return {"env": env}

    def generate_codex_auth(self, provider: Dict) -> Dict:
        """Generate Codex auth.json configuration.

        Args:
            provider: OpenCode Provider configuration

        Returns:
            Codex auth.json configuration dictionary
        """
        api_key = provider.get("apiKey", "") or provider.get("options", {}).get(
            "apiKey", ""
        )
        return {"OPENAI_API_KEY": api_key}

    def generate_codex_config(self, provider: Dict, model: str) -> str:
        """Generate Codex config.toml configuration.

        Args:
            provider: OpenCode Provider configuration
            model: Default model ID

        Returns:
            TOML-formatted configuration string
        """
        base_url = provider.get("baseURL", "") or provider.get("options", {}).get(
            "baseURL", ""
        )

        # Ensure base_url ends with /v1
        if base_url and not base_url.rstrip("/").endswith("/v1"):
            base_url = base_url.rstrip("/") + "/v1"

        provider_name = provider.get("name", "newapi")

        lines = [
            f'model_provider = "{provider_name}"',
            f'model = "{model}"',
            'model_reasoning_effort = "high"',
            "disable_response_storage = true",
            "",
            f"[model_providers.{provider_name}]",
            f'name = "{provider_name}"',
            f'base_url = "{base_url}"',
            'wire_api = "responses"',
            "requires_openai_auth = true",
        ]

        return "\n".join(lines) + "\n"

    def generate_gemini_env(self, provider: Dict, model: str) -> Dict[str, str]:
        """Generate Gemini .env configuration

        Args:
            provider: OpenCode Provider configuration
            model: Default model ID

        Returns:
            Dictionary of environment variables
        """
        base_url = provider.get("baseURL", "") or provider.get("options", {}).get(
            "baseURL", ""
        )
        api_key = provider.get("apiKey", "") or provider.get("options", {}).get(
            "apiKey", ""
        )

        return {
            "GOOGLE_GEMINI_BASE_URL": base_url,
            "GEMINI_API_KEY": api_key,
            "GEMINI_MODEL": model,
        }

    def generate_gemini_settings(self, auth_type: str = "gemini-api-key") -> Dict:
        """Generate security configuration for Gemini settings.json

        Args:
            auth_type: Authentication type, default "gemini-api-key"

        Returns:
            security configuration dictionary
        """
        return {"security": {"auth": {"selectedType": auth_type}}}


class CLIExportManager:
    """CLI Tool Export Manager"""

    def __init__(self):
        self.config_generator = CLIConfigGenerator()
        self.config_writer = CLIConfigWriter()
        self.backup_manager = CLIBackupManager()

    def detect_cli_tools(self) -> Dict[str, CLIToolStatus]:
        """Detect installed CLI tools

        Returns:
            Dictionary {cli_type: CLIToolStatus}
        """
        result = {}

        for cli_type in ["claude", "codex", "gemini"]:
            cli_dir = CLIConfigWriter.get_cli_dir(cli_type)
            installed = cli_dir.exists()

            # Check if configuration file exists
            has_config = False
            if installed:
                if cli_type == "claude":
                    has_config = (cli_dir / "settings.json").exists()
                elif cli_type == "codex":
                    has_config = (cli_dir / "config.toml").exists() or (
                        cli_dir / "auth.json"
                    ).exists()
                elif cli_type == "gemini":
                    has_config = (cli_dir / "settings.json").exists() or (
                        cli_dir / ".env"
                    ).exists()

            result[cli_type] = CLIToolStatus(
                cli_type=cli_type,
                installed=installed,
                config_dir=cli_dir if installed else None,
                has_config=has_config,
                version=None,  # Version detection not yet implemented
            )

        return result

    def validate_provider(self, provider: Dict) -> ValidationResult:
        """Validate Provider configuration completeness

        Args:
            provider: OpenCode Provider configuration

        Returns:
            ValidationResult
        """
        errors = []
        warnings = []

        # Check baseURL
        base_url = provider.get("baseURL", "") or provider.get("options", {}).get(
            "baseURL", ""
        )
        if not base_url or not base_url.strip():
            errors.append("Missing API URL (baseURL)")

        # Check apiKey
        api_key = provider.get("apiKey", "") or provider.get("options", {}).get(
            "apiKey", ""
        )
        if not api_key or not api_key.strip():
            errors.append("Missing API Key (apiKey)")

        # Check Model configuration
        models = provider.get("models", {})
        if not models:
            warnings.append("No models configured")

        if errors:
            return ValidationResult.failure(errors, warnings)
        return ValidationResult(valid=True, errors=[], warnings=warnings)

    def export_to_claude(self, provider: Dict, model: str) -> ExportResult:
        """Export to Claude Code

        Args:
            provider: OpenCode Provider configuration
            model: Default model ID

        Returns:
            ExportResult
        """
        cli_type = "claude"
        backup_path = None

        try:
            # Validate Provider
            validation = self.validate_provider(provider)
            if not validation.valid:
                return ExportResult.fail(cli_type, "; ".join(validation.errors))

            # Create backup
            backup_path = self.backup_manager.create_backup(cli_type)

            # Generate configuration
            config = self.config_generator.generate_claude_config(provider, model)

            # Write configuration
            self.config_writer.write_claude_settings(config)

            settings_path = CLIConfigWriter.get_claude_dir() / "settings.json"
            return ExportResult.ok(cli_type, [settings_path], backup_path)

        except CLIExportError as e:
            return ExportResult.fail(cli_type, str(e), backup_path)
        except Exception as e:
            return ExportResult.fail(cli_type, f"Export failed: {e}", backup_path)

    def export_to_codex(self, provider: Dict, model: str) -> ExportResult:
        """Export to Codex CLI

        Args:
            provider: OpenCode Provider configuration
            model: Default model ID

        Returns:
            ExportResult
        """
        cli_type = "codex"
        backup_path = None

        try:
            # Validate Provider
            validation = self.validate_provider(provider)
            if not validation.valid:
                return ExportResult.fail(cli_type, "; ".join(validation.errors))

            # Create backup
            backup_path = self.backup_manager.create_backup(cli_type)

            # Generate configuration
            auth = self.config_generator.generate_codex_auth(provider)
            config_toml = self.config_generator.generate_codex_config(provider, model)

            # Write configuration
            self.config_writer.write_codex_auth(auth)
            self.config_writer.write_codex_config(config_toml)

            codex_dir = CLIConfigWriter.get_codex_dir()
            return ExportResult.ok(
                cli_type,
                [codex_dir / "auth.json", codex_dir / "config.toml"],
                backup_path,
            )

        except CLIExportError as e:
            return ExportResult.fail(cli_type, str(e), backup_path)
        except Exception as e:
            return ExportResult.fail(cli_type, f"Export failed: {e}", backup_path)

    def export_to_gemini(self, provider: Dict, model: str) -> ExportResult:
        """Export to Gemini CLI

        Args:
            provider: OpenCode Provider configuration
            model: Default model ID

        Returns:
            ExportResult
        """
        cli_type = "gemini"
        backup_path = None

        try:
            # Validate Provider
            validation = self.validate_provider(provider)
            if not validation.valid:
                return ExportResult.fail(cli_type, "; ".join(validation.errors))

            # Create backup
            backup_path = self.backup_manager.create_backup(cli_type)

            # Generate configuration
            env_map = self.config_generator.generate_gemini_env(provider, model)
            settings = self.config_generator.generate_gemini_settings()

            # Write configuration
            self.config_writer.write_gemini_env(env_map)
            self.config_writer.write_gemini_settings(settings)

            gemini_dir = CLIConfigWriter.get_gemini_dir()
            return ExportResult.ok(
                cli_type,
                [gemini_dir / ".env", gemini_dir / "settings.json"],
                backup_path,
            )

        except CLIExportError as e:
            return ExportResult.fail(cli_type, str(e), backup_path)
        except Exception as e:
            return ExportResult.fail(cli_type, f"Export failed: {e}", backup_path)

    def batch_export(
        self, provider: Dict, models: Dict[str, str], targets: List[str]
    ) -> BatchExportResult:
        """Batch export to multiple CLI tools

        Args:
            provider: OpenCode Provider configuration
            models: Dictionary {cli_type: model_id}
            targets: List of CLI types to export to

        Returns:
            BatchExportResult
        """
        results = []

        for cli_type in targets:
            model = models.get(cli_type, "")

            try:
                if cli_type == "claude":
                    result = self.export_to_claude(provider, model)
                elif cli_type == "codex":
                    result = self.export_to_codex(provider, model)
                elif cli_type == "gemini":
                    result = self.export_to_gemini(provider, model)
                else:
                    result = ExportResult.fail(cli_type, f"Unknown CLI type: {cli_type}")
            except Exception as e:
                result = ExportResult.fail(cli_type, f"Export exception: {e}")

            results.append(result)

        successful = sum(1 for r in results if r.success)
        failed = len(results) - successful

        return BatchExportResult(
            total=len(results), successful=successful, failed=failed, results=results
        )

    def validate_exported_config(self, cli_type: str) -> ValidationResult:
        """Validate exported configuration

        Args:
            cli_type: CLI type

        Returns:
            ValidationResult
        """
        errors = []
        warnings = []

        cli_dir = CLIConfigWriter.get_cli_dir(cli_type)

        if cli_type == "claude":
            settings_path = cli_dir / "settings.json"
            if not settings_path.exists():
                errors.append("settings.json file does not exist")
            else:
                try:
                    with open(settings_path, "r", encoding="utf-8") as f:
                        config = json.load(f)
                    if "env" not in config:
                        errors.append("settings.json missing 'env' field")
                    else:
                        env = config["env"]
                        if "ANTHROPIC_BASE_URL" not in env:
                            errors.append("Missing ANTHROPIC_BASE_URL")
                        if "ANTHROPIC_AUTH_TOKEN" not in env:
                            errors.append("Missing ANTHROPIC_AUTH_TOKEN")
                except json.JSONDecodeError as e:
                    errors.append(f"settings.json format error: {e}")
                except Exception as e:
                    errors.append(f"Failed to read settings.json: {e}")

        elif cli_type == "codex":
            auth_path = cli_dir / "auth.json"
            config_path = cli_dir / "config.toml"

            if not auth_path.exists():
                errors.append("auth.json file does not exist")
            else:
                try:
                    with open(auth_path, "r", encoding="utf-8") as f:
                        auth = json.load(f)
                    if "OPENAI_API_KEY" not in auth:
                        errors.append("auth.json missing OPENAI_API_KEY")
                except json.JSONDecodeError as e:
                    errors.append(f"auth.json format error: {e}")
                except Exception as e:
                    errors.append(f"Failed to read auth.json: {e}")

            if not config_path.exists():
                errors.append("config.toml file does not exist")
            else:
                try:
                    with open(config_path, "r", encoding="utf-8") as f:
                        content = f.read()
                    if "model_provider" not in content:
                        errors.append("config.toml missing model_provider")
                    if "model =" not in content:
                        errors.append("config.toml missing model")
                except Exception as e:
                    errors.append(f"Failed to read config.toml: {e}")

        elif cli_type == "gemini":
            env_path = cli_dir / ".env"
            settings_path = cli_dir / "settings.json"

            if not env_path.exists():
                errors.append(".env file does not exist")
            else:
                try:
                    with open(env_path, "r", encoding="utf-8") as f:
                        content = f.read()
                    if "GEMINI_API_KEY" not in content:
                        errors.append(".env is missing GEMINI_API_KEY")
                    if "GOOGLE_GEMINI_BASE_URL" not in content:
                        errors.append(".env is missing GOOGLE_GEMINI_BASE_URL")
                except Exception as e:
                    errors.append(f"Failed to read .env: {e}")

            if not settings_path.exists():
                warnings.append("settings.json file does not exist")
            else:
                try:
                    with open(settings_path, "r", encoding="utf-8") as f:
                        config = json.load(f)
                    if "security" not in config:
                        warnings.append("settings.json is missing security field")
                except json.JSONDecodeError as e:
                    errors.append(f"settings.json format error: {e}")
                except Exception as e:
                    errors.append(f"Failed to read settings.json: {e}")

        if errors:
            return ValidationResult.failure(errors, warnings)
        return ValidationResult(valid=True, errors=[], warnings=warnings)


class ConfigValidator:
    """Config file validator - checks if OpenCode config format is correct"""

    @staticmethod
    def _is_blank(value: Any) -> bool:
        if value is None:
            return True
        if isinstance(value, str):
            return value.strip() == ""
        return False

    # Required Provider fields
    PROVIDER_REQUIRED_FIELDS = ["npm", "options"]
    # Required Provider options fields
    PROVIDER_OPTIONS_REQUIRED = ["baseURL", "apiKey"]
    # Recommended Model fields
    MODEL_RECOMMENDED_FIELDS = ["name", "limit"]
    # Required Oh My OpenCode fields
    OHMY_AGENT_REQUIRED_FIELDS = ["model"]
    OHMY_CATEGORY_REQUIRED_FIELDS = ["model"]
    # Valid npm packages
    VALID_NPM_PACKAGES = [
        "@ai-sdk/anthropic",
        "@ai-sdk/openai",
        "@ai-sdk/openai-compatible",
        "@ai-sdk/google",
        "@ai-sdk/azure",
        "@ai-sdk/amazon-bedrock",
        "@ai-sdk/google-vertex",
        "@ai-sdk/mistral",
        "@ai-sdk/xai",
        "@ai-sdk/togetherai",
        "@ai-sdk/cohere",
        "@ai-sdk/deepseek",
    ]

    @staticmethod
    def validate_opencode_config(config: Dict) -> List[Dict]:
        """
        Validate OpenCode configuration file
        Returns list of issues: [{"level": "error/warning", "path": "provider.xxx", "message": "..."}]
        """
        issues = []

        # Distinguish None from empty dict
        if config is None:
            issues.append(
                {
                    "level": "error",
                    "path": "root",
                    "message": "Configuration file cannot be parsed or read",
                }
            )
            return issues

        if not isinstance(config, dict):
            issues.append(
                {"level": "error", "path": "root", "message": "Configuration root must be an object type"}
            )
            return issues

        # Treat empty config as warning (not error)
        if not config or config == {}:
            issues.append(
                {
                    "level": "warning",
                    "path": "root",
                    "message": "Configuration is empty; no Provider has been added yet",
                }
            )
            return issues

        # Validate $schema
        schema = config.get("$schema")
        if schema != "https://opencode.ai/config.json":
            issues.append(
                {
                    "level": "warning",
                    "path": "$schema",
                    "message": "It is recommended to set $schema to https://opencode.ai/config.json",
                }
            )

        # Validate provider section
        providers = config.get("provider", {})
        if not providers:
            issues.append(
                {
                    "level": "warning",
                    "path": "provider",
                    "message": "No Provider configured",
                }
            )
        if not isinstance(providers, dict):
            issues.append(
                {
                    "level": "error",
                    "path": "provider",
                    "message": "provider must be an object type",
                }
            )
            return issues

        for provider_name, provider_data in providers.items():
            provider_path = f"provider.{provider_name}"

            # Check if provider value is a dict
            if not isinstance(provider_data, dict):
                issues.append(
                    {
                        "level": "error",
                        "path": provider_path,
                        "message": f"The value of Provider '{provider_name}' must be an object, currently {type(provider_data).__name__}",
                    }
                )
                continue

            # Check required fields
            for field in ConfigValidator.PROVIDER_REQUIRED_FIELDS:
                if field not in provider_data:
                    issues.append(
                        {
                            "level": "error",
                            "path": f"{provider_path}.{field}",
                            "message": f"Provider '{provider_name}' is missing required field '{field}'",
                        }
                    )
                elif ConfigValidator._is_blank(provider_data.get(field)):
                    issues.append(
                        {
                            "level": "error",
                            "path": f"{provider_path}.{field}",
                            "message": f"Provider '{provider_name}' has empty '{field}'",
                        }
                    )

            # Check if npm package is valid
            npm = provider_data.get("npm", "")
            if npm and npm not in ConfigValidator.VALID_NPM_PACKAGES:
                issues.append(
                    {
                        "level": "warning",
                        "path": f"{provider_path}.npm",
                        "message": f"Provider '{provider_name}' npm package '{npm}' is not in the known list",
                    }
                )

            # Check options
            options = provider_data.get("options", {})
            if not isinstance(options, dict):
                issues.append(
                    {
                        "level": "error",
                        "path": f"{provider_path}.options",
                        "message": f"Provider '{provider_name}' options must be an object",
                    }
                )
            else:
                for opt_field in ConfigValidator.PROVIDER_OPTIONS_REQUIRED:
                    if opt_field not in options:
                        issues.append(
                            {
                                "level": "warning",
                                "path": f"{provider_path}.options.{opt_field}",
                                "message": f"Provider '{provider_name}' options is missing '{opt_field}'",
                            }
                        )
                    elif ConfigValidator._is_blank(options.get(opt_field)):
                        issues.append(
                            {
                                "level": "warning",
                                "path": f"{provider_path}.options.{opt_field}",
                                "message": f"Provider '{provider_name}' options.{opt_field} is empty",
                            }
                        )

            # Check models
            models = provider_data.get("models", {})
            if not isinstance(models, dict):
                issues.append(
                    {
                        "level": "error",
                        "path": f"{provider_path}.models",
                        "message": f"Provider '{provider_name}' models must be an object",
                    }
                )
            else:
                if not models:
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{provider_path}.models",
                            "message": f"Provider '{provider_name}' has no models configured",
                        }
                    )
                for model_id, model_data in models.items():
                    model_path = f"{provider_path}.models.{model_id}"
                    if ConfigValidator._is_blank(model_id):
                        issues.append(
                            {
                                "level": "error",
                                "path": model_path,
                                "message": f"Provider '{provider_name}' has empty model ID",
                            }
                        )
                        continue
                    if not isinstance(model_data, dict):
                        issues.append(
                            {
                                "level": "error",
                                "path": model_path,
                                "message": f"Model '{model_id}' value must be an object",
                            }
                        )
                        continue

                    # Check limit field
                    limit = model_data.get("limit", {})
                    if not isinstance(limit, dict):
                        issues.append(
                            {
                                "level": "warning",
                                "path": f"{model_path}.limit",
                                "message": f"Model '{model_id}' limit should be an object",
                            }
                        )
                    elif limit:
                        context = limit.get("context")
                        output = limit.get("output")
                        if context is not None and not isinstance(context, int):
                            issues.append(
                                {
                                    "level": "warning",
                                    "path": f"{model_path}.limit.context",
                                    "message": f"Model '{model_id}' context should be an integer",
                                }
                            )
                        if output is not None and not isinstance(output, int):
                            issues.append(
                                {
                                    "level": "warning",
                                    "path": f"{model_path}.limit.output",
                                    "message": f"Model '{model_id}' output should be an integer",
                                }
                            )

        # Validate mcp section
        mcp = config.get("mcp", {})
        if mcp and not isinstance(mcp, dict):
            issues.append(
                {"level": "error", "path": "mcp", "message": "mcp must be an object type"}
            )
        elif isinstance(mcp, dict):
            for mcp_name, mcp_data in mcp.items():
                mcp_path = f"mcp.{mcp_name}"
                if not isinstance(mcp_data, dict):
                    issues.append(
                        {
                            "level": "error",
                            "path": mcp_path,
                            "message": f"MCP '{mcp_name}' value must be an object",
                        }
                    )
                    continue

                mcp_type = mcp_data.get("type")
                if mcp_type == "local" and "command" not in mcp_data:
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{mcp_path}.command",
                            "message": f"Local MCP '{mcp_name}' is missing the 'command' field",
                        }
                    )
                elif mcp_type == "remote" and "url" not in mcp_data:
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{mcp_path}.url",
                            "message": f"Remote MCP '{mcp_name}' is missing the 'url' field",
                        }
                    )

        # Validate agent section
        agent = config.get("agent", {})
        if agent and not isinstance(agent, dict):
            issues.append(
                {"level": "error", "path": "agent", "message": "agent must be an object type"}
            )

        return issues

    @staticmethod
    def validate_ohmyopencode_config(config: Dict) -> List[Dict]:
        """
        Validate Oh My OpenCode configuration file
        Returns list of issues: [{"level": "error/warning", "path": "agents.xxx", "message": "..."}]
        """
        issues = []
        if not config:
            issues.append(
                {"level": "error", "path": "root", "message": "Configuration file is empty or cannot be parsed"}
            )
            return issues
        if not isinstance(config, dict):
            issues.append(
                {"level": "error", "path": "root", "message": "Configuration root must be an object type"}
            )
            return issues

        agents = config.get("agents", {})
        if not agents:
            issues.append(
                {"level": "warning", "path": "agents", "message": "No Agent configured"}
            )
        if agents and not isinstance(agents, dict):
            issues.append(
                {"level": "error", "path": "agents", "message": "agents must be an object type"}
            )
            return issues

        if isinstance(agents, dict):
            for agent_name, agent_data in agents.items():
                agent_path = f"agents.{agent_name}"
                if ConfigValidator._is_blank(agent_name):
                    issues.append(
                        {
                            "level": "error",
                            "path": agent_path,
                            "message": "Agent name is empty",
                        }
                    )
                    continue
                if not isinstance(agent_data, dict):
                    issues.append(
                        {
                            "level": "error",
                            "path": agent_path,
                            "message": f"The value of Agent '{agent_name}' must be an object",
                        }
                    )
                    continue
                for field in ConfigValidator.OHMY_AGENT_REQUIRED_FIELDS:
                    if field not in agent_data:
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{agent_path}.{field}",
                                "message": f"Agent '{agent_name}' is missing required field '{field}'",
                            }
                        )
                    elif ConfigValidator._is_blank(agent_data.get(field)):
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{agent_path}.{field}",
                                "message": f"Agent '{agent_name}' has empty '{field}'",
                            }
                        )
                if "description" in agent_data and ConfigValidator._is_blank(
                    agent_data.get("description")
                ):
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{agent_path}.description",
                            "message": f"Agent '{agent_name}' has empty description",
                        }
                    )

        categories = config.get("categories", {})
        if not categories:
            issues.append(
                {
                    "level": "warning",
                    "path": "categories",
                    "message": "No Category configured",
                }
            )
        if categories and not isinstance(categories, dict):
            issues.append(
                {
                    "level": "error",
                    "path": "categories",
                    "message": "categories must be an object type",
                }
            )
            return issues

        if isinstance(categories, dict):
            for category_name, category_data in categories.items():
                category_path = f"categories.{category_name}"
                if ConfigValidator._is_blank(category_name):
                    issues.append(
                        {
                            "level": "error",
                            "path": category_path,
                            "message": "Category name is empty",
                        }
                    )
                    continue
                if not isinstance(category_data, dict):
                    issues.append(
                        {
                            "level": "error",
                            "path": category_path,
                            "message": f"The value of Category '{category_name}' must be an object",
                        }
                    )
                    continue
                for field in ConfigValidator.OHMY_CATEGORY_REQUIRED_FIELDS:
                    if field not in category_data:
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{category_path}.{field}",
                                "message": f"Category '{category_name}' is missing required field '{field}'",
                            }
                        )
                    elif ConfigValidator._is_blank(category_data.get(field)):
                        issues.append(
                            {
                                "level": "error",
                                "path": f"{category_path}.{field}",
                                "message": f"Category '{category_name}' has empty '{field}'",
                            }
                        )

                temperature = category_data.get("temperature")
                if temperature is not None and not isinstance(
                    temperature, (int, float)
                ):
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{category_path}.temperature",
                            "message": f"Category '{category_name}' temperature must be a number",
                        }
                    )
                if "description" in category_data and ConfigValidator._is_blank(
                    category_data.get("description")
                ):
                    issues.append(
                        {
                            "level": "warning",
                            "path": f"{category_path}.description",
                            "message": f"Category '{category_name}' has empty description",
                        }
                    )

        return issues

    @staticmethod
    def fix_provider_structure(config: Dict) -> Tuple[Dict, List[str]]:
        """
        Fix Provider structure issues
        Returns: (fixed config, list of fix logs)
        """
        fixes = []
        if not config:
            return config, fixes

        providers = config.get("provider", {})
        if not isinstance(providers, dict):
            return config, fixes

        fixed_providers = {}
        for provider_name, provider_data in providers.items():
            if not isinstance(provider_data, dict):
                fixes.append(f"Skipping invalid Provider '{provider_name}' (value is not an object)")
                continue

            # Ensure required fields exist
            fixed_provider = dict(provider_data)

            # Ensure npm field exists
            if "npm" not in fixed_provider:
                fixed_provider["npm"] = "@ai-sdk/openai"
                fixes.append(f"Provider '{provider_name}': Adding default npm field")

            # Ensure options field exists and is an object
            if "options" not in fixed_provider or not isinstance(
                fixed_provider.get("options"), dict
            ):
                fixed_provider["options"] = fixed_provider.get("options", {})
                if not isinstance(fixed_provider["options"], dict):
                    fixed_provider["options"] = {}
                fixes.append(f"Provider '{provider_name}': Fixing options field")

            # Ensure options contains baseURL and apiKey
            if "baseURL" not in fixed_provider["options"]:
                fixed_provider["options"]["baseURL"] = ""
                fixes.append(f"Provider '{provider_name}': Adding empty baseURL")
            if "apiKey" not in fixed_provider["options"]:
                fixed_provider["options"]["apiKey"] = ""
                fixes.append(f"Provider '{provider_name}': Adding empty apiKey")

            # Ensure models field exists and is an object
            if "models" not in fixed_provider:
                fixed_provider["models"] = {}
                fixes.append(f"Provider '{provider_name}': Adding empty models field")
            elif not isinstance(fixed_provider.get("models"), dict):
                fixed_provider["models"] = {}
                fixes.append(f"Provider '{provider_name}': Fixing models field to be an object")

            # Normalize models.limit to avoid writing limit: {} which triggers upstream validation failure
            for model_id, model_cfg in list(fixed_provider.get("models", {}).items()):
                if not isinstance(model_cfg, dict):
                    continue
                if "limit" not in model_cfg:
                    continue

                limit = model_cfg.get("limit")
                if not isinstance(limit, dict):
                    model_cfg.pop("limit", None)
                    fixes.append(
                        f"Provider '{provider_name}' Model '{model_id}': Removed invalid limit"
                    )
                    continue

                normalized_limit = {}
                if isinstance(limit.get("context"), int):
                    normalized_limit["context"] = limit["context"]
                if isinstance(limit.get("output"), int):
                    normalized_limit["output"] = limit["output"]

                if normalized_limit:
                    model_cfg["limit"] = normalized_limit
                else:
                    model_cfg.pop("limit", None)
                    fixes.append(
                        f"Provider '{provider_name}' Model '{model_id}': Removed empty limit"
                    )

            # Normalize field order: npm, name, options, models
            ordered_provider = {}
            if "npm" in fixed_provider:
                ordered_provider["npm"] = fixed_provider["npm"]
            if "name" in fixed_provider:
                ordered_provider["name"] = fixed_provider["name"]
            if "options" in fixed_provider:
                ordered_provider["options"] = fixed_provider["options"]
            if "models" in fixed_provider:
                ordered_provider["models"] = fixed_provider["models"]
            # Preserve other fields
            for k, v in fixed_provider.items():
                if k not in ordered_provider:
                    ordered_provider[k] = v

            fixed_providers[provider_name] = ordered_provider

        config["provider"] = fixed_providers
        return config, fixes

    @staticmethod
    def get_issues_summary(issues: List[Dict]) -> str:
        """Generate issue summary"""
        errors = [i for i in issues if i["level"] == "error"]
        warnings = [i for i in issues if i["level"] == "warning"]

        lines = []
        if errors:
            lines.append(f"[ERROR] {len(errors)} error(s):")
            for e in errors[:5]:  # Max 5 items displayed
                lines.append(f"  • {e['message']}")
            if len(errors) > 5:
                lines.append(f"  ... and {len(errors) - 5} more errors")

        if warnings:
            lines.append(f"[WARN] {len(warnings)} warnings: ")
            for w in warnings[:5]:
                lines.append(f"  • {w['message']}")
            if len(warnings) > 5:
                lines.append(f"  ... and {len(warnings) - 5} more warnings")

        return "\n".join(lines) if lines else "[OK] Configuration format is valid"


class ModelRegistry:
    """Model Registry — manages all configured models"""

    def __init__(
        self,
        opencode_config: Optional[Dict],
        auth_manager: Optional[AuthManager] = None,
    ):
        self.config = opencode_config or {}
        self.auth_manager = auth_manager or AuthManager()
        self.models: Dict[str, bool] = {}
        self.native_providers: Dict[str, bool] = {}  # Configured native Providers
        self.refresh()

    def refresh(self):
        self.models = {}
        self.native_providers = {}

        # Get models from custom Provider
        providers = self.config.get("provider", {})
        for provider_name, provider_data in providers.items():
            if not isinstance(provider_data, dict):
                continue
            models = provider_data.get("models", {})
            for model_id in models.keys():
                full_ref = f"{provider_name}/{model_id}"
                self.models[full_ref] = True

        # Get configured native Providers
        try:
            auth_data = self.auth_manager.read_auth()
            for provider_id in auth_data:
                if auth_data[provider_id]:  # Has authentication data
                    self.native_providers[provider_id] = True
        except Exception:
            pass

    def get_all_models(self) -> List[str]:
        return list(self.models.keys())

    def get_configured_native_providers(self) -> List[str]:
        """Get list of configured native Provider IDs"""
        return list(self.native_providers.keys())

    def is_native_provider_configured(self, provider_id: str) -> bool:
        """Check whether a native Provider is configured"""
        return provider_id in self.native_providers


class ImportService:
    """External Configuration Import Service — Supports configuration formats from Claude Code, Codex, Gemini, cc-switch, etc."""

    @staticmethod
    def _first_existing_path(paths: List[Path]) -> Path:
        for path in paths:
            if path.exists():
                return path
        return paths[0]

    @staticmethod
    def _parse_toml_value(value: str):
        lower_value = value.lower()
        if lower_value in {"true", "false"}:
            return lower_value == "true"
        if (value.startswith('"') and value.endswith('"')) or (
            value.startswith("'") and value.endswith("'")
        ):
            return value[1:-1]
        try:
            if "." in value:
                return float(value)
            return int(value)
        except ValueError:
            return value

    def _parse_toml_string(self, content: str) -> Dict[str, Any]:
        result: Dict[str, Any] = {}
        current_section: Dict[str, Any] = result
        for line in content.split("\n"):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1]
                current_section = result
                for part in section.split("."):
                    current_section = current_section.setdefault(part, {})
                continue
            if "=" in line:
                key, value = line.split("=", 1)
                key = key.strip()
                value = self._parse_toml_value(value.strip())
                current_section[key] = value
        return result

    @staticmethod
    def _normalize_base_url(base_url: str, require_v1: bool) -> str:
        if not base_url:
            return ""
        trimmed = base_url.rstrip("/")
        if require_v1 and not trimmed.endswith("/v1"):
            trimmed = f"{trimmed}/v1"
        return trimmed

    @staticmethod
    def _sanitize_provider_key(name: str) -> str:
        cleaned = re.sub(r"[^a-z0-9-]+", "-", name.strip().lower())
        return cleaned.strip("-") or "provider"

    @staticmethod
    def _unique_provider_key(base: str, used_keys: set) -> str:
        candidate = base
        index = 2
        while candidate in used_keys:
            candidate = f"{base}-{index}"
            index += 1
        used_keys.add(candidate)
        return candidate

    def scan_external_configs(self) -> Dict:
        """Scan all supported external configuration files"""
        results = {}
        test_root = Path(__file__).parent / "test"

        # Claude Code configuration
        claude_settings = ConfigPaths.get_import_path("claude")
        if claude_settings is None:
            claude_settings = ConfigPaths.get_claude_settings()
            if not claude_settings.exists() and test_root.exists():
                test_path = test_root / ".claude" / "settings.json"
                if test_path.exists():
                    claude_settings = test_path
        results["Claude Code Settings"] = {
            "path": str(claude_settings),
            "exists": claude_settings.exists(),
            "data": ConfigManager.load_json(claude_settings)
            if claude_settings.exists()
            else None,
            "type": "claude",
        }

        claude_providers = ConfigPaths.get_import_path("claude_providers")
        if claude_providers is None:
            claude_providers = ConfigPaths.get_claude_providers()
            if not claude_providers.exists() and test_root.exists():
                test_path = test_root / ".claude" / "providers.json"
                if test_path.exists():
                    claude_providers = test_path
        results["Claude Providers"] = {
            "path": str(claude_providers),
            "exists": claude_providers.exists(),
            "data": ConfigManager.load_json(claude_providers)
            if claude_providers.exists()
            else None,
            "type": "claude_providers",
        }

        # Codex configuration (TOML format)
        codex_config = ConfigPaths.get_import_path("codex")
        if codex_config is None:
            codex_config = Path.home() / ".codex" / "config.toml"
            if not codex_config.exists() and test_root.exists():
                test_path = test_root / ".codex" / "config.toml"
                if test_path.exists():
                    codex_config = test_path
        results["Codex Config"] = {
            "path": str(codex_config),
            "exists": codex_config.exists(),
            "data": self._parse_toml(codex_config) if codex_config.exists() else None,
            "type": "codex",
        }

        # Gemini configuration
        gemini_dir = Path.home() / ".gemini"
        gemini_config = ConfigPaths.get_import_path("gemini")
        if gemini_config is None:
            gemini_config = self._first_existing_path(
                [gemini_dir / "config.json", gemini_dir / "settings.json"]
            )
            if not gemini_config.exists() and test_root.exists():
                test_path = test_root / ".gemini" / "settings.json"
                if test_path.exists():
                    gemini_config = test_path
        results["Gemini Config"] = {
            "path": str(gemini_config),
            "exists": gemini_config.exists(),
            "data": ConfigManager.load_json(gemini_config)
            if gemini_config.exists()
            else None,
            "type": "gemini",
        }

        # cc-switch configuration
        ccswitch_dir = Path.home() / ".cc-switch"
        ccswitch_config = ConfigPaths.get_import_path("ccswitch")
        if ccswitch_config is None:
            ccswitch_config = self._first_existing_path(
                [
                    ccswitch_dir / "config.json.migrated",
                    ccswitch_dir / "config.json.bak",
                    ccswitch_dir / "config.json",
                ]
            )
            if not ccswitch_config.exists() and test_root.exists():
                test_path = test_root / ".cc-switch" / "config.json.migrated"
                if test_path.exists():
                    ccswitch_config = test_path
        results["CC-Switch Config"] = {
            "path": str(ccswitch_config),
            "exists": ccswitch_config.exists(),
            "data": ConfigManager.load_json(ccswitch_config)
            if ccswitch_config.exists()
            else None,
            "type": "ccswitch",
        }

        return results

    def _parse_toml(self, path: Path) -> Optional[Dict]:
        """Simple TOML Parser"""
        try:
            with open(path, "r", encoding="utf-8") as f:
                content = f.read()
            return self._parse_toml_string(content)
        except Exception as e:
            print(f"TOML parse failed: {e}")
            return None

    @staticmethod
    def _extract_from_env(env: Dict[str, Any]) -> Dict[str, str]:
        if not isinstance(env, dict):
            return {}
        api_key = env.get("ANTHROPIC_AUTH_TOKEN") or env.get("ANTHROPIC_API_TOKEN")
        base_url = env.get("ANTHROPIC_BASE_URL") or ""
        default_model = env.get("ANTHROPIC_MODEL")
        return {
            "api_key": api_key or "",
            "base_url": base_url or "",
            "default_model": default_model or "",
        }

    @staticmethod
    def _extract_provider_items(source_data: Any) -> List[Dict[str, Any]]:
        if isinstance(source_data, list):
            return [item for item in source_data if isinstance(item, dict)]
        if isinstance(source_data, dict):
            if "providers" in source_data and isinstance(
                source_data["providers"], dict
            ):
                items = []
                for item in source_data["providers"].values():
                    if isinstance(item, dict):
                        items.append(item)
                return items
            return [source_data]
        return []

    @staticmethod
    def _collect_model_ids(*values: Any) -> List[str]:
        model_ids: List[str] = []

        def add_value(value: Any) -> None:
            if value is None:
                return
            if isinstance(value, str):
                cleaned = value.strip()
                if cleaned:
                    model_ids.append(cleaned)
                return
            if isinstance(value, list):
                for item in value:
                    add_value(item)
                return
            if isinstance(value, dict):
                for key, item in value.items():
                    key_upper = str(key).upper()
                    if "MODEL" in key_upper:
                        add_value(item)
                for key in (
                    "model",
                    "default_model",
                    "defaultModel",
                    "model_id",
                    "modelId",
                    "id",
                    "name",
                ):
                    if key in value:
                        add_value(value.get(key))
                if "models" in value:
                    add_value(value.get("models"))

        for value in values:
            add_value(value)

        seen = set()
        deduped: List[str] = []
        for item in model_ids:
            lowered = item.lower()
            if lowered in {"opus", "sonnet", "haiku"}:
                continue
            if re.fullmatch(
                r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", lowered
            ):
                continue
            if item not in seen:
                seen.add(item)
                deduped.append(item)
        return deduped

    def convert_to_opencode(
        self, source_type: str, source_data: Dict
    ) -> Optional[Dict]:
        """Convert external configuration to OpenCode format"""
        if not source_data:
            return None

        result = {"provider": {}, "permission": {}}
        used_keys: set = set()

        def add_provider(
            key: str,
            display_name: str,
            npm: str,
            api_key: str,
            base_url: str,
            require_v1: bool = False,
            model_ids: Optional[List[str]] = None,
        ) -> None:
            provider_key = self._unique_provider_key(key, used_keys)
            normalized_url = self._normalize_base_url(base_url, require_v1)
            models: Dict[str, Any] = {}
            if model_ids:
                for model_id in model_ids:
                    if model_id and isinstance(model_id, str):
                        models[model_id] = {"name": model_id}
            result["provider"][provider_key] = {
                "npm": npm,
                "name": display_name,
                "options": {
                    "apiKey": api_key or "",
                    "baseURL": normalized_url,
                },
                "models": models,
            }

        if source_type == "claude":
            env = source_data.get("env", source_data)
            extracted = self._extract_from_env(env)
            model_ids = self._collect_model_ids(
                extracted.get("default_model"),
                source_data.get("model"),
                source_data.get("default_model"),
                source_data.get("defaultModel"),
            )
            if extracted["api_key"] or extracted["base_url"] or model_ids:
                add_provider(
                    "anthropic",
                    "Anthropic (Claude)",
                    "@ai-sdk/anthropic",
                    extracted["api_key"],
                    extracted["base_url"],
                    require_v1=False,
                    model_ids=model_ids or None,
                )
            if "permissions" in source_data:
                for tool, perm in source_data.get("permissions", {}).items():
                    result["permission"][tool] = perm

        elif source_type == "claude_providers":
            for provider_data in self._extract_provider_items(source_data):
                display_name = provider_data.get("name") or provider_data.get("id")
                display_name = display_name or "Anthropic (Claude)"
                provider_key = self._sanitize_provider_key(display_name)
                api_key = provider_data.get("api_key") or provider_data.get(
                    "auth_token"
                )
                base_url = provider_data.get("base_url") or ""
                model_ids = self._collect_model_ids(
                    provider_data.get("models"),
                    provider_data.get("model"),
                    provider_data.get("default_model"),
                    provider_data.get("defaultModel"),
                )
                add_provider(
                    provider_key,
                    display_name,
                    "@ai-sdk/anthropic",
                    api_key or "",
                    base_url,
                    require_v1=False,
                    model_ids=model_ids or None,
                )

        elif source_type == "codex":
            model_providers = source_data.get("model_providers", {})
            provider_name = source_data.get("model_provider")
            provider_config = None
            if provider_name and isinstance(model_providers, dict):
                provider_config = model_providers.get(provider_name)
            if provider_config is None and isinstance(model_providers, dict):
                provider_name = next(iter(model_providers.keys()), None)
                provider_config = (
                    model_providers.get(provider_name) if provider_name else None
                )
            model_ids = self._collect_model_ids(
                source_data.get("model"),
                source_data.get("default_model"),
                source_data.get("defaultModel"),
                provider_config,
            )
            if isinstance(provider_config, dict):
                display_name = provider_config.get("name") or provider_name or "Codex"
                provider_key = self._sanitize_provider_key(
                    provider_name or display_name
                )
                base_url = provider_config.get("base_url", "")
                add_provider(
                    provider_key,
                    display_name,
                    "@ai-sdk/openai",
                    "",
                    base_url,
                    require_v1=True,
                    model_ids=model_ids or None,
                )
            elif model_ids:
                add_provider(
                    "codex",
                    "Codex",
                    "@ai-sdk/openai",
                    "",
                    "",
                    require_v1=True,
                    model_ids=model_ids,
                )

        elif source_type == "gemini":
            env = source_data.get("env", source_data)
            api_key = ""
            if isinstance(env, dict):
                api_key = env.get("GOOGLE_API_KEY") or env.get("GEMINI_API_KEY")
            api_key = api_key or source_data.get("apiKey") or ""
            base_url = source_data.get("baseURL") or source_data.get("base_url") or ""
            if api_key or base_url:
                add_provider(
                    "google",
                    "Google (Gemini)",
                    "@ai-sdk/google",
                    api_key,
                    base_url,
                    require_v1=False,
                )

        elif source_type == "ccswitch":
            claude = source_data.get("claude", {})
            claude_providers = claude.get("providers", {})
            if isinstance(claude_providers, dict):
                for provider_data in claude_providers.values():
                    if not isinstance(provider_data, dict):
                        continue
                    settings = provider_data.get("settingsConfig", {})
                    extracted = self._extract_from_env(settings.get("env", {}))
                    model_ids = self._collect_model_ids(
                        settings.get("env", {}),
                        settings.get("config", {}),
                        provider_data,
                        claude,
                    )
                    if not (extracted["api_key"] or extracted["base_url"] or model_ids):
                        continue
                    display_name = provider_data.get("name", "Anthropic (Claude)")
                    provider_key = self._sanitize_provider_key(display_name)
                    add_provider(
                        provider_key,
                        display_name,
                        "@ai-sdk/anthropic",
                        extracted["api_key"],
                        extracted["base_url"],
                        require_v1=False,
                        model_ids=model_ids or None,
                    )

            codex = source_data.get("codex", {})
            codex_providers = codex.get("providers", {})
            if isinstance(codex_providers, dict):
                for provider_data in codex_providers.values():
                    if not isinstance(provider_data, dict):
                        continue
                    settings = provider_data.get("settingsConfig", {})
                    auth = settings.get("auth", {})
                    config = settings.get("config", {})
                    if isinstance(config, str):
                        config = self._parse_toml_string(config)
                    api_key = ""
                    if isinstance(auth, dict):
                        api_key = auth.get("OPENAI_API_KEY") or ""
                    base_url = ""
                    if isinstance(config, dict):
                        base_url = config.get("base_url", "")
                    model_ids = self._collect_model_ids(
                        auth,
                        config,
                        settings.get("env", {}),
                        provider_data,
                        codex,
                    )
                    if not (api_key or base_url or model_ids):
                        continue
                    display_name = provider_data.get("name", "Codex")
                    provider_key = self._sanitize_provider_key(display_name)
                    require_v1 = True
                    if "/v1/" in base_url or base_url.rstrip("/").endswith("/v1"):
                        require_v1 = False
                    add_provider(
                        provider_key,
                        display_name,
                        "@ai-sdk/openai",
                        api_key,
                        base_url,
                        require_v1=require_v1,
                        model_ids=model_ids or None,
                    )

        return result


class ModelFetchService(QObject):
    """Model list fetching service"""

    fetch_finished = pyqtSignal(str, list, str)  # provider_name, model_ids, error

    def __init__(self, parent=None):
        super().__init__(parent)

    def fetch_async(self, provider_name: str, options: Dict[str, Any]) -> None:
        thread = threading.Thread(
            target=self._fetch_models, args=(provider_name, options), daemon=True
        )
        thread.start()

    def _build_urls(self, options: Dict[str, Any]) -> List[str]:
        base_url = (options.get("baseURL") or "").strip()
        urls: List[str] = []

        if not base_url:
            return urls

        if base_url.rstrip("/").endswith("/v1"):
            urls.append(base_url.rstrip("/") + "/models")
            return urls

        urls.append(base_url.rstrip("/") + "/v1/models")
        urls.append(base_url.rstrip("/") + "/models")
        return urls

    def _extract_model_ids(self, data: Any) -> List[str]:
        model_ids: List[str] = []
        if isinstance(data, dict):
            items = None
            if isinstance(data.get("data"), list):
                items = data.get("data")
            elif isinstance(data.get("models"), list):
                items = data.get("models")
            elif isinstance(data.get("result"), list):
                items = data.get("result")
            if items is not None:
                for item in items:
                    if isinstance(item, dict):
                        model_id = normalize_model_id(
                            item.get("id") or item.get("name") or ""
                        )
                        if model_id:
                            model_ids.append(str(model_id))
                    elif isinstance(item, str):
                        model_id = normalize_model_id(item)
                        if model_id:
                            model_ids.append(model_id)
        elif isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    model_id = normalize_model_id(
                        item.get("id") or item.get("name") or ""
                    )
                    if model_id:
                        model_ids.append(str(model_id))
                elif isinstance(item, str):
                    model_id = normalize_model_id(item)
                    if model_id:
                        model_ids.append(model_id)
        return model_ids

    def _fetch_models(self, provider_name: str, options: Dict[str, Any]) -> None:
        urls = self._build_urls(options)
        if not urls:
            self.fetch_finished.emit(provider_name, [], "Model list URL not configured")
            return

        api_key = (options.get("apiKey") or "").strip()
        headers = {"User-Agent": "ConfigCode"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        last_error = ""
        for url in urls:
            try:
                req = urllib.request.Request(url, headers=headers)
                with urllib.request.urlopen(req, timeout=10) as response:
                    data = json.loads(response.read().decode("utf-8"))
                model_ids = self._extract_model_ids(data)
                if model_ids:
                    self.fetch_finished.emit(provider_name, model_ids, "")
                    return
                last_error = "No available model list returned"
            except Exception as e:
                last_error = str(e)

        self.fetch_finished.emit(provider_name, [], last_error or "Failed to retrieve")


class VersionChecker(QObject):
    """GitHub version check service — thread-safe + rate limit handling"""

    # Signal: safely update UI in the main thread
    update_available = pyqtSignal(str, str)  # (latest_version, release_url)
    check_failed = pyqtSignal(str)  # New: failure signal

    def __init__(self, callback=None, parent=None):
        super().__init__(parent)
        self.callback = callback
        self.latest_version: Optional[str] = None
        self.release_url: Optional[str] = None
        self.checking = False
        self.last_check_time = 0  # Timestamp of last check
        self.check_interval = 3600  # Check interval (seconds), default 1 hour
        # Connect signals to callbacks
        if callback:
            self.update_available.connect(callback)

    def check_update_async(self):
        """Asynchronous update check — with rate-limit protection"""
        if self.checking:
            return

        # Check if within cooldown period
        current_time = time.time()
        if current_time - self.last_check_time < self.check_interval:
            print(
                f"Version check skipped: within cooldown period ({self.check_interval}s)"
            )
            return

        self.checking = True
        thread = threading.Thread(target=self._check_update, daemon=True)
        thread.start()

    def _check_update(self):
        """Check GitHub latest version — with error handling and rate limiting"""
        try:
            req = urllib.request.Request(
                GITHUB_RELEASES_API,
                headers={
                    "User-Agent": "ConfigCode",
                    "Accept": "application/vnd.github.v3+json",
                },
            )
            with urllib.request.urlopen(req, timeout=10) as response:
                data = json.loads(response.read().decode("utf-8"))
                tag_name = data.get("tag_name", "")
                version_match = re.search(r"v?(\d+\.\d+\.\d+)", tag_name)
                if version_match:
                    self.latest_version = version_match.group(1)
                    self.release_url = data.get("html_url", GITHUB_URL + "/releases")
                    # Update last check time
                    self.last_check_time = time.time()
                    # Safely invoke callback in main thread via signal
                    self.update_available.emit(self.latest_version, self.release_url)
        except urllib.error.HTTPError as e:
            error_msg = ""
            if e.code == 403:
                # GitHub API rate limit
                error_msg = f"GitHub API rate limit (403), retry in 6 hours"
                print(f"Version check failed: {error_msg}")
                # Extend cooldown to 6 hours
                self.check_interval = 21600
            else:
                error_msg = f"HTTP {e.code} - {e.reason}"
                print(f"Version check failed: {error_msg}")
            self.check_failed.emit(error_msg)
        except urllib.error.URLError as e:
            error_msg = f"Network error - {e.reason}"
            print(f"Version check failed: {error_msg}")
            self.check_failed.emit(error_msg)
        except Exception as e:
            error_msg = str(e)
            print(f"Version check failed: {error_msg}")
            self.check_failed.emit(error_msg)
        finally:
            self.checking = False

    @staticmethod
    def compare_versions(current: str, latest: str) -> bool:
        """Compare version numbers, return True if a newer version exists"""
        try:
            current_parts = [int(x) for x in current.split(".")]
            latest_parts = [int(x) for x in latest.split(".")]
            return latest_parts > current_parts
        except:
            return False


# ==================== Base page class ====================
class BaseDialog(QDialog):
    """Base dialog class — all dialogs inherit from this class and automatically adapt to themes"""

    def __init__(self, parent=None):
        super().__init__(parent)
        # Listen to theme changes
        qconfig.themeChanged.connect(self._apply_theme)

    def showEvent(self, event):
        """Apply current theme on show"""
        super().showEvent(event)
        self._apply_theme()

    def _apply_theme(self):
        """Apply styles based on current theme"""
        if isDarkTheme():
            # Dark theme
            self.setStyleSheet("""
                QDialog {
                    background-color: #202020;
                    color: #E0E0E0;
                }
                QLabel {
                    color: #E0E0E0;
                }
                SubtitleLabel {
                    color: #FFFFFF;
                }
                QTableWidget {
                    background-color: #0d1117;
                    color: #E0E0E0;
                    gridline-color: #30363d;
                    border: 1px solid #30363d;
                }
                QTableWidget::item {
                    padding: 6px;
                }
                QTableWidget::item:selected {
                    background-color: #0078D4;
                }
                QHeaderView::section {
                    background-color: #161b22;
                    color: #B0B0B0;
                    border: none;
                    border-bottom: 1px solid #30363d;
                    padding: 8px;
                    font-weight: bold;
                }
                QTextEdit, TextEdit {
                    background-color: #0d1117;
                    color: #E0E0E0;
                    border: 1px solid #30363d;
                }
            """)
        else:
            # Light theme — creamy white background (reference: left-side app)
            self.setStyleSheet("""
                QDialog {
                    background-color: #F7F8FA;
                    color: #1A1A1A;
                }
                QLabel {
                    color: #1A1A1A;
                }
                SubtitleLabel {
                    color: #000000;
                }
                QTableWidget {
                    background-color: #FFFFFF;
                    color: #1A1A1A;
                    gridline-color: #E8E8E8;
                    border: 1px solid #E0E0E0;
                }
                QTableWidget::item {
                    padding: 6px;
                }
                QTableWidget::item:selected {
                    background-color: #2979FF;
                    color: #FFFFFF;
                }
                QHeaderView::section {
                    background-color: #F0F1F3;
                    color: #505050;
                    border: none;
                    border-bottom: 1px solid #E0E0E0;
                    padding: 8px;
                    font-weight: bold;
                }
                QTextEdit, TextEdit {
                    background-color: #FFFFFF;
                    color: #1A1A1A;
                    border: 1px solid #E0E0E0;
                }
            """)


class BasePage(QWidget):
    """Base page class — all pages inherit from this class"""

    def __init__(self, title: str, parent=None):
        super().__init__(parent)
        self.setObjectName(title.replace(" ", "_").lower())
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(36, 20, 36, 20)
        self._layout.setSpacing(16)

        # Page title
        self.title_label = TitleLabel(title, self)
        self._layout.addWidget(self.title_label)
        self.setLayout(self._layout)

    def add_card(self, title: Optional[str] = None) -> SimpleCardWidget:
        """Add a card container"""
        card = SimpleCardWidget(self)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 16, 20, 16)
        card_layout.setSpacing(12)

        if title:
            card_title = SubtitleLabel(title, card)
            card_layout.addWidget(card_title)

        self._layout.addWidget(card)
        return card

    def show_success(self, title: str, content: str):
        """Show success notification"""
        InfoBar.success(
            title=title,
            content=content,
            orient=QtCore.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=3000,
            parent=self,
        )

    def show_error(self, title: str, content: str):
        """Show error notification"""
        InfoBar.error(
            title=title,
            content=content,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=5000,
            parent=self,
        )

    def show_warning(self, title: str, content: str):
        """Show warning notification"""
        InfoBar.warning(
            title=title,
            content=content,
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=4000,
            parent=self,
        )

    def _refresh_ui_texts(self):
        """Refresh UI text (subclass may override this method)"""
        # Default implementation: perform no action
        # Subclasses may override this method to update their own UI text
        pass


class OpenCodeLiveCard(SimpleCardWidget):
    """Read-only list of what OpenCode itself reports as loaded."""

    loaded = pyqtSignal(object, str)

    def __init__(self, kind: str, parent=None):
        super().__init__(parent)
        self.kind = kind
        self._requested = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 10, 16, 12)
        header = QHBoxLayout()
        self.heading = SubtitleLabel(tr("live.title"), self)
        header.addWidget(self.heading)
        header.addStretch()
        self.refresh_btn = PushButton(tr("live.refresh"), self)
        self.refresh_btn.clicked.connect(self.refresh)
        header.addWidget(self.refresh_btn)
        layout.addLayout(header)

        self.table = TableWidget(self)
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(
            [tr("live.name"), tr("live.detail"), tr("live.status")]
        )
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setFixedHeight(170)
        layout.addWidget(self.table)
        self.loaded.connect(self._show)

    def showEvent(self, event):
        super().showEvent(event)
        if not self._requested:
            self.refresh()

    def refresh(self):
        self._requested = True
        self.refresh_btn.setEnabled(False)
        self.heading.setText(tr("live.loading"))
        threading.Thread(target=self._fetch, daemon=True).start()

    def _fetch(self):
        try:
            self.loaded.emit(opencode_live.fetch(self.kind), "")
        except opencode_live.OpenCodeUnavailable as error:
            self.loaded.emit([], str(error))

    def _show(self, rows, error: str):
        self.refresh_btn.setEnabled(True)
        if error:
            self.heading.setText(f"{tr('live.unavailable')}: {error}")
        else:
            self.heading.setText(f"{tr('live.title')} ({len(rows)})")
        self.table.setRowCount(len(rows))
        for index, row in enumerate(rows):
            for column, key in enumerate(("name", "detail", "status")):
                item = QTableWidgetItem(row[key])
                item.setToolTip(row[key])
                self.table.setItem(index, column, item)


# ==================== Home ====================
class HomePage(BasePage):
    """Home page — displays config file path, statistics, and toolbar"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("home.title"), parent)
        self.main_window = main_window
        # Hide page title
        self.title_label.hide()
        self._setup_ui()
        self._load_stats()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh statistics when config changes"""
        self._load_stats()

    def _setup_ui(self):
        # ===== About card (no title) =====
        about_card = self.add_card()
        about_layout = about_card.layout()
        if about_layout is None:
            about_layout = QVBoxLayout(about_card)

        # Top layout: left logo, right title and buttons
        hero_layout = QHBoxLayout()
        hero_layout.setSpacing(16)

        # Logo image — preserve original aspect ratio, set fixed size to ensure full display
        logo_path = get_resource_path("assets/logo1.png")
        logo_label = QLabel(about_card)
        logo_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            # Scale to height 100, preserving aspect ratio (original 383x146, scaled to approx. 262x100)
            scaled_pixmap = pixmap.scaledToHeight(100, Qt.SmoothTransformation)  # type: ignore[attr-defined]
            logo_label.setPixmap(scaled_pixmap)
            # Set fixed size to ensure full display
            logo_label.setFixedSize(scaled_pixmap.width(), scaled_pixmap.height())
        else:
            logo_label.setText("{ }")
            logo_label.setStyleSheet(
                "font-size: 36px; font-weight: bold; color: #3498DB;"
            )
        hero_layout.addWidget(logo_label)

        right_layout = QVBoxLayout()
        right_layout.setSpacing(6)

        title_label = TitleLabel(f"ConfigCode v{APP_VERSION}", about_card)
        title_label.setStyleSheet("font-size: 28px; font-weight: bold; color: #e6edf3;")
        right_layout.addWidget(title_label)

        right_layout.addWidget(
            BodyLabel(
                tr("home.welcome"),
                about_card,
            )
        )

        # Link button
        link_layout = QHBoxLayout()
        github_btn = PrimaryPushButton(FIF.GITHUB, tr("help.github"), about_card)
        github_btn.clicked.connect(lambda: webbrowser.open(GITHUB_URL))
        link_layout.addWidget(github_btn)

        author_btn = PushButton(
            FIF.PEOPLE, f"{tr('help.author')}: {AUTHOR_NAME}", about_card
        )
        author_btn.clicked.connect(lambda: webbrowser.open(AUTHOR_GITHUB))
        link_layout.addWidget(author_btn)

        link_layout.addStretch()
        right_layout.addLayout(link_layout)

        right_layout.addStretch()
        hero_layout.addLayout(right_layout, 1)
        about_layout.addLayout(hero_layout)

        # ===== Configuration File Path Card =====
        paths_card = self.add_card(tr("home.config_path"))
        paths_layout = paths_card.layout()

        # Path label style
        def create_path_label(text):
            label = StrongBodyLabel(text)
            label.setStyleSheet("color: #58a6ff; min-width: 120px;")
            return label

        # OpenCode configuration path
        oc_layout = QHBoxLayout()
        oc_layout.addWidget(create_path_label("OpenCode:"))
        self.oc_path_label = CaptionLabel(
            str(ConfigPaths.get_opencode_config()), paths_card
        )
        self.oc_path_label.setToolTip(str(ConfigPaths.get_opencode_config()))
        oc_layout.addWidget(self.oc_path_label, 1)

        oc_view_btn = ToolButton(FIF.VIEW, paths_card)
        oc_view_btn.setToolTip("View configuration file")
        oc_view_btn.clicked.connect(
            lambda: self._view_config_file(ConfigPaths.get_opencode_config())
        )
        oc_layout.addWidget(oc_view_btn)

        oc_copy_btn = ToolButton(FIF.COPY, paths_card)
        oc_copy_btn.setToolTip(tr("common.copy"))
        oc_copy_btn.clicked.connect(
            lambda: self._copy_to_clipboard(self.oc_path_label.text())
        )
        oc_layout.addWidget(oc_copy_btn)

        oc_browse_btn = ToolButton(FIF.FOLDER, paths_card)
        oc_browse_btn.setToolTip(tr("home.select_config"))
        oc_browse_btn.clicked.connect(lambda: self._browse_config("opencode"))
        oc_layout.addWidget(oc_browse_btn)

        self.oc_reset_btn = ToolButton(FIF.SYNC, paths_card)
        self.oc_reset_btn.setToolTip(tr("home.reset_path"))
        self.oc_reset_btn.clicked.connect(lambda: self._reset_config_path("opencode"))
        self.oc_reset_btn.setVisible(ConfigPaths.is_custom_path("opencode"))
        oc_layout.addWidget(self.oc_reset_btn)

        paths_layout.addLayout(oc_layout)

        # Oh My OpenCode configuration path
        ohmy_layout = QHBoxLayout()
        ohmy_layout.addWidget(create_path_label("Oh My OpenCode:"))
        self.ohmy_path_label = CaptionLabel(
            str(ConfigPaths.get_ohmyopencode_config()), paths_card
        )
        self.ohmy_path_label.setToolTip(str(ConfigPaths.get_ohmyopencode_config()))
        ohmy_layout.addWidget(self.ohmy_path_label, 1)

        ohmy_view_btn = ToolButton(FIF.VIEW, paths_card)
        ohmy_view_btn.setToolTip("View configuration file")
        ohmy_view_btn.clicked.connect(
            lambda: self._view_config_file(ConfigPaths.get_ohmyopencode_config())
        )
        ohmy_layout.addWidget(ohmy_view_btn)

        ohmy_copy_btn = ToolButton(FIF.COPY, paths_card)
        ohmy_copy_btn.setToolTip(tr("common.copy"))
        ohmy_copy_btn.clicked.connect(
            lambda: self._copy_to_clipboard(self.ohmy_path_label.text())
        )
        ohmy_layout.addWidget(ohmy_copy_btn)

        ohmy_browse_btn = ToolButton(FIF.FOLDER, paths_card)
        ohmy_browse_btn.setToolTip(tr("home.select_config"))
        ohmy_browse_btn.clicked.connect(lambda: self._browse_config("ohmyopencode"))
        ohmy_layout.addWidget(ohmy_browse_btn)

        self.ohmy_reset_btn = ToolButton(FIF.SYNC, paths_card)
        self.ohmy_reset_btn.setToolTip(tr("home.reset_path"))
        self.ohmy_reset_btn.clicked.connect(
            lambda: self._reset_config_path("ohmyopencode")
        )
        self.ohmy_reset_btn.setVisible(ConfigPaths.is_custom_path("ohmyopencode"))
        ohmy_layout.addWidget(self.ohmy_reset_btn)

        paths_layout.addLayout(ohmy_layout)

        # Auth file path
        auth_layout = QHBoxLayout()
        auth_layout.addWidget(create_path_label("Auth File:"))
        auth_manager = AuthManager()
        self.auth_path_label = CaptionLabel(str(auth_manager.auth_path), paths_card)
        self.auth_path_label.setToolTip(str(auth_manager.auth_path))
        auth_layout.addWidget(self.auth_path_label, 1)

        auth_view_btn = ToolButton(FIF.VIEW, paths_card)
        auth_view_btn.setToolTip("View authentication file")
        auth_view_btn.clicked.connect(
            lambda: self._view_config_file(auth_manager.auth_path)
        )
        auth_layout.addWidget(auth_view_btn)

        auth_copy_btn = ToolButton(FIF.COPY, paths_card)
        auth_copy_btn.setToolTip(tr("common.copy"))
        auth_copy_btn.clicked.connect(
            lambda: self._copy_to_clipboard(str(auth_manager.auth_path))
        )
        auth_layout.addWidget(auth_copy_btn)

        paths_layout.addLayout(auth_layout)

        # Backup directory path
        backup_layout = QHBoxLayout()
        backup_layout.addWidget(create_path_label(tr("home.backup_path") + ":"))
        self.backup_path_label = CaptionLabel(
            str(ConfigPaths.get_backup_dir()), paths_card
        )
        self.backup_path_label.setToolTip(str(ConfigPaths.get_backup_dir()))
        backup_layout.addWidget(self.backup_path_label, 1)

        backup_copy_btn = ToolButton(FIF.COPY, paths_card)
        backup_copy_btn.setToolTip(tr("common.copy"))
        backup_copy_btn.clicked.connect(
            lambda: self._copy_to_clipboard(self.backup_path_label.text())
        )
        backup_layout.addWidget(backup_copy_btn)

        backup_browse_btn = ToolButton(FIF.FOLDER, paths_card)
        backup_browse_btn.setToolTip(tr("home.select_backup_dir"))
        backup_browse_btn.clicked.connect(self._browse_backup_dir)
        backup_layout.addWidget(backup_browse_btn)

        self.backup_reset_btn = ToolButton(FIF.SYNC, paths_card)
        self.backup_reset_btn.setToolTip(tr("home.reset_path"))
        self.backup_reset_btn.clicked.connect(self._reset_backup_dir)
        self.backup_reset_btn.setVisible(ConfigPaths.is_custom_path("backup"))
        backup_layout.addWidget(self.backup_reset_btn)

        paths_layout.addLayout(backup_layout)

        # ===== Statistics Card =====
        stats_card = self.add_card(tr("home.config_stats"))
        stats_layout = stats_card.layout()

        stats_row = QHBoxLayout()
        stats_row.setSpacing(24)

        # Statistics items — horizontal layout, bold and colored values
        def create_stat_item(label_text, parent):
            container = QWidget(parent)
            layout = QHBoxLayout(container)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(6)

            label = CaptionLabel(label_text, container)
            label.setStyleSheet("color: #7d8590;")
            layout.addWidget(label)

            value = StrongBodyLabel("0", container)
            value.setStyleSheet("font-size: 14px; color: #58a6ff;")
            layout.addWidget(value)

            return container, value

        self.provider_count_label = None
        self.model_count_label = None
        self.mcp_count_label = None
        self.agent_count_label = None
        self.ohmy_agent_count_label = None
        self.category_count_label = None

        stats_items = [
            ("Provider:", "provider_count_label"),
            ("Model:", "model_count_label"),
            ("MCP:", "mcp_count_label"),
            ("Agent:", "agent_count_label"),
            ("Oh My Agent:", "ohmy_agent_count_label"),
            ("Category:", "category_count_label"),
        ]

        for label_text, attr_name in stats_items:
            container, value_label = create_stat_item(label_text, stats_card)
            setattr(self, attr_name, value_label)
            stats_row.addWidget(container)

        stats_row.addStretch()
        stats_layout.addLayout(stats_row)

        # ===== Action Buttons Card =====
        action_card = self.add_card(tr("home.quick_actions"))
        action_layout = action_card.layout()

        btn_layout = QHBoxLayout()

        reload_btn = PrimaryPushButton(FIF.SYNC, tr("home.reload_config"), action_card)
        reload_btn.clicked.connect(self._on_reload)
        btn_layout.addWidget(reload_btn)

        backup_btn = PushButton(FIF.SAVE, tr("home.backup_now"), action_card)
        backup_btn.clicked.connect(self._on_backup)
        btn_layout.addWidget(backup_btn)

        self.validate_btn = PushButton(
            FIF.SEARCH, tr("home.validate_config"), action_card
        )
        self.validate_btn.clicked.connect(self._on_validate_config)
        btn_layout.addWidget(self.validate_btn)

        btn_layout.addStretch()
        action_layout.addLayout(btn_layout)

        # ===== Configuration Validation Details Card =====
        validate_card = self.add_card(tr("home.validation_details"))
        validate_layout = validate_card.layout()
        self.validation_details = PlainTextEdit(validate_card)
        self.validation_details.setReadOnly(True)
        self.validation_details.setPlaceholderText(tr("home.no_validation_yet"))
        self.validation_details.setMinimumHeight(120)
        self.validation_details.setMaximumHeight(200)
        self.validation_details.setStyleSheet("""
            PlainTextEdit {
                background-color: #161b22;
                border: 1px solid #30363d;
                border-radius: 6px;
                padding: 8px;
                font-family: "Consolas", "Monaco", monospace;
                font-size: 12px;
                color: #e6edf3;
            }
        """)
        validate_layout.addWidget(self.validation_details)

        self._layout.addStretch()

    def _format_validation_details(self, issues: List[Dict]) -> str:
        if not issues:
            return tr("home.validation_no_issues")
        lines = []
        for index, issue in enumerate(issues, start=1):
            level_label = (
                tr("home.validation_error_label")
                if issue.get("level") == "error"
                else tr("home.validation_warning_label")
            )
            path = issue.get("path", "")
            message = issue.get("message", "")
            lines.append(f"{index}. [{level_label}] {path} - {message}")
        return "\n".join(lines)

    def _on_validate_config(self):
        """Manual configuration validation"""
        oc_issues = ConfigValidator.validate_opencode_config(
            self.main_window.opencode_config or {}
        )
        ohmy_issues = ConfigValidator.validate_ohmyopencode_config(
            self.main_window.ohmyopencode_config or {}
        )
        issues = []
        for issue in oc_issues:
            issue_copy = dict(issue)
            issue_copy["path"] = f"OpenCode.{issue_copy.get('path', '')}".rstrip(".")
            issues.append(issue_copy)
        for issue in ohmy_issues:
            issue_copy = dict(issue)
            issue_copy["path"] = f"OhMy.{issue_copy.get('path', '')}".rstrip(".")
            issues.append(issue_copy)

        errors = [i for i in issues if i.get("level") == "error"]
        warnings = [i for i in issues if i.get("level") == "warning"]
        if not issues:
            self.show_success(
                tr("home.validation_complete"), tr("home.validation_no_issues_msg")
            )
        elif errors:
            self.show_error(
                tr("home.validation_complete"),
                tr(
                    "home.validation_errors_warnings",
                    error_count=len(errors),
                    warning_count=len(warnings),
                ),
            )
        else:
            self.show_warning(
                tr("home.validation_complete"),
                tr("home.validation_warnings_only", warning_count=len(warnings)),
            )

        self.validation_details.setPlainText(self._format_validation_details(issues))

    def _view_config_file(self, config_path: Path):
        """View configuration file (with syntax highlighting and editing support)"""
        try:
            # Read file content
            with open(config_path, "r", encoding="utf-8") as f:
                content = f.read()

            # Create dialog
            dialog = QDialog(self)
            dialog.setWindowTitle(f"View configuration file - {config_path.name}")
            dialog.resize(900, 700)

            # Apply dialog theme style
            if isDarkTheme():
                dialog.setStyleSheet("""
                    QDialog {
                        background-color: #1e1e1e;
                    }
                    QLabel {
                        color: #d4d4d4;
                    }
                """)
            else:
                dialog.setStyleSheet("""
                    QDialog {
                        background-color: #f5f5f5;
                    }
                    QLabel {
                        color: #333333;
                    }
                """)

            layout = QVBoxLayout(dialog)
            layout.setSpacing(12)
            layout.setContentsMargins(16, 16, 16, 16)

            # Create text editor (using QTextEdit for syntax highlighting support)
            text_edit = QTextEdit(dialog)
            text_edit.setReadOnly(True)
            text_edit.setPlainText(content)

            # Set monospace font
            font = QFont("Consolas", 10)
            if not font.exactMatch():
                font = QFont("Courier New", 10)
            text_edit.setFont(font)

            # Apply JSON syntax highlighting
            highlighter = JsonSyntaxHighlighter(text_edit.document())

            # Create bracket matcher
            bracket_matcher = JsonBracketMatcher(text_edit)

            # Connect cursor position change signal to bracket matching
            text_edit.cursorPositionChanged.connect(
                bracket_matcher.highlight_matching_bracket
            )

            # Set styles (dark theme)
            if isDarkTheme():
                text_edit.setStyleSheet("""
                    QTextEdit {
                        background-color: #1e1e1e;
                        color: #d4d4d4;
                        border: 1px solid #3e3e3e;
                        border-radius: 4px;
                        padding: 8px;
                        selection-background-color: #264f78;
                    }
                """)
            else:
                text_edit.setStyleSheet("""
                    QTextEdit {
                        background-color: #ffffff;
                        color: #000000;
                        border: 1px solid #d0d0d0;
                        border-radius: 4px;
                        padding: 8px;
                        selection-background-color: #add6ff;
                    }
                """)

            layout.addWidget(text_edit)

            # Button layout
            btn_layout = QHBoxLayout()
            btn_layout.addStretch()

            # Save button (initially disabled) — created first to be referenced in lambda
            save_btn = PrimaryPushButton("Save", dialog)
            save_btn.setEnabled(False)
            save_btn.clicked.connect(
                lambda: self._save_config_file(text_edit, config_path, dialog)
            )

            # Edit button
            edit_btn = PushButton("Edit", dialog)

            # Use closure to capture variables
            def on_edit_clicked():
                self._enable_edit_mode(text_edit, edit_btn, save_btn, config_path)

            edit_btn.clicked.connect(on_edit_clicked)
            btn_layout.addWidget(edit_btn)

            btn_layout.addWidget(save_btn)

            # Close button
            close_btn = PushButton("Close", dialog)
            close_btn.clicked.connect(dialog.accept)
            btn_layout.addWidget(close_btn)

            layout.addLayout(btn_layout)

            dialog.exec_()

        except Exception as e:
            self.show_error("Error", f"Failed to read configuration file: {str(e)}")

    def _enable_edit_mode(
        self,
        text_edit: QTextEdit,
        edit_btn: PushButton,
        save_btn: PrimaryPushButton,
        config_path: Path,
    ):
        """Enable edit mode"""
        # Auto backup
        try:
            self.main_window.backup_manager.backup(config_path, tag="before_edit")
            InfoBar.success("Backed up", "Configuration file automatically backed up", parent=self)
        except Exception as e:
            self.show_warning("Backup failed", f"Failed to back up configuration file: {str(e)}")
            return

        # Enable editing
        text_edit.setReadOnly(False)
        edit_btn.setEnabled(False)
        save_btn.setEnabled(True)

        # Modify styles to indicate editable state
        if isDarkTheme():
            text_edit.setStyleSheet("""
                QTextEdit {
                    background-color: #2d2d2d;
                    color: #d4d4d4;
                    border: 2px solid #007acc;
                    border-radius: 4px;
                    padding: 8px;
                    selection-background-color: #264f78;
                }
            """)
        else:
            text_edit.setStyleSheet("""
                QTextEdit {
                    background-color: #fffef7;
                    color: #000000;
                    border: 2px solid #007acc;
                    border-radius: 4px;
                    padding: 8px;
                    selection-background-color: #add6ff;
                }
            """)

    def _save_config_file(
        self, text_edit: QTextEdit, config_path: Path, dialog: QDialog
    ):
        """Save configuration file"""
        try:
            content = text_edit.toPlainText()

            # Validate JSON format
            try:
                import json

                json.loads(content)
            except json.JSONDecodeError as e:
                self.show_error("JSON format error", f"Configuration file format is incorrect:\n{str(e)}")
                return

            # Save file
            with open(config_path, "w", encoding="utf-8") as f:
                f.write(content)

            # Reload configuration
            if "opencode.json" in config_path.name:
                self.main_window.opencode_config = ConfigManager.load_json(config_path)
            elif "oh-my-opencode.json" in config_path.name:
                self.main_window.ohmyopencode_config = ConfigManager.load_json(
                    config_path
                )

            self.show_success("Save successful", "Configuration file saved")
            self.main_window.notify_config_changed()
            dialog.accept()

        except Exception as e:
            self.show_error("Save failed", f"Failed to save configuration file: {str(e)}")

    def _copy_to_clipboard(self, text: str):
        """Copy text to clipboard"""
        clipboard = QApplication.clipboard()
        clipboard.setText(text)
        self.show_success(tr("common.success"), tr("home.copy_success"))

    def _browse_config(self, config_type: str):
        """Browse and select configuration file"""
        title = (
            tr("home.select_opencode_config")
            if config_type == "opencode"
            else tr("home.select_ohmyopencode_config")
        )
        file_filter = tr("home.json_filter")

        # Get current path as starting directory
        if config_type == "opencode":
            start_path = str(ConfigPaths.get_opencode_config().parent)
        else:
            start_path = str(ConfigPaths.get_ohmyopencode_config().parent)

        file_path, _ = QFileDialog.getOpenFileName(self, title, start_path, file_filter)

        if file_path:
            path = Path(file_path)
            # Validate file is a valid JSON/JSONC
            config_data = ConfigManager.load_json(path)
            if config_data is None:
                self.show_error(tr("common.error"), tr("home.invalid_config"))
                return

            # Set custom path
            if config_type == "opencode":
                ConfigPaths.set_opencode_config(path)
                self.oc_path_label.setText(str(path))
                self.oc_path_label.setToolTip(str(path))
                self.oc_reset_btn.setVisible(True)
                # Reload configuration
                self.main_window.opencode_config = config_data
            else:
                ConfigPaths.set_ohmyopencode_config(path)
                self.ohmy_path_label.setText(str(path))
                self.ohmy_path_label.setToolTip(str(path))
                self.ohmy_reset_btn.setVisible(True)
                # Reload configuration
                self.main_window.ohmyopencode_config = config_data

            self._load_stats()
            self.show_success(
                tr("common.success"), tr("home.switched_to_custom", filename=path.name)
            )

    def _reset_config_path(self, config_type: str):
        """Reset to default configuration path"""
        ConfigPaths.reset_to_default(config_type)

        if config_type == "opencode":
            default_path = ConfigPaths.get_opencode_config()
            self.oc_path_label.setText(str(default_path))
            self.oc_path_label.setToolTip(str(default_path))
            self.oc_reset_btn.setVisible(False)
            # Reload default configuration
            self.main_window.opencode_config = (
                ConfigManager.load_json(default_path) or {}
            )
        else:
            default_path = ConfigPaths.get_ohmyopencode_config()
            self.ohmy_path_label.setText(str(default_path))
            self.ohmy_path_label.setToolTip(str(default_path))
            self.ohmy_reset_btn.setVisible(False)
            # Reload default configuration
            self.main_window.ohmyopencode_config = (
                ConfigManager.load_json(default_path) or {}
            )

        self._load_stats()
        self.show_success(tr("common.success"), tr("home.reset_to_default"))

    def _browse_backup_dir(self):
        """Browse and select backup directory"""
        start_path = str(ConfigPaths.get_backup_dir())
        dir_path = QFileDialog.getExistingDirectory(
            self, tr("home.select_backup_dir_title"), start_path
        )

        if dir_path:
            path = Path(dir_path)
            ConfigPaths.set_backup_dir(path)
            self.backup_path_label.setText(str(path))
            self.backup_path_label.setToolTip(str(path))
            self.backup_reset_btn.setVisible(True)
            # Update backup manager directory
            self.main_window.backup_manager.backup_dir = path
            path.mkdir(parents=True, exist_ok=True)
            self.show_success(
                tr("common.success"),
                tr("home.switched_to_custom_backup", dirname=path.name),
            )

    def _reset_backup_dir(self):
        """Reset to default backup directory"""
        ConfigPaths.reset_to_default("backup")
        default_path = ConfigPaths.get_backup_dir()
        self.backup_path_label.setText(str(default_path))
        self.backup_path_label.setToolTip(str(default_path))
        self.backup_reset_btn.setVisible(False)
        # Update backup manager directory
        self.main_window.backup_manager.backup_dir = default_path
        self.show_success(tr("common.success"), tr("home.reset_to_default_backup"))

    def _update_path_labels(self):
        """Update path label display"""
        oc_path = str(ConfigPaths.get_opencode_config())
        ohmy_path = str(ConfigPaths.get_ohmyopencode_config())

        self.oc_path_label.setText(oc_path)
        self.oc_path_label.setToolTip(oc_path)
        self.oc_reset_btn.setVisible(ConfigPaths.is_custom_path("opencode"))

        self.ohmy_path_label.setText(ohmy_path)
        self.ohmy_path_label.setToolTip(ohmy_path)
        self.ohmy_reset_btn.setVisible(ConfigPaths.is_custom_path("ohmyopencode"))

    def _load_stats(self):
        """Load statistics"""
        oc_config = self.main_window.opencode_config or {}
        ohmy_config = self.main_window.ohmyopencode_config or {}

        # Provider count
        providers = oc_config.get("provider", {})
        self.provider_count_label.setText(str(len(providers)))

        # Model count
        model_count = 0
        for provider_data in providers.values():
            if isinstance(provider_data, dict):
                model_count += len(provider_data.get("models", {}))
        self.model_count_label.setText(str(model_count))

        # MCP count - MCP config is directly under 'mcp', not 'mcp.servers'
        mcp_count = len(oc_config.get("mcp", {}))
        self.mcp_count_label.setText(str(mcp_count))

        # OpenCode Agent count
        agent_count = len(oc_config.get("agent", {}))
        self.agent_count_label.setText(str(agent_count))

        # Oh My Agent count
        ohmy_agent_count = len(ohmy_config.get("agents", {}))
        self.ohmy_agent_count_label.setText(str(ohmy_agent_count))

        # Category count
        category_count = len(ohmy_config.get("categories", {}))
        self.category_count_label.setText(str(category_count))

    def _on_reload(self):
        """Reload configuration"""
        self.main_window.opencode_config = ConfigManager.load_json(
            ConfigPaths.get_opencode_config()
        )
        self.main_window.ohmyopencode_config = ConfigManager.load_json(
            ConfigPaths.get_ohmyopencode_config()
        )

        if self.main_window.opencode_config is None:
            self.main_window.opencode_config = {}
        if self.main_window.ohmyopencode_config is None:
            self.main_window.ohmyopencode_config = {}

        self.main_window._refresh_file_hashes()
        self._load_stats()
        self.show_success(tr("common.success"), tr("home.config_reloaded"))

    def _on_backup(self):
        """Backup configuration"""
        backup_manager = self.main_window.backup_manager
        oc_file_path = ConfigPaths.get_opencode_config()
        ohmy_file_path = ConfigPaths.get_ohmyopencode_config()

        oc_path = backup_manager.backup_data(
            oc_file_path, self.main_window.opencode_config, tag="manual-memory"
        )
        ohmy_path = backup_manager.backup_data(
            ohmy_file_path, self.main_window.ohmyopencode_config, tag="manual-memory"
        )
        backup_manager.backup(oc_file_path, tag="manual-file")
        backup_manager.backup(ohmy_file_path, tag="manual-file")

        if oc_path and ohmy_path:
            self.show_success(tr("common.success"), tr("home.backup_success"))
        else:
            self.show_error(tr("common.error"), tr("home.backup_failed"))


# ==================== Provider Page ====================
class ProviderPage(BasePage):
    """Provider Management Page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("provider.title"), parent)
        self.main_window = main_window

        # Initialize managers required for native Providers
        self.auth_manager = AuthManager()
        self.env_detector = EnvVarDetector()

        # Initialize UI
        self._setup_ui()

        # Load data
        self._load_custom_data()
        self._load_native_data()

        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_custom_models_fetched(
        self, provider_name: str, model_ids: List[str], error: str
    ):
        if error:
            self.show_warning(
                tr("common.info"), tr("provider.fetch_failed", error=error)
            )
            return

        if not model_ids:
            self.show_warning(tr("common.info"), tr("provider.no_models_found"))
            return

        dialog = ModelSelectDialog(
            self.main_window, provider_name, model_ids, parent=self
        )
        if not dialog.exec_():
            return

        selected = dialog.get_selected_model_ids()
        if not selected:
            self.show_warning(tr("common.info"), tr("provider.no_models_selected"))
            return

        batch_config = dialog.get_batch_config()
        self._custom_add_models(provider_name, selected, batch_config)

    def _custom_add_models(
        self,
        provider_name: str,
        model_ids: List[str],
        batch_config: Dict[str, Any] | None = None,
    ) -> None:
        config = self.main_window.opencode_config or {}
        provider = config.get("provider", {}).get(provider_name)
        if not isinstance(provider, dict):
            self.show_warning(tr("common.info"), tr("provider.provider_not_exist"))
            return

        models = provider.setdefault("models", {})
        added = 0
        for model_id in model_ids:
            if model_id in models:
                continue
            category = self._custom_resolve_model_category(model_id)
            model_data = {"name": model_id}
            if batch_config:
                model_data.update(
                    self._custom_apply_batch_config(category, batch_config)
                )
            models[model_id] = model_data
            added += 1

        self.main_window.save_opencode_config()
        self._load_custom_data()
        if added:
            self.show_success(
                tr("common.success"), tr("provider.models_added", count=added)
            )
        else:
            self.show_warning(tr("common.info"), tr("provider.models_exist"))

    def _custom_resolve_model_category(self, model_id: str) -> str:
        lower = model_id.lower()
        if "claude" in lower:
            return tr("provider.claude_series")
        if "gemini" in lower:
            return tr("provider.gemini_series")
        if any(token in lower for token in ("gpt", "openai", "codex", "o1")):
            return tr("provider.openai_series")
        return tr("provider.other_models")

    def _custom_get_preset_for_category(
        self, category: str, preset_name: str
    ) -> Dict[str, Any]:
        custom = MODEL_PRESET_CUSTOM.get(category, {})
        if preset_name in custom:
            return copy.deepcopy(custom[preset_name])
        presets = MODEL_PRESET_PACKS.get(category, {})
        if preset_name in presets:
            return copy.deepcopy(presets[preset_name])
        return {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 64000, "output": 8192},
            "options": {},
            "variants": {},
        }

    def _custom_apply_batch_config(
        self, category: str, batch_config: Dict[str, Any]
    ) -> Dict[str, Any]:
        support = {
            "attachment": True,
            "modalities": True,
            "limit": True,
            "options": False,
            "thinking": False,
            "variants": False,
        }
        if category == tr("provider.claude_series_short"):
            support["thinking"] = True
            support["variants"] = True
        elif category == tr("provider.openai_series_short"):
            support["options"] = True
            support["variants"] = True
        elif category == tr("provider.gemini_series_short"):
            support["thinking"] = True
            support["variants"] = True

        result: Dict[str, Any] = {}
        if not batch_config:
            return result

        base_preset = self._custom_get_preset_for_category(
            category, MODEL_PRESET_DEFAULT.get(category, "Basic")
        )

        for key in (
            "attachment",
            "modalities",
            "limit",
            "options",
            "thinking",
            "variants",
        ):
            config = batch_config.get(key)
            if not config or not config.get("enabled"):
                continue
            if not support.get(key, False):
                continue
            if key == "attachment":
                result["attachment"] = True
                continue
            if key == "modalities":
                result["modalities"] = {"input": ["text", "image"], "output": ["text"]}
                continue

            if key == "limit":
                value = config.get("value")
                limit_map = {
                    "4k": {"context": 64000, "output": 4096},
                    "8k": {"context": 128000, "output": 8192},
                    "16k": {"context": 200000, "output": 16384},
                    "32k": {"context": 256000, "output": 32768},
                    "64k": {"context": 256000, "output": 65536},
                }
                if value in limit_map:
                    result["limit"] = limit_map[value]
                continue
            if key == "thinking":
                value = config.get("value")
                if category == tr("provider.claude_series_short"):
                    result["options"] = {
                        "thinking": {"type": "enabled", "budgetTokens": 64000}
                    }
                    thinking_map = {
                        "8k": 8000,
                        "16k": 16000,
                        "32k": 32000,
                        "64k": 64000,
                    }
                    if value in thinking_map:
                        result["options"]["thinking"]["budgetTokens"] = thinking_map[
                            value
                        ]
                elif category == tr("provider.gemini_series_short"):
                    result["options"] = {"thinkingConfig": {"thinkingBudget": 32000}}
                    thinking_map = {
                        "8k": 8000,
                        "16k": 16000,
                        "32k": 32000,
                        "64k": 64000,
                    }
                    if value in thinking_map:
                        result["options"]["thinkingConfig"]["thinkingBudget"] = (
                            thinking_map[value]
                        )
                continue
            if key == "options":
                value = config.get("value")
                if value:
                    result["options"] = {"reasoningEffort": value}
                continue
            if key == "variants":
                value = config.get("value")
                if value == "high/medium/low":
                    result["variants"] = {
                        "high": {"reasoningEffort": "high"},
                        "medium": {"reasoningEffort": "medium"},
                        "low": {"reasoningEffort": "low"},
                    }
                elif value == "high/low":
                    result["variants"] = {
                        "high": {"reasoningEffort": "high"},
                        "low": {"reasoningEffort": "low"},
                    }
                continue
        return result

    def _on_config_changed(self):
        """Refresh data in both tabs when configuration changes"""
        self._load_custom_data()
        self._load_native_data()

    def _setup_ui(self):
        """Initialize UI - using Pivot tabs"""
        # Pivot tabs
        self.pivot = Pivot(self)
        self.pivot.addItem(routeKey="custom", text=tr("provider.custom_provider"))
        self.pivot.addItem(routeKey="native", text=tr("provider.native_provider"))
        self.pivot.setCurrentItem("custom")
        self.pivot.currentItemChanged.connect(self._on_tab_changed)
        self._layout.addWidget(self.pivot)

        # QStackedWidget
        self.stack = QStackedWidget(self)

        # Custom Provider page
        self.custom_widget = self._create_custom_provider_widget()
        self.stack.addWidget(self.custom_widget)

        # Native Provider page
        self.native_widget = self._create_native_provider_widget()
        self.stack.addWidget(self.native_widget)

        self._layout.addWidget(self.stack, 1)

    def _on_tab_changed(self, route_key: str):
        """Switch tabs"""
        if route_key == "custom":
            self.stack.setCurrentIndex(0)
        else:
            self.stack.setCurrentIndex(1)

    def _create_custom_provider_widget(self) -> QWidget:
        """Create Custom Provider management widget"""
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Toolbar
        toolbar = QHBoxLayout()

        self.custom_add_btn = PrimaryPushButton(
            FIF.ADD, tr("provider.add_provider"), widget
        )
        self.custom_add_btn.clicked.connect(self._on_custom_add)
        toolbar.addWidget(self.custom_add_btn)

        self.custom_edit_btn = PushButton(FIF.EDIT, tr("common.edit"), widget)
        self.custom_edit_btn.clicked.connect(self._on_custom_edit)
        toolbar.addWidget(self.custom_edit_btn)

        self.custom_delete_btn = PushButton(FIF.DELETE, tr("common.delete"), widget)
        self.custom_delete_btn.clicked.connect(self._on_custom_delete)
        toolbar.addWidget(self.custom_delete_btn)

        self.custom_fetch_models_btn = PushButton(
            FIF.SYNC, tr("provider.fetch_models"), widget
        )
        self.custom_fetch_models_btn.clicked.connect(self._on_custom_fetch_models)
        toolbar.addWidget(self.custom_fetch_models_btn)

        self.custom_export_cli_btn = PushButton(
            FIF.SEND, tr("provider.export_to_cli"), widget
        )
        self.custom_export_cli_btn.clicked.connect(self._on_custom_export_to_cli)
        toolbar.addWidget(self.custom_export_cli_btn)

        self.custom_query_balance_btn = PushButton(
            FIF.MARKET, tr("provider.query_balance"), widget
        )
        self.custom_query_balance_btn.clicked.connect(self._on_custom_query_balance)
        toolbar.addWidget(self.custom_query_balance_btn)

        toolbar.addStretch()
        layout.addLayout(toolbar)

        # Provider list table
        self.custom_table = TableWidget(widget)
        self.custom_table.setColumnCount(5)
        self.custom_table.setHorizontalHeaderLabels(
            [
                tr("common.name"),
                tr("provider.display_name"),
                tr("provider.sdk_type"),
                tr("provider.api_address"),
                tr("provider.model_count"),
            ]
        )

        # Table configuration
        header = self.custom_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 120)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 180)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        header.resizeSection(4, 60)

        self.custom_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.custom_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.custom_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.custom_table.doubleClicked.connect(self._on_custom_edit)

        layout.addWidget(self.custom_table)

        return widget

    def _create_native_provider_widget(self) -> QWidget:
        """Create Native Provider management widget"""
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Toolbar
        toolbar = QHBoxLayout()

        self.native_config_btn = PrimaryPushButton(
            FIF.SETTING, tr("native_provider.config_provider"), widget
        )
        self.native_config_btn.clicked.connect(self._on_native_config)
        toolbar.addWidget(self.native_config_btn)

        self.native_detect_btn = PushButton(
            FIF.SEARCH, tr("native_provider.detect_configured"), widget
        )
        self.native_detect_btn.clicked.connect(self._on_native_detect_configured)
        toolbar.addWidget(self.native_detect_btn)

        self.native_test_btn = PushButton(
            FIF.WIFI, tr("native_provider.test_connection"), widget
        )
        self.native_test_btn.clicked.connect(self._on_native_test)
        toolbar.addWidget(self.native_test_btn)

        self.native_delete_btn = PushButton(
            FIF.DELETE, tr("native_provider.delete_config"), widget
        )
        self.native_delete_btn.clicked.connect(self._on_native_delete)
        toolbar.addWidget(self.native_delete_btn)

        self.native_query_balance_btn = PushButton(
            FIF.MARKET, tr("provider.query_balance"), widget
        )
        self.native_query_balance_btn.clicked.connect(self._on_native_query_balance)
        toolbar.addWidget(self.native_query_balance_btn)

        toolbar.addStretch()
        layout.addLayout(toolbar)

        # Provider list table
        self.native_table = TableWidget(widget)
        self.native_table.setColumnCount(4)
        self.native_table.setHorizontalHeaderLabels(
            [
                tr("native_provider.provider_name"),
                tr("provider.sdk_type"),
                tr("native_provider.status"),
                tr("native_provider.env_vars"),
            ]
        )

        # Table configuration
        header = self.native_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 160)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 80)
        header.setSectionResizeMode(3, QHeaderView.Stretch)

        self.native_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.native_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.native_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.native_table.doubleClicked.connect(self._on_native_config)

        layout.addWidget(self.native_table)

        return widget

    def _load_custom_data(self):
        """Load Custom Provider data"""
        self.custom_table.setRowCount(0)
        config = self.main_window.opencode_config or {}
        providers = config.get("provider", {})

        for name, data in providers.items():
            if not isinstance(data, dict):
                continue
            row = self.custom_table.rowCount()
            self.custom_table.insertRow(row)
            self.custom_table.setItem(row, 0, QTableWidgetItem(name))
            self.custom_table.setItem(row, 1, QTableWidgetItem(data.get("name", "")))
            self.custom_table.setItem(row, 2, QTableWidgetItem(data.get("npm", "")))
            # Add tooltip to API address to show full text
            api_url = data.get("options", {}).get("baseURL", "")
            api_item = QTableWidgetItem(api_url)
            api_item.setToolTip(
                api_url if api_url else tr("provider.use_default_address")
            )
            self.custom_table.setItem(row, 3, api_item)
            self.custom_table.setItem(
                row, 4, QTableWidgetItem(str(len(data.get("models", {}))))
            )

    def _on_custom_add(self):
        """Add Provider"""
        dialog = ProviderDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_custom_data()
            self.show_success(tr("common.success"), tr("provider.added_success"))

    def _on_custom_edit(self):
        """Edit Provider"""
        row = self.custom_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("provider.select_first"))
            return

        name = self.custom_table.item(row, 0).text()
        dialog = ProviderDialog(self.main_window, provider_name=name, parent=self)
        if dialog.exec_():
            self._load_custom_data()
            self.show_success(tr("common.success"), tr("provider.updated_success"))

    def _on_custom_delete(self):
        """Delete Provider"""
        row = self.custom_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("provider.select_first"))
            return

        name = self.custom_table.item(row, 0).text()
        w = FluentMessageBox(
            tr("provider.delete_confirm_title"),
            tr("provider.delete_confirm", name=name),
            self,
        )
        if w.exec_():
            config = self.main_window.opencode_config or {}
            if "provider" in config and name in config["provider"]:
                del config["provider"][name]
                self.main_window.save_opencode_config()
                self._load_custom_data()
                self.show_success(
                    tr("common.success"), tr("provider.deleted_success", name=name)
                )

    def _on_custom_fetch_models(self):
        """Fetch model list"""
        row = self.custom_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("provider.select_first"))
            return

        provider_name = self.custom_table.item(row, 0).text()
        config = self.main_window.opencode_config or {}
        provider = config.get("provider", {}).get(provider_name, {})
        options = provider.get("options", {}) if isinstance(provider, dict) else {}
        if not options.get("baseURL"):
            self.show_warning(tr("common.info"), tr("provider.no_base_url"))
            return

        self._custom_fetch_models_for_provider(provider_name, options)

    def _custom_fetch_models_for_provider(
        self, provider_name: str, options: Dict[str, Any]
    ):
        if not hasattr(self, "_model_fetch_service"):
            self._model_fetch_service = ModelFetchService(self)
            self._model_fetch_service.fetch_finished.connect(
                self._on_custom_models_fetched
            )

        self.show_warning(
            tr("common.info"), tr("provider.fetch_models_hint", name=provider_name)
        )
        self._model_fetch_service.fetch_async(provider_name, options)

    def _on_custom_export_to_cli(self):
        """Export to CLI Tool"""
        row = self.custom_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("provider.select_first"))
            return

        provider_name = self.custom_table.item(row, 0).text()

        # Switch to CLI Export Page
        if hasattr(self.main_window, "cli_export_page"):
            self.main_window.switchTo(self.main_window.cli_export_page)
            # Pre-select Current Provider
            cli_page = self.main_window.cli_export_page
            index = cli_page.provider_combo.findText(provider_name)
            if index >= 0:
                cli_page.provider_combo.setCurrentIndex(index)
        else:
            self.show_warning(tr("common.info"), tr("provider.cli_page_unavailable"))

    def _on_custom_query_balance(self):
        """Query Balance"""
        row = self.custom_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("provider.select_first"))
            return

        provider_name = self.custom_table.item(row, 0).text()
        config = self.main_window.opencode_config or {}
        provider = config.get("provider", {}).get(provider_name, {})

        if not isinstance(provider, dict):
            self.show_warning(tr("common.info"), tr("provider.provider_not_exist"))
            return

        # Retrieve baseURL and apiKey
        options = provider.get("options", {})
        base_url = options.get("baseURL", "")
        api_key = options.get("apiKey", "")

        if not base_url:
            self.show_warning(tr("common.info"), tr("provider.no_base_url"))
            return

        if not api_key:
            self.show_warning(tr("common.info"), tr("provider.no_api_key"))
            return

        # Show loading indicator
        state_tooltip = StateToolTip(
            tr("provider.querying_balance"), tr("provider.please_wait"), self.window()
        )
        state_tooltip.move(state_tooltip.getSuitablePos())
        state_tooltip.show()

        # Query balance in background thread
        def query_thread():
            try:
                usage_data = self._custom_query_provider_usage(base_url, api_key)
                # Display result on main thread
                QMetaObject.invokeMethod(
                    self,
                    "_custom_show_balance_result",
                    Qt.QueuedConnection,
                    Q_ARG(str, provider_name),
                    Q_ARG(object, usage_data),
                    Q_ARG(str, api_key),
                    Q_ARG(object, state_tooltip),
                )
            except Exception as e:
                # Display error on main thread
                QMetaObject.invokeMethod(
                    self,
                    "_custom_show_balance_error",
                    Qt.QueuedConnection,
                    Q_ARG(str, str(e)),
                    Q_ARG(object, state_tooltip),
                )

        thread = threading.Thread(target=query_thread, daemon=True)
        thread.start()

    def _custom_query_provider_usage(
        self, base_url: str, api_key: str
    ) -> Dict[str, Any]:
        """Query Provider Usage (supports OpenAI API and NewAPI)"""
        import json
        from datetime import datetime, timedelta

        # Normalize base_url — remove trailing slash
        base_url = base_url.rstrip("/")

        # First try NewAPI endpoint
        try:
            return self._custom_query_newapi_usage(base_url, api_key)
        except Exception as newapi_error:
            # NewAPI failed, try OpenAI API
            pass

        # Attempt OpenAI API endpoint
        try:
            return self._custom_query_openai_usage(base_url, api_key)
        except Exception as openai_error:
            # Both methods failed, raise error
            raise Exception(
                f"Balance query failed. NewAPI: {str(newapi_error)[:50]}... OpenAI API: {str(openai_error)[:50]}..."
            )

    def _custom_query_newapi_usage(self, base_url: str, api_key: str) -> Dict[str, Any]:
        """Query NewAPI Usage"""
        import json

        # NewAPI balance query endpoint
        balance_url = f"{base_url}/api/usage/token"
        req = urllib.request.Request(balance_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                response_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"NewAPI query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"NewAPI request failed: {str(e)}")

        # Parse NewAPI response
        if not response_data.get("code") or "data" not in response_data:
            raise Exception("NewAPI response format is invalid")

        usage_data = response_data["data"]

        # NewAPI returns credits, need to convert to USD
        # Conversion rate: 500,000 credits = $1
        CONVERSION_RATE = 500000.0

        total_granted_points = usage_data.get("total_granted", 0)
        total_used_points = usage_data.get("total_used", 0)
        total_available_points = usage_data.get("total_available", 0)

        # Convert to USD
        total_balance = total_granted_points / CONVERSION_RATE
        used_balance = total_used_points / CONVERSION_RATE
        remaining_balance = total_available_points / CONVERSION_RATE

        # Check if quota is unlimited
        is_unlimited = usage_data.get("unlimited_quota", False)

        return {
            "api_type": "newapi",
            "token_name": usage_data.get("name", ""),
            "total_balance": total_balance,
            "used_balance": used_balance,
            "remaining_balance": remaining_balance,
            "is_unlimited": is_unlimited,
            "access_until": usage_data.get("expires_at", 0),
            "query_start_date": "",
            "query_end_date": "",
        }

    def _custom_query_openai_usage(self, base_url: str, api_key: str) -> Dict[str, Any]:
        """Query OpenAI API usage"""
        import json
        from datetime import datetime, timedelta

        # Normalize base_url — remove trailing slash
        base_url = base_url.rstrip("/")

        # Smartly handle /v1 path — if already present, do not add again
        if base_url.endswith("/v1"):
            api_base = base_url
        else:
            api_base = f"{base_url}/v1"

        # 1. Query subscription info
        subscription_url = f"{api_base}/dashboard/billing/subscription"
        req = urllib.request.Request(subscription_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                subscription_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"Subscription info query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"Request for subscription info failed: {str(e)}")

        total_balance = subscription_data.get("hard_limit_usd", 0.0)
        access_until = subscription_data.get("access_until", 0)
        is_unlimited = total_balance >= 100000000.0

        # 2. Query usage (last 100 days)
        now = datetime.now()
        start = now - timedelta(days=100)
        start_date = start.strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        usage_url = f"{api_base}/dashboard/billing/usage?start_date={start_date}&end_date={end_date}"
        req = urllib.request.Request(usage_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                usage_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"Usage query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"Request for usage failed: {str(e)}")

        # total_usage is in cents; divide by 100 to convert to USD
        total_usage_cents = usage_data.get("total_usage", 0.0)
        used_balance = total_usage_cents / 100.0

        # Calculate remaining quota
        remaining_balance = (
            float("inf") if is_unlimited else (total_balance - used_balance)
        )

        return {
            "api_type": "openai",
            "token_name": "",
            "total_balance": total_balance,
            "used_balance": used_balance,
            "remaining_balance": remaining_balance,
            "is_unlimited": is_unlimited,
            "access_until": access_until,
            "query_start_date": start_date,
            "query_end_date": end_date,
        }

        # 1. Query subscription info
        subscription_url = f"{api_base}/dashboard/billing/subscription"
        req = urllib.request.Request(subscription_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                subscription_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"Subscription info query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"Request for subscription info failed: {str(e)}")

        total_balance = subscription_data.get("hard_limit_usd", 0.0)
        access_until = subscription_data.get("access_until", 0)
        is_unlimited = total_balance >= 100000000.0

        # 2. Query usage (last 100 days)
        now = datetime.now()
        start = now - timedelta(days=100)
        start_date = start.strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        usage_url = f"{api_base}/dashboard/billing/usage?start_date={start_date}&end_date={end_date}"
        req = urllib.request.Request(usage_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                usage_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"Usage query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"Request for usage failed: {str(e)}")

        # total_usage is in cents; divide by 100 to convert to USD
        total_usage_cents = usage_data.get("total_usage", 0.0)
        used_balance = total_usage_cents / 100.0

        # Calculate remaining quota
        remaining_balance = (
            float("inf") if is_unlimited else (total_balance - used_balance)
        )

        return {
            "total_balance": total_balance,
            "used_balance": used_balance,
            "remaining_balance": remaining_balance,
            "is_unlimited": is_unlimited,
            "access_until": access_until,
            "query_start_date": start_date,
            "query_end_date": end_date,
        }

    @pyqtSlot(str, object, str, object)
    def _custom_show_balance_result(
        self,
        provider_name: str,
        usage_data: Dict[str, Any],
        api_key: str,
        state_tooltip,
    ):
        """Display balance query results"""
        state_tooltip.setContent(tr("provider.query_complete"))
        state_tooltip.setState(True)
        state_tooltip.close()

        # Create results dialog
        dialog = BalanceResultDialog(provider_name, usage_data, api_key, self)
        dialog.exec_()

    @pyqtSlot(str, object)
    def _custom_show_balance_error(self, error_msg: str, state_tooltip):
        """Display balance query error"""
        state_tooltip.setContent(tr("provider.query_failed"))
        state_tooltip.setState(False)
        state_tooltip.close()

        self.show_error(
            tr("common.error"), tr("provider.query_balance_error", error=error_msg)
        )

    # ==================== Native Provider Methods ====================

    def _load_native_data(self):
        """Load native Provider data"""
        self.native_table.setRowCount(0)

        # Read configured credentials
        auth_data = {}
        try:
            auth_data = self.auth_manager.read_auth()
        except Exception:
            pass

        for provider in NATIVE_PROVIDERS:
            row = self.native_table.rowCount()
            self.native_table.insertRow(row)

            # Provider name
            name_item = QTableWidgetItem(provider.name)
            name_item.setData(Qt.UserRole, provider.id)
            self.native_table.setItem(row, 0, name_item)

            # SDK
            self.native_table.setItem(row, 1, QTableWidgetItem(provider.sdk))

            # Status
            is_configured = provider.id in auth_data and auth_data[provider.id]
            status_text = (
                tr("native_provider.configured")
                if is_configured
                else tr("native_provider.not_configured")
            )
            status_item = QTableWidgetItem(status_text)
            if is_configured:
                status_item.setForeground(QColor("#4CAF50"))
            else:
                status_item.setForeground(QColor("#9E9E9E"))
            self.native_table.setItem(row, 2, status_item)

            # Environment variables
            env_vars = ", ".join(provider.env_vars) if provider.env_vars else "-"
            env_item = QTableWidgetItem(env_vars)
            env_item.setToolTip(env_vars)
            self.native_table.setItem(row, 3, env_item)

    def _get_selected_native_provider(self) -> Optional[NativeProviderConfig]:
        """Get currently selected native Provider"""
        row = self.native_table.currentRow()
        if row < 0:
            return None
        provider_id = self.native_table.item(row, 0).data(Qt.UserRole)
        return get_native_provider(provider_id)

    def _on_native_config(self):
        """Configure native Provider"""
        provider = self._get_selected_native_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        dialog = NativeProviderDialog(
            self.main_window,
            provider,
            self.auth_manager,
            self.env_detector,
            parent=self,
        )
        if dialog.exec_():
            self._load_native_data()
            self.show_success(
                tr("common.success"),
                tr("native_provider.config_saved", name=provider.name),
            )

    def _on_native_test(self):
        """Test connection"""
        provider = self._get_selected_native_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        if not provider.test_endpoint:
            self.show_warning(
                tr("common.info"), tr("native_provider.test_not_supported")
            )
            return

        # Get authentication credentials
        auth_data = self.auth_manager.get_provider_auth(provider.id)
        if not auth_data:
            self.show_error(
                tr("provider.test_failed"), tr("provider.please_configure_provider")
            )
            return

        api_key = auth_data.get("apiKey", "")
        if api_key:
            api_key = _resolve_env_value(api_key)

        if not api_key:
            self.show_error(
                tr("provider.test_failed"), tr("provider.api_key_not_found")
            )
            return

        # Get baseURL
        config = self.main_window.opencode_config or {}
        provider_options = (
            config.get("provider", {}).get(provider.id, {}).get("options", {})
        )
        base_url = provider_options.get("baseURL", "")

        if not base_url:
            default_urls = {
                "anthropic": "https://api.anthropic.com",
                "openai": "https://api.openai.com",
                "gemini": "https://generativelanguage.googleapis.com",
                "xai": "https://api.x.ai",
                "groq": "https://api.groq.com",
                "openrouter": "https://openrouter.ai/api",
                "deepseek": "https://api.deepseek.com",
                "opencode": "https://api.opencode.ai",
            }
            base_url = default_urls.get(provider.id, "")

        if not base_url:
            self.show_error(
                tr("provider.test_failed"), tr("provider.cannot_determine_api_address")
            )
            return

        test_url = base_url.rstrip("/") + provider.test_endpoint

        # Execute test
        self.show_warning("Testing...", "Testing connection...")

        start_time = time.time()
        try:
            req = urllib.request.Request(test_url)
            req.add_header("Authorization", f"Bearer {api_key}")
            req.add_header("x-api-key", api_key)
            with urllib.request.urlopen(req, timeout=10) as resp:
                elapsed = int((time.time() - start_time) * 1000)
                self.show_success(
                    tr("provider.connection_success"),
                    f"{tr('provider.response_time')}: {elapsed}ms",
                )
        except urllib.error.HTTPError as e:
            self.show_error(
                tr("provider.connection_failed"), f"HTTP {e.code}: {e.reason}"
            )
        except Exception as e:
            self.show_error(tr("provider.connection_failed"), str(e))

    def _on_native_delete(self):
        """Delete native Provider configuration"""
        provider = self._get_selected_native_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        # Check if already configured
        auth_data = self.auth_manager.get_provider_auth(provider.id)
        if not auth_data:
            self.show_warning(
                tr("common.info"), tr("native_provider.provider_not_configured")
            )
            return

        # Confirm deletion
        msg_box = FluentMessageBox(
            "Confirm Deletion",
            f"Are you sure you want to delete the configuration for {provider.name}?\nThis will remove authentication credentials and option settings.",
            self,
        )
        if msg_box.exec_():
            # Delete authentication credentials
            self.auth_manager.delete_provider_auth(provider.id)

            # Delete configuration from opencode.json
            config = self.main_window.opencode_config or {}
            if "provider" in config and provider.id in config["provider"]:
                del config["provider"][provider.id]
                self.main_window.save_opencode_config()

            self._load_native_data()
            self.show_success(
                tr("common.success"),
                tr("native_provider.config_deleted", name=provider.name),
            )

    def _on_native_detect_configured(self):
        """Detect configured native Providers"""
        detected = []
        for provider in NATIVE_PROVIDERS:
            if not provider.env_vars:
                continue
            for env_var in provider.env_vars:
                value = os.environ.get(env_var)
                if value:
                    detected.append(f"{provider.name} ({env_var})")
                    break

        if detected:
            msg = "Detected the following configured Providers:\n\n" + "\n".join(detected)
            self.show_success("Detection Complete", msg)
        else:
            self.show_warning("Detection Complete", "No configured Providers detected")

    def _is_balance_query_supported(
        self, provider_id: str, base_url: str
    ) -> Tuple[bool, str]:
        """Check whether the current Provider supports balance queries (to avoid crashes from incompatible interfaces)"""
        unsupported_ids = {
            "zhipuai",
            "zhipuai-coding-plan",
            "gemini",
            "google-vertex",
            "azure",
            "amazon-bedrock",
            "github-copilot",
        }
        if provider_id in unsupported_ids:
            return (
                False,
                "The current Provider does not currently support the generic balance query interface (only services compatible with the NewAPI/OpenAI billing interface are supported).",
            )

        if not base_url:
            return False, "No valid baseURL configured; balance query is unavailable."

        return True, ""

    def _on_native_query_balance(self):
        """Query native Provider balance"""
        provider = self._get_selected_native_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        # Get authentication credentials
        auth_data = self.auth_manager.get_provider_auth(provider.id)
        if not auth_data:
            self.show_error(
                tr("provider.test_failed"), tr("provider.please_configure_provider")
            )
            return

        api_key = auth_data.get("apiKey", "")
        if api_key:
            api_key = _resolve_env_value(api_key)

        if not api_key:
            self.show_error(
                tr("provider.test_failed"), tr("provider.api_key_not_found")
            )
            return

        # Get baseURL
        config = self.main_window.opencode_config or {}
        provider_options = (
            config.get("provider", {}).get(provider.id, {}).get("options", {})
        )
        base_url = provider_options.get("baseURL", "")

        if not base_url:
            default_urls = {
                "anthropic": "https://api.anthropic.com",
                "openai": "https://api.openai.com",
                "gemini": "https://generativelanguage.googleapis.com",
                "xai": "https://api.x.ai",
                "groq": "https://api.groq.com",
                "openrouter": "https://openrouter.ai/api",
                "deepseek": "https://api.deepseek.com",
                "opencode": "https://api.opencode.ai",
            }
            base_url = default_urls.get(provider.id, "")

        if not base_url:
            self.show_error(
                tr("provider.test_failed"), tr("provider.cannot_determine_api_address")
            )
            return

        supported, reason = self._is_balance_query_supported(provider.id, base_url)
        if not supported:
            self.show_warning("Balance Query Unavailable", reason)
            return

        # Show loading indicator
        state_tooltip = StateToolTip(
            tr("provider.querying_balance"), tr("provider.please_wait"), self.window()
        )
        state_tooltip.move(state_tooltip.getSuitablePos())
        state_tooltip.show()

        # Query balance in background thread
        def query_thread():
            try:
                usage_data = self._custom_query_provider_usage(base_url, api_key)
                # Display result on main thread
                QMetaObject.invokeMethod(
                    self,
                    "_custom_show_balance_result",
                    Qt.QueuedConnection,
                    Q_ARG(str, provider.name),
                    Q_ARG(object, usage_data),
                    Q_ARG(str, api_key),
                    Q_ARG(object, state_tooltip),
                )
            except Exception as e:
                # Display error on main thread
                QMetaObject.invokeMethod(
                    self,
                    "_custom_show_balance_error",
                    Qt.QueuedConnection,
                    Q_ARG(str, str(e)),
                    Q_ARG(object, state_tooltip),
                )

        thread = threading.Thread(target=query_thread, daemon=True)
        thread.start()


class BalanceResultDialog(BaseDialog):
    """Balance query result dialog"""

    def __init__(
        self,
        provider_name: str,
        usage_data: Dict[str, Any],
        api_key: str = "",
        parent=None,
    ):
        super().__init__(parent)
        self.provider_name = provider_name
        self.usage_data = usage_data
        self.api_key = api_key
        self.setWindowTitle(tr("provider.balance_info"))
        self.setMinimumSize(500, 400)
        self._setup_ui()

    def _mask_api_key(self, api_key: str) -> str:
        """Mask the middle portion of the API Key"""
        if not api_key or len(api_key) < 10:
            return "***"
        # Show first 4 and last 4 characters, replace middle with ***
        return f"{api_key[:4]}***{api_key[-4:]}"

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Title
        title = TitleLabel(tr("provider.balance_info"), self)
        layout.addWidget(title)

        # Provider Name and Key
        provider_key_layout = QHBoxLayout()
        provider_label = BodyLabel(
            f"{tr('provider.provider_name')}: {self.provider_name}", self
        )
        provider_key_layout.addWidget(provider_label)

        # Show masked API Key
        if self.api_key:
            masked_key = self._mask_api_key(self.api_key)
            key_label = CaptionLabel(f"Key: {masked_key}", self)
            key_label.setStyleSheet("color: #888888; margin-left: 10px;")
            provider_key_layout.addWidget(key_label)

        provider_key_layout.addStretch()
        layout.addLayout(provider_key_layout)

        # API type (for NewAPI)
        api_type = self.usage_data.get("api_type", "openai")
        if api_type == "newapi":
            api_type_label = CaptionLabel(f"API Type: NewAPI / One-API", self)
            api_type_label.setStyleSheet("color: #888888;")
            layout.addWidget(api_type_label)

            # Token Name
            token_name = self.usage_data.get("token_name", "")
            if token_name:
                token_label = CaptionLabel(f"Token Name: {token_name}", self)
                token_label.setStyleSheet("color: #888888;")
                layout.addWidget(token_label)

        # Balance info card
        card = QWidget(self)
        card_layout = QVBoxLayout(card)
        card_layout.setSpacing(16)

        # Check if quota is unlimited
        is_unlimited = self.usage_data.get("is_unlimited", False)

        # ========== Key Quota Section ==========
        quota_section = QWidget(self)
        quota_layout = QVBoxLayout(quota_section)
        quota_layout.setSpacing(8)
        quota_layout.setContentsMargins(0, 0, 0, 0)

        # Section title
        quota_title = StrongBodyLabel(tr("provider.key_quota_info"), self)
        quota_layout.addWidget(quota_title)

        # Key quota
        key_quota_layout = QHBoxLayout()
        key_quota_layout.addWidget(BodyLabel(tr("provider.key_quota") + ":", self))
        if is_unlimited:
            key_quota_value = BodyLabel("Unlimited", self)
            key_quota_value.setStyleSheet(
                "font-weight: bold; color: #107c10; font-size: 15px;"
            )
        else:
            key_quota_value = BodyLabel(
                self._format_currency(self.usage_data["total_balance"]), self
            )
            key_quota_value.setStyleSheet(
                "font-weight: bold; color: #0078d4; font-size: 15px;"
            )
        key_quota_layout.addWidget(key_quota_value)
        key_quota_layout.addStretch()
        quota_layout.addLayout(key_quota_layout)

        # Key balance
        key_balance_layout = QHBoxLayout()
        key_balance_layout.addWidget(BodyLabel(tr("provider.key_balance") + ":", self))
        if is_unlimited:
            key_balance_value = BodyLabel("Unlimited", self)
            key_balance_value.setStyleSheet(
                "font-weight: bold; color: #107c10; font-size: 15px;"
            )
        else:
            remaining = self.usage_data["remaining_balance"]
            key_balance_value = BodyLabel(self._format_currency(remaining), self)
            color = "#107c10" if remaining > 10 else "#d13438"
            key_balance_value.setStyleSheet(
                f"font-weight: bold; color: {color}; font-size: 15px;"
            )
        key_balance_layout.addWidget(key_balance_value)
        key_balance_layout.addStretch()
        quota_layout.addLayout(key_balance_layout)

        card_layout.addWidget(quota_section)

        # Separator line
        separator1 = QWidget(self)
        separator1.setFixedHeight(1)
        separator1.setStyleSheet("background-color: #e0e0e0;")
        card_layout.addWidget(separator1)

        # ========== Usage Details Section ==========
        usage_section = QWidget(self)
        usage_layout = QVBoxLayout(usage_section)
        usage_layout.setSpacing(8)
        usage_layout.setContentsMargins(0, 0, 0, 0)

        # Section title
        usage_title = StrongBodyLabel(tr("provider.usage_details"), self)
        usage_layout.addWidget(usage_title)

        # Used
        used_layout = QHBoxLayout()
        used_layout.addWidget(BodyLabel(tr("provider.used") + ":", self))
        used_value = BodyLabel(
            self._format_currency(self.usage_data["used_balance"]), self
        )
        used_value.setStyleSheet("font-weight: bold; color: #d13438;")
        used_layout.addWidget(used_value)
        used_layout.addStretch()
        usage_layout.addLayout(used_layout)

        # Usage rate (shown only for limited quota)
        if not is_unlimited and self.usage_data["total_balance"] > 0:
            usage_rate = (
                self.usage_data["used_balance"] / self.usage_data["total_balance"]
            ) * 100
            usage_rate_layout = QHBoxLayout()
            usage_rate_layout.addWidget(
                BodyLabel(tr("provider.usage_rate") + ":", self)
            )
            usage_rate_value = BodyLabel(f"{usage_rate:.2f}%", self)
            usage_rate_value.setStyleSheet("font-weight: bold; color: #888888;")
            usage_rate_layout.addWidget(usage_rate_value)
            usage_rate_layout.addStretch()
            usage_layout.addLayout(usage_rate_layout)

        card_layout.addWidget(usage_section)

        # Separator line
        separator2 = QWidget(self)
        separator2.setFixedHeight(1)
        separator2.setStyleSheet("background-color: #e0e0e0;")
        card_layout.addWidget(separator2)

        # ========== Other Info Section ==========
        other_section = QWidget(self)
        other_layout = QVBoxLayout(other_section)
        other_layout.setSpacing(8)
        other_layout.setContentsMargins(0, 0, 0, 0)

        # Expiry date
        if self.usage_data["access_until"] > 0:
            expiry_layout = QHBoxLayout()
            expiry_layout.addWidget(BodyLabel(tr("provider.access_until") + ":", self))
            expiry_date = datetime.fromtimestamp(self.usage_data["access_until"])
            expiry_value = BodyLabel(expiry_date.strftime("%Y-%m-%d %H:%M:%S"), self)
            expiry_layout.addWidget(expiry_value)
            expiry_layout.addStretch()
            other_layout.addLayout(expiry_layout)
        else:
            # Never expires
            expiry_layout = QHBoxLayout()
            expiry_layout.addWidget(BodyLabel(tr("provider.expiry") + ":", self))
            expiry_value = BodyLabel(tr("provider.never_expire"), self)
            expiry_value.setStyleSheet("color: #107c10;")
            expiry_layout.addWidget(expiry_value)
            expiry_layout.addStretch()
            other_layout.addLayout(expiry_layout)

        # Query time range (shown only for OpenAI API)
        if api_type == "openai" and self.usage_data["query_start_date"]:
            date_range_layout = QHBoxLayout()
            date_range_layout.addWidget(
                BodyLabel(tr("provider.query_period") + ":", self)
            )
            date_range_value = CaptionLabel(
                f"{self.usage_data['query_start_date']} ~ {self.usage_data['query_end_date']}",
                self,
            )
            date_range_layout.addWidget(date_range_value)
            date_range_layout.addStretch()
            other_layout.addLayout(date_range_layout)

        card_layout.addWidget(other_section)

        # Add descriptive text
        note_label = CaptionLabel(
            tr("provider.balance_note"),
            self,
        )
        note_label.setStyleSheet("color: #888888; font-style: italic;")
        card_layout.addWidget(note_label)

        layout.addWidget(card)
        layout.addStretch()

        # Close button
        close_btn = PrimaryPushButton(tr("common.close"), self)
        close_btn.clicked.connect(self.accept)
        layout.addWidget(close_btn)

    def _format_currency(self, value: float) -> str:
        """Format currency"""
        if value == float("inf"):
            return tr("provider.unlimited")
        return f"${value:.2f}"


class ModelPresetCustomDialog(BaseDialog):
    """Model preset custom dialog"""

    def __init__(self, category: str, preset_name: str = "", parent=None):
        super().__init__(parent)
        self.category = category
        self.preset_name = preset_name
        self._preset: Dict[str, Any] = {}

        self.setWindowTitle(tr("provider.custom_preset"))
        self.setMinimumSize(560, 420)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(TitleLabel(tr("provider.custom_preset"), self))
        layout.addWidget(BodyLabel(tr("provider.category") + " " + self.category, self))

        name_layout = QHBoxLayout()
        name_layout.addWidget(BodyLabel(tr("provider.custom_preset_name"), self))
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(tr("provider.custom_preset_placeholder"))
        if self.preset_name:
            self.name_edit.setText(self.preset_name)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        layout.addWidget(
            BodyLabel(
                tr("provider.custom_preset_config"),
                self,
            )
        )
        self.config_edit = PlainTextEdit(self)
        self.config_edit.setPlaceholderText(
            tr("provider.custom_preset_json_placeholder")
        )
        self.config_edit.setPlainText(
            json.dumps(
                {
                    "attachment": False,
                    "modalities": {"input": ["text"], "output": ["text"]},
                    "limit": {"context": 200000, "output": 16000},
                    "options": {},
                    "variants": {},
                },
                indent=2,
                ensure_ascii=False,
            )
        )
        layout.addWidget(self.config_edit, 1)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

        # Initialize
        self._on_series_changed(self.series_combo.currentText())

    def _on_series_changed(self, series: str):
        self.model_list.clear()
        # Convert display names back to original keys
        original_key = self._series_map.get(series, series)
        if original_key in PRESET_MODEL_CONFIGS:
            models = PRESET_MODEL_CONFIGS[original_key]["models"]
            for model_id, data in models.items():
                self.model_list.addItem(f"{model_id} - {data.get('name', '')}")

    def _on_add(self):
        selected = self.model_list.selectedItems()
        if not selected:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.select_at_least_one_model"), parent=self
            )
            return

        series = self.series_combo.currentText()
        # Convert display names back to original keys
        original_key = self._series_map.get(series, series)
        series_data = PRESET_MODEL_CONFIGS.get(original_key, {})
        models_data = series_data.get("models", {})

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "provider" not in config:
            config["provider"] = {}

        # Validate that the Provider exists and has a complete structure
        if self.provider_name not in config["provider"]:
            InfoBar.error(
                "Error",
                f'Provider "{self.provider_name}" does not exist. Please create it first on the Provider Management page.',
                parent=self,
            )
            return

        provider = config["provider"][self.provider_name]

        # Check whether the Provider structure is complete
        if "npm" not in provider or "options" not in provider:
            InfoBar.error(
                "Error",
                f'Provider "{self.provider_name}" configuration is incomplete. Please complete the configuration first on the Provider Management page.',
                parent=self,
            )
            return

        # Ensure the 'models' field exists
        if "models" not in provider:
            provider["models"] = {}

        models = provider["models"]
        added = 0

        for item in selected:
            model_id = item.text().split(" - ")[0]
            if model_id in models_data:
                preset = models_data[model_id]
                model_cfg = {
                    "name": preset.get("name", ""),
                    "attachment": preset.get("attachment", False),
                    "options": preset.get("options", {}),
                    "variants": preset.get("variants", {}),
                }

                # Retain only valid numeric 'limit' fields to avoid generating 'limit: {}'
                preset_limit = preset.get("limit", {})
                if isinstance(preset_limit, dict):
                    normalized_limit = {}
                    if isinstance(preset_limit.get("context"), int):
                        normalized_limit["context"] = preset_limit["context"]
                    if isinstance(preset_limit.get("output"), int):
                        normalized_limit["output"] = preset_limit["output"]
                    if normalized_limit:
                        model_cfg["limit"] = normalized_limit

                models[model_id] = model_cfg
                added += 1

        self.main_window.save_opencode_config()
        InfoBar.success(
            tr("common.success"), tr("dialog.models_added", count=added), parent=self
        )
        self.accept()


# ==================== MCP Page ====================
class NativeProviderPage(BasePage):
    """Native Provider Configuration Page — Manage native AI service providers officially supported by OpenCode"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("native_provider.title"), parent)
        self.main_window = main_window
        self.auth_manager = AuthManager()
        self.env_detector = EnvVarDetector()
        self._setup_ui()
        self._load_data()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh the list when configuration changes"""
        self._load_data()

    def _setup_ui(self):
        """Initialize UI layout"""
        # Toolbar
        toolbar = QHBoxLayout()

        self.config_btn = PrimaryPushButton(
            FIF.SETTING, tr("native_provider.config_provider"), self
        )
        self.config_btn.clicked.connect(self._on_config)
        toolbar.addWidget(self.config_btn)

        self.detect_btn = PushButton(
            FIF.SEARCH, tr("native_provider.detect_configured"), self
        )
        self.detect_btn.clicked.connect(self._on_detect_configured)
        toolbar.addWidget(self.detect_btn)

        self.test_btn = PushButton(
            FIF.WIFI, tr("native_provider.test_connection"), self
        )
        self.test_btn.clicked.connect(self._on_test)
        toolbar.addWidget(self.test_btn)

        self.delete_btn = PushButton(
            FIF.DELETE, tr("native_provider.delete_config"), self
        )
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        # Commented out balance query button — Native Provider does not require this feature
        # self.query_balance_btn = PushButton(
        #     FIF.MARKET, tr("provider.query_balance"), self
        # )
        # self.query_balance_btn.clicked.connect(self._on_query_balance)
        # toolbar.addWidget(self.query_balance_btn)

        toolbar.addStretch()
        self._layout.addLayout(toolbar)

        # Provider list table
        self.table = TableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("native_provider.provider_name"),
                tr("provider.sdk_type"),
                tr("native_provider.status"),
                tr("native_provider.env_vars"),
            ]
        )

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 160)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 80)
        header.setSectionResizeMode(3, QHeaderView.Stretch)

        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_config)
        self._layout.addWidget(self.table)

    def _load_data(self):
        """Load Provider data"""
        self.table.setRowCount(0)

        # Read configured credentials
        auth_data = {}
        try:
            auth_data = self.auth_manager.read_auth()
        except Exception:
            pass

        for provider in NATIVE_PROVIDERS:
            row = self.table.rowCount()
            self.table.insertRow(row)

            # Provider name
            name_item = QTableWidgetItem(provider.name)
            name_item.setData(Qt.UserRole, provider.id)
            self.table.setItem(row, 0, name_item)

            # SDK
            self.table.setItem(row, 1, QTableWidgetItem(provider.sdk))

            # Status — Check both auth.json and environment variables
            has_auth = provider.id in auth_data and auth_data[provider.id]
            has_env = bool(self.env_detector.detect_env_vars(provider.id))

            # Determine status and color
            if has_auth and has_env:
                # Both present: green, display "Configured"
                status_text = tr("native_provider.configured")
                status_color = "#4CAF50"  # Green
                status_tooltip = "auth.json + environment variables"
            elif has_auth:
                # Only auth.json: green, display "Configured"
                status_text = tr("native_provider.configured")
                status_color = "#4CAF50"  # Green
                status_tooltip = "auth.json"
            elif has_env:
                # Only environment variables: blue, display "Configured (ENV)"
                status_text = tr("native_provider.configured") + "(ENV)"
                status_color = "#2196F3"  # Blue
                status_tooltip = "Environment variables configured, but not saved to auth.json"
            else:
                # Neither present: gray, display "Not Configured"
                status_text = tr("native_provider.not_configured")
                status_color = "#9E9E9E"  # Gray
                status_tooltip = ""

            status_item = QTableWidgetItem(status_text)
            status_item.setForeground(QColor(status_color))
            if status_tooltip:
                status_item.setToolTip(status_tooltip)
            self.table.setItem(row, 2, status_item)

            # Environment variables
            env_vars = ", ".join(provider.env_vars) if provider.env_vars else "-"
            env_item = QTableWidgetItem(env_vars)
            env_item.setToolTip(env_vars)
            self.table.setItem(row, 3, env_item)

    def _get_selected_provider(self) -> Optional[NativeProviderConfig]:
        """Get the currently selected Provider"""
        row = self.table.currentRow()
        if row < 0:
            return None
        provider_id = self.table.item(row, 0).data(Qt.UserRole)
        return get_native_provider(provider_id)

    def _on_config(self):
        """Configure Provider"""
        provider = self._get_selected_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        dialog = NativeProviderDialog(
            self.main_window,
            provider,
            self.auth_manager,
            self.env_detector,
            parent=self,
        )
        if dialog.exec_():
            self._load_data()
            self.show_success(
                tr("common.success"),
                tr("native_provider.config_saved", name=provider.name),
            )

    def _on_test(self):
        """Test connection"""
        provider = self._get_selected_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        if not provider.test_endpoint:
            self.show_warning(
                tr("common.info"), tr("native_provider.test_not_supported")
            )
            return

        # Retrieve authentication info — prioritize auth.json, fallback to environment variables
        auth_data = self.auth_manager.get_provider_auth(provider.id)
        api_key = ""

        if auth_data:
            api_key = auth_data.get("apiKey", "")
            if api_key:
                api_key = _resolve_env_value(api_key)

        # If not present in auth.json, attempt to retrieve from environment variables
        if not api_key:
            env_vars = self.env_detector.detect_env_vars(provider.id)
            if env_vars:
                # Retrieve the first detected environment variable value
                api_key = list(env_vars.values())[0]

        if not api_key:
            self.show_error(
                tr("provider.test_failed"),
                tr("provider.api_key_not_found") + ". Please configure a Provider or set environment variables first.",
            )
            return

        # Retrieve baseURL — prioritize default value from NativeProviderConfig
        base_url = ""

        # 1. First, retrieve default baseURL from provider's option_fields
        for field in provider.option_fields:
            if (
                field.name == "baseURL"
                and field.default is not None
                and field.default != ""
            ):
                base_url = field.default
                break

        # 2. If no default exists, retrieve from opencode_config
        if not base_url:
            config = self.main_window.opencode_config or {}
            provider_options = (
                config.get("provider", {}).get(provider.id, {}).get("options", {})
            )
            base_url = provider_options.get("baseURL", "")

        # 3. Finally, use the hardcoded default URL
        if not base_url:
            default_urls = {
                "anthropic": "https://api.anthropic.com",
                "openai": "https://api.openai.com",
                "gemini": "https://generativelanguage.googleapis.com",
                "xai": "https://api.x.ai",
                "groq": "https://api.groq.com",
                "openrouter": "https://openrouter.ai/api",
                "deepseek": "https://api.deepseek.com",
                "opencode": "https://api.opencode.ai/v1",
                "zhipuai": "https://open.bigmodel.cn/api/paas/v4",
                "zhipuai-coding-plan": "https://open.bigmodel.cn/api/coding/paas/v4",
                "zai": "https://api.z.ai/api/paas/v4",
                "zai-coding-plan": "https://api.z.ai/api/coding/paas/v4",
            }
            base_url = default_urls.get(provider.id, "")

        if not base_url:
            self.show_error(
                tr("provider.test_failed"), tr("provider.cannot_determine_api_address")
            )
            return

        test_url = base_url.rstrip("/") + provider.test_endpoint

        # Execute test
        InfoBar.info("Testing...", f"Testing connection: {test_url}", parent=self)

        start_time = time.time()
        try:
            req = urllib.request.Request(test_url)
            req.add_header("Authorization", f"Bearer {api_key}")
            req.add_header("x-api-key", api_key)
            with urllib.request.urlopen(req, timeout=10) as resp:
                elapsed = int((time.time() - start_time) * 1000)
                self.show_success(
                    tr("provider.connection_success"),
                    f"{tr('provider.response_time')}: {elapsed}ms",
                )
        except urllib.error.HTTPError as e:
            self.show_error(
                tr("provider.connection_failed"), f"HTTP {e.code}: {e.reason}"
            )
        except Exception as e:
            self.show_error(tr("provider.connection_failed"), str(e))

    def _on_delete(self):
        """Delete configuration"""
        provider = self._get_selected_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        # Check if already configured
        auth_data = self.auth_manager.get_provider_auth(provider.id)
        if not auth_data:
            self.show_warning(
                tr("common.info"), tr("native_provider.provider_not_configured")
            )
            return

        # Confirm deletion
        msg_box = FluentMessageBox(
            "Confirm Deletion",
            f"Are you sure you want to delete the configuration for {provider.name}?\nThis will remove authentication credentials and option settings.",
            self,
        )
        if msg_box.exec_() != QMessageBox.Yes:
            return

        # Delete authentication
        try:
            self.auth_manager.delete_provider_auth(provider.id)
        except Exception as e:
            self.show_error("Deletion failed", f"Failed to delete authentication configuration: {e}")
            return

        # Delete options
        config = self.main_window.opencode_config or {}
        if "provider" in config and provider.id in config["provider"]:
            if "options" in config["provider"][provider.id]:
                del config["provider"][provider.id]["options"]
                if not config["provider"][provider.id]:
                    del config["provider"][provider.id]
                self.main_window.opencode_config = config
                self.main_window.save_opencode_config()

        self.show_success("Deletion successful", f"{provider.name} configuration deleted")
        self._load_data()

    def _on_detect_configured(self):
        """Detect configured native Providers — checks both auth.json and environment variables"""
        # Read auth.json
        auth_data = {}
        try:
            auth_data = self.auth_manager.read_auth()
        except Exception:
            pass

        # Count configured Providers
        auth_providers = []  # Configured in auth.json
        env_providers = []  # Configured via environment variables

        for provider in NATIVE_PROVIDERS:
            has_auth = provider.id in auth_data and auth_data[provider.id]
            has_env = bool(self.env_detector.detect_env_vars(provider.id))

            if has_auth:
                auth_providers.append(provider.name)
            if has_env and not has_auth:
                # Only environment variables, no auth.json
                env_vars = self.env_detector.detect_env_vars(provider.id)
                env_names = ", ".join(env_vars.keys())
                env_providers.append(f"{provider.name} ({env_names})")

        if auth_providers or env_providers:
            message = ""

            if auth_providers:
                message += f"Configured in auth.json folder ({len(auth_providers)}):\n"
                message += "\n".join([f"  [OK] {name}" for name in auth_providers])
                message += "\n\n"

            if env_providers:
                message += f"Dev environment variables configured ({len(env_providers)}):\n"
                message += "\n".join([f"  [OK] {name}" for name in env_providers])
                message += "\n\nTip: Providers configured via environment variables can be used directly, "
                message += 'but it is recommended to click "Configure Provider" to save them to auth.json for easier management'

            # Show result dialog
            w = FluentMessageBox("Detection Result", message.strip(), self)
            w.exec_()

            # Refresh list
            self._load_data()
        else:
            InfoBar.info("Detection Result", "No configured native providers detected", parent=self)

    def _is_balance_query_supported(
        self, provider_id: str, base_url: str
    ) -> Tuple[bool, str]:
        """Check whether the current Provider supports balance queries (to avoid crashes from incompatible interfaces)"""
        unsupported_ids = {
            "zhipuai",
            "zhipuai-coding-plan",
            "gemini",
            "google-vertex",
            "azure",
            "amazon-bedrock",
            "github-copilot",
        }
        if provider_id in unsupported_ids:
            return (
                False,
                "The current Provider does not currently support the generic balance query interface (only services compatible with the NewAPI/OpenAI billing interface are supported).",
            )

        if not base_url:
            return False, "No valid baseURL configured; balance query is unavailable."

        return True, ""

    def _on_query_balance(self):
        """Query Balance"""
        provider = self._get_selected_provider()
        if not provider:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Provider")
            )
            return

        # Get authentication credentials
        auth_data = self.auth_manager.get_provider_auth(provider.id)
        if not auth_data:
            self.show_warning(
                tr("common.info"), tr("native_provider.provider_not_configured")
            )
            return

        # Get API Key
        api_key = auth_data.get("apiKey", "")
        if not api_key:
            self.show_warning(tr("common.info"), tr("provider.no_api_key"))
            return

        # Get baseURL
        config = self.main_window.opencode_config or {}
        provider_config = config.get("provider", {}).get(provider.id, {})
        options = provider_config.get("options", {})
        base_url = options.get("baseURL", provider.default_base_url)

        if not base_url:
            self.show_warning(tr("common.info"), tr("provider.no_base_url"))
            return

        supported, reason = self._is_balance_query_supported(provider.id, base_url)
        if not supported:
            self.show_warning("Balance Query Unavailable", reason)
            return

        # Show loading indicator
        state_tooltip = StateToolTip(
            tr("provider.querying_balance"), tr("provider.please_wait"), self.window()
        )
        state_tooltip.move(state_tooltip.getSuitablePos())
        state_tooltip.show()

        # Query balance in background thread
        def query_thread():
            try:
                usage_data = self._query_provider_usage(base_url, api_key)
                # Display result on main thread
                QMetaObject.invokeMethod(
                    self,
                    "_show_balance_result",
                    Qt.QueuedConnection,
                    Q_ARG(str, provider.name),
                    Q_ARG(object, usage_data),
                    Q_ARG(str, api_key),
                    Q_ARG(object, state_tooltip),
                )
            except Exception as e:
                # Display error on main thread
                QMetaObject.invokeMethod(
                    self,
                    "_show_balance_error",
                    Qt.QueuedConnection,
                    Q_ARG(str, str(e)),
                    Q_ARG(object, state_tooltip),
                )

        thread = threading.Thread(target=query_thread, daemon=True)
        thread.start()

    def _query_provider_usage(self, base_url: str, api_key: str) -> Dict[str, Any]:
        """Query Provider Usage (supports OpenAI API and NewAPI)"""
        import json
        from datetime import datetime, timedelta

        # Normalize base_url — remove trailing slash
        base_url = base_url.rstrip("/")

        # First try NewAPI endpoint
        try:
            return self._query_newapi_usage(base_url, api_key)
        except Exception as newapi_error:
            # NewAPI failed, try OpenAI API
            pass

        # Attempt OpenAI API endpoint
        try:
            return self._query_openai_usage(base_url, api_key)
        except Exception as openai_error:
            # Both methods failed, raise error
            raise Exception(
                f"Balance query failed. NewAPI: {str(newapi_error)[:50]}... OpenAI API: {str(openai_error)[:50]}..."
            )

    def _query_newapi_usage(self, base_url: str, api_key: str) -> Dict[str, Any]:
        """Query NewAPI Usage"""
        import json

        # NewAPI balance query endpoint
        balance_url = f"{base_url}/api/usage/token"
        req = urllib.request.Request(balance_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                response_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"NewAPI query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"NewAPI request failed: {str(e)}")

        # Parse NewAPI response
        if not response_data.get("code") or "data" not in response_data:
            raise Exception("NewAPI response format is invalid")

        usage_data = response_data["data"]

        # NewAPI returns credits, need to convert to USD
        # Conversion rate: 500,000 credits = $1
        CONVERSION_RATE = 500000.0

        total_granted_points = usage_data.get("total_granted", 0)
        total_used_points = usage_data.get("total_used", 0)
        total_available_points = usage_data.get("total_available", 0)

        # Convert to USD
        total_balance = total_granted_points / CONVERSION_RATE
        used_balance = total_used_points / CONVERSION_RATE
        remaining_balance = total_available_points / CONVERSION_RATE

        # Check if quota is unlimited
        is_unlimited = usage_data.get("unlimited_quota", False)

        return {
            "api_type": "newapi",
            "token_name": usage_data.get("name", ""),
            "total_balance": total_balance,
            "used_balance": used_balance,
            "remaining_balance": remaining_balance,
            "is_unlimited": is_unlimited,
            "access_until": usage_data.get("expires_at", 0),
            "query_start_date": "",
            "query_end_date": "",
        }

    def _query_openai_usage(self, base_url: str, api_key: str) -> Dict[str, Any]:
        """Query OpenAI API usage"""
        import json
        from datetime import datetime, timedelta

        # Smartly handle /v1 path — if already present, do not add again
        if base_url.endswith("/v1"):
            api_base = base_url
        else:
            api_base = f"{base_url}/v1"

        # 1. Query subscription info
        subscription_url = f"{api_base}/dashboard/billing/subscription"
        req = urllib.request.Request(subscription_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                subscription_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"Subscription info query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"Request for subscription info failed: {str(e)}")

        total_balance = subscription_data.get("hard_limit_usd", 0.0)
        access_until = subscription_data.get("access_until", 0)
        is_unlimited = total_balance >= 100000000.0

        # 2. Query usage (last 100 days)
        now = datetime.now()
        start = now - timedelta(days=100)
        start_date = start.strftime("%Y-%m-%d")
        end_date = now.strftime("%Y-%m-%d")

        usage_url = f"{api_base}/dashboard/billing/usage?start_date={start_date}&end_date={end_date}"
        req = urllib.request.Request(usage_url)
        req.add_header("Authorization", f"Bearer {api_key}")
        req.add_header("Content-Type", "application/json")

        try:
            with urllib.request.urlopen(req, timeout=30) as response:
                usage_data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            error_body = e.read().decode("utf-8") if e.fp else ""
            raise Exception(f"Usage query failed: {e.code} - {error_body}")
        except Exception as e:
            raise Exception(f"Request for usage failed: {str(e)}")

        # total_usage is in cents; divide by 100 to convert to USD
        total_usage_cents = usage_data.get("total_usage", 0.0)
        used_balance = total_usage_cents / 100.0

        # Calculate remaining quota
        remaining_balance = (
            float("inf") if is_unlimited else (total_balance - used_balance)
        )

        return {
            "api_type": "openai",
            "token_name": "",
            "total_balance": total_balance,
            "used_balance": used_balance,
            "remaining_balance": remaining_balance,
            "is_unlimited": is_unlimited,
            "access_until": access_until,
            "query_start_date": start_date,
            "query_end_date": end_date,
        }

    @pyqtSlot(str, object, str, object)
    def _show_balance_result(
        self,
        provider_name: str,
        usage_data: Dict[str, Any],
        api_key: str,
        state_tooltip,
    ):
        """Display balance query results"""
        state_tooltip.setContent(tr("provider.query_complete"))
        state_tooltip.setState(True)
        state_tooltip.close()

        # Create results dialog
        dialog = BalanceResultDialog(provider_name, usage_data, api_key, self)
        dialog.exec_()

    @pyqtSlot(str, object)
    def _show_balance_error(self, error_msg: str, state_tooltip):
        """Display balance query error"""
        state_tooltip.setContent(tr("provider.query_failed"))
        state_tooltip.setState(False)
        state_tooltip.close()

        self.show_error(
            tr("common.error"), tr("provider.query_balance_error", error=error_msg)
        )


class ModelSelectDialog(BaseDialog):
    """Model selection dialog"""

    def __init__(
        self, main_window, provider_name: str, model_ids: List[str], parent=None
    ):
        super().__init__(parent)
        self.main_window = main_window
        self.provider_name = provider_name
        self.model_ids = list(dict.fromkeys(model_ids or []))
        self._selected: List[str] = []
        self._items = []
        self._row_widgets: Dict[str, Dict[str, Any]] = {}
        self._visible_model_ids: List[str] = []
        self._bulk_controls: Dict[str, Dict[str, Any]] = {}
        self._batch_config: Dict[str, Any] = {}

        self.setWindowTitle(tr("provider.model_select_title"))
        self.setMinimumSize(900, 560)
        self._setup_ui()
        self._load_categories()
        self._refresh_models()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(TitleLabel(tr("provider.model_select_title"), self))
        layout.addWidget(BodyLabel(tr("provider.model_list_hint"), self))

        filter_layout = QHBoxLayout()
        filter_layout.setSpacing(8)

        filter_layout.addWidget(BodyLabel(tr("provider.group_mode"), self))
        self.group_mode_combo = ComboBox(self)
        self.group_mode_combo.addItems(
            [
                tr("provider.group_vendor"),
                tr("provider.group_prefix"),
                tr("provider.group_letter"),
            ]
        )
        self.group_mode_combo.currentTextChanged.connect(self._on_group_mode_changed)
        filter_layout.addWidget(self.group_mode_combo)

        filter_layout.addWidget(BodyLabel(tr("provider.filter_mode"), self))
        self.match_mode_combo = ComboBox(self)
        self.match_mode_combo.addItems(
            [
                tr("provider.filter_contains"),
                tr("provider.filter_prefix"),
                tr("provider.filter_regex"),
            ]
        )
        self.match_mode_combo.currentTextChanged.connect(self._on_filter_changed)
        filter_layout.addWidget(self.match_mode_combo)

        self.keyword_edit = LineEdit(self)
        self.keyword_edit.setPlaceholderText(tr("provider.keyword_filter"))
        self.keyword_edit.textChanged.connect(self._on_filter_changed)
        filter_layout.addWidget(self.keyword_edit, 1)

        self.clear_btn = PushButton(tr("provider.clear_filter"), self)
        self.clear_btn.clicked.connect(self._clear_filters)
        filter_layout.addWidget(self.clear_btn)

        layout.addLayout(filter_layout)

        self.batch_layout = QHBoxLayout()
        self.batch_layout.setSpacing(8)
        self.batch_layout.addWidget(BodyLabel(tr("provider.batch_config") + ":", self))
        layout.addLayout(self.batch_layout)

        content_layout = QHBoxLayout()
        content_layout.setSpacing(12)

        self.category_list = ListWidget(self)
        self.category_list.setFixedWidth(200)
        self.category_list.currentTextChanged.connect(self._on_category_list_changed)
        content_layout.addWidget(self.category_list)

        self.model_list = ListWidget(self)
        self.model_list.setSpacing(6)
        self.model_list.setUniformItemSizes(True)
        self.model_list.setSelectionMode(QAbstractItemView.NoSelection)
        content_layout.addWidget(self.model_list, 1)

        layout.addLayout(content_layout, 1)

        footer_layout = QHBoxLayout()
        footer_layout.setSpacing(8)

        self.select_all_check = CheckBox(tr("common.select_all"), self)
        self.select_all_check.stateChanged.connect(self._on_select_all_changed)
        self.select_all_check.setTristate(False)
        footer_layout.addWidget(self.select_all_check)

        self.count_label = CaptionLabel(
            tr("provider.selected_count", selected=0, total=0), self
        )
        footer_layout.addWidget(self.count_label)

        self.empty_label = CaptionLabel(tr("provider.no_models_to_add"), self)
        self.empty_label.setVisible(False)
        footer_layout.addWidget(self.empty_label)

        footer_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        footer_layout.addWidget(self.cancel_btn)

        self.confirm_btn = PrimaryPushButton(tr("provider.add_selected"), self)
        self.confirm_btn.clicked.connect(self._on_confirm)
        footer_layout.addWidget(self.confirm_btn)

        layout.addLayout(footer_layout)

    def _build_batch_controls(self):
        self._batch_config = {}
        self._bulk_controls = {}
        while self.batch_layout.count() > 1:
            item = self.batch_layout.takeAt(1)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)

    def _load_categories(self):
        self._rebuild_categories()
        self._build_batch_controls()
        self._add_batch_control("attachment", tr("provider.attachment"), [])
        self._add_batch_control("modalities", tr("provider.image"), [])
        self._add_batch_control(
            "limit", tr("provider.output_length"), ["4k", "8k", "16k", "32k", "64k"]
        )
        self._add_batch_control(
            "options", "Options", ["fast", "medium", "high", "xhigh"]
        )
        self._add_batch_control("thinking", "Thinking", ["8k", "16k", "32k", "64k"])
        self._add_batch_control("variants", "Variants", ["high/medium/low", "high/low"])

    def _add_batch_control(
        self,
        key: str,
        label: str,
        choices: List[str],
    ):
        container = QWidget(self)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        checkbox = CheckBox(label, container)
        checkbox.stateChanged.connect(
            lambda state, k=key: self._on_batch_check_changed(k, state)
        )
        layout.addWidget(checkbox)

        combo = None
        if choices:
            combo = ComboBox(container)
            combo.addItems(choices)
            combo.currentTextChanged.connect(
                lambda text, k=key: self._on_batch_combo_changed(k, text)
            )
            metrics = QFontMetrics(combo.font())
            max_text_width = max(metrics.horizontalAdvance(text) for text in choices)
            combo.setMinimumWidth(max_text_width + 18)
            layout.addWidget(combo)

        self.batch_layout.addWidget(container)
        self._bulk_controls[key] = {
            "container": container,
            "checkbox": checkbox,
            "combo": combo,
        }
        self._batch_config[key] = {"enabled": False, "value": None}

    def _on_batch_check_changed(self, key: str, state: int):
        config = self._batch_config.get(key)
        if config is None:
            return
        config["enabled"] = state == Qt.Checked

    def _on_batch_combo_changed(self, key: str, text: str):
        config = self._batch_config.get(key)
        if config is None:
            return
        config["value"] = text

    def _on_group_mode_changed(self):
        self._rebuild_categories()
        self._refresh_models()

    def _on_category_list_changed(self, text: str):
        self._refresh_models()
        self._update_batch_controls()

    def _on_filter_changed(self):
        self._refresh_models()

    def _clear_filters(self):
        self.group_mode_combo.setCurrentIndex(0)
        self.match_mode_combo.setCurrentIndex(0)
        self.keyword_edit.clear()

    def _rebuild_categories(self):
        self.category_list.blockSignals(True)
        self.category_list.clear()
        self.category_list.addItem(tr("provider.all_categories"))

        groups = self._group_models()
        for group in sorted(groups.keys(), key=str.lower):
            if group != tr("provider.all_categories"):
                self.category_list.addItem(group)

        self.category_list.setCurrentRow(0)
        self.category_list.blockSignals(False)

    def _group_models(self) -> Dict[str, List[str]]:
        mode = self.group_mode_combo.currentText()
        groups: Dict[str, List[str]] = {}
        for model_id in self.model_ids:
            key = self._get_group_key(model_id, mode)
            groups.setdefault(key, []).append(model_id)
        return groups

    def _get_group_key(self, model_id: str, mode: str) -> str:
        lower = model_id.lower()
        if mode == "Prefix grouping":
            if "-" in model_id:
                return model_id.split("-", 1)[0]
            if "/" in model_id:
                return model_id.split("/", 1)[0]
            return model_id[:1].upper() if model_id else "Other"
        if mode == "First letter":
            return model_id[:1].upper() if model_id else "Other"
        # Vendor recognition
        if "claude" in lower:
            return tr("provider.claude_series_short")
        if "gemini" in lower:
            return tr("provider.gemini_series_short")
        if any(token in lower for token in ("gpt", "openai", "codex", "o1")):
            return tr("provider.openai_series_short")
        return tr("provider.other_models_short")

    def _resolve_category_for_preset(self, model_id: str) -> str:
        return self._get_group_key(model_id, "Vendor recognition")

    def _refresh_preset_combo(self):
        return

    def _get_preset_names(self, category: str) -> List[str]:
        names = list(MODEL_PRESET_PACKS.get(category, {}).keys())
        names += list(MODEL_PRESET_CUSTOM.get(category, {}).keys())
        if not names:
            names.append("Basic")
        return names

    def _get_default_preset_for_category(self, category: str) -> Dict[str, Any]:
        preset_name = MODEL_PRESET_DEFAULT.get(category, "Basic")
        return self._get_preset(category, preset_name)

    def _get_bulk_category(self) -> str:
        if not self._visible_model_ids:
            return tr("provider.other_models_short")
        return self._resolve_category_for_preset(self._visible_model_ids[0])

    def _get_category_bulk_support(self, category: str) -> Dict[str, bool]:
        support = {
            "attachment": True,
            "modalities": True,
            "limit": True,
            "options": False,
            "thinking": False,
            "variants": False,
        }
        if category == tr("provider.claude_series_short"):
            support["thinking"] = True
            support["variants"] = True
        elif category == tr("provider.openai_series_short"):
            support["options"] = True
            support["variants"] = True
        elif category == tr("provider.gemini_series_short"):
            support["thinking"] = True
            support["variants"] = True
        return support

    def _update_batch_controls(self):
        if not self._bulk_controls:
            return
        category = self._get_bulk_category()
        support = self._get_category_bulk_support(category)
        for key, meta in self._bulk_controls.items():
            checkbox = meta.get("checkbox")
            combo = meta.get("combo")
            enabled = support.get(key, False)
            if checkbox is not None:
                checkbox.setEnabled(enabled)
                if not enabled:
                    checkbox.setChecked(False)
                    config = self._batch_config.get(key)
                    if config is not None:
                        config["enabled"] = False
            if combo is not None:
                combo.setEnabled(enabled)

    def _get_preset(self, category: str, preset_name: str) -> Dict[str, Any]:
        if preset_name in MODEL_PRESET_CUSTOM.get(category, {}):
            return MODEL_PRESET_CUSTOM[category][preset_name]
        presets = MODEL_PRESET_PACKS.get(category, {})
        if preset_name in presets:
            return presets[preset_name]
        return {
            "attachment": False,
            "modalities": {"input": ["text"], "output": ["text"]},
            "limit": {"context": 64000, "output": 8192},
            "options": {},
            "variants": {},
        }

    def _on_model_check_changed(self, model_id: str, state: int):
        if state == Qt.Checked:
            if model_id not in self._selected:
                self._selected.append(model_id)
        else:
            if model_id in self._selected:
                self._selected.remove(model_id)
        self._update_count_label()
        self._sync_select_all_state()

    def _toggle_model_check(self, model_id: str):
        row = self._row_widgets.get(model_id)
        if not row:
            return
        checkbox = row.get("checkbox")
        if checkbox is None:
            return
        checkbox.setChecked(not checkbox.isChecked())

    def _build_model_row(self, model_id: str):
        row_widget = QWidget(self.model_list)
        row_layout = QHBoxLayout(row_widget)
        row_layout.setContentsMargins(6, 4, 6, 4)
        row_layout.setSpacing(8)

        check = CheckBox("", row_widget)
        check.setChecked(model_id in self._selected)
        check.stateChanged.connect(
            lambda state, mid=model_id: self._on_model_check_changed(mid, state)
        )
        row_layout.addWidget(check)

        name_label = BodyLabel(model_id, row_widget)
        name_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        name_label.mousePressEvent = (
            lambda event, mid=model_id: self._toggle_model_check(mid)
        )
        row_layout.addWidget(name_label, 1)

        row_widget.mousePressEvent = (
            lambda event, mid=model_id: self._toggle_model_check(mid)
        )

        item = QListWidgetItem(self.model_list)
        item.setSizeHint(row_widget.sizeHint())
        self.model_list.setItemWidget(item, row_widget)

        self._row_widgets[model_id] = {
            "item": item,
            "checkbox": check,
        }
        self._items.append(model_id)

    def _refresh_models(self):
        self.model_list.blockSignals(True)
        self.model_list.clear()
        self._items = []
        self._visible_model_ids = []
        self._row_widgets = {}
        self.model_list.setFocusPolicy(Qt.NoFocus)

        group = (
            self.category_list.currentItem().text()
            if self.category_list.currentItem()
            else tr("provider.all_categories")
        )
        keyword = self.keyword_edit.text().strip()
        match_mode = self.match_mode_combo.currentText()
        pattern = keyword.lower()
        regex = None
        if pattern and match_mode == "Regex":
            try:
                regex = re.compile(pattern, re.IGNORECASE)
            except re.error:
                regex = None

        for model_id in self.model_ids:
            if group != tr("provider.all_categories"):
                if (
                    self._get_group_key(model_id, self.group_mode_combo.currentText())
                    != group
                ):
                    continue
            if pattern:
                if match_mode == "Contains":
                    if pattern not in model_id.lower():
                        continue
                elif match_mode == "Prefix":
                    if not model_id.lower().startswith(pattern):
                        continue
                elif match_mode == "Regex":
                    if not regex or not regex.search(model_id):
                        continue
            self._build_model_row(model_id)
            self._visible_model_ids.append(model_id)

        self.model_list.blockSignals(False)
        self._update_count_label()
        self._sync_select_all_state()
        self._update_batch_controls()

        if not self._items:
            self.empty_label.setVisible(True)
        else:
            self.empty_label.setVisible(False)

    def _on_select_all_changed(self, state):
        if not self._items:
            return
        target_state = state == Qt.Checked
        for model_id, row in self._row_widgets.items():
            checkbox = row.get("checkbox")
            if checkbox is None:
                continue
            checkbox.blockSignals(True)
            checkbox.setChecked(target_state)
            checkbox.blockSignals(False)
            if target_state:
                if model_id not in self._selected:
                    self._selected.append(model_id)
            else:
                if model_id in self._selected:
                    self._selected.remove(model_id)
        self._update_count_label()

    def _sync_select_all_state(self):
        if not self._items:
            self.select_all_check.setChecked(False)
            return
        checked = sum(1 for model_id in self._items if model_id in self._selected)
        if checked == len(self._items):
            self.select_all_check.setChecked(True)
        else:
            self.select_all_check.setChecked(False)

    def _update_count_label(self):
        total = len(self._items)
        selected = len(self._selected)
        self.count_label.setText(
            tr("provider.selected_count", selected=selected, total=total)
        )

    def _on_confirm(self):
        selected = [model_id for model_id in self._items if model_id in self._selected]
        self._selected = selected
        self.accept()

    def get_selected_model_ids(self) -> List[str]:
        return list(self._selected)

    def get_batch_config(self) -> Dict[str, Any]:
        return dict(self._batch_config)


class ProviderDialog(BaseDialog):
    """Provider edit dialog"""

    def __init__(self, main_window, provider_name: str = None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.provider_name = provider_name
        self.is_edit = provider_name is not None

        self.setWindowTitle(
            tr("provider.edit_provider")
            if self.is_edit
            else tr("provider.add_provider")
        )
        self.setMinimumWidth(520)
        self._setup_ui()

        if self.is_edit:
            self._load_provider_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Provider name
        name_layout = QHBoxLayout()
        name_label = BodyLabel(tr("provider.provider_key") + ":", self)
        name_label.setMinimumWidth(90)
        name_layout.addWidget(name_label)
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(tr("provider.placeholder_key"))
        self.name_edit.setToolTip(get_tooltip("provider_name"))
        self.name_edit.setMinimumHeight(36)
        if self.is_edit:
            self.name_edit.setEnabled(False)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        # Display name
        display_layout = QHBoxLayout()
        display_label = BodyLabel(tr("provider.display_name") + ":", self)
        display_label.setMinimumWidth(90)
        display_layout.addWidget(display_label)
        self.display_edit = LineEdit(self)
        self.display_edit.setPlaceholderText(tr("provider.placeholder_display"))
        self.display_edit.setToolTip(get_tooltip("provider_display"))
        self.display_edit.setMinimumHeight(36)
        display_layout.addWidget(self.display_edit)
        layout.addLayout(display_layout)

        # SDK
        sdk_layout = QHBoxLayout()
        sdk_label = BodyLabel("SDK:", self)
        sdk_label.setMinimumWidth(90)
        sdk_layout.addWidget(sdk_label)
        self.sdk_combo = ComboBox(self)
        self.sdk_combo.addItems(PRESET_SDKS)
        self.sdk_combo.setToolTip(get_tooltip("provider_sdk"))
        self.sdk_combo.setMinimumHeight(36)
        sdk_layout.addWidget(self.sdk_combo)
        layout.addLayout(sdk_layout)

        # API address
        url_layout = QHBoxLayout()
        url_label = BodyLabel(tr("provider.base_url") + ":", self)
        url_label.setMinimumWidth(90)
        url_layout.addWidget(url_label)
        self.url_edit = LineEdit(self)
        self.url_edit.setPlaceholderText(tr("provider.placeholder_base_url"))
        self.url_edit.setToolTip(get_tooltip("provider_url"))
        self.url_edit.setMinimumHeight(36)
        url_layout.addWidget(self.url_edit)
        layout.addLayout(url_layout)

        # API key
        key_layout = QHBoxLayout()
        key_label = BodyLabel(tr("provider.api_key") + ":", self)
        key_label.setMinimumWidth(90)
        key_layout.addWidget(key_label)
        self.key_edit = LineEdit(self)
        self.key_edit.setPlaceholderText(tr("provider.placeholder_api_key"))
        self.key_edit.setToolTip(get_tooltip("provider_apikey"))
        self.key_edit.setMinimumHeight(36)
        key_layout.addWidget(self.key_edit)
        layout.addLayout(key_layout)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _load_provider_data(self):
        config = self.main_window.opencode_config or {}
        provider = config.get("provider", {}).get(self.provider_name, {})

        self.name_edit.setText(self.provider_name)
        self.display_edit.setText(provider.get("name", ""))
        self.sdk_combo.setCurrentText(provider.get("npm", ""))

        options = provider.get("options", {}) if isinstance(provider, dict) else {}
        self.url_edit.setText(options.get("baseURL", ""))
        self.key_edit.setText(options.get("apiKey", ""))

    def _on_save(self):
        name = self.name_edit.text().strip()
        if not name:
            InfoBar.error(tr("common.error"), tr("provider.enter_name"), parent=self)
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "provider" not in config:
            config["provider"] = {}

        if not self.is_edit and name in config["provider"]:
            InfoBar.error(
                tr("common.error"),
                tr("provider.provider_exists", name=name),
                parent=self,
            )
            return

        provider_data = config["provider"].get(name, {"models": {}})
        provider_data["npm"] = self.sdk_combo.currentText()
        provider_data["name"] = self.display_edit.text().strip()
        provider_data["options"] = {
            "baseURL": self.url_edit.text().strip(),
            "apiKey": self.key_edit.text().strip(),
        }

        config["provider"][name] = provider_data
        self.main_window.save_opencode_config()

        options = provider_data.get("options", {})
        if options.get("baseURL"):
            if not hasattr(self.main_window, "_model_fetch_service"):
                self.main_window._model_fetch_service = ModelFetchService(
                    self.main_window
                )

            service = self.main_window._model_fetch_service
            if hasattr(self.main_window, "provider_page") and not getattr(
                service, "_provider_page_connected", False
            ):
                _pp = self.main_window.provider_page
                if hasattr(_pp, "_on_models_fetched"):
                    service.fetch_finished.connect(_pp._on_models_fetched)
                    service._provider_page_connected = True

            service.fetch_async(name, options)
        else:
            InfoBar.warning(
                tr("common.info"),
                tr("provider.no_base_url") + ", skipping auto-fetch",
                parent=self,
            )

        self.accept()


# ==================== Native Provider Page ====================
class NativeProviderDialog(BaseDialog):
    """Native Provider Configuration Dialog"""

    def __init__(
        self,
        main_window,
        provider: NativeProviderConfig,
        auth_manager: AuthManager,
        env_detector: EnvVarDetector,
        parent=None,
    ):
        super().__init__(parent)
        self.main_window = main_window
        self.provider = provider
        self.auth_manager = auth_manager
        self.env_detector = env_detector
        self.auth_inputs: Dict[str, QWidget] = {}
        self.option_inputs: Dict[str, QWidget] = {}
        self._setup_ui()

    def _setup_ui(self):
        """Initialize dialog UI"""
        self.setWindowTitle(tr("provider.configure_provider", name=self.provider.name))
        self.setMinimumWidth(500)
        self.setMinimumHeight(400)

        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Provider Info
        info_label = CaptionLabel(f"SDK: {self.provider.sdk}", self)
        layout.addWidget(info_label)

        # Environment Variable Detection Prompt
        detected_env = self.env_detector.detect_env_vars(self.provider.id)
        if detected_env:
            env_hint = CaptionLabel(
                f"[OK] {tr('native_provider.detected_env_vars')}: {', '.join(detected_env.keys())}",
                self,
            )
            env_hint.setStyleSheet("color: #4CAF50;")
            layout.addWidget(env_hint)

        # Authentication Configuration Card
        auth_card = SimpleCardWidget(self)
        auth_card_layout = QVBoxLayout(auth_card)
        auth_card_layout.setContentsMargins(16, 16, 16, 16)
        auth_card_layout.setSpacing(12)

        auth_title = StrongBodyLabel(tr("native_provider.auth_config"), auth_card)
        auth_card_layout.addWidget(auth_title)

        current_auth = self.auth_manager.get_provider_auth(self.provider.id) or {}

        for field in self.provider.auth_fields:
            field_layout = QHBoxLayout()

            label = BodyLabel(
                f"{field.label}{'*' if field.required else ''}", auth_card
            )
            label.setMinimumWidth(120)
            field_layout.addWidget(label)

            if field.field_type == "password":
                input_widget = LineEdit(auth_card)
                input_widget.setEchoMode(LineEdit.Password)
            else:
                input_widget = LineEdit(auth_card)

            input_widget.setPlaceholderText(field.placeholder)
            if field.key in current_auth:
                input_widget.setText(str(current_auth[field.key]))

            field_layout.addWidget(input_widget, 1)

            # Import Environment Variable Button
            env_var = self._get_env_var_for_field(field.key)
            if env_var and env_var in detected_env:
                import_btn = ToolButton(FIF.DOWNLOAD, auth_card)
                import_btn.setToolTip(
                    tr("native_provider.import_env_var", env_var=env_var)
                )
                import_btn.clicked.connect(
                    partial(self._import_env_var, input_widget, env_var)
                )
                field_layout.addWidget(import_btn)

            self.auth_inputs[field.key] = input_widget
            auth_card_layout.addLayout(field_layout)

        layout.addWidget(auth_card)

        # Option Configuration Card
        if self.provider.option_fields:
            option_card = SimpleCardWidget(self)
            option_card_layout = QVBoxLayout(option_card)
            option_card_layout.setContentsMargins(16, 16, 16, 16)
            option_card_layout.setSpacing(12)

            option_title = StrongBodyLabel(
                tr("native_provider.provider_options"), option_card
            )
            option_card_layout.addWidget(option_title)

            config = self.main_window.opencode_config or {}
            current_options = (
                config.get("provider", {}).get(self.provider.id, {}).get("options", {})
            )

            for field in self.provider.option_fields:
                field_layout = QHBoxLayout()

                label = BodyLabel(field.label, option_card)
                label.setMinimumWidth(120)
                field_layout.addWidget(label)

                if field.field_type == "select" and field.options:
                    input_widget = ComboBox(option_card)
                    input_widget.addItems(field.options)
                    current_value = current_options.get(field.key, field.default)
                    if current_value in field.options:
                        input_widget.setCurrentText(current_value)
                else:
                    input_widget = LineEdit(option_card)
                    input_widget.setPlaceholderText(field.default or "Optional")
                    input_widget.setText(str(current_options.get(field.key, "")))

                field_layout.addWidget(input_widget, 1)
                self.option_inputs[field.key] = input_widget
                option_card_layout.addLayout(field_layout)

            layout.addWidget(option_card)

        layout.addStretch()

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        cancel_btn = PushButton(tr("common.cancel"), self)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        save_btn = PrimaryPushButton(tr("common.save"), self)
        save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(save_btn)

        layout.addLayout(btn_layout)

    def _get_env_var_for_field(self, field_key: str) -> Optional[str]:
        """Get environment variable name for field"""
        for env_var, auth_field in self.env_detector.ENV_TO_AUTH_FIELD.items():
            if auth_field == field_key:
                provider_vars = self.env_detector.PROVIDER_ENV_VARS.get(
                    self.provider.id, []
                )
                if env_var in provider_vars:
                    return env_var
        return None

    def _import_env_var(self, input_widget: LineEdit, env_var: str):
        """Import environment variable reference"""
        ref = self.env_detector.format_env_reference(env_var)
        input_widget.setText(ref)

    def _on_save(self):
        """Save configuration"""
        # Check for duplicates
        config = self.main_window.opencode_config or {}
        custom_providers = config.get("provider", {})
        if self.provider.id in custom_providers:
            if custom_providers[self.provider.id].get("npm"):
                msg_box = FluentMessageBox(
                    "Configuration Conflict",
                    f"A custom Provider with the same name '{self.provider.id}' already exists.\nContinue saving?",
                    self,
                )
                if msg_box.exec_() != QMessageBox.Yes:
                    return

        # Collect authentication data
        auth_data = {}
        for field in self.provider.auth_fields:
            input_widget = self.auth_inputs.get(field.key)
            if input_widget:
                value = input_widget.text().strip()
                if value:
                    auth_data[field.key] = value
                elif field.required:
                    QMessageBox.warning(self, "Validation Failed", f"{field.label} is required")
                    return

        # Save authentication
        try:
            self.auth_manager.set_provider_auth(self.provider.id, auth_data)
        except Exception as e:
            QMessageBox.critical(self, "Save failed", f"Failed to save authentication configuration: {e}")
            return

        provider_entry = _ensure_provider_for_model_operations(config, self.provider.id)

        # Save options (overwrite user-filled fields)
        if self.option_inputs:
            current_options = provider_entry.get("options", {})
            for field in self.provider.option_fields:
                input_widget = self.option_inputs.get(field.key)
                if input_widget:
                    if isinstance(input_widget, ComboBox):
                        value = input_widget.currentText()
                    else:
                        value = input_widget.text().strip()
                    if value:
                        current_options[field.key] = value
            provider_entry["options"] = current_options

        self.main_window.opencode_config = config
        self.main_window.save_opencode_config()

        self.accept()


# ==================== Model Page ====================


class ModelPage(BasePage):
    """Model Management Page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("model.title"), parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_providers()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh Provider list and models on config change"""
        current_provider = self.provider_combo.currentData()  # Get current provider_key
        self._load_providers()
        # Attempt to restore previously selected Provider
        for i in range(self.provider_combo.count()):
            if self.provider_combo.itemData(i) == current_provider:
                self.provider_combo.setCurrentIndex(i)
                break
        else:
            # If not found, select the first one
            if self.provider_combo.count() > 0:
                self.provider_combo.setCurrentIndex(0)

    def _setup_ui(self):
        # Provider selection
        provider_layout = QHBoxLayout()
        provider_layout.addWidget(BodyLabel(tr("model.select_provider"), self))
        self.provider_combo = ComboBox(self)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        provider_layout.addWidget(self.provider_combo)
        provider_layout.addStretch()
        self._layout.addLayout(provider_layout)

        # Toolbar
        toolbar = QHBoxLayout()

        self._bulk_models_owner = "model"

        self.add_btn = PrimaryPushButton(FIF.ADD, tr("model.add_model"), self)
        self.add_btn.clicked.connect(self._on_add)
        toolbar.addWidget(self.add_btn)

        self.preset_btn = PushButton(FIF.LIBRARY, tr("model.add_from_preset"), self)
        self.preset_btn.clicked.connect(self._on_add_preset)
        toolbar.addWidget(self.preset_btn)

        self.fetch_btn = PushButton(FIF.DOWNLOAD, tr("model.fetch_models"), self)
        self.fetch_btn.clicked.connect(self._on_fetch_models)
        toolbar.addWidget(self.fetch_btn)

        self.edit_btn = PushButton(FIF.EDIT, tr("common.edit"), self)
        self.edit_btn.clicked.connect(self._on_edit)
        toolbar.addWidget(self.edit_btn)

        self.copy_btn = PushButton(FIF.COPY, tr("common.copy"), self)
        self.copy_btn.clicked.connect(self._on_copy_model)
        toolbar.addWidget(self.copy_btn)

        self.delete_btn = PushButton(FIF.DELETE, tr("common.delete"), self)
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        toolbar.addStretch()
        self._layout.addLayout(toolbar)

        # Agent list
        self.table = TableWidget(self)

        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            [
                tr("model.model_id"),
                tr("model.model_name"),
                tr("model.context"),
                tr("model.output"),
                tr("model.attachment"),
            ]
        )
        # Adjust column widths: Model ID and Display Name widened; Context/Output/Attachments each 10 characters (~80px)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)  # Model ID: evenly distributed
        header.setSectionResizeMode(1, QHeaderView.Stretch)  # Display Name: evenly distributed
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 120)  # Context: 15 characters
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(3, 80)  # Output: 10 characters
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        header.resizeSection(4, 60)  # Attachments: 10 characters
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        self._layout.addWidget(self.table)

    def _load_providers(self):
        """Load Provider list"""
        self.provider_combo.clear()
        config = self.main_window.opencode_config or {}
        providers = config.get("provider", {})
        provider_keys: List[str] = list(providers.keys())

        # Backward compatibility: legacy Providers may have only written auth.json without creating a provider node in opencode.json
        try:
            auth_data = AuthManager().read_auth()
            for provider_id, auth_value in auth_data.items():
                if (
                    auth_value
                    and get_native_provider(provider_id) is not None
                    and provider_id not in provider_keys
                ):
                    provider_keys.append(provider_id)
        except Exception:
            pass

        for provider_key in provider_keys:
            provider_data = providers.get(provider_key, {})

            # Get display name
            display_name = ""
            if isinstance(provider_data, dict):
                # Prefer using the 'name' field
                display_name = provider_data.get("name", "")

                # If 'name' is missing, try retrieving from legacy Provider
                if not display_name:
                    native_provider = get_native_provider(provider_key)
                    if native_provider:
                        display_name = native_provider.name

            # Build display text
            if display_name:
                display_text = f"{provider_key} - {display_name}"
            else:
                display_text = provider_key

            # Add to combo box; userData stores the actual provider_key
            self.provider_combo.addItem(display_text, userData=provider_key)

    def _on_provider_changed(self, index: int):
        """Refresh model list when Provider changes"""
        if index < 0:
            return
        provider_key = self.provider_combo.itemData(index)
        if provider_key:
            self._load_models(provider_key)

    def _load_models(self, provider_name: str):
        """Load model list for specified Provider"""
        self.table.setRowCount(0)
        if not provider_name:
            return

        config = self.main_window.opencode_config or {}
        provider = config.get("provider", {}).get(provider_name, {})
        if not isinstance(provider, dict):
            return
        models = provider.get("models", {})

        for model_id, data in models.items():
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(model_id))
            self.table.setItem(row, 1, QTableWidgetItem(data.get("name", "")))
            limit = data.get("limit", {})
            self.table.setItem(row, 2, QTableWidgetItem(str(limit.get("context", ""))))
            self.table.setItem(row, 3, QTableWidgetItem(str(limit.get("output", ""))))
            self.table.setItem(
                row, 4, QTableWidgetItem("[OK]" if data.get("attachment") else "")
            )

    def _on_add(self):
        """Add model"""
        provider = self.provider_combo.currentData()
        if not provider:
            self.show_warning(tr("common.info"), tr("model.select_provider_first"))
            return
        dialog = ModelDialog(self.main_window, provider, parent=self)
        if dialog.exec_():
            self._load_models(provider)
            self.show_success(tr("common.success"), tr("model.added_success"))

    def _on_add_preset(self):
        """Add model from preset"""
        provider = self.provider_combo.currentData()
        if not provider:
            self.show_warning(tr("common.info"), tr("model.select_provider_first"))
            return
        dialog = PresetModelDialog(self.main_window, provider, parent=self)
        if dialog.exec_():
            self._load_models(provider)
            self.show_success(tr("common.success"), tr("model.preset_added_success"))

    def _on_edit(self):
        """Edit model"""
        provider = self.provider_combo.currentData()
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("model.select_model_first"))
            return
        model_id = self.table.item(row, 0).text()
        dialog = ModelDialog(self.main_window, provider, model_id=model_id, parent=self)
        if dialog.exec_():
            self._load_models(provider)
            self.show_success(tr("common.success"), tr("model.updated_success"))

    def _on_delete(self):
        """Delete model"""
        provider = self.provider_combo.currentData()
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("model.select_model_first"))
            return

        model_id = self.table.item(row, 0).text()
        w = FluentMessageBox(
            tr("model.delete_confirm_title"),
            tr("model.delete_confirm", name=model_id),
            self,
        )
        if w.exec_():
            config = self.main_window.opencode_config or {}
            if "provider" in config and provider in config["provider"]:
                models = config["provider"][provider].get("models", {})
                if model_id in models:
                    del models[model_id]
                    self.main_window.save_opencode_config()
                    self._load_models(provider)

                    # Fix focus issue: automatically select the next or previous row after deletion
                    new_row_count = self.table.rowCount()
                    if new_row_count > 0:
                        # If the deleted row is not the last one, select the row at the original position (currently the next row)
                        # If the deleted row is the last one, select the new last row
                        new_row = min(row, new_row_count - 1)
                        self.table.selectRow(new_row)
                        self.table.setCurrentCell(new_row, 0)

                    self.show_success(
                        tr("common.success"), tr("model.deleted_success", name=model_id)
                    )

    def _on_copy_model(self):
        """Copy an existing model, quickly modify it, and save as a new model"""
        provider = self.provider_combo.currentData()
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("model.select_model_first"))
            return
        model_id = self.table.item(row, 0).text()
        dialog = ModelDialog(
            self.main_window,
            provider,
            copy_from_model_id=model_id,
            parent=self,
        )
        if dialog.exec_():
            self._load_models(provider)
            self.show_success(tr("common.success"), tr("model.added_success"))

    def _on_fetch_models(self):
        """Fetch model list from API"""
        provider_name = self.provider_combo.currentData()
        if not provider_name:
            self.show_warning(tr("common.info"), tr("model.select_provider_first"))
            return

        # Get Provider configuration
        config = self.main_window.opencode_config or {}
        provider_config = config.get("provider", {}).get(provider_name, {})

        # Get baseURL and apiKey
        options = provider_config.get("options", {})
        base_url = options.get("baseURL", "")
        api_key = options.get("apiKey", "")  # For custom Providers, apiKey is in options

        # Default API URLs for native Providers (handled automatically by SDK)
        NATIVE_PROVIDER_DEFAULT_URLS = {
            "anthropic": "https://api.anthropic.com/v1",
            "openai": "https://api.openai.com/v1",
            "xai": "https://api.x.ai/v1",
            "groq": "https://api.groq.com/openai/v1",
        }

        # Providers that do not support fetching model lists
        UNSUPPORTED_FETCH_PROVIDERS = [
            "amazon-bedrock",
            "azure",
            "github-copilot",
            "google-vertex",
            "gemini",  # Gemini API format differs
        ]

        # For native Providers, retrieve from auth.json
        auth_manager = AuthManager()
        native_provider = get_native_provider(provider_name)

        if native_provider:
            # OpenCode Zen uses CLI to fetch model list (`opencode models`)
            if provider_name == "opencode":
                try:
                    import subprocess

                    result = subprocess.run(
                        ["opencode", "models", provider_name],
                        capture_output=True,
                        text=True,
                        timeout=30,
                        check=False,
                    )
                except FileNotFoundError:
                    self.show_error(
                        tr("provider.fetch_failed"),
                        "opencode command not found. Please install OpenCode CLI first.",
                    )
                    return
                except Exception as e:
                    self.show_error(tr("provider.fetch_failed"), str(e))
                    return

                if result.returncode != 0:
                    err = (result.stderr or result.stdout or "").strip()
                    self.show_error(
                        tr("provider.fetch_failed"),
                        err or "opencode models execution failed",
                    )
                    return

                model_ids = extract_model_ids_from_opencode_models_output(
                    result.stdout, provider_name
                )
                if not model_ids:
                    self.show_warning(
                        tr("provider.fetch_failed"),
                        "opencode models did not return a parseable model list",
                    )
                    return

                dialog = FetchedModelsDialog(
                    self.main_window, provider_name, model_ids, parent=self
                )
                if dialog.exec_():
                    self._load_models(provider_name)
                    self.show_success("Added successfully", f"{dialog.added_count} models added")
                return

            # Check if fetching models is supported
            if provider_name in UNSUPPORTED_FETCH_PROVIDERS:
                reason = "Fetching model list via API is not supported"
                self.show_warning(
                    tr("provider.fetch_failed"),
                    f"{native_provider.name} {reason}.\nPlease use 'Add from Preset' or add models manually.",
                )
                return

            # Native Provider — retrieve authentication from auth.json
            auth_data = auth_manager.get_provider_auth(provider_name)
            if auth_data:
                api_key = auth_data.get("apiKey", "")

            # If baseURL is missing, first try the default value from native Provider's option_fields
            if not base_url:
                for field in native_provider.option_fields:
                    if field.key == "baseURL" and field.default:
                        base_url = field.default
                        break

            # If baseURL is still missing, use the built-in default address
            if not base_url and provider_name in NATIVE_PROVIDER_DEFAULT_URLS:
                base_url = NATIVE_PROVIDER_DEFAULT_URLS[provider_name]

            # If no API key is available, try retrieving it from environment variables
            if not api_key:
                env_detector = EnvVarDetector()
                env_vars = env_detector.detect_env_vars(provider_name)
                if env_vars:
                    api_key = list(env_vars.values())[0]

        # Parse environment variable references
        if api_key:
            api_key = _resolve_env_value(api_key)

        if not base_url:
            self.show_error(
                tr("provider.fetch_failed"),
                "Unable to determine API URL. Please configure the Provider's baseURL first.",
            )
            return

        # Build the models list API URL
        models_url = base_url.rstrip("/") + "/models"

        InfoBar.info("Fetching...", f"Fetching model list from {models_url}...", parent=self)

        try:
            req = urllib.request.Request(models_url)

            # If an API key exists, add authentication headers
            if api_key:
                req.add_header("Authorization", f"Bearer {api_key}")
                req.add_header("x-api-key", api_key)

            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode("utf-8"))

                # Parse model list — supports multiple formats
                models = []
                if isinstance(data, dict):
                    if "data" in data:
                        models = data["data"]
                    elif "models" in data:
                        models = data["models"]
                elif isinstance(data, list):
                    models = data

                if not models:
                    self.show_warning("Fetching completed", "The model list returned by the API is empty")
                    return

                # Display model selection dialog
                dialog = FetchedModelsDialog(
                    self.main_window, provider_name, models, parent=self
                )
                if dialog.exec_():
                    self._load_models(provider_name)
                    self.show_success("Added successfully", f"{dialog.added_count} models added")

        except urllib.error.HTTPError as e:
            body_text = decode_http_error_body(e.read())
            error_msg = build_models_fetch_error_message(
                status_code=e.code,
                reason=e.reason,
                api_key_present=bool(api_key),
                response_body=body_text,
            )
            self.show_error(tr("provider.fetch_failed"), error_msg)
        except Exception as e:
            self.show_error(tr("provider.fetch_failed"), str(e))


class ModelDialog(BaseDialog):
    """Model editing dialog — full version with Options/Variants tab"""

    def __init__(
        self,
        main_window,
        provider_name: str,
        model_id: str = None,
        copy_from_model_id: str = None,
        parent=None,
    ):
        super().__init__(parent)
        self.main_window = main_window
        self.provider_name = provider_name
        self.model_id = model_id
        self.copy_from_model_id = copy_from_model_id
        self.is_edit = model_id is not None
        self.original_model_id = model_id
        self.current_model_data = {"options": {}, "variants": {}}

        if self.is_edit:
            self.setWindowTitle(tr("model.edit_model"))
        else:
            self.setWindowTitle(tr("model.add_model"))
        self.setMinimumSize(750, 750)
        self._setup_ui()
        self._apply_enhanced_style()

        if self.is_edit:
            self._load_model_data(self.model_id)
        elif self.copy_from_model_id:
            self._load_model_data(self.copy_from_model_id)
            self.id_edit.setText(f"{self.copy_from_model_id}-copy")
            self.id_edit.setFocus()
            self.id_edit.selectAll()

    def _apply_enhanced_style(self):
        """Apply enhanced styling — adds depth layering"""
        if isDarkTheme():
            self.setStyleSheet(
                self.styleSheet()
                + """
                /* Tab/Pivot styling enhancement */
                Pivot {
                    background-color: #161b22;
                    border-radius: 6px;
                    padding: 4px;
                }
                /* Card styling enhancement */
                CardWidget {
                    background-color: #161b22;
                    border: 1px solid #30363d;
                    border-radius: 8px;
                    margin: 4px 0;
                }
                /* Table styling enhancement — Antigravity style */
                QTableWidget, TableWidget {
                    background-color: #0d1117;
                    border: none;
                    border-radius: 8px;
                    gridline-color: transparent;
                    outline: none;
                }
                QTableWidget::item, TableWidget::item {
                    padding: 12px 16px;
                    border: none;
                    border-bottom: 1px solid #21262d;
                    color: #e6edf3;
                }
                QTableWidget::item:selected, TableWidget::item:selected {
                    background-color: #1f6feb;
                    color: #ffffff;
                }
                QTableWidget::item:hover, TableWidget::item:hover {
                    background-color: #161b22;
                }
                QHeaderView::section {
                    background-color: #0d1117;
                    color: #7d8590;
                    border: none;
                    border-bottom: 1px solid #21262d;
                    padding: 12px 16px;
                    font-weight: 600;
                    font-size: 12px;
                }
                QHeaderView {
                    background-color: #0d1117;
                }
                /* Scrollbar styling */
                QScrollBar:vertical {
                    background-color: #0d1117;
                    width: 8px;
                    border-radius: 4px;
                }
                QScrollBar::handle:vertical {
                    background-color: #30363d;
                    border-radius: 4px;
                    min-height: 30px;
                }
                QScrollBar::handle:vertical:hover {
                    background-color: #484f58;
                }
                /* Group header styling */
                CaptionLabel {
                    color: #58a6ff;
                    font-weight: bold;
                    padding: 4px 0;
                }
            """
            )

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.setContentsMargins(16, 16, 16, 16)

        # ===== Basic Information Section =====
        basic_card = CardWidget(self)
        basic_layout = QVBoxLayout(basic_card)
        basic_layout.setSpacing(10)
        basic_layout.setContentsMargins(16, 12, 16, 12)

        # Title
        basic_layout.addWidget(SubtitleLabel(tr("model.basic_info"), basic_card))

        # Model ID
        id_layout = QHBoxLayout()
        id_layout.addWidget(BodyLabel(tr("model.model_id") + ":", self))
        self.id_edit = LineEdit(self)
        self.id_edit.setPlaceholderText("e.g., claude-sonnet-4-5-20250929")
        self.id_edit.setToolTip(get_tooltip("model_id"))
        id_layout.addWidget(self.id_edit)
        basic_layout.addLayout(id_layout)

        # Display name
        name_layout = QHBoxLayout()
        name_layout.addWidget(BodyLabel(tr("model.model_name") + ":", self))
        self.name_edit = LineEdit(self)
        self.name_edit.setToolTip(get_tooltip("model_name"))
        name_layout.addWidget(self.name_edit)
        basic_layout.addLayout(name_layout)

        # Supports attachments
        self.attachment_check = CheckBox(tr("model.support_attachment"), self)
        self.attachment_check.setToolTip(get_tooltip("model_attachment"))
        basic_layout.addWidget(self.attachment_check)

        # Modalities — input/output types
        modalities_layout = QHBoxLayout()
        modalities_layout.addWidget(BodyLabel(tr("model.input_modality") + ":", self))
        self.input_text_check = CheckBox("text", self)
        self.input_text_check.setChecked(True)
        modalities_layout.addWidget(self.input_text_check)
        self.input_image_check = CheckBox("image", self)
        modalities_layout.addWidget(self.input_image_check)
        self.input_audio_check = CheckBox("audio", self)
        modalities_layout.addWidget(self.input_audio_check)
        self.input_video_check = CheckBox("video", self)
        modalities_layout.addWidget(self.input_video_check)
        modalities_layout.addSpacing(20)
        modalities_layout.addWidget(BodyLabel(tr("model.output_modality") + ":", self))
        self.output_text_check = CheckBox("text", self)
        self.output_text_check.setChecked(True)
        modalities_layout.addWidget(self.output_text_check)
        self.output_image_check = CheckBox("image", self)
        modalities_layout.addWidget(self.output_image_check)
        self.output_audio_check = CheckBox("audio", self)
        modalities_layout.addWidget(self.output_audio_check)
        modalities_layout.addStretch()
        basic_layout.addLayout(modalities_layout)

        # Context window and max output
        limit_layout = QHBoxLayout()
        limit_layout.addWidget(BodyLabel(tr("model.context") + ":", self))
        self.context_spin = SpinBox(self)
        self.context_spin.setRange(0, 10000000)
        self.context_spin.setValue(200000)
        self.context_spin.setMinimumWidth(120)
        self.context_spin.setToolTip(get_tooltip("model_context"))
        limit_layout.addWidget(self.context_spin)
        limit_layout.addSpacing(20)
        limit_layout.addWidget(BodyLabel(tr("model.output") + ":", self))
        self.output_spin = SpinBox(self)
        self.output_spin.setRange(0, 1000000)
        self.output_spin.setValue(16000)
        self.output_spin.setMinimumWidth(100)
        self.output_spin.setToolTip(get_tooltip("model_output"))
        limit_layout.addWidget(self.output_spin)
        basic_layout.addLayout(limit_layout)

        layout.addWidget(basic_card)

        # ===== Tab Switching Area =====
        tab_container = CardWidget(self)
        tab_layout = QVBoxLayout(tab_container)
        tab_layout.setContentsMargins(12, 8, 12, 12)

        self.pivot = Pivot(self)
        self.stacked_widget = QStackedWidget(self)

        # Options Tab
        self.options_widget = QWidget()
        self._setup_options_tab(self.options_widget)
        self.stacked_widget.addWidget(self.options_widget)
        self.pivot.addItem(routeKey="options", text=tr("model.options_tab"))

        # Variants Tab
        self.variants_widget = QWidget()
        self._setup_variants_tab(self.variants_widget)
        self.stacked_widget.addWidget(self.variants_widget)
        self.pivot.addItem(routeKey="variants", text=tr("model.variants_tab"))

        self.pivot.currentItemChanged.connect(
            lambda k: self.stacked_widget.setCurrentIndex(0 if k == "options" else 1)
        )
        self.pivot.setCurrentItem("options")

        tab_layout.addWidget(self.pivot)
        tab_layout.addWidget(self.stacked_widget, 1)

        layout.addWidget(tab_container, 1)

        # ===== Button Area =====
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _setup_options_tab(self, parent):
        """Set Options tab — uses ScrollArea to address insufficient space"""
        # Main layout
        main_layout = QVBoxLayout(parent)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(0, 0, 0, 0)

        # Create scroll area
        scroll_area = QScrollArea(parent)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QFrame.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll_area.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
        )

        # Scroll content container
        scroll_content = QWidget()
        scroll_content.setStyleSheet("QWidget { background: transparent; }")
        layout = QVBoxLayout(scroll_content)
        layout.setSpacing(10)
        layout.setContentsMargins(4, 8, 4, 8)

        # Claude Thinking quick button
        claude_card = CardWidget(scroll_content)
        claude_layout = QVBoxLayout(claude_card)
        claude_layout.setContentsMargins(6, 4, 6, 4)
        claude_layout.setSpacing(4)
        claude_layout.addWidget(
            CaptionLabel(tr("model.claude_thinking_config"), claude_card)
        )
        claude_btn_layout = QHBoxLayout()
        claude_btn_layout.setSpacing(4)

        btn_thinking_type = PushButton("type=enabled", claude_card)
        btn_thinking_type.setToolTip(get_tooltip("option_thinking_type"))
        btn_thinking_type.setFixedHeight(26)
        btn_thinking_type.clicked.connect(
            lambda: self._add_thinking_config("type", "enabled")
        )
        claude_btn_layout.addWidget(btn_thinking_type)

        btn_budget = PushButton("budget=16000", claude_card)
        btn_budget.setToolTip(get_tooltip("option_thinking_budget"))
        btn_budget.setFixedHeight(26)
        btn_budget.clicked.connect(
            lambda: self._add_thinking_config("budgetTokens", 16000)
        )
        claude_btn_layout.addWidget(btn_budget)

        btn_full = PrimaryPushButton(tr("model.one_click_add"), claude_card)
        btn_full.setFixedHeight(26)
        btn_full.clicked.connect(self._add_full_thinking_config)
        claude_btn_layout.addWidget(btn_full)

        claude_layout.addLayout(claude_btn_layout)
        layout.addWidget(claude_card)

        # OpenAI Reasoning quick button
        openai_card = CardWidget(scroll_content)
        openai_layout = QVBoxLayout(openai_card)
        openai_layout.setContentsMargins(6, 4, 6, 4)
        openai_layout.setSpacing(4)
        openai_layout.addWidget(
            CaptionLabel(tr("model.openai_reasoning_config"), openai_card)
        )
        openai_btn_layout = QHBoxLayout()
        openai_btn_layout.setSpacing(4)

        openai_presets = [
            ("reasoning", "high", "option_reasoningEffort"),
            ("verbosity", "low", "option_textVerbosity"),
            ("summary", "auto", "option_reasoningSummary"),
        ]
        for key, val, tooltip_key in openai_presets:
            btn = PushButton(f"{key}={val}", openai_card)
            btn.setToolTip(get_tooltip(tooltip_key))
            btn.setFixedHeight(26)
            btn.clicked.connect(
                lambda checked, k=key, v=val: self._add_option_preset(k, v)
            )
            openai_btn_layout.addWidget(btn)

        openai_layout.addLayout(openai_btn_layout)
        layout.addWidget(openai_card)

        # Gemini Thinking quick button
        gemini_card = CardWidget(scroll_content)
        gemini_layout = QVBoxLayout(gemini_card)
        gemini_layout.setContentsMargins(6, 4, 6, 4)
        gemini_layout.setSpacing(4)
        gemini_layout.addWidget(
            CaptionLabel(tr("model.gemini_thinking_config"), gemini_card)
        )
        gemini_btn_layout = QHBoxLayout()
        gemini_btn_layout.setSpacing(4)

        btn_gemini_8k = PushButton("budget=8000", gemini_card)
        btn_gemini_8k.setToolTip(get_tooltip("option_thinking_budget"))
        btn_gemini_8k.setFixedHeight(26)
        btn_gemini_8k.clicked.connect(lambda: self._add_gemini_thinking_config(8000))
        gemini_btn_layout.addWidget(btn_gemini_8k)

        btn_gemini_16k = PushButton("budget=16000", gemini_card)
        btn_gemini_16k.setToolTip(get_tooltip("option_thinking_budget"))
        btn_gemini_16k.setFixedHeight(26)
        btn_gemini_16k.clicked.connect(lambda: self._add_gemini_thinking_config(16000))
        gemini_btn_layout.addWidget(btn_gemini_16k)

        gemini_layout.addLayout(gemini_btn_layout)
        layout.addWidget(gemini_card)

        # Options list
        options_label = BodyLabel(
            tr("model.options_key_value_list_label"), scroll_content
        )
        options_label.setToolTip(get_tooltip("model_options"))
        layout.addWidget(options_label)

        self.options_table = TableWidget(scroll_content)
        self.options_table.setColumnCount(2)
        self.options_table.setHorizontalHeaderLabels(
            [tr("model.key"), tr("model.value")]
        )
        self.options_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.options_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.options_table.setMinimumHeight(100)
        self.options_table.setMaximumHeight(150)
        self.options_table.verticalHeader().setDefaultSectionSize(24)
        self.options_table.horizontalHeader().setFixedHeight(28)
        self.options_table.horizontalHeader().setDefaultAlignment(Qt.AlignCenter)
        layout.addWidget(self.options_table)

        # Key-value input - single-line compact layout
        input_layout = QHBoxLayout()
        input_layout.setSpacing(6)

        key_label = BodyLabel(tr("model.key") + ":", scroll_content)
        key_label.setFixedWidth(24)
        input_layout.addWidget(key_label)

        self.option_key_edit = LineEdit(scroll_content)
        self.option_key_edit.setPlaceholderText("temperature")
        self.option_key_edit.setFixedHeight(26)
        input_layout.addWidget(self.option_key_edit, 1)

        value_label = BodyLabel(tr("model.value") + ":", scroll_content)
        value_label.setFixedWidth(24)
        input_layout.addWidget(value_label)

        self.option_value_edit = LineEdit(scroll_content)
        self.option_value_edit.setPlaceholderText("0.7")
        self.option_value_edit.setFixedHeight(26)
        input_layout.addWidget(self.option_value_edit, 1)

        layout.addLayout(input_layout)

        # Add/remove buttons
        opt_btn_layout = QHBoxLayout()
        opt_btn_layout.setSpacing(6)
        add_opt_btn = PrimaryPushButton(tr("model.add"), scroll_content)
        add_opt_btn.setFixedHeight(26)
        add_opt_btn.clicked.connect(self._add_option)
        opt_btn_layout.addWidget(add_opt_btn)
        del_opt_btn = PushButton(tr("model.delete_selected"), scroll_content)
        del_opt_btn.setFixedHeight(26)
        del_opt_btn.clicked.connect(self._delete_option)
        opt_btn_layout.addWidget(del_opt_btn)
        opt_btn_layout.addStretch()
        layout.addLayout(opt_btn_layout)

        # Add stretchable space
        layout.addStretch()

        # Set scroll area content
        scroll_area.setWidget(scroll_content)
        main_layout.addWidget(scroll_area)

    def _setup_variants_tab(self, parent):
        """Set Variants Tab"""
        layout = QVBoxLayout(parent)
        layout.setSpacing(6)
        layout.setContentsMargins(4, 6, 4, 6)

        variants_label = BodyLabel(tr("model.variants_config_label"), parent)
        variants_label.setToolTip(get_tooltip("model_variants"))
        layout.addWidget(variants_label)

        # Variants list
        self.variants_table = TableWidget(parent)
        self.variants_table.setColumnCount(2)
        self.variants_table.setHorizontalHeaderLabels(
            [tr("model.variant_name"), tr("model.config")]
        )
        # Set column widths: variant name fixed width, config columns auto-stretch
        self.variants_table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.Fixed
        )
        self.variants_table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.Stretch
        )
        self.variants_table.setColumnWidth(0, 100)  # Variant name column width
        self.variants_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.variants_table.setMinimumHeight(80)
        self.variants_table.setMaximumHeight(120)
        self.variants_table.verticalHeader().setDefaultSectionSize(24)
        self.variants_table.horizontalHeader().setMinimumHeight(26)
        self.variants_table.setWordWrap(False)  # Disable auto-wrap
        self.variants_table.setTextElideMode(Qt.ElideRight)  # Show ellipsis when text is too long
        self.variants_table.itemSelectionChanged.connect(self._on_variant_select)
        layout.addWidget(self.variants_table)

        # Variant name input
        name_layout = QHBoxLayout()
        name_layout.setSpacing(6)
        name_label = BodyLabel(tr("model.variant_name_label") + ":", parent)
        name_label.setFixedWidth(70)
        name_layout.addWidget(name_label)
        self.variant_name_edit = LineEdit(parent)
        self.variant_name_edit.setPlaceholderText("high, low, thinking")
        self.variant_name_edit.setFixedHeight(24)
        name_layout.addWidget(self.variant_name_edit)
        layout.addLayout(name_layout)

        # Preset name button
        preset_layout = QHBoxLayout()
        preset_layout.setSpacing(4)
        preset_layout.addWidget(CaptionLabel(tr("model.preset_label") + ":", parent))
        for name in ["high", "low", "thinking", "fast", "default"]:
            btn = PushButton(name, parent)
            btn.setFixedHeight(24)
            btn.clicked.connect(
                lambda checked, n=name: self.variant_name_edit.setText(n)
            )
            preset_layout.addWidget(btn)
        preset_layout.addStretch()
        layout.addLayout(preset_layout)

        # JSON configuration editor
        config_label = BodyLabel(tr("model.config_json_label") + ":", parent)
        layout.addWidget(config_label)
        self.variant_config_edit = TextEdit(parent)
        self.variant_config_edit.setPlaceholderText('{"reasoningEffort": "high"}')
        self.variant_config_edit.setMinimumHeight(50)
        self.variant_config_edit.setMaximumHeight(70)
        layout.addWidget(self.variant_config_edit)

        # Add/remove buttons
        var_btn_layout = QHBoxLayout()
        var_btn_layout.setSpacing(6)
        add_var_btn = PrimaryPushButton(tr("model.add_variant"), parent)
        add_var_btn.setFixedHeight(24)
        add_var_btn.clicked.connect(self._add_variant)
        var_btn_layout.addWidget(add_var_btn)
        del_var_btn = PushButton(tr("model.delete_variant"), parent)
        del_var_btn.setFixedHeight(24)
        del_var_btn.clicked.connect(self._delete_variant)
        var_btn_layout.addWidget(del_var_btn)
        var_btn_layout.addStretch()
        layout.addLayout(var_btn_layout)

        layout.addStretch()

    # ===== Options helper methods =====
    def _add_thinking_config(self, param, value):
        """Add Claude thinking configuration parameters"""
        options = self.current_model_data.setdefault("options", {})
        thinking = options.setdefault("thinking", {})
        thinking[param] = value
        self._refresh_options_table()

    def _add_full_thinking_config(self):
        """Add complete Claude thinking configuration with one click"""
        options = self.current_model_data.setdefault("options", {})
        options["thinking"] = {"type": "enabled", "budgetTokens": 16000}
        self._refresh_options_table()
        InfoBar.success(
            "Success", "Claude Thinking configuration added", parent=self, duration=2000
        )

    def _add_gemini_thinking_config(self, budget):
        """Add Gemini thinking configuration"""
        options = self.current_model_data.setdefault("options", {})
        options["thinkingConfig"] = {"thinkingBudget": budget}
        self._refresh_options_table()

    def _add_option_preset(self, key, value):
        """Add preset option"""
        self.option_key_edit.setText(key)
        self.option_value_edit.setText(str(value))

    def _add_option(self):
        """Add custom option"""
        key = self.option_key_edit.text().strip()
        value = self.option_value_edit.text().strip()
        if not key:
            return
        # Try converting value type
        try:
            if value.lower() == "true":
                value = True
            elif value.lower() == "false":
                value = False
            elif value.isdigit():
                value = int(value)
            elif value.replace(".", "", 1).isdigit():
                value = float(value)
        except Exception:
            pass
        self.current_model_data.setdefault("options", {})[key] = value
        self._refresh_options_table()
        self.option_key_edit.clear()
        self.option_value_edit.clear()

    def _delete_option(self):
        """Delete selected option"""
        selected = self.options_table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        key = self.options_table.item(row, 0).text()
        options = self.current_model_data.get("options", {})
        if key in options:
            del options[key]
            self._refresh_options_table()

    def _refresh_options_table(self):
        """Refresh options table"""
        self.options_table.setRowCount(0)
        options = self.current_model_data.get("options", {})
        for key, value in options.items():
            row = self.options_table.rowCount()
            self.options_table.insertRow(row)
            self.options_table.setItem(row, 0, QTableWidgetItem(str(key)))
            self.options_table.setItem(row, 1, QTableWidgetItem(str(value)))

    # ===== Variants Helper Methods =====
    def _on_variant_select(self):
        """Load configuration when variant is selected"""
        selected = self.variants_table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        name = self.variants_table.item(row, 0).text()
        variants = self.current_model_data.get("variants", {})
        if name in variants:
            self.variant_name_edit.setText(name)
            self.variant_config_edit.setPlainText(
                json.dumps(variants[name], indent=2, ensure_ascii=False)
            )

    def _add_variant(self):
        """Add variant"""
        name = self.variant_name_edit.text().strip()
        if not name:
            InfoBar.warning(
                tr("common.info"), tr("model.enter_variant_name"), parent=self
            )
            return
        try:
            config = json.loads(self.variant_config_edit.toPlainText().strip() or "{}")
        except json.JSONDecodeError as e:
            InfoBar.error("Error", f"JSON format error: {e}", parent=self)
            return
        self.current_model_data.setdefault("variants", {})[name] = config
        self._refresh_variants_table()
        self.variant_name_edit.clear()

    def _delete_variant(self):
        """Delete selected variant"""
        selected = self.variants_table.selectedItems()
        if not selected:
            return
        row = selected[0].row()
        name = self.variants_table.item(row, 0).text()
        variants = self.current_model_data.get("variants", {})
        if name in variants:
            del variants[name]
            self._refresh_variants_table()

    def _refresh_variants_table(self):
        """Refresh variants table"""
        self.variants_table.setRowCount(0)
        variants = self.current_model_data.get("variants", {})
        for name, config in variants.items():
            row = self.variants_table.rowCount()
            self.variants_table.insertRow(row)

            # Variant name
            name_item = QTableWidgetItem(name)
            name_item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.variants_table.setItem(row, 0, name_item)

            # Configuration content (single-line display, no line breaks)
            config_str = json.dumps(config, ensure_ascii=False)
            if len(config_str) > 80:
                config_str = config_str[:80] + "..."
            config_item = QTableWidgetItem(config_str)
            config_item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            self.variants_table.setItem(row, 1, config_item)

            # Set row height
            self.variants_table.setRowHeight(row, 24)

    def _load_model_data(self, source_model_id: str):
        """Load model data"""
        config = self.main_window.opencode_config or {}
        provider = config.get("provider", {}).get(self.provider_name, {})
        if not isinstance(provider, dict):
            return
        model = provider.get("models", {}).get(source_model_id, {})

        self.id_edit.setText(source_model_id)
        self.name_edit.setText(model.get("name", ""))
        self.attachment_check.setChecked(model.get("attachment", False))

        # Load modalities
        modalities = model.get("modalities", {})
        input_modalities = modalities.get("input", ["text"])
        output_modalities = modalities.get("output", ["text"])
        self.input_text_check.setChecked("text" in input_modalities)
        self.input_image_check.setChecked("image" in input_modalities)
        self.input_audio_check.setChecked("audio" in input_modalities)
        self.input_video_check.setChecked("video" in input_modalities)
        self.output_text_check.setChecked("text" in output_modalities)
        self.output_image_check.setChecked("image" in output_modalities)
        self.output_audio_check.setChecked("audio" in output_modalities)

        limit = model.get("limit", {})
        self.context_spin.setValue(limit.get("context", 200000))
        self.output_spin.setValue(limit.get("output", 16000))

        # Load options and variants
        self.current_model_data["options"] = model.get("options", {}).copy()
        self.current_model_data["variants"] = model.get("variants", {}).copy()
        self._refresh_options_table()
        self._refresh_variants_table()

    def _on_save(self):
        """Save model"""
        model_id = self.id_edit.text().strip()
        if not model_id:
            InfoBar.error("Error", "Please enter model ID", parent=self)
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "provider" not in config:
            config["provider"] = {}
        provider = _ensure_provider_for_model_operations(config, self.provider_name)

        # Ensure the 'models' field exists
        if "models" not in provider:
            provider["models"] = {}

        models = provider["models"]

        # Check name conflict (allow same name when editing; check conflict when renaming)
        if not self.is_edit and model_id in models:
            InfoBar.error("Error", f'Model "{model_id}" already exists', parent=self)
            return
        if self.is_edit and model_id != self.original_model_id and model_id in models:
            InfoBar.error("Error", f'Model "{model_id}" already exists', parent=self)
            return

        # Save data
        model_data = {
            "name": self.name_edit.text().strip(),
            "attachment": self.attachment_check.isChecked(),
            "limit": {
                "context": self.context_spin.value(),
                "output": self.output_spin.value(),
            },
        }

        # Save modalities
        input_modalities = []
        if self.input_text_check.isChecked():
            input_modalities.append("text")
        if self.input_image_check.isChecked():
            input_modalities.append("image")
        if self.input_audio_check.isChecked():
            input_modalities.append("audio")
        if self.input_video_check.isChecked():
            input_modalities.append("video")
        output_modalities = []
        if self.output_text_check.isChecked():
            output_modalities.append("text")
        if self.output_image_check.isChecked():
            output_modalities.append("image")
        if self.output_audio_check.isChecked():
            output_modalities.append("audio")
        if input_modalities or output_modalities:
            model_data["modalities"] = {
                "input": input_modalities if input_modalities else ["text"],
                "output": output_modalities if output_modalities else ["text"],
            }

        # Validate configuration before saving to avoid writing malformed structure
        temp_provider = dict(provider)
        temp_models = dict(temp_provider.get("models", {}))
        if self.is_edit and self.original_model_id in temp_models:
            del temp_models[self.original_model_id]
        temp_models[model_id] = model_data
        temp_provider["models"] = temp_models
        temp_config = dict(config)
        temp_providers = dict(temp_config.get("provider", {}))
        temp_providers[self.provider_name] = temp_provider
        temp_config["provider"] = temp_providers
        issues = ConfigValidator.validate_opencode_config(temp_config)
        errors = [i for i in issues if i["level"] == "error"]
        if errors:
            msg = "\n".join(f"• {e['message']}" for e in errors[:8])
            if len(errors) > 8:
                msg += f"\n... and {len(errors) - 8} more errors"
            InfoBar.error("Error", f"Configuration validation failed:\n{msg}", parent=self)
            return

        options = self.current_model_data.get("options", {})
        if options:
            model_data["options"] = options
        variants = self.current_model_data.get("variants", {})
        if variants:
            model_data["variants"] = variants

        if self.is_edit and self.original_model_id != model_id:
            if self.original_model_id in models:
                del models[self.original_model_id]
            self.model_id = model_id
            self.original_model_id = model_id

        models[model_id] = model_data
        self.main_window.save_opencode_config()
        self.accept()


class FetchedModelsDialog(BaseDialog):
    """Model selection dialog fetched from API"""

    def __init__(self, main_window, provider_name: str, models: list, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.provider_name = provider_name
        self.models = models
        self.added_count = 0

        self.setWindowTitle(tr("model.select_models_to_add"))
        self.setMinimumSize(600, 500)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)

        # Title
        title = SubtitleLabel(
            f"Retrieved {len(self.models)} models from {self.provider_name}", self
        )
        layout.addWidget(title)

        # Select all / Deselect all
        select_layout = QHBoxLayout()
        self.select_all_btn = PushButton("Select All", self)
        self.select_all_btn.clicked.connect(self._select_all)
        select_layout.addWidget(self.select_all_btn)

        self.deselect_all_btn = PushButton("Deselect All", self)
        self.deselect_all_btn.clicked.connect(self._deselect_all)
        select_layout.addWidget(self.deselect_all_btn)

        select_layout.addStretch()
        layout.addLayout(select_layout)

        # Model list table
        self.table = TableWidget(self)
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(["Select", "Model ID", "Creation Time"])

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 60)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 150)

        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)

        # Populate model data
        for model in self.models:
            row = self.table.rowCount()
            self.table.insertRow(row)

            # Checkbox
            checkbox = CheckBox()
            checkbox.setChecked(False)
            checkbox_widget = QWidget()
            checkbox_layout = QHBoxLayout(checkbox_widget)
            checkbox_layout.addWidget(checkbox)
            checkbox_layout.setAlignment(Qt.AlignCenter)
            checkbox_layout.setContentsMargins(0, 0, 0, 0)
            self.table.setCellWidget(row, 0, checkbox_widget)

            # Model ID
            model_id = self._extract_model_id(model)
            self.table.setItem(row, 1, QTableWidgetItem(model_id))

            # Creation time
            created = self._extract_created(model)
            if isinstance(created, int):
                from datetime import datetime

                created = datetime.fromtimestamp(created).strftime("%Y-%m-%d %H:%M")
            self.table.setItem(row, 2, QTableWidgetItem(str(created)))

        layout.addWidget(self.table)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.add_btn = PrimaryPushButton(tr("model.add_selected"), self)
        self.add_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.add_btn)

        layout.addLayout(btn_layout)

    @staticmethod
    def _extract_model_id(model: Any) -> str:
        """Extract model ID, supporting multiple API response formats"""
        if isinstance(model, dict):
            # OpenAI-compatible: id
            # Native Gemini format: name
            # Other compatible formats: model/model_id/modelId/fullName
            for key in ("id", "name", "model", "model_id", "modelId", "fullName"):
                value = model.get(key)
                if isinstance(value, str) and value.strip():
                    return normalize_model_id(value)
            return ""
        return normalize_model_id(model)

    @staticmethod
    def _extract_created(model: Any) -> Any:
        """Extract creation time, supporting multiple field names"""
        if not isinstance(model, dict):
            return ""
        for key in ("created", "created_at", "createTime", "updated_at"):
            value = model.get(key)
            if value not in (None, ""):
                return value
        return ""

    def _select_all(self):
        """Select all"""
        for row in range(self.table.rowCount()):
            widget = self.table.cellWidget(row, 0)
            if widget:
                checkbox = widget.findChild(CheckBox)
                if checkbox:
                    checkbox.setChecked(True)

    def _deselect_all(self):
        """Deselect all"""
        for row in range(self.table.rowCount()):
            widget = self.table.cellWidget(row, 0)
            if widget:
                checkbox = widget.findChild(CheckBox)
                if checkbox:
                    checkbox.setChecked(False)

    def _on_add(self):
        """Add selected models"""
        selected_models = []
        for row in range(self.table.rowCount()):
            widget = self.table.cellWidget(row, 0)
            if widget:
                checkbox = widget.findChild(CheckBox)
                if checkbox and checkbox.isChecked():
                    model_id = self.table.item(row, 1).text()
                    if model_id:
                        selected_models.append(model_id)

        if not selected_models:
            InfoBar.warning("Prompt", "Please select at least one valid model", parent=self)
            return

        # Add to configuration
        config = self.main_window.opencode_config or {}
        if "provider" not in config:
            config["provider"] = {}
        if self.provider_name not in config["provider"]:
            config["provider"][self.provider_name] = {}
        if "models" not in config["provider"][self.provider_name]:
            config["provider"][self.provider_name]["models"] = {}

        models_config = config["provider"][self.provider_name]["models"]

        for model_id in selected_models:
            if model_id not in models_config:
                models_config[model_id] = {
                    "name": model_id,
                    "options": {},
                    "variants": {},
                }
                self.added_count += 1

        self.main_window.opencode_config = config
        self.main_window.save_opencode_config()
        self.accept()


class PresetModelDialog(BaseDialog):
    """Preset Model Selection Dialog"""

    def __init__(self, main_window, provider_name: str, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.provider_name = provider_name

        self.setWindowTitle(tr("model.add_from_preset_title"))
        self.setMinimumSize(500, 400)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Model family selection
        series_layout = QHBoxLayout()
        series_layout.addWidget(BodyLabel(tr("model.model_series") + ":", self))
        self.series_combo = ComboBox(self)
        # Add translated family names
        self._series_map = {}
        for key in PRESET_MODEL_CONFIGS.keys():
            if key == "Claude Series":
                display_name = tr("provider.claude_series_short")
            elif key == "OpenAI/Codex Series":
                display_name = tr("provider.openai_series_short")
            elif key == "Gemini Series":
                display_name = tr("provider.gemini_series_short")
            elif key == "Other Models":
                display_name = tr("provider.other_models_short")
            else:
                display_name = key
            self._series_map[display_name] = key
            self.series_combo.addItem(display_name)
        self.series_combo.currentTextChanged.connect(self._on_series_changed)
        series_layout.addWidget(self.series_combo)
        layout.addLayout(series_layout)

        # Model list
        layout.addWidget(BodyLabel(tr("cli_export.select_model") + ":", self))
        self.model_list = ListWidget(self)
        self.model_list.setSelectionMode(QAbstractItemView.MultiSelection)
        layout.addWidget(self.model_list)

        # Model description
        self.desc_label = CaptionLabel("", self)
        self.desc_label.setWordWrap(True)
        layout.addWidget(self.desc_label)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

        # Initialize
        self._on_series_changed(self.series_combo.currentText())

    def _on_series_changed(self, series: str):
        self.model_list.clear()
        # Convert display names back to original keys
        original_key = self._series_map.get(series, series)
        if original_key in PRESET_MODEL_CONFIGS:
            models = PRESET_MODEL_CONFIGS[original_key]["models"]
            for model_id, data in models.items():
                self.model_list.addItem(f"{model_id} - {data.get('name', '')}")

    def _on_add(self):
        selected = self.model_list.selectedItems()
        if not selected:
            InfoBar.warning(
                tr("common.info"), tr("model.select_at_least_one"), parent=self
            )
            return

        series = self.series_combo.currentText()
        # Convert display names back to original keys
        original_key = self._series_map.get(series, series)
        series_data = PRESET_MODEL_CONFIGS.get(original_key, {})
        models_data = series_data.get("models", {})

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "provider" not in config:
            config["provider"] = {}
        provider = _ensure_provider_for_model_operations(config, self.provider_name)

        # Ensure the 'models' field exists
        if "models" not in provider:
            provider["models"] = {}

        models = provider["models"]
        added = 0

        for item in selected:
            model_id = item.text().split(" - ")[0]
            if model_id in models_data:
                preset = models_data[model_id]
                models[model_id] = {
                    "name": preset.get("name", ""),
                    "attachment": preset.get("attachment", False),
                    "limit": preset.get("limit", {}),
                    "options": preset.get("options", {}),
                    "variants": preset.get("variants", {}),
                }
                added += 1

        self.main_window.save_opencode_config()
        InfoBar.success(
            tr("common.success"), tr("provider.models_added", count=added), parent=self
        )
        self.accept()


# ==================== MCP Page ====================


class MCPPage(BasePage):
    """MCP Server Management Page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("mcp.title"), parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_data()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh data when configuration changes"""
        self._load_data()

    def _setup_ui(self):
        # Toolbar
        toolbar = QHBoxLayout()

        self.add_local_btn = PrimaryPushButton(FIF.ADD, tr("mcp.add_local"), self)
        self.add_local_btn.clicked.connect(lambda: self._on_add("local"))
        toolbar.addWidget(self.add_local_btn)

        self.add_remote_btn = PushButton(FIF.CLOUD, tr("mcp.add_remote"), self)
        self.add_remote_btn.clicked.connect(lambda: self._on_add("remote"))
        toolbar.addWidget(self.add_remote_btn)

        self.edit_btn = PushButton(FIF.EDIT, tr("common.edit"), self)
        self.edit_btn.clicked.connect(self._on_edit)
        toolbar.addWidget(self.edit_btn)

        self.delete_btn = PushButton(FIF.DELETE, tr("common.delete"), self)
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        self.awesome_btn = PushButton(FIF.LIBRARY, tr("mcp.awesome_mcp"), self)
        self.awesome_btn.setToolTip(tr("mcp.awesome_mcp_tooltip"))
        self.awesome_btn.clicked.connect(self._open_awesome_mcp)
        toolbar.addWidget(self.awesome_btn)

        self.ohmy_mcp_btn = PushButton(FIF.ROBOT, tr("mcp.oh_my_mcp"), self)
        self.ohmy_mcp_btn.setToolTip(tr("mcp.oh_my_mcp_tooltip"))
        self.ohmy_mcp_btn.clicked.connect(self._on_ohmy_mcp)
        toolbar.addWidget(self.ohmy_mcp_btn)

        toolbar.addStretch()
        self._layout.addLayout(toolbar)

        # Agent list
        self.table = TableWidget(self)

        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            [
                tr("mcp.server_name"),
                tr("mcp.server_type"),
                tr("mcp.enabled"),
                tr("mcp.timeout"),
                tr("mcp.command_url"),
            ]
        )
        # Column width settings: Name adaptive, Type 15 chars (120px), Enabled 8 chars (64px), Timeout 10 chars (80px), Command/URL adaptive
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)  # Name
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 120)  # Type 15 chars
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 64)  # Enabled 8 chars
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(3, 80)  # Timeout 10 chars
        header.setSectionResizeMode(4, QHeaderView.Stretch)  # Command/URL
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        self._layout.addWidget(self.table)

    def _load_data(self):
        self.table.setRowCount(0)
        config = self.main_window.opencode_config or {}
        mcps = config.get("mcp", {})

        # Add type check to prevent crash when mcp field is non-dict type
        if not isinstance(mcps, dict):
            mcps = {}

        for name, data in mcps.items():
            # Skip non-dict values
            if not isinstance(data, dict):
                continue

            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(name))

            mcp_type = "remote" if "url" in data else "local"
            self.table.setItem(row, 1, QTableWidgetItem(mcp_type))

            enabled = data.get("enabled", True)
            self.table.setItem(row, 2, QTableWidgetItem("[OK]" if enabled else "[X]"))
            self.table.setItem(row, 3, QTableWidgetItem(str(data.get("timeout", 5000))))

            if mcp_type == "local":
                cmd = data.get("command", [])
                self.table.setItem(
                    row,
                    4,
                    QTableWidgetItem(
                        " ".join(cmd) if isinstance(cmd, list) else str(cmd)
                    ),
                )
            else:
                self.table.setItem(row, 4, QTableWidgetItem(data.get("url", "")))

    def _open_awesome_mcp(self):
        webbrowser.open("https://github.com/punkpeye/awesome-mcp-servers")

    def _on_ohmy_mcp(self):
        """Open Oh My OpenCode MCP Management Dialog"""
        dialog = OhMyMCPDialog(self.main_window, parent=self)
        if dialog.exec_():
            self.show_success(tr("common.success"), tr("mcp.ohmy_updated_success"))

    def _on_add(self, mcp_type: str):
        dialog = MCPDialog(self.main_window, mcp_type=mcp_type, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(tr("common.success"), tr("mcp.added_success"))

    def _on_edit(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("mcp.select_first"))
            return

        name = self.table.item(row, 0).text()
        mcp_type = self.table.item(row, 1).text()
        dialog = MCPDialog(
            self.main_window, mcp_name=name, mcp_type=mcp_type, parent=self
        )
        if dialog.exec_():
            self._load_data()
            self.show_success(tr("common.success"), tr("mcp.updated_success"))

    def _on_delete(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("mcp.select_first"))
            return

        name = self.table.item(row, 0).text()
        w = FluentMessageBox(
            tr("mcp.delete_confirm_title"), tr("mcp.delete_confirm", name=name), self
        )
        if w.exec_():
            config = self.main_window.opencode_config or {}
            if "mcp" in config and name in config["mcp"]:
                del config["mcp"][name]
                self.main_window.save_opencode_config()
                self._load_data()
                self.show_success(
                    tr("common.success"), tr("mcp.deleted_success", name=name)
                )


class OhMyMCPDialog(BaseDialog):
    """Oh My OpenCode MCP Management Dialog"""

    # MCP servers bundled with Oh My OpenCode
    OHMY_MCPS = {
        "websearch": {
            "name": "websearch",
            "description": "websearch_desc",
            "type": "remote",
            "enabled_by_default": True,
        },
        "context7": {
            "name": "context7",
            "description": "context7_desc",
            "type": "remote",
            "enabled_by_default": True,
        },
        "grep_app": {
            "name": "grep_app",
            "description": "grep_app_desc",
            "type": "remote",
            "enabled_by_default": True,
        },
    }

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.setWindowTitle(tr("mcp.ohmy_dialog.title"))
        self.setMinimumWidth(700)
        self.setMinimumHeight(400)
        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Description text
        info_label = BodyLabel(
            tr("mcp.ohmy_dialog.info_text"),
            self,
        )
        info_label.setWordWrap(True)
        layout.addWidget(info_label)

        # MCP list
        self.table = TableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("mcp.ohmy_dialog.table_name"),
                tr("mcp.ohmy_dialog.table_type"),
                tr("mcp.ohmy_dialog.table_status"),
                tr("mcp.ohmy_dialog.table_description"),
            ]
        )

        # Column width settings
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 120)  # Name
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 80)  # Type
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 100)  # Status — widened to display full "[OK] Enabled"
        header.setSectionResizeMode(3, QHeaderView.Stretch)  # Description

        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.table)

        # Action Buttons
        btn_layout = QHBoxLayout()

        self.toggle_btn = PushButton(tr("mcp.ohmy_dialog.toggle_button"), self)
        self.toggle_btn.setToolTip(tr("mcp.ohmy_dialog.toggle_tooltip"))
        self.toggle_btn.clicked.connect(self._on_toggle)
        btn_layout.addWidget(self.toggle_btn)

        self.enable_all_btn = PushButton(tr("mcp.ohmy_dialog.enable_all"), self)
        self.enable_all_btn.clicked.connect(self._on_enable_all)
        btn_layout.addWidget(self.enable_all_btn)

        self.disable_all_btn = PushButton(tr("mcp.ohmy_dialog.disable_all"), self)
        self.disable_all_btn.clicked.connect(self._on_disable_all)
        btn_layout.addWidget(self.disable_all_btn)

        btn_layout.addStretch()

        self.close_btn = PrimaryPushButton(tr("common.close"), self)
        self.close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(self.close_btn)

        layout.addLayout(btn_layout)

    def _load_data(self):
        """Load Oh My MCP data — dynamically read from config file"""
        self.table.setRowCount(0)

        # Read Oh My OpenCode config
        config = self.main_window.ohmyopencode_config or {}

        # Get MCP config
        mcps = config.get("mcp", {})
        if not isinstance(mcps, dict):
            mcps = {}

        # Get disabled list
        disabled_mcps = config.get("disabled_mcps", [])
        if not isinstance(disabled_mcps, list):
            disabled_mcps = []

        # If MCP is missing in config, show a prompt
        if not mcps:
            InfoBar.info(
                tr("common.info"),
                tr("mcp.ohmy_dialog.no_mcp_info"),
                parent=self,
            )
            # Display default 3 MCPs
            mcps = self.OHMY_MCPS

        # Populate table
        for mcp_name, mcp_data in mcps.items():
            row = self.table.rowCount()
            self.table.insertRow(row)

            # Name
            self.table.setItem(row, 0, QTableWidgetItem(mcp_name))

            # Type — read from config or use default
            if isinstance(mcp_data, dict):
                mcp_type = "remote" if "url" in mcp_data else "local"
                description = mcp_data.get("description", "")
            else:
                # If it's a preset MCP, use preset info
                mcp_type = (
                    mcp_data.get("type", "remote")
                    if isinstance(mcp_data, dict)
                    else "remote"
                )
                description = (
                    mcp_data.get("description", "")
                    if isinstance(mcp_data, dict)
                    else ""
                )

            self.table.setItem(row, 1, QTableWidgetItem(mcp_type))

            # Status
            is_enabled = mcp_name not in disabled_mcps
            status_text = (
                tr("mcp.ohmy_dialog.status_enabled")
                if is_enabled
                else tr("mcp.ohmy_dialog.status_disabled")
            )
            status_item = QTableWidgetItem(status_text)
            if is_enabled:
                status_item.setForeground(QColor("#4CAF50"))  # Green
            else:
                status_item.setForeground(QColor("#F44336"))  # Red
            self.table.setItem(row, 2, status_item)

            # Description — use translation
            if not description:
                description = tr("mcp.ohmy_dialog.default_desc", name=mcp_name)
            elif description in ["websearch_desc", "context7_desc", "grep_app_desc"]:
                # If it's a preset description key, use translation
                description = tr(f"mcp.ohmy_dialog.{description}")
            desc_item = QTableWidgetItem(description)
            desc_item.setToolTip(description)
            self.table.setItem(row, 3, desc_item)

    def _on_toggle(self):
        """Toggle enabled state of the selected MCP"""
        row = self.table.currentRow()
        if row < 0:
            InfoBar.warning(
                tr("common.warning"),
                tr("mcp.ohmy_dialog.select_first_warning"),
                parent=self,
            )
            return

        mcp_name = self.table.item(row, 0).text()
        self._toggle_mcp(mcp_name)
        self._load_data()

    def _on_enable_all(self):
        """Enable all MCPs"""
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        # Clear disabled_mcps list
        config["disabled_mcps"] = []
        self.main_window.save_ohmyopencode_config()
        self._load_data()
        InfoBar.success(
            tr("common.success"), tr("mcp.ohmy_dialog.enable_all_success"), parent=self
        )

    def _on_disable_all(self):
        """Disable all MCPs"""
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        # Get all MCP names
        mcps = config.get("mcp", {})
        if not isinstance(mcps, dict):
            mcps = {}

        # If no MCP is configured, use the default 3
        if not mcps:
            mcps = self.OHMY_MCPS

        # Add all MCPs to disabled_mcps list
        config["disabled_mcps"] = list(mcps.keys())
        self.main_window.save_ohmyopencode_config()
        self._load_data()
        InfoBar.success(
            tr("common.success"), tr("dialog.disabled_all_ohmymcp"), parent=self
        )

    def _toggle_mcp(self, mcp_name: str):
        """Toggle enabled state of a specified MCP"""
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        disabled_mcps = config.get("disabled_mcps", [])
        if not isinstance(disabled_mcps, list):
            disabled_mcps = []

        if mcp_name in disabled_mcps:
            # Currently disabled — enable it
            disabled_mcps.remove(mcp_name)
            InfoBar.success(
                tr("common.success"),
                tr("dialog.mcp_enabled", name=mcp_name),
                parent=self,
            )
        else:
            # Currently enabled — disable it
            disabled_mcps.append(mcp_name)
            InfoBar.success(
                tr("common.success"),
                tr("dialog.mcp_disabled", name=mcp_name),
                parent=self,
            )

        config["disabled_mcps"] = disabled_mcps
        self.main_window.save_ohmyopencode_config()


class MCPDialog(BaseDialog):
    """MCP Edit Dialog"""

    PRESET_MCP_TEMPLATES = {
        "fetch": {
            "name": "mcp-server-fetch",
            "type": "local",
            "command": ["uvx", "mcp-server-fetch"],
            "environment": {},
            "description": "A basic MCP server for fetching web content and resources",
            "tags": ["stdio", "http", "web"],
            "homepage": "https://github.com/modelcontextprotocol/servers",
            "docs": "https://github.com/modelcontextprotocol/servers/tree/main/src/fetch",
        },
        "time": {
            "name": "@modelcontextprotocol/server-time",
            "type": "local",
            "command": ["npx", "-y", "@modelcontextprotocol/server-time"],
            "environment": {},
            "description": "A lightweight MCP server providing time-related tools",
            "tags": ["stdio", "time", "utility"],
            "homepage": "https://github.com/modelcontextprotocol/servers",
            "docs": "https://github.com/modelcontextprotocol/servers/tree/main/src/time",
        },
        "memory": {
            "name": "@modelcontextprotocol/server-memory",
            "type": "local",
            "command": ["npx", "-y", "@modelcontextprotocol/server-memory"],
            "environment": {},
            "description": "An MCP server providing memory graph capabilities",
            "tags": ["stdio", "memory", "graph"],
            "homepage": "https://github.com/modelcontextprotocol/servers",
            "docs": "https://github.com/modelcontextprotocol/servers/tree/main/src/memory",
        },
        "sequential-thinking": {
            "name": "@modelcontextprotocol/server-sequential-thinking",
            "type": "local",
            "command": [
                "npx",
                "-y",
                "@modelcontextprotocol/server-sequential-thinking",
            ],
            "environment": {},
            "description": "An MCP server for structured reasoning and step-by-step thinking",
            "tags": ["stdio", "thinking", "reasoning"],
            "homepage": "https://github.com/modelcontextprotocol/servers",
            "docs": "https://github.com/modelcontextprotocol/servers/tree/main/src/sequentialthinking",
        },
        "context7": {
            "name": "@upstash/context7-mcp",
            "type": "local",
            "command": ["npx", "-y", "@upstash/context7-mcp"],
            "environment": {},
            "description": "Context7 MCP providing latest document retrieval",
            "tags": ["stdio", "docs", "search"],
            "homepage": "https://context7.com",
            "docs": "https://github.com/upstash/context7/blob/master/README.md",
        },
        "chrome-devtools": {
            "name": "chrome-devtools-mcp",
            "type": "local",
            "command": ["npx", "-y", "chrome-devtools-mcp@latest"],
            "environment": {},
            "description": "A debugging MCP server connecting Chrome DevTools",
            "tags": ["stdio", "browser", "devtools"],
            "homepage": "https://github.com/ChromeDevTools/chrome-devtools-mcp",
            "docs": "https://github.com/ChromeDevTools/chrome-devtools-mcp",
        },
        "open-web-mcp": {
            "name": "open-web-mcp",
            "type": "local",
            "command": ["npx", "-y", "open-web-mcp"],
            "environment": {},
            "description": "An MCP server for open web search and page opening",
            "tags": ["stdio", "web", "search"],
            "homepage": "https://github.com/modelcontextprotocol/servers",
            "docs": "https://github.com/modelcontextprotocol/servers",
        },
        "serena": {
            "name": "serena",
            "type": "local",
            "command": [
                "uvx",
                "--from",
                "git+https://github.com/oraios/serena",
                "serena",
                "start-mcp-server",
                "--context",
                "ide-assistant",
            ],
            "environment": {},
            "description": "Serena MCP providing local project understanding and command execution",
            "tags": ["stdio", "local", "automation"],
            "homepage": "https://github.com/oraios/serena",
            "docs": "https://oraios.github.io/serena/",
        },
    }

    def __init__(
        self, main_window, mcp_name: str = None, mcp_type: str = "local", parent=None
    ):
        super().__init__(parent)
        self.main_window = main_window
        self.mcp_name = mcp_name
        self.mcp_type = mcp_type
        self.is_edit = mcp_name is not None

        if self.is_edit:
            self.setWindowTitle(tr("mcp.dialog.edit_title"))
        else:
            title = (
                tr("mcp.dialog.add_local_title")
                if mcp_type == "local"
                else tr("mcp.dialog.add_remote_title")
            )
            self.setWindowTitle(title)
        self.setMinimumWidth(550)
        self.setMinimumHeight(620)
        self.setSizeGripEnabled(True)
        self._setup_ui()

        if self.is_edit:
            self._load_mcp_data()
        self._update_preview()

        # Listen for language switch events
        _lang_manager.language_changed.connect(self._on_language_changed)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        preset_layout = QHBoxLayout()
        preset_layout.setSpacing(6)
        preset_layout.addWidget(BodyLabel(tr("mcp.dialog.preset_label"), self))
        self.preset_buttons = {}
        current_type_label = (
            tr("mcp.remote") if self.mcp_type == "remote" else tr("mcp.local")
        )
        for preset_name in self.PRESET_MCP_TEMPLATES.keys():
            preset_data = self._get_preset_data(preset_name)
            preset_type = preset_data.get("type", "local")
            preset_type_label = (
                tr("mcp.remote") if preset_type == "remote" else tr("mcp.local")
            )
            preset_btn = PushButton(preset_name, self)
            preset_btn.clicked.connect(partial(self._on_preset_clicked, preset_name))
            if preset_type != self.mcp_type:
                preset_btn.setEnabled(False)
                preset_btn.setToolTip(
                    tr("mcp.dialog.preset_disabled_tooltip").format(
                        current=current_type_label, preset=preset_type_label
                    )
                )
            else:
                preset_btn.setToolTip(tr("mcp.dialog.preset_tooltip"))
            preset_layout.addWidget(preset_btn)
            self.preset_buttons[preset_name] = preset_btn
        preset_layout.addStretch()
        layout.addLayout(preset_layout)

        # MCP name
        name_layout = QHBoxLayout()
        name_layout.addWidget(BodyLabel(tr("mcp.dialog.mcp_name_label"), self))
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(tr("mcp.dialog.mcp_name_placeholder"))
        self.name_edit.setToolTip(get_tooltip("mcp_name"))
        if self.is_edit:
            self.name_edit.setEnabled(False)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        # Enabled status
        self.enabled_check = CheckBox(tr("mcp.dialog.enable_checkbox"), self)
        self.enabled_check.setChecked(True)
        self.enabled_check.setToolTip(get_tooltip("mcp_enabled"))
        layout.addWidget(self.enabled_check)

        if self.mcp_type == "local":
            # Startup command
            cmd_label = BodyLabel(tr("mcp.dialog.command_label"), self)
            cmd_label.setToolTip(get_tooltip("mcp_command"))
            layout.addWidget(cmd_label)
            self.command_edit = TextEdit(self)
            self.command_edit.setPlaceholderText(tr("mcp.dialog.command_placeholder"))
            self.command_edit.setMaximumHeight(80)
            layout.addWidget(self.command_edit)

            # Environment variables
            env_label = BodyLabel(tr("mcp.dialog.env_label"), self)
            env_label.setToolTip(get_tooltip("mcp_environment"))
            layout.addWidget(env_label)
            self.env_edit = TextEdit(self)
            self.env_edit.setPlaceholderText(tr("mcp.dialog.env_placeholder"))
            self.env_edit.setMaximumHeight(80)
            layout.addWidget(self.env_edit)
        else:
            # URL
            url_layout = QHBoxLayout()
            url_layout.addWidget(BodyLabel(tr("mcp.dialog.url_label"), self))
            self.url_edit = LineEdit(self)
            self.url_edit.setPlaceholderText(tr("mcp.dialog.url_placeholder"))
            self.url_edit.setToolTip(get_tooltip("mcp_url"))
            url_layout.addWidget(self.url_edit)
            layout.addLayout(url_layout)

            # Headers
            headers_label = BodyLabel(tr("mcp.dialog.headers_label"), self)
            headers_label.setToolTip(get_tooltip("mcp_headers"))
            layout.addWidget(headers_label)
            self.headers_edit = TextEdit(self)
            self.headers_edit.setPlaceholderText(tr("mcp.dialog.headers_placeholder"))
            self.headers_edit.setMaximumHeight(80)
            layout.addWidget(self.headers_edit)

        # Timeout
        timeout_layout = QHBoxLayout()
        timeout_layout.addWidget(BodyLabel(tr("mcp.dialog.timeout_label"), self))
        self.timeout_spin = SpinBox(self)
        self.timeout_spin.setRange(1000, 300000)
        self.timeout_spin.setValue(5000)
        self.timeout_spin.setToolTip(get_tooltip("mcp_timeout"))
        timeout_layout.addWidget(self.timeout_spin)
        layout.addLayout(timeout_layout)

        # Additional info (collapsed by default)
        self.extra_group = QGroupBox(tr("mcp.additional_info"), self)
        self.extra_group.setCheckable(True)
        self.extra_group.setChecked(False)
        self.extra_group.setToolTip(tr("dialog.tooltip_toggle_expand"))
        self.extra_group.toggled.connect(self._on_extra_group_toggled)
        group_layout = QVBoxLayout(self.extra_group)
        group_layout.setSpacing(0)

        self.extra_content = QWidget(self.extra_group)
        extra_layout = QVBoxLayout(self.extra_content)
        extra_layout.setSpacing(8)

        desc_label = BodyLabel(tr("skill.description") + ":", self.extra_group)
        self.desc_edit = TextEdit(self.extra_group)
        self.desc_edit.setPlaceholderText(tr("dialog.placeholder_mcp_desc"))
        self.desc_edit.setMaximumHeight(80)
        extra_layout.addWidget(desc_label)
        extra_layout.addWidget(self.desc_edit)

        tags_layout = QHBoxLayout()
        tags_layout.addWidget(BodyLabel(tr("mcp.tags") + ":", self.extra_group))
        self.tags_edit = LineEdit(self.extra_group)
        self.tags_edit.setPlaceholderText(tr("dialog.placeholder_mcp_tags"))
        tags_layout.addWidget(self.tags_edit)
        extra_layout.addLayout(tags_layout)

        homepage_layout = QHBoxLayout()
        homepage_layout.addWidget(
            BodyLabel(tr("mcp.homepage_link") + ":", self.extra_group)
        )
        self.homepage_edit = LineEdit(self.extra_group)
        self.homepage_edit.setPlaceholderText("https://github.com/xxx")
        homepage_layout.addWidget(self.homepage_edit)
        extra_layout.addLayout(homepage_layout)

        docs_layout = QHBoxLayout()
        docs_layout.addWidget(BodyLabel(tr("mcp.docs_link") + ":", self.extra_group))
        self.docs_edit = LineEdit(self.extra_group)
        self.docs_edit.setPlaceholderText("https://docs.example.com")
        docs_layout.addWidget(self.docs_edit)
        extra_layout.addLayout(docs_layout)

        group_layout.addWidget(self.extra_content)
        self.extra_content.setVisible(False)
        layout.addWidget(self.extra_group)

        # JSON preview
        self.preview_group = QGroupBox(tr("mcp.full_json_preview"), self)
        preview_layout = QVBoxLayout(self.preview_group)
        preview_layout.setSpacing(8)

        preview_header = QHBoxLayout()
        preview_header.addWidget(
            BodyLabel(tr("mcp.full_mcp_config_preview"), self.preview_group)
        )
        self.preview_wrap_check = CheckBox(
            tr("mcp.include_wrapper"), self.preview_group
        )
        self.preview_wrap_check.setChecked(False)
        self.preview_wrap_check.stateChanged.connect(lambda: self._update_preview())
        preview_header.addWidget(self.preview_wrap_check)
        preview_header.addStretch()
        self.format_btn = PushButton(tr("cli_export.format_json"), self.preview_group)
        self.format_btn.clicked.connect(self._on_format_preview)
        preview_header.addWidget(self.format_btn)
        preview_layout.addLayout(preview_header)

        self.preview_edit = TextEdit(self.preview_group)
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setMinimumHeight(180)
        self.preview_edit.setLineWrapMode(QTextEdit.NoWrap)
        self.preview_edit.setFont(QFont("Consolas", 10))
        preview_layout.addWidget(self.preview_edit)
        layout.addWidget(self.preview_group)

        self._preview_highlighter = JsonTomlHighlighter(
            self.preview_edit.document(), isDarkTheme()
        )
        self.preview_edit.cursorPositionChanged.connect(
            lambda: apply_bracket_match_highlight(self.preview_edit, isDarkTheme())
        )

        self._bind_preview_signals()
        if self.mcp_type == "remote":
            self.preview_wrap_check.setChecked(True)
        self._update_preview()

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    @classmethod
    def register_preset(cls, name: str, data: Dict[str, Any]) -> None:
        """Register or update MCP preset templates"""
        if not name or not isinstance(data, dict):
            return
        cls.PRESET_MCP_TEMPLATES[name] = data

    def _get_preset_data(self, preset_key: str) -> Dict[str, Any]:
        data = self.PRESET_MCP_TEMPLATES.get(preset_key, {})
        if not isinstance(data, dict):
            return {}
        return {
            "name": data.get("name") or preset_key,
            "type": data.get("type", "local"),
            "command": data.get("command", []),
            "environment": data.get("environment", {}),
            "description": data.get("description", ""),
            "tags": data.get("tags", []),
            "homepage": data.get("homepage", ""),
            "docs": data.get("docs", ""),
        }

    def _on_preset_clicked(self, preset_key: str) -> None:
        preset = self._get_preset_data(preset_key)
        if not preset:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.preset_data_unavailable"), parent=self
            )
            return
        if preset.get("type") != self.mcp_type:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.preset_type_mismatch"), parent=self
            )
            return
        # Use the preset key as MCP name instead of the 'name' field (which may contain special characters)
        if self.name_edit.isEnabled():
            self.name_edit.setText(preset_key)
        if self.mcp_type == "local":
            command = preset.get("command", [])
            env = preset.get("environment", {})
            self.command_edit.setPlainText(
                json.dumps(command, ensure_ascii=False) if command else ""
            )
            self.env_edit.setPlainText(
                json.dumps(env, indent=2, ensure_ascii=False) if env else ""
            )
        self._apply_extra_info(preset)
        self._update_preview()

    def _load_mcp_data(self):
        config = self.main_window.opencode_config or {}
        mcp = config.get("mcp", {}).get(self.mcp_name, {})

        self.name_edit.setText(self.mcp_name)
        self.enabled_check.setChecked(mcp.get("enabled", True))
        self.timeout_spin.setValue(mcp.get("timeout", 5000))

        if self.mcp_type == "local":
            cmd = mcp.get("command", [])
            if cmd:
                self.command_edit.setPlainText(json.dumps(cmd, ensure_ascii=False))
            env = mcp.get("environment", {})
            if env:
                self.env_edit.setPlainText(
                    json.dumps(env, indent=2, ensure_ascii=False)
                )
        else:
            self.url_edit.setText(mcp.get("url", ""))
            headers = mcp.get("headers", {})
            if headers:
                self.headers_edit.setPlainText(
                    json.dumps(headers, indent=2, ensure_ascii=False)
                )

        extra_info = {
            "description": mcp.get("description", ""),
            "tags": mcp.get("tags", []),
            "homepage": mcp.get("homepage", ""),
            "docs": mcp.get("docs", ""),
        }
        self._apply_extra_info(extra_info)
        self._update_preview()

    def _on_save(self):
        name = self.name_edit.text().strip()
        if not name:
            InfoBar.error(
                tr("common.error"), tr("mcp.dialog.name_required"), parent=self
            )
            return

        self._update_preview()

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "mcp" not in config:
            config["mcp"] = {}

        if not self.is_edit and name in config["mcp"]:
            InfoBar.error(tr("common.error"), tr("mcp.dialog.name_exists"), parent=self)
            return

        mcp_data = {
            "type": self.mcp_type,
            "enabled": self.enabled_check.isChecked(),
            "timeout": self.timeout_spin.value(),
        }

        if self.mcp_type == "local":
            cmd_text = self.command_edit.toPlainText().strip()
            if cmd_text:
                try:
                    mcp_data["command"] = json.loads(cmd_text)
                except json.JSONDecodeError as e:
                    InfoBar.error(
                        tr("common.error"),
                        tr("mcp.dialog.command_invalid").format(error=str(e)),
                        parent=self,
                    )
                    return

            env_text = self.env_edit.toPlainText().strip()
            if env_text:
                try:
                    mcp_data["environment"] = json.loads(env_text)
                except json.JSONDecodeError as e:
                    InfoBar.error(
                        tr("common.error"),
                        tr("mcp.dialog.env_invalid").format(error=str(e)),
                        parent=self,
                    )
                    return
        else:
            url = self.url_edit.text().strip()
            if not url:
                InfoBar.error(
                    tr("common.error"), tr("mcp.dialog.url_required"), parent=self
                )
                return
            mcp_data["url"] = url

            headers_text = self.headers_edit.toPlainText().strip()
            if headers_text:
                try:
                    mcp_data["headers"] = json.loads(headers_text)
                except json.JSONDecodeError as e:
                    InfoBar.error(
                        tr("common.error"),
                        tr("mcp.dialog.headers_invalid").format(error=str(e)),
                        parent=self,
                    )
                    return

        self._update_extra_info(mcp_data)
        config["mcp"][name] = mcp_data
        self.main_window.save_opencode_config()
        self.accept()

    def _apply_extra_info(self, data: Dict[str, Any]) -> None:
        description = (data.get("description") or "").strip()
        tags = data.get("tags", [])
        homepage = (data.get("homepage") or "").strip()
        docs = (data.get("docs") or "").strip()

        self.desc_edit.setPlainText(description)
        if isinstance(tags, list):
            tags_text = ", ".join(str(tag).strip() for tag in tags if str(tag).strip())
        else:
            tags_text = str(tags).strip()
        self.tags_edit.setText(tags_text)
        self.homepage_edit.setText(homepage)
        self.docs_edit.setText(docs)

    def _update_extra_info(self, mcp_data: Dict[str, Any]) -> None:
        """Update additional info into MCP data

        Note: According to the OpenCode official documentation, MCP configuration can only contain fixed standard fields:
        - Local MCP: type, command, environment, enabled, timeout
        - Remote MCP: type, url, headers, oauth, enabled, timeout

        Fields like description, tags, homepage, docs are only for UI display and should not be written to the config file.
        """
        # No longer write non-standard fields to keep config file compliant with OpenCode specifications
        pass

    def _bind_preview_signals(self) -> None:
        self.name_edit.textChanged.connect(lambda: self._update_preview())
        self.enabled_check.stateChanged.connect(lambda: self._update_preview())
        self.timeout_spin.valueChanged.connect(lambda: self._update_preview())
        self.desc_edit.textChanged.connect(lambda: self._update_preview())
        self.tags_edit.textChanged.connect(lambda: self._update_preview())
        self.homepage_edit.textChanged.connect(lambda: self._update_preview())
        self.docs_edit.textChanged.connect(lambda: self._update_preview())

        if self.mcp_type == "local":
            self.command_edit.textChanged.connect(lambda: self._update_preview())
            self.env_edit.textChanged.connect(lambda: self._update_preview())
        else:
            self.url_edit.textChanged.connect(lambda: self._update_preview())
            self.headers_edit.textChanged.connect(lambda: self._update_preview())

    def _on_extra_group_toggled(self, checked: bool) -> None:
        self.extra_content.setVisible(checked)
        # Adjust window height proactively after expand/collapse to avoid excessive height after collapse
        self.adjustSize()
        screen = QApplication.primaryScreen()
        max_h = screen.availableGeometry().height() - 40 if screen else 900
        target_h = max(self.minimumHeight(), self.sizeHint().height())
        self.resize(self.width(), min(target_h, max_h))

    def _parse_json_text(self, text: str, default_value: Any) -> Any:
        if not text:
            return default_value
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return text

    def _collect_preview_data(self) -> Dict[str, Any]:
        tags_text = self.tags_edit.text().strip()
        tags = [tag.strip() for tag in tags_text.split(",") if tag.strip()]

        data = {
            "type": self.mcp_type,
            "enabled": self.enabled_check.isChecked(),
            "timeout": self.timeout_spin.value(),
        }

        description = self.desc_edit.toPlainText().strip()
        if description:
            data["description"] = description

        if tags:
            data["tags"] = tags

        homepage = self.homepage_edit.text().strip()
        if homepage:
            data["homepage"] = homepage

        docs = self.docs_edit.text().strip()
        if docs:
            data["docs"] = docs

        if self.mcp_type == "local":
            command_text = self.command_edit.toPlainText().strip()
            env_text = self.env_edit.toPlainText().strip()
            data["command"] = self._parse_json_text(command_text, [])
            data["environment"] = self._parse_json_text(env_text, {})
        else:
            data["url"] = self.url_edit.text().strip()
            headers_text = self.headers_edit.toPlainText().strip()
            data["headers"] = self._parse_json_text(headers_text, {})

        return data

    def _update_preview(self) -> None:
        data = self._collect_preview_data()
        if self.preview_wrap_check.isChecked():
            data = {"mcpServers": {self.name_edit.text().strip() or "server": data}}
        preview_text = json.dumps(data, indent=2, ensure_ascii=False)
        self.preview_edit.setPlainText(preview_text)
        apply_bracket_match_highlight(self.preview_edit, isDarkTheme())

    def _on_format_preview(self) -> None:
        self._update_preview()
        self.preview_edit.moveCursor(QTextCursor.Start)

    def _on_language_changed(self, lang_code: str) -> None:
        """Handle language switch events"""
        # Update window title
        if self.is_edit:
            self.setWindowTitle(tr("mcp.dialog.edit_title"))
        else:
            title = (
                tr("mcp.dialog.add_local_title")
                if self.mcp_type == "local"
                else tr("mcp.dialog.add_remote_title")
            )
            self.setWindowTitle(title)

        # Update QGroupBox title
        self.extra_group.setTitle(tr("mcp.additional_info"))
        self.preview_group.setTitle(tr("mcp.full_json_preview"))

        # Update CheckBox text
        self.preview_wrap_check.setText(tr("mcp.include_wrapper"))
        self.enabled_check.setText(tr("mcp.dialog.enable_checkbox"))

        # Update button text
        self.cancel_btn.setText(tr("common.cancel"))
        self.save_btn.setText(tr("common.save"))
        self.format_btn.setText(tr("cli_export.format_json"))


# ==================== Agent Group Management UI Components ====================


class AgentGroupWidget(QWidget):
    """Agent Group Selector Component"""

    group_changed = pyqtSignal(str)  # Group switch signal (group_id)

    def __init__(self, group_manager: AgentGroupManager, parent=None):
        super().__init__(parent)
        self.group_manager = group_manager
        self.current_group_id = None
        self._init_ui()
        self._refresh_groups()

    def _init_ui(self):
        """Initialize UI"""
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        # Current group label
        label = BodyLabel(tr("agent_group.current_group"))
        layout.addWidget(label)

        # Group dropdown
        self.group_combo = ComboBox()
        self.group_combo.setMinimumWidth(200)
        self.group_combo.currentIndexChanged.connect(self._on_group_selected)
        layout.addWidget(self.group_combo)

        # Apply button
        self.apply_btn = PrimaryPushButton(tr("agent_group.apply"))
        self.apply_btn.clicked.connect(self._on_apply_clicked)
        layout.addWidget(self.apply_btn)

        # Manage button
        self.manage_btn = PushButton(tr("agent_group.manage"))
        self.manage_btn.clicked.connect(self._on_manage_clicked)
        layout.addWidget(self.manage_btn)

        layout.addStretch()

    def _refresh_groups(self):
        """Refresh group list"""
        self.group_combo.clear()

        # Add "No Group" option
        self.group_combo.addItem(tr("agent_group.no_group"), None)

        # Add preset templates
        presets = self.group_manager.get_presets()
        for preset in presets:
            icon = preset.get("icon", "")
            name = preset.get("name", preset["id"])
            self.group_combo.addItem(f"{icon} {name}", preset["id"])

        # Add custom groups
        groups = self.group_manager.list_groups()
        if groups:
            # qfluentwidgets.ComboBox does not support insertSeparator; use a disabled item to simulate a separator line
            self.group_combo.addItem("──────────", "__separator__")
            sep_index = self.group_combo.count() - 1
            try:
                model = self.group_combo.model()
                item = model.item(sep_index) if hasattr(model, "item") else None
                if item is not None:
                    item.setEnabled(False)
            except Exception:
                pass
            for group in groups:
                icon = group.get("icon", "Folder")
                name = group["name"]
                self.group_combo.addItem(f"{icon} {name}", group["id"])

    def _on_group_selected(self, index):
        """Group selection changed"""
        if index >= 0:
            self.current_group_id = self.group_combo.itemData(index)
            if self.current_group_id == "__separator__":
                self.current_group_id = None

    def _on_apply_clicked(self):
        """Apply group"""
        if self.current_group_id:
            self.group_changed.emit(self.current_group_id)

    def _on_manage_clicked(self):
        """Open group management dialog"""
        dialog = AgentGroupDialog(self.group_manager, self)
        if dialog.exec_():
            self._refresh_groups()

    def set_current_group(self, group_id: Optional[str]):
        """Set current group"""
        for i in range(self.group_combo.count()):
            if self.group_combo.itemData(i) == group_id:
                self.group_combo.setCurrentIndex(i)
                break


class AgentGroupDialog(QDialog):
    """Agent Group Management Dialog"""

    def __init__(self, group_manager: AgentGroupManager, parent=None):
        super().__init__(parent)
        self.group_manager = group_manager

        # Set dialog properties
        self.setWindowTitle(tr("agent_group.dialog.title"))
        self.setMinimumSize(800, 600)
        self.setWindowModality(Qt.ApplicationModal)

        # Set styles
        if isDarkTheme():
            self.setStyleSheet("""
                QDialog {
                    background-color: #202020;
                }
            """)

        self._init_ui()
        self._load_groups()

    def _init_ui(self):
        """Initialize UI"""
        layout = QVBoxLayout(self)
        layout.setSpacing(15)
        layout.setContentsMargins(20, 20, 20, 20)

        # Title
        title_label = TitleLabel(tr("agent_group.dialog.title"))
        layout.addWidget(title_label)

        # Create tab pages
        self.tab_widget = Pivot()
        self.tab_widget.addItem(
            routeKey="custom",
            text=tr("agent_group.dialog.my_groups"),
            onClick=lambda: self._switch_tab("custom"),
        )
        self.tab_widget.addItem(
            routeKey="preset",
            text=tr("agent_group.dialog.presets"),
            onClick=lambda: self._switch_tab("preset"),
        )
        layout.addWidget(self.tab_widget)

        # Create stacked widget
        self.stack_widget = QStackedWidget()
        layout.addWidget(self.stack_widget)

        # Custom Groups Page
        self.custom_page = QWidget()
        self._init_custom_page()
        self.stack_widget.addWidget(self.custom_page)

        # Preset Templates Page
        self.preset_page = QWidget()
        self._init_preset_page()
        self.stack_widget.addWidget(self.preset_page)

        # Bottom Buttons
        btn_layout = QHBoxLayout()

        self.new_btn = PrimaryPushButton(tr("agent_group.dialog.new_group"))
        self.new_btn.clicked.connect(self._on_new_group)
        btn_layout.addWidget(self.new_btn)

        self.import_btn = PushButton(tr("agent_group.dialog.import"))
        self.import_btn.clicked.connect(self._on_import)
        btn_layout.addWidget(self.import_btn)

        self.export_btn = PushButton(tr("agent_group.dialog.export"))
        self.export_btn.clicked.connect(self._on_export)
        btn_layout.addWidget(self.export_btn)

        btn_layout.addStretch()

        self.close_btn = PushButton(tr("common.close"))
        self.close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(self.close_btn)

        layout.addLayout(btn_layout)

    def _init_custom_page(self):
        """Initialize custom groups page"""
        layout = QVBoxLayout(self.custom_page)

        # Group List
        self.custom_list = ListWidget()
        self.custom_list.setAlternatingRowColors(True)
        layout.addWidget(self.custom_list)

    def _init_preset_page(self):
        """Initialize preset templates page"""
        layout = QVBoxLayout(self.preset_page)

        # Preset List
        self.preset_list = ListWidget()
        self.preset_list.setAlternatingRowColors(True)
        layout.addWidget(self.preset_list)

    def _switch_tab(self, tab_key: str):
        """Switch tabs"""
        if tab_key == "custom":
            self.stack_widget.setCurrentIndex(0)
            self.new_btn.setEnabled(True)
            self.export_btn.setEnabled(True)
        else:
            self.stack_widget.setCurrentIndex(1)
            self.new_btn.setEnabled(False)
            self.export_btn.setEnabled(False)

    def _load_groups(self):
        """Load group data"""
        # Load custom groups
        self.custom_list.clear()
        groups = self.group_manager.list_groups()
        for group in groups:
            self._add_group_item(self.custom_list, group, is_preset=False)

        # Load preset templates
        self.preset_list.clear()
        presets = self.group_manager.get_presets()
        for preset in presets:
            self._add_group_item(self.preset_list, preset, is_preset=True)

    def _add_group_item(self, list_widget: ListWidget, group: Dict, is_preset: bool):
        """Add group item to list"""
        item = QListWidgetItem(list_widget)

        # Create custom widget
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(10, 5, 10, 5)

        # Icon
        icon_label = BodyLabel(group.get("icon", "Folder"))
        icon_label.setFixedWidth(30)
        layout.addWidget(icon_label)

        # Left info area (name and description)
        info_layout = QVBoxLayout()
        name_label = SubtitleLabel(group["name"])
        info_layout.addWidget(name_label)

        desc_label = CaptionLabel(group.get("description", ""))
        desc_label.setTextColor(QColor(128, 128, 128), QColor(200, 200, 200))
        info_layout.addWidget(desc_label)

        # Statistics (custom groups only)
        if not is_preset and "statistics" in group:
            stats = group["statistics"]
            usage_count = stats.get("usage_count", 0)
            last_used = stats.get("last_used")

            stats_text = tr("agent_group.dialog.usage_count").format(count=usage_count)
            if last_used:
                from datetime import datetime

                last_used_dt = datetime.fromisoformat(last_used)
                time_diff = datetime.now() - last_used_dt
                if time_diff.days > 0:
                    stats_text += f"  {tr('agent_group.dialog.last_used_days').format(days=time_diff.days)}"
                elif time_diff.seconds > 3600:
                    hours = time_diff.seconds // 3600
                    stats_text += f"  {tr('agent_group.dialog.last_used_hours').format(hours=hours)}"
                else:
                    stats_text += f"  {tr('agent_group.dialog.last_used_recent')}"

            stats_label = CaptionLabel(stats_text)
            stats_label.setTextColor(QColor(100, 100, 100), QColor(180, 180, 180))
            info_layout.addWidget(stats_label)

        layout.addLayout(info_layout)
        layout.addStretch()

        # Agent count (between title and button)
        agents_config = group.get("agents", {})
        opencode_agents = agents_config.get("opencode", [])
        omo_agents = agents_config.get("oh_my_opencode", [])

        # Count enabled Agents in group (selected ones)
        opencode_enabled_list = [
            a["agent_id"] for a in opencode_agents if a.get("enabled", False)
        ]
        opencode_enabled = len(opencode_enabled_list)
        omo_enabled_list = [
            a["agent_id"] for a in omo_agents if a.get("enabled", False)
        ]
        omo_enabled = len(omo_enabled_list)

        # Get total number of Agents in system
        # Try to get main_window from parent
        main_window = None
        parent_widget = self.parent()
        while parent_widget:
            if hasattr(parent_widget, "main_window"):
                main_window = parent_widget.main_window
                break
            parent_widget = parent_widget.parent()

        # Get total Agent count from system config
        opencode_total = 0
        omo_total = 0

        if main_window:
            # OpenCode total Agent count
            opencode_config = getattr(main_window, "opencode_config", None) or {}
            opencode_system_agents = opencode_config.get("agent", {})
            if isinstance(opencode_system_agents, dict):
                opencode_total = len(opencode_system_agents)

            # Oh My OpenCode total Agent count
            omo_config = getattr(main_window, "ohmyopencode_config", None) or {}
            omo_system_agents = omo_config.get("agents", {})
            if isinstance(omo_system_agents, dict):
                omo_total = len(omo_system_agents)

        # Fallback to group count if system config unavailable
        if opencode_total == 0:
            opencode_total = len(opencode_agents)
        if omo_total == 0:
            omo_total = len(omo_agents)

        # Create Agent count label (vertical layout)
        agent_count_layout = QVBoxLayout()
        agent_count_layout.setSpacing(2)

        # OpenCode Agent count
        if opencode_total > 0:
            opencode_count_label = CaptionLabel(
                f"OpenCode: {opencode_enabled}/{opencode_total}"
            )
            opencode_count_label.setTextColor(
                QColor(100, 149, 237), QColor(135, 206, 250)
            )

            # Set tooltip to show all enabled Agents
            if opencode_enabled > 0:
                tooltip_text = "OpenCode Agents:\n" + "\n".join(
                    f"• {agent_id}" for agent_id in opencode_enabled_list
                )
                opencode_count_label.setToolTip(tooltip_text)

            agent_count_layout.addWidget(opencode_count_label)

        # Oh My OpenCode Agent count
        if omo_total > 0:
            omo_count_label = CaptionLabel(f"Oh My OpenCode: {omo_enabled}/{omo_total}")
            omo_count_label.setTextColor(QColor(100, 149, 237), QColor(135, 206, 250))

            # Set tooltip to show all enabled Agents
            if omo_enabled > 0:
                tooltip_text = "Oh My OpenCode Agents:\n" + "\n".join(
                    f"• {agent_id}" for agent_id in omo_enabled_list
                )
                omo_count_label.setToolTip(tooltip_text)

            agent_count_layout.addWidget(omo_count_label)

        layout.addLayout(agent_count_layout)
        layout.addSpacing(10)

        # Buttons
        if is_preset:
            use_btn = PushButton(tr("agent_group.dialog.use_template"))
            use_btn.clicked.connect(lambda: self._on_use_preset(group))
            layout.addWidget(use_btn)
        else:
            apply_btn = PrimaryPushButton(tr("agent_group.apply"))
            apply_btn.clicked.connect(lambda: self._on_apply_group(group))
            layout.addWidget(apply_btn)

            edit_btn = PushButton(tr("common.edit"))
            edit_btn.clicked.connect(lambda: self._on_edit_group(group))
            layout.addWidget(edit_btn)

            delete_btn = PushButton(tr("common.delete"))
            delete_btn.clicked.connect(lambda: self._on_delete_group(group))
            layout.addWidget(delete_btn)

        item.setSizeHint(widget.sizeHint())
        list_widget.setItemWidget(item, widget)

    def _on_new_group(self):
        """Create new group"""
        dialog = AgentGroupEditDialog(self.group_manager, parent=self)
        if dialog.exec_():
            self._load_groups()

    def _on_edit_group(self, group: Dict):
        """Edit group"""
        dialog = AgentGroupEditDialog(self.group_manager, group["id"], parent=self)
        if dialog.exec_():
            self._load_groups()

    def _on_delete_group(self, group: Dict):
        """Delete group"""
        title = tr("agent_group.dialog.delete_confirm_title")
        content = tr("agent_group.dialog.delete_confirm_content").format(
            name=group["name"]
        )

        w = MessageBox(title, content, self)
        if w.exec_():
            if self.group_manager.delete_group(group["id"]):
                InfoBar.success(
                    title=tr("common.success"),
                    content=tr("agent_group.dialog.delete_success"),
                    parent=self,
                )
                self._load_groups()
            else:
                InfoBar.error(
                    title=tr("common.error"),
                    content=tr("agent_group.dialog.delete_failed"),
                    parent=self,
                )

    def _on_apply_group(self, group: Dict):
        """Apply group"""
        # Here, a signal must be emitted to notify the main window to apply the group
        # Temporarily only display a prompt
        InfoBar.info(
            title=tr("agent_group.dialog.apply_info"),
            content=tr("agent_group.dialog.apply_info_content").format(
                name=group["name"]
            ),
            parent=self,
        )
        self.accept()

    def _on_use_preset(self, preset: Dict):
        """Create group using preset template"""
        # Pop up dialog to input name
        from qfluentwidgets import LineEdit

        dialog = MessageBoxBase(self)
        dialog.titleLabel = SubtitleLabel(tr("agent_group.dialog.create_from_preset"))
        dialog.viewLayout.addWidget(dialog.titleLabel)

        name_edit = LineEdit()
        name_edit.setPlaceholderText(tr("agent_group.dialog.group_name_placeholder"))
        name_edit.setText(preset["name"])
        dialog.viewLayout.addWidget(name_edit)

        desc_edit = TextEdit()
        desc_edit.setPlaceholderText(tr("agent_group.dialog.group_desc_placeholder"))
        desc_edit.setPlainText(preset["description"])
        desc_edit.setFixedHeight(80)
        dialog.viewLayout.addWidget(desc_edit)

        dialog.yesButton.setText(tr("common.create"))
        dialog.cancelButton.setText(tr("common.cancel"))

        if dialog.exec_():
            name = name_edit.text().strip()
            description = desc_edit.toPlainText().strip()

            if not name:
                InfoBar.warning(
                    title=tr("common.warning"),
                    content=tr("agent_group.dialog.name_required"),
                    parent=self,
                )
                return

            group_id = self.group_manager.create_from_preset(
                preset["id"], name, description
            )
            if group_id:
                InfoBar.success(
                    title=tr("common.success"),
                    content=tr("agent_group.dialog.create_success"),
                    parent=self,
                )
                self._load_groups()
                self._switch_tab("custom")
            else:
                InfoBar.error(
                    title=tr("common.error"),
                    content=tr("agent_group.dialog.create_failed"),
                    parent=self,
                )

    def _on_import(self):
        """Import group"""
        file_path, _ = QFileDialog.getOpenFileName(
            self, tr("agent_group.dialog.import_title"), "", "JSON Files (*.json)"
        )

        if not file_path:
            return

        group_id = self.group_manager.import_group(Path(file_path))
        if group_id:
            InfoBar.success(
                title=tr("common.success"),
                content=tr("agent_group.dialog.import_success"),
                parent=self,
            )
            self._load_groups()
        else:
            InfoBar.error(
                title=tr("common.error"),
                content=tr("agent_group.dialog.import_failed"),
                parent=self,
            )

    def _on_export(self):
        """Export group"""
        # Get currently selected group
        current_item = self.custom_list.currentItem()
        if not current_item:
            InfoBar.warning(
                title=tr("common.warning"),
                content=tr("agent_group.dialog.select_group_first"),
                parent=self,
            )
            return

        # Get group ID (from item's widget)
        widget = self.custom_list.itemWidget(current_item)
        # This needs improvement; temporarily skipped
        InfoBar.info(
            title=tr("common.info"),
            content=tr("agent_group.dialog.export_not_implemented"),
            parent=self,
        )


class AgentGroupEditDialog(QDialog):
    """Agent Group Edit Dialog"""

    def __init__(
        self,
        group_manager: AgentGroupManager,
        group_id: Optional[str] = None,
        parent=None,
    ):
        super().__init__(parent)
        self.group_manager = group_manager
        self.group_id = group_id
        self.is_edit = group_id is not None

        title = (
            tr("agent_group.edit.title_edit")
            if self.is_edit
            else tr("agent_group.edit.title_new")
        )

        # Set dialog properties
        self.setWindowTitle(title)
        self.setMinimumSize(900, 700)
        self.setWindowModality(Qt.ApplicationModal)

        # Set styles (dark theme)
        if isDarkTheme():
            self.setStyleSheet("""
                QDialog {
                    background-color: #202020;
                }
                QGroupBox {
                    background-color: #2b2b2b;
                    border: 1px solid #3c3c3c;
                    border-radius: 6px;
                    margin-top: 10px;
                    padding-top: 10px;
                    color: #ffffff;
                }
                QGroupBox::title {
                    subcontrol-origin: margin;
                    subcontrol-position: top left;
                    padding: 0 5px;
                    color: #ffffff;
                }
                QScrollArea {
                    background-color: #202020;
                    border: none;
                }
                QWidget {
                    background-color: transparent;
                }
            """)

        self._init_ui()

        if self.is_edit:
            self._load_group_data()

    def _init_ui(self):
        """Initialize UI"""
        layout = QVBoxLayout(self)
        layout.setSpacing(10)  # Reduce spacing: 15 → 10
        layout.setContentsMargins(15, 15, 15, 15)  # Reduce margin: 20 → 15

        # Title
        title = (
            tr("agent_group.edit.title_edit")
            if self.is_edit
            else tr("agent_group.edit.title_new")
        )
        title_label = TitleLabel(title)
        layout.addWidget(title_label)

        # Basic info (placed directly at top, no scroll area)
        basic_group = QGroupBox(tr("agent_group.edit.basic_info"))
        basic_layout = QFormLayout(basic_group)
        basic_layout.setVerticalSpacing(8)  # Reduce form row spacing

        self.name_edit = LineEdit()
        self.name_edit.setPlaceholderText(tr("agent_group.edit.name_placeholder"))
        basic_layout.addRow(tr("agent_group.edit.name"), self.name_edit)

        self.icon_combo = ComboBox()
        icons = ["Folder", "Fast", "Standard", "Advanced", "Creative", "Dev", "Tip", "Hot", "Star", "Target"]
        for icon in icons:
            self.icon_combo.addItem(icon, icon)
        basic_layout.addRow(tr("agent_group.edit.icon"), self.icon_combo)

        self.desc_edit = TextEdit()
        self.desc_edit.setPlaceholderText(tr("agent_group.edit.desc_placeholder"))
        self.desc_edit.setFixedHeight(50)  # Reduce height: 60 → 50
        basic_layout.addRow(tr("agent_group.edit.description"), self.desc_edit)

        layout.addWidget(basic_group)

        # Agent configuration – use Pivot tabs
        agent_pivot = Pivot(self)
        agent_pivot.setFixedHeight(40)  # Set fixed height to make tabs more prominent
        agent_pivot.addItem(
            routeKey="opencode",
            text=tr("agent_group.edit.opencode_agents"),
            onClick=lambda: agent_stacked.setCurrentIndex(0),
        )
        agent_pivot.addItem(
            routeKey="omo",
            text=tr("agent_group.edit.omo_agents"),
            onClick=lambda: agent_stacked.setCurrentIndex(1),
        )
        layout.addWidget(agent_pivot)

        # Add separator line to clearly distinguish tabs and content area
        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        layout.addWidget(separator)

        # Tab content container (wrapped with scroll area for table)
        agent_stacked = QStackedWidget()

        # OpenCode Agent configuration page
        opencode_page = QWidget()
        opencode_page_layout = QVBoxLayout(opencode_page)
        opencode_page_layout.setContentsMargins(0, 5, 0, 0)  # Reduce top margin: 10 → 5

        self.opencode_table = TableWidget()
        self.opencode_table.setColumnCount(4)
        self.opencode_table.setHorizontalHeaderLabels(
            [
                tr("agent_group.edit.enabled"),
                tr("agent_group.edit.agent_id"),
                tr("agent_group.edit.temperature"),
                tr("agent_group.edit.max_steps"),
            ]
        )
        # Set column widths: fix specific columns, let others auto-resize
        header = self.opencode_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 60)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        opencode_page_layout.addWidget(self.opencode_table)

        agent_stacked.addWidget(opencode_page)

        # Oh My OpenCode Agent configuration page
        omo_page = QWidget()
        omo_page_layout = QVBoxLayout(omo_page)
        omo_page_layout.setContentsMargins(0, 5, 0, 0)  # Reduce top margin: 10 → 5

        self.omo_table = TableWidget()
        self.omo_table.setColumnCount(3)
        self.omo_table.setHorizontalHeaderLabels(
            [
                tr("agent_group.edit.enabled"),
                tr("agent_group.edit.agent_id"),
                tr("common.description"),
            ]
        )
        # Set column widths: fix specific columns, let others auto-resize
        header = self.omo_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 60)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        omo_page_layout.addWidget(self.omo_table)

        agent_stacked.addWidget(omo_page)

        # Add tab content to layout (occupies remaining space)
        layout.addWidget(agent_stacked, 1)  # stretch factor = 1, occupies remaining space

        # Initialize Agent list
        self._init_agent_tables()

        # Bottom Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"))
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"))
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _init_agent_tables(self):
        """Initialize Agent table"""
        # Get main_window
        main_window = None
        parent_widget = self.parent()
        while parent_widget:
            if hasattr(parent_widget, "main_window"):
                main_window = parent_widget.main_window
                break
            parent_widget = parent_widget.parent()

        # OpenCode Agents — fetched from config
        opencode_agents = []
        if main_window and hasattr(main_window, "opencode_config"):
            opencode_config = main_window.opencode_config or {}
            agent_config = opencode_config.get("agent", {})
            if isinstance(agent_config, dict):
                opencode_agents = list(agent_config.keys())

        # If no config exists, use default list
        if not opencode_agents:
            opencode_agents = ["build", "plan", "explore", "code-reviewer"]

        self.opencode_table.setRowCount(len(opencode_agents))

        for i, agent_id in enumerate(opencode_agents):
            # Enable checkboxes
            check_item = QTableWidgetItem()
            check_item.setCheckState(Qt.Unchecked)
            self.opencode_table.setItem(i, 0, check_item)

            # Agent ID
            self.opencode_table.setItem(i, 1, QTableWidgetItem(agent_id))

            # Temperature
            temp_edit = LineEdit()
            temp_edit.setText("0.5")
            temp_edit.setPlaceholderText("0.0-1.0")
            self.opencode_table.setCellWidget(i, 2, temp_edit)

            # Max Steps
            steps_edit = LineEdit()
            steps_edit.setText("50")
            steps_edit.setPlaceholderText("1-1000")
            self.opencode_table.setCellWidget(i, 3, steps_edit)

        # Oh My OpenCode Agents — fetched from config
        omo_agents = []
        if main_window and hasattr(main_window, "ohmyopencode_config"):
            omo_config = main_window.ohmyopencode_config or {}
            agent_config = omo_config.get("agents", {})
            if isinstance(agent_config, dict):
                omo_agents = list(agent_config.keys())

        # If no config exists, use default list
        if not omo_agents:
            omo_agents = [
                "prometheus",
                "sisyphus-junior",
                "oracle",
                "librarian",
                "explore",
            ]

        self.omo_table.setRowCount(len(omo_agents))

        for i, agent_id in enumerate(omo_agents):
            # Enable checkboxes
            check_item = QTableWidgetItem()
            check_item.setCheckState(Qt.Unchecked)
            self.omo_table.setItem(i, 0, check_item)

            # Agent ID
            self.omo_table.setItem(i, 1, QTableWidgetItem(agent_id))

            # Description — fetched from config; if missing, use preset description
            description = ""
            if main_window and hasattr(main_window, "ohmyopencode_config"):
                omo_config = main_window.ohmyopencode_config or {}
                agent_config = omo_config.get("agents", {})
                if isinstance(agent_config, dict) and agent_id in agent_config:
                    agent_data = agent_config[agent_id]
                    if isinstance(agent_data, dict):
                        description = agent_data.get("description", "")

            # If description is missing in config, use preset description
            if not description:
                description = PRESET_AGENTS.get(agent_id, "")

            desc_item = QTableWidgetItem(description)
            self.omo_table.setItem(i, 2, desc_item)

    def _load_group_data(self):
        """Load group data into form"""
        group = self.group_manager.get_group(self.group_id)
        if not group:
            return

        # Basic information
        self.name_edit.setText(group["name"])
        self.desc_edit.setPlainText(group.get("description", ""))

        icon = group.get("icon", "Folder")
        for i in range(self.icon_combo.count()):
            if self.icon_combo.itemData(i) == icon:
                self.icon_combo.setCurrentIndex(i)
                break

        # OpenCode Agents
        opencode_agents = {
            a["agent_id"]: a for a in group["agents"].get("opencode", [])
        }
        for i in range(self.opencode_table.rowCount()):
            agent_id = self.opencode_table.item(i, 1).text()
            if agent_id in opencode_agents:
                agent_cfg = opencode_agents[agent_id]

                # Enabled status
                check_item = self.opencode_table.item(i, 0)
                check_item.setCheckState(
                    Qt.Checked if agent_cfg["enabled"] else Qt.Unchecked
                )

                # Configuration parameters
                config = agent_cfg.get("config", {})
                if "temperature" in config:
                    temp_edit = self.opencode_table.cellWidget(i, 2)
                    temp_edit.setText(str(config["temperature"]))
                if "maxSteps" in config:
                    steps_edit = self.opencode_table.cellWidget(i, 3)
                    steps_edit.setText(str(config["maxSteps"]))

        # Oh My OpenCode Agents
        omo_agents = {
            a["agent_id"]: a for a in group["agents"].get("oh_my_opencode", [])
        }
        for i in range(self.omo_table.rowCount()):
            agent_id = self.omo_table.item(i, 1).text()
            if agent_id in omo_agents:
                agent_cfg = omo_agents[agent_id]

                # Enabled status
                check_item = self.omo_table.item(i, 0)
                check_item.setCheckState(
                    Qt.Checked if agent_cfg["enabled"] else Qt.Unchecked
                )

    def _on_save(self):
        """Save group"""
        # Validate form
        name = self.name_edit.text().strip()
        if not name:
            InfoBar.warning(
                title=tr("common.warning"),
                content=tr("agent_group.edit.name_required"),
                parent=self,
            )
            return

        # Collect data
        description = self.desc_edit.toPlainText().strip()
        icon = self.icon_combo.currentData()

        # Collect OpenCode Agent configuration
        opencode_agents = []
        for i in range(self.opencode_table.rowCount()):
            agent_id = self.opencode_table.item(i, 1).text()
            enabled = self.opencode_table.item(i, 0).checkState() == Qt.Checked

            config = {}
            temp_edit = self.opencode_table.cellWidget(i, 2)
            steps_edit = self.opencode_table.cellWidget(i, 3)

            try:
                if temp_edit.text():
                    config["temperature"] = float(temp_edit.text())
                if steps_edit.text():
                    config["maxSteps"] = int(steps_edit.text())
            except ValueError:
                pass

            opencode_agents.append(
                {"agent_id": agent_id, "enabled": enabled, "config": config}
            )

        # Collect Oh My OpenCode Agent configuration
        omo_agents = []
        for i in range(self.omo_table.rowCount()):
            agent_id = self.omo_table.item(i, 1).text()
            enabled = self.omo_table.item(i, 0).checkState() == Qt.Checked

            omo_agents.append(
                {
                    "agent_id": agent_id,
                    "enabled": enabled,
                }
            )

        agents = {"opencode": opencode_agents, "oh_my_opencode": omo_agents}

        # Save or Update
        try:
            if self.is_edit:
                success = self.group_manager.update_group(
                    self.group_id,
                    name=name,
                    description=description,
                    icon=icon,
                    agents=agents,
                )
            else:
                group_id = self.group_manager.create_group(
                    name=name, description=description, agents=agents, icon=icon
                )
                success = group_id is not None

            if success:
                InfoBar.success(
                    title=tr("common.success"),
                    content=tr("agent_group.edit.save_success"),
                    parent=self,
                )
                self.accept()
            else:
                InfoBar.error(
                    title=tr("common.error"),
                    content=tr("agent_group.edit.save_failed"),
                    parent=self,
                )
        except Exception as e:
            InfoBar.error(
                title=tr("common.error"),
                content=f"{tr('agent_group.edit.save_failed')}: {str(e)}",
                parent=self,
            )


# ==================== OpenCode Agent Page ====================
class OpenCodeAgentPage(BasePage):
    """OpenCode Native Agent Configuration Page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("agent.title"), parent)
        self.main_window = main_window

        # Initialize group manager
        config_dir = ConfigPaths.get_config_base_dir()
        self.group_manager = AgentGroupManager(config_dir)

        self._setup_ui()
        self._load_data()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh data when configuration changes"""
        self._load_data()

    def _setup_ui(self):
        # Agent group selector
        self.group_widget = AgentGroupWidget(self.group_manager, self)
        self.group_widget.group_changed.connect(self._on_group_applied)
        self._layout.addWidget(self.group_widget)

        # Add separator
        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        self._layout.addWidget(separator)

        # Toolbar
        toolbar = QHBoxLayout()

        self.add_btn = PrimaryPushButton(FIF.ADD, tr("agent.add_agent"), self)
        self.add_btn.clicked.connect(self._on_add)
        toolbar.addWidget(self.add_btn)

        self.preset_btn = PushButton(FIF.LIBRARY, tr("model.add_from_preset"), self)
        self.preset_btn.clicked.connect(self._on_add_preset)
        toolbar.addWidget(self.preset_btn)

        self.edit_btn = PushButton(FIF.EDIT, tr("common.edit"), self)
        self.edit_btn.clicked.connect(self._on_edit)
        toolbar.addWidget(self.edit_btn)

        self.delete_btn = PushButton(FIF.DELETE, tr("common.delete"), self)
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        toolbar.addStretch()
        self._layout.addLayout(toolbar)

        # Agent list
        self.table = TableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("common.name"),
                tr("agent.mode"),
                tr("agent.temperature"),
                tr("common.description"),
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        self._layout.addWidget(self.table)

    def _load_data(self):
        self.table.setRowCount(0)
        config = self.main_window.opencode_config or {}
        agents = config.get("agent", {})

        # Add type check to prevent crash when agent field is not a dict
        if not isinstance(agents, dict):
            agents = {}

        for name, data in agents.items():
            # Skip non-dict values
            if not isinstance(data, dict):
                continue

            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(name))
            self.table.setItem(row, 1, QTableWidgetItem(data.get("mode", "subagent")))
            self.table.setItem(
                row, 2, QTableWidgetItem(str(data.get("temperature", "")))
            )
            desc = data.get("description", "")
            if not desc:
                desc = PRESET_OPENCODE_AGENTS.get(name, {}).get("description", "")
            desc_item = QTableWidgetItem(desc[:50] + "..." if len(desc) > 50 else desc)
            desc_item.setToolTip(desc)
            self.table.setItem(row, 3, desc_item)

    def _on_add(self):
        dialog = OpenCodeAgentDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(tr("common.success"), tr("agent.added_success"))

    def _on_add_preset(self):
        dialog = PresetOpenCodeAgentDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(tr("common.success"), tr("agent.preset_added_success"))

    def _on_edit(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("agent.select_first"))
            return

        name = self.table.item(row, 0).text()
        dialog = OpenCodeAgentDialog(self.main_window, agent_name=name, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(tr("common.success"), tr("agent.updated_success"))

    def _on_delete(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("agent.select_first"))
            return

        name = self.table.item(row, 0).text()
        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            tr("dialog.confirm_delete_agent", name=name),
            self,
        )
        if w.exec_():
            config = self.main_window.opencode_config or {}
            if "agent" in config and name in config["agent"]:
                del config["agent"][name]
                self.main_window.save_opencode_config()
                self._load_data()
                self.show_success(
                    tr("common.success"), tr("dialog.agent_deleted", name=name)
                )

    def _on_group_applied(self, group_id: str):
        """Apply Agent Group"""
        try:
            # Get current configuration
            opencode_config = self.main_window.opencode_config or {}
            omo_config = self.main_window.omo_config or {}

            # Check if Oh My OpenCode is installed
            has_omo = (
                hasattr(self.main_window, "ohmyopencode_config")
                and self.main_window.ohmyopencode_config is not None
            )

            # Apply group
            opencode_config, omo_config = self.group_manager.apply_group(
                group_id, opencode_config, omo_config
            )

            # Save configuration
            self.main_window.opencode_config = opencode_config
            self.main_window.save_opencode_config()

            # Save OMO configuration only if OMO is installed
            if has_omo:
                self.main_window.omo_config = omo_config
                self.main_window.save_omo_config()

            # Refresh display
            self._load_data()

            # Show success notification
            group = self.group_manager.get_group(group_id)
            if not group:
                # Try to retrieve from presets
                for preset in self.group_manager.get_presets():
                    if preset["id"] == group_id:
                        group = preset
                        break

            if group:
                self.show_success(
                    tr("common.success"),
                    tr("agent_group.dialog.apply_info_content").format(
                        name=group["name"]
                    ),
                )
        except Exception as e:
            self.show_error(tr("common.error"), f"Failed to apply group: {str(e)}")


class OpenCodeAgentDialog(BaseDialog):
    """OpenCode Agent Edit Dialog - Full Version"""

    def __init__(self, main_window, agent_name: str = None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.agent_name = agent_name
        self.is_edit = agent_name is not None

        self.setWindowTitle(
            tr("agent.dialog.edit_title")
            if self.is_edit
            else tr("agent.dialog.add_title")
        )
        self.setMinimumSize(600, 700)
        self._setup_ui()
        self._apply_scroll_style()

        if self.is_edit:
            self._load_agent_data()

    def _apply_scroll_style(self):
        """Apply Scroll Area Inner Style"""
        if isDarkTheme():
            # Ensure scroll area interior is also dark
            self.setStyleSheet(
                self.styleSheet()
                + """
                QScrollArea { background-color: #0d1117; border: none; }
                QScrollArea > QWidget > QWidget { background-color: #0d1117; }
                QWidget { background-color: transparent; }
                CardWidget { background-color: #161b22; border: 1px solid #30363d; border-radius: 8px; }
            """
            )

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        # Use scroll area
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        content = QWidget()
        content.setObjectName("scrollContent")
        if isDarkTheme():
            content.setStyleSheet(
                "QWidget#scrollContent { background-color: #0d1117; }"
            )
        content_layout = QVBoxLayout(content)
        content_layout.setSpacing(10)

        # ===== Basic Information =====
        basic_card = CardWidget(content)
        basic_layout = QVBoxLayout(basic_card)
        basic_layout.setSpacing(10)
        basic_layout.addWidget(
            SubtitleLabel(tr("agent.dialog.agent_key_label"), basic_card)
        )

        # Agent Name
        name_layout = QHBoxLayout()
        name_layout.setSpacing(8)
        name_label = BodyLabel(tr("agent.dialog.agent_key_label"), basic_card)
        name_label.setMinimumWidth(80)
        name_layout.addWidget(name_label)
        self.name_edit = LineEdit(basic_card)
        self.name_edit.setPlaceholderText(tr("agent.dialog.agent_key_placeholder"))
        self.name_edit.setMinimumHeight(36)
        self.name_edit.setToolTip(get_tooltip("agent_name"))
        if self.is_edit:
            self.name_edit.setEnabled(False)
        name_layout.addWidget(self.name_edit)
        basic_layout.addLayout(name_layout)

        # Description
        desc_layout = QHBoxLayout()
        desc_layout.setSpacing(8)
        desc_label = BodyLabel(tr("common.description") + ":", basic_card)
        desc_label.setMinimumWidth(80)
        desc_layout.addWidget(desc_label)
        self.desc_edit = LineEdit(basic_card)
        self.desc_edit.setPlaceholderText(tr("dialog.placeholder_agent_desc"))
        self.desc_edit.setMinimumHeight(36)
        self.desc_edit.setToolTip(get_tooltip("agent_description"))
        desc_layout.addWidget(self.desc_edit)
        basic_layout.addLayout(desc_layout)

        # Mode
        mode_layout = QHBoxLayout()
        mode_layout.setSpacing(8)
        mode_label = BodyLabel(tr("agent.dialog.mode_label"), basic_card)
        mode_label.setMinimumWidth(80)
        mode_layout.addWidget(mode_label)
        self.mode_combo = ComboBox(basic_card)
        self.mode_combo.addItems(["primary", "subagent", "all"])
        self.mode_combo.setMinimumHeight(36)
        self.mode_combo.setToolTip(get_tooltip("opencode_agent_mode"))
        mode_layout.addWidget(self.mode_combo)
        mode_layout.addStretch()
        basic_layout.addLayout(mode_layout)

        # Model (Optional)
        model_layout = QHBoxLayout()
        model_layout.setSpacing(8)
        model_label = BodyLabel(tr("agent.dialog.model_optional_label"), basic_card)
        model_label.setMinimumWidth(80)
        model_layout.addWidget(model_label)
        self.model_edit = LineEdit(basic_card)
        self.model_edit.setPlaceholderText("claude-sonnet-4-5-20250929")
        self.model_edit.setMinimumHeight(36)
        self.model_edit.setToolTip(get_tooltip("agent_model"))
        model_layout.addWidget(self.model_edit)
        basic_layout.addLayout(model_layout)

        content_layout.addWidget(basic_card)

        # ===== Parameter Configuration =====
        param_card = CardWidget(content)
        param_layout = QVBoxLayout(param_card)
        param_layout.setSpacing(10)
        param_layout.addWidget(
            SubtitleLabel(tr("agent.dialog.param_config_title"), param_card)
        )

        # Temperature
        temp_layout = QHBoxLayout()
        temp_layout.setSpacing(8)
        temp_layout.addWidget(
            BodyLabel(tr("agent.dialog.temperature_label"), param_card)
        )
        self.temp_slider = Slider(Qt.Orientation.Horizontal, param_card)
        self.temp_slider.setRange(0, 200)
        self.temp_slider.setValue(30)
        self.temp_slider.setToolTip(get_tooltip("opencode_agent_temperature"))
        self.temp_label = BodyLabel("0.3", param_card)
        self.temp_slider.valueChanged.connect(
            lambda v: self.temp_label.setText(f"{v / 100:.1f}")
        )
        temp_layout.addWidget(self.temp_slider)
        temp_layout.addWidget(self.temp_label)
        param_layout.addLayout(temp_layout)

        # Max Steps
        steps_layout = QHBoxLayout()
        steps_layout.setSpacing(8)
        steps_layout.addWidget(
            BodyLabel(tr("agent.dialog.max_steps_label"), param_card)
        )
        self.maxsteps_spin = SpinBox(param_card)
        self.maxsteps_spin.setRange(0, 1000)
        self.maxsteps_spin.setValue(0)
        self.maxsteps_spin.setSpecialValueText(tr("agent.dialog.max_steps_unlimited"))
        self.maxsteps_spin.setMinimumHeight(36)
        self.maxsteps_spin.setToolTip(get_tooltip("opencode_agent_maxSteps"))
        steps_layout.addWidget(self.maxsteps_spin)
        steps_layout.addStretch()
        param_layout.addLayout(steps_layout)

        # Checkbox
        check_layout = QHBoxLayout()
        check_layout.setSpacing(16)
        self.hidden_check = CheckBox(tr("agent.dialog.hidden_checkbox"), param_card)
        self.hidden_check.setToolTip(get_tooltip("opencode_agent_hidden"))
        check_layout.addWidget(self.hidden_check)
        self.disable_check = CheckBox(tr("agent.dialog.disable_checkbox"), param_card)
        self.disable_check.setToolTip(get_tooltip("opencode_agent_disable"))
        check_layout.addWidget(self.disable_check)
        check_layout.addStretch()
        param_layout.addLayout(check_layout)

        content_layout.addWidget(param_card)

        # ===== Tools & Permissions Configuration =====
        tools_card = CardWidget(content)
        tools_layout = QVBoxLayout(tools_card)
        tools_layout.setSpacing(8)
        tools_layout.addWidget(
            SubtitleLabel(tr("agent.dialog.tools_permission_title"), tools_card)
        )

        # Tools Configuration (JSON)
        tools_label = BodyLabel(tr("agent.dialog.tools_label"), tools_card)
        tools_label.setToolTip(get_tooltip("opencode_agent_tools"))
        tools_layout.addWidget(tools_label)
        self.tools_edit = TextEdit(tools_card)
        self.tools_edit.setPlaceholderText(tr("agent.dialog.tools_placeholder"))
        self.tools_edit.setMinimumHeight(100)
        self.tools_edit.setMaximumHeight(150)
        tools_layout.addWidget(self.tools_edit)

        # Permissions Configuration (JSON)
        perm_label = BodyLabel(tr("agent.dialog.permission_label"), tools_card)
        perm_label.setToolTip(get_tooltip("opencode_agent_permission"))
        tools_layout.addWidget(perm_label)
        self.permission_edit = TextEdit(tools_card)
        self.permission_edit.setPlaceholderText('{"edit": "allow", "bash": "ask"}')
        self.permission_edit.setMinimumHeight(150)
        self.permission_edit.setMaximumHeight(160)
        tools_layout.addWidget(self.permission_edit)
        tools_layout.addWidget(self.permission_edit, stretch=1)
        content_layout.addWidget(tools_card)

        # ===== System Prompt =====
        prompt_card = CardWidget(content)
        prompt_layout = QVBoxLayout(prompt_card)
        prompt_layout.setSpacing(8)
        prompt_label = SubtitleLabel(
            tr("agent.dialog.system_prompt_title"), prompt_card
        )
        prompt_label.setToolTip(get_tooltip("opencode_agent_prompt"))
        prompt_layout.addWidget(prompt_label)
        self.prompt_edit = TextEdit(prompt_card)
        self.prompt_edit.setPlaceholderText(tr("dialog.placeholder_custom_prompt"))
        self.prompt_edit.setMinimumHeight(80)
        prompt_layout.addWidget(self.prompt_edit)

        content_layout.addWidget(prompt_card)
        content_layout.addStretch()

        scroll.setWidget(content)
        layout.addWidget(scroll, 1)

        # ===== Buttons =====
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.setMinimumHeight(36)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.setMinimumHeight(36)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _load_agent_data(self):
        config = self.main_window.opencode_config or {}
        agent = config.get("agent", {}).get(self.agent_name, {})

        self.name_edit.setText(self.agent_name)
        self.desc_edit.setText(agent.get("description", ""))

        mode = agent.get("mode", "subagent")
        self.mode_combo.setCurrentText(mode)

        self.model_edit.setText(agent.get("model", ""))

        temp = agent.get("temperature", 0.3)
        self.temp_slider.setValue(int(temp * 100))

        maxsteps = agent.get("maxSteps", 0)
        self.maxsteps_spin.setValue(maxsteps if maxsteps else 0)

        self.hidden_check.setChecked(agent.get("hidden", False))
        self.disable_check.setChecked(agent.get("disable", False))

        tools = agent.get("tools", {})
        if tools:
            self.tools_edit.setPlainText(
                json.dumps(tools, indent=2, ensure_ascii=False)
            )

        permission = agent.get("permission", {})
        if permission:
            self.permission_edit.setPlainText(
                json.dumps(permission, indent=2, ensure_ascii=False)
            )

        self.prompt_edit.setPlainText(agent.get("prompt", ""))

    def _on_save(self):
        name = self.name_edit.text().strip()
        if not name:
            InfoBar.error(
                tr("common.error"), tr("agent.dialog.key_required"), parent=self
            )
            return

        desc = self.desc_edit.text().strip()
        if not desc:
            InfoBar.error(tr("common.error"), "Please enter Agent description", parent=self)
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "agent" not in config:
            config["agent"] = {}

        if not self.is_edit and name in config["agent"]:
            InfoBar.error(
                tr("common.error"), tr("agent.dialog.key_exists"), parent=self
            )
            return

        agent_data = {
            "description": desc,
            "mode": self.mode_combo.currentText(),
        }

        # Model
        model = self.model_edit.text().strip()
        if model:
            agent_data["model"] = model

        # Temperature (only save if non-default)
        temp = self.temp_slider.value() / 100
        if temp != 0.3:
            agent_data["temperature"] = temp

        # Max Steps
        maxsteps = self.maxsteps_spin.value()
        if maxsteps > 0:
            agent_data["maxSteps"] = maxsteps

        # Checkbox
        if self.hidden_check.isChecked():
            agent_data["hidden"] = True
        if self.disable_check.isChecked():
            agent_data["disable"] = True

        # Tools Configuration
        tools_text = self.tools_edit.toPlainText().strip()
        if tools_text:
            try:
                tools = json.loads(tools_text)
                if tools:
                    agent_data["tools"] = tools
            except json.JSONDecodeError as e:
                InfoBar.error(
                    tr("common.error"),
                    tr("agent.dialog.tools_invalid").format(error=str(e)),
                    parent=self,
                )
                return

        # Permissions Configuration
        perm_text = self.permission_edit.toPlainText().strip()
        if perm_text:
            try:
                permission = json.loads(perm_text)
                if permission:
                    agent_data["permission"] = permission
            except json.JSONDecodeError as e:
                InfoBar.error(
                    tr("common.error"), f"Permissions configuration JSON format error: {e}", parent=self
                )
                return

        # System Prompt
        prompt = self.prompt_edit.toPlainText().strip()
        if prompt:
            agent_data["prompt"] = prompt

        config["agent"][name] = agent_data
        self.main_window.save_opencode_config()
        self.accept()


class PresetOpenCodeAgentDialog(BaseDialog):
    """Predefined OpenCode Agent selection dialog"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window

        self.setWindowTitle(tr("agent.preset_dialog.title"))
        self.setMinimumSize(450, 350)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(BodyLabel(tr("agent.preset_dialog.select_label"), self))

        self.agent_list = ListWidget(self)
        self.agent_list.setSelectionMode(QAbstractItemView.MultiSelection)
        for name, data in PRESET_OPENCODE_AGENTS.items():
            self.agent_list.addItem(f"{name} - {data.get('description', '')[:40]}")
        layout.addWidget(self.agent_list)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.add_btn = PrimaryPushButton(tr("agent.preset_dialog.add_selected"), self)
        self.add_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.add_btn)

        layout.addLayout(btn_layout)

    def _on_add(self):
        selected = self.agent_list.selectedItems()
        if not selected:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.select_at_least_one_agent"), parent=self
            )
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "agent" not in config:
            config["agent"] = {}

        added = 0
        for item in selected:
            name = item.text().split(" - ")[0]
            if name in PRESET_OPENCODE_AGENTS:
                preset = PRESET_OPENCODE_AGENTS[name]
                config["agent"][name] = {
                    "mode": preset.get("mode", "subagent"),
                    "description": preset.get("description", ""),
                }
                if "tools" in preset:
                    config["agent"][name]["tools"] = preset["tools"]
                if "permission" in preset:
                    config["agent"][name]["permission"] = preset["permission"]
                added += 1

        self.main_window.save_opencode_config()
        InfoBar.success(
            tr("common.success"), tr("dialog.agents_added", count=added), parent=self
        )
        self.accept()


# ==================== Permission Page ====================
class PermissionPage(BasePage):
    """Permission management page - includes permission settings and context compression"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("permission.title"), parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        # Tab switching
        self.pivot = Pivot(self)
        self.pivot.addItem(routeKey="permission", text=tr("permission.title"))
        self.pivot.addItem(routeKey="compaction", text=tr("compaction.title"))
        self.pivot.setCurrentItem("permission")
        self.pivot.currentItemChanged.connect(self._on_tab_changed)
        self._layout.addWidget(self.pivot)

        # Stacked widget
        self.stack = QStackedWidget(self)

        # Permission management page
        self.permission_widget = self._create_permission_widget()
        self.stack.addWidget(self.permission_widget)

        # Context compression page
        self.compaction_widget = self._create_compaction_widget()
        self.stack.addWidget(self.compaction_widget)

        self._layout.addWidget(self.stack, 1)

    def _on_tab_changed(self, route_key: str):
        """Switch tabs"""
        if route_key == "permission":
            self.stack.setCurrentIndex(0)
        else:
            self.stack.setCurrentIndex(1)

    def _create_permission_widget(self) -> QWidget:
        """Create permission management widget"""
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Toolbar
        toolbar = QHBoxLayout()

        self.add_btn = PrimaryPushButton(
            FIF.ADD, tr("permission.add_permission"), widget
        )
        self.add_btn.clicked.connect(self._on_add)
        toolbar.addWidget(self.add_btn)

        self.edit_btn = PushButton(FIF.EDIT, tr("common.edit"), widget)
        self.edit_btn.clicked.connect(self._on_edit)
        toolbar.addWidget(self.edit_btn)

        self.delete_btn = PushButton(FIF.DELETE, tr("common.delete"), widget)
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        toolbar.addStretch()

        # Quick buttons
        for tool in ["Bash", "Read", "Write", "Edit", "WebFetch"]:
            btn = PushButton(tool, widget)
            btn.clicked.connect(lambda checked, t=tool: self._quick_add(t))
            toolbar.addWidget(btn)

        layout.addLayout(toolbar)

        # Permission list
        self.table = TableWidget(widget)
        self.table.setColumnCount(2)
        self.table.setHorizontalHeaderLabels(
            [tr("permission.tool_name"), tr("permission.permission_level")]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        layout.addWidget(self.table)

        return widget

    def _create_compaction_widget(self) -> QWidget:
        """Create context compaction widget"""
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(12)

        # Info card
        desc_card = SimpleCardWidget(widget)
        desc_layout = QVBoxLayout(desc_card)
        desc_layout.setContentsMargins(16, 12, 16, 12)

        title_label = StrongBodyLabel(tr("compaction.card_title"), desc_card)
        desc_layout.addWidget(title_label)

        desc_layout.addWidget(
            BodyLabel(
                tr("compaction.description"),
                desc_card,
            )
        )

        # auto option
        self.auto_check = CheckBox(tr("compaction.auto_compress"), desc_card)
        self.auto_check.setChecked(True)
        desc_layout.addWidget(self.auto_check)

        # prune option
        self.prune_check = CheckBox(tr("compaction.prune_old_output"), desc_card)
        self.prune_check.setChecked(True)
        desc_layout.addWidget(self.prune_check)

        # Save button
        save_btn = PrimaryPushButton(tr("compaction.save_settings"), desc_card)
        save_btn.clicked.connect(self._on_save_compaction)
        desc_layout.addWidget(save_btn)

        layout.addWidget(desc_card)

        # Config preview card
        preview_card = SimpleCardWidget(widget)
        preview_layout = QVBoxLayout(preview_card)
        preview_layout.setContentsMargins(16, 12, 16, 12)

        preview_title = StrongBodyLabel(tr("compaction.preview"), preview_card)
        preview_layout.addWidget(preview_title)

        self.preview_edit = TextEdit(preview_card)
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setMaximumHeight(150)
        preview_layout.addWidget(self.preview_edit)

        layout.addWidget(preview_card)

        layout.addStretch()

        # Connect signals to update preview
        self.auto_check.stateChanged.connect(self._update_compaction_preview)
        self.prune_check.stateChanged.connect(self._update_compaction_preview)

        return widget

    def _load_data(self):
        """Load permissions and compaction configuration data"""
        self._load_permission_data()
        self._load_compaction_data()

    def _load_permission_data(self):
        """Load permission data"""
        self.table.setRowCount(0)
        config = self.main_window.opencode_config or {}
        permissions = config.get("permission", {})

        # Add type check to prevent crash when permission field is not a dict
        if not isinstance(permissions, dict):
            permissions = {}

        for tool, level in permissions.items():
            # Skip skill sub-config
            if tool == "skill":
                continue
            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(tool))
            self.table.setItem(row, 1, QTableWidgetItem(str(level)))

    def _load_compaction_data(self):
        """Load Compaction configuration"""
        config = self.main_window.opencode_config or {}
        compaction = config.get("compaction", {})

        self.auto_check.setChecked(compaction.get("auto", True))
        self.prune_check.setChecked(compaction.get("prune", True))

        self._update_compaction_preview()

    def _update_compaction_preview(self):
        """Update config preview"""
        import json

        config = {
            "compaction": {
                "auto": self.auto_check.isChecked(),
                "prune": self.prune_check.isChecked(),
            }
        }
        self.preview_edit.setPlainText(json.dumps(config, indent=2, ensure_ascii=False))

    def _on_save_compaction(self):
        """Save compaction configuration"""
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        config["compaction"] = {
            "auto": self.auto_check.isChecked(),
            "prune": self.prune_check.isChecked(),
        }

        self.main_window.save_opencode_config()
        self._update_compaction_preview()
        self.show_success(tr("common.success"), tr("compaction.settings_saved"))

    def _on_add(self):
        dialog = PermissionDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_permission_data()
            self.show_success(tr("common.success"), tr("permission.permission_saved"))

    def _on_edit(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.warning"), tr("common.select_item_first"))
            return

        tool = self.table.item(row, 0).text()
        level = self.table.item(row, 1).text()
        dialog = PermissionDialog(self.main_window, tool=tool, level=level, parent=self)
        if dialog.exec_():
            self._load_permission_data()
            self.show_success(tr("common.success"), tr("permission.permission_saved"))

    def _quick_add(self, tool: str):
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "permission" not in config:
            config["permission"] = {}

        config["permission"][tool] = "allow"
        self.main_window.save_opencode_config()
        self._load_permission_data()
        self.show_success(
            tr("common.success"),
            tr("permission.permission_added", tool=tool, level="allow"),
        )

    def _on_delete(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(tr("common.warning"), tr("common.select_item_first"))
            return

        tool = self.table.item(row, 0).text()
        config = self.main_window.opencode_config or {}
        if "permission" in config and tool in config["permission"]:
            del config["permission"][tool]
            self.main_window.save_opencode_config()
            self._load_permission_data()
            self.show_success(
                tr("common.success"), tr("permission.permission_deleted_msg", tool=tool)
            )


class PermissionDialog(BaseDialog):
    """Permission edit dialog"""

    def __init__(self, main_window, tool: str = None, level: str = None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.original_tool = tool
        self.is_edit = tool is not None

        self.setWindowTitle(
            tr("permission.edit_permission")
            if self.is_edit
            else tr("permission.add_permission")
        )
        self.setMinimumWidth(400)
        self._setup_ui()

        if self.is_edit:
            self.tool_edit.setText(tool)
            self.tool_edit.setEnabled(False)
            if level:
                self.level_combo.setCurrentText(level)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        # Tool name
        tool_layout = QHBoxLayout()
        tool_layout.addWidget(BodyLabel(tr("permission.tool_name") + ":", self))
        self.tool_edit = LineEdit(self)
        self.tool_edit.setPlaceholderText(tr("dialog.placeholder_tool_names"))
        self.tool_edit.setToolTip(get_tooltip("permission_tool"))
        tool_layout.addWidget(self.tool_edit)
        layout.addLayout(tool_layout)

        # Permission level
        level_layout = QHBoxLayout()
        level_layout.addWidget(BodyLabel(tr("permission.permission_level") + ":", self))
        self.level_combo = ComboBox(self)
        self.level_combo.addItems(
            [tr("permission.allow"), tr("permission.ask"), tr("permission.deny")]
        )
        self.level_combo.setToolTip(get_tooltip("permission_level"))
        level_layout.addWidget(self.level_combo)
        layout.addLayout(level_layout)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _on_save(self):
        tool = self.tool_edit.text().strip()
        if not tool:
            InfoBar.error(tr("common.error"), tr("dialog.enter_tool_name"), parent=self)
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "permission" not in config:
            config["permission"] = {}

        config["permission"][tool] = self.level_combo.currentText()
        self.main_window.save_opencode_config()
        self.accept()


# ==================== Help Page ====================
class HelpPage(BasePage):
    """Help page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("help.title"), parent)
        self.main_window = main_window
        # Hide page title
        self.title_label.hide()
        self._setup_ui()

    def _setup_ui(self):
        # ===== About Card - Horizontal Layout =====
        about_card = SimpleCardWidget(self)
        about_card.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        about_card_layout = QHBoxLayout(about_card)
        about_card_layout.setContentsMargins(20, 16, 20, 16)
        about_card_layout.setSpacing(16)

        # Left Logo
        logo_path = get_resource_path("assets/logo1.png")
        logo_label = QLabel(about_card)
        if logo_path.exists():
            pixmap = QPixmap(str(logo_path))
            logo_label.setPixmap(pixmap.scaledToHeight(80, Qt.SmoothTransformation))
        else:
            logo_label.setText("{ }")
            logo_label.setStyleSheet(
                "font-size: 36px; font-weight: bold; color: #9B59B6;"
            )
        about_card_layout.addWidget(logo_label)

        # Right Info
        right_layout = QVBoxLayout()
        right_layout.setSpacing(6)

        # Title row
        title_layout = QHBoxLayout()
        configcode_label = TitleLabel("ConfigCode", about_card)
        configcode_label.setStyleSheet("font-size: 28px; font-weight: bold; color: #9B59B6;")
        title_layout.addWidget(configcode_label)

        version_label = SubtitleLabel(
            f"ConfigCode v{APP_VERSION}", about_card
        )
        title_layout.addWidget(version_label)
        title_layout.addStretch()
        right_layout.addLayout(title_layout)

        right_layout.addWidget(
            BodyLabel(
                tr("help.about_description"),
                about_card,
            )
        )

        # Button row
        link_layout = QHBoxLayout()
        github_btn = PrimaryPushButton(
            FIF.GITHUB, tr("help.github_homepage"), about_card
        )
        github_btn.clicked.connect(lambda: webbrowser.open(GITHUB_URL))
        link_layout.addWidget(github_btn)

        author_btn = PushButton(
            FIF.PEOPLE, f"{tr('help.author')}: {AUTHOR_NAME}", about_card
        )
        author_btn.clicked.connect(lambda: webbrowser.open(AUTHOR_GITHUB))
        link_layout.addWidget(author_btn)
        link_layout.addStretch()
        right_layout.addLayout(link_layout)

        about_card_layout.addLayout(right_layout, 1)
        self._layout.addWidget(about_card)

        # ===== Tab Switching Area - Fill Remaining Space =====
        tab_container = CardWidget(self)
        tab_container.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        tab_layout = QVBoxLayout(tab_container)
        tab_layout.setContentsMargins(12, 8, 12, 12)

        self.pivot = Pivot(self)
        self.stacked_widget = QStackedWidget(self)
        self.stacked_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

        # Configuration Priority Tab
        priority_widget = QWidget()
        priority_layout = QVBoxLayout(priority_widget)
        priority_layout.addWidget(
            SubtitleLabel(tr("help.priority_title"), priority_widget)
        )
        priority_content = tr("help.priority_content")
        priority_text = PlainTextEdit(priority_widget)
        priority_text.setPlainText(priority_content.strip())
        priority_text.setReadOnly(True)
        priority_layout.addWidget(priority_text, 1)
        self.stacked_widget.addWidget(priority_widget)
        self.pivot.addItem(routeKey="priority", text=tr("help.tab_priority"))

        # Usage Instructions Tab
        usage_widget = QWidget()
        usage_layout = QVBoxLayout(usage_widget)
        usage_layout.addWidget(SubtitleLabel(tr("help.usage_title"), usage_widget))
        usage_content = tr("help.usage_content")
        usage_text = PlainTextEdit(usage_widget)
        usage_text.setPlainText(usage_content.strip())
        usage_text.setReadOnly(True)
        usage_layout.addWidget(usage_text, 1)
        self.stacked_widget.addWidget(usage_widget)
        self.pivot.addItem(routeKey="usage", text=tr("help.tab_usage"))

        # Options vs Variants Tab
        options_widget = QWidget()
        options_layout = QVBoxLayout(options_widget)
        options_layout.addWidget(
            SubtitleLabel(tr("help.options_title"), options_widget)
        )
        options_content = tr("help.options_content")
        options_text = PlainTextEdit(options_widget)
        options_text.setPlainText(options_content.strip())
        options_text.setReadOnly(True)
        options_layout.addWidget(options_text, 1)
        self.stacked_widget.addWidget(options_widget)
        self.pivot.addItem(routeKey="options", text=tr("help.tab_options"))

        # Tab Switch Connection
        def on_tab_changed(key):
            index_map = {"priority": 0, "usage": 1, "options": 2}
            self.stacked_widget.setCurrentIndex(index_map.get(key, 0))

        self.pivot.currentItemChanged.connect(on_tab_changed)
        self.pivot.setCurrentItem("priority")

        tab_layout.addWidget(self.pivot)
        tab_layout.addWidget(self.stacked_widget, 1)

        self._layout.addWidget(tab_container, 1)


# ==================== Main Window ====================
class MainWindow(FluentWindow):
    """Main Window"""

    # Configuration Change Signal - Used for Cross-Page Data Synchronization
    config_changed = pyqtSignal()

    def __init__(self):
        super().__init__()

        # Load Language Preference
        lang_code = _lang_manager._load_language_preference()
        _lang_manager.set_language(lang_code)

        # Backup Manager (Must Be Initialized Before Conflict Detection)
        self.backup_manager = BackupManager()

        # Detect Configuration File Conflicts (Both .json and .jsonc Present)
        self._check_config_conflicts()

        # Load Configuration
        self.opencode_config = ConfigManager.load_json(
            ConfigPaths.get_opencode_config()
        )
        self.ohmyopencode_config = ConfigManager.load_json(
            ConfigPaths.get_ohmyopencode_config()
        )

        if self.opencode_config is None:
            self.opencode_config = {}
        if self.ohmyopencode_config is None:
            self.ohmyopencode_config = {}

        # Initialize File Fingerprints
        self._refresh_file_hashes()

        # Validate Configuration at Startup
        self._validate_config_on_startup()

        # Version Checker
        self.version_checker = VersionChecker(
            callback=self._on_version_check, parent=self
        )
        self.latest_version = None
        self.release_url = None
        self._version_info_bar = None

        # External Modification Detection (Record File Fingerprints)
        self._opencode_file_hash = None
        self._ohmy_file_hash = None
        self._external_change_pending: Dict[str, Optional[str]] = {}

        self._init_window()
        self._init_navigation()

        # Version Check Timer
        if STARTUP_VERSION_CHECK_ENABLED:
            # Delay First Check After Startup
            QTimer.singleShot(
                IMMEDIATE_VERSION_CHECK_MS, self.version_checker.check_update_async
            )
        # 30-Minute Periodic Check
        self._version_update_timer = QTimer(self)
        self._version_update_timer.setInterval(UPDATE_INTERVAL_MS)
        self._version_update_timer.timeout.connect(
            self.version_checker.check_update_async
        )
        self._version_update_timer.start()

        # External Modification Detection Timer
        self._file_watch_timer = QTimer(self)
        self._file_watch_timer.setInterval(10000)
        self._file_watch_timer.timeout.connect(self._check_external_file_changes)
        self._file_watch_timer.start()

    def _init_window(self):
        self.setWindowTitle(f"ConfigCode v{APP_VERSION}")
        self.setMinimumSize(900, 600)  # Reduce Minimum Height
        self.resize(UIConfig.WINDOW_WIDTH, UIConfig.WINDOW_HEIGHT)

        # Center Window on Main Screen
        screen = QApplication.primaryScreen()
        if screen:
            screen_geometry = screen.availableGeometry()
            x = (screen_geometry.width() - self.width()) // 2 + screen_geometry.x()
            y = (screen_geometry.height() - self.height()) // 2 + screen_geometry.y()
            # Ensure Window Is Within Screen Bounds
            x = max(
                screen_geometry.x(),
                min(x, screen_geometry.x() + screen_geometry.width() - self.width()),
            )
            y = max(
                screen_geometry.y(),
                min(y, screen_geometry.y() + screen_geometry.height() - self.height()),
            )
            self.move(x, y)

        # Immediately Apply Dark Background
        self._apply_dark_background()

        # Listen to theme changes
        qconfig.themeChanged.connect(self._apply_dark_background)

        # Create System Theme Listener
        self.themeListener = SystemThemeListener(self)
        self.themeListener.start()

        # Set window icon - use assets/icon.png
        icon_path = get_resource_path("assets/icon.png")
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        else:
            # Fallback icon.ico
            icon_path = get_resource_path("assets/icon.ico")
            if icon_path.exists():
                self.setWindowIcon(QIcon(str(icon_path)))
            else:
                self.setWindowIcon(FIF.CODE.icon())

        # Make navigation bar collapsible and responsive to window size
        self.navigationInterface.setExpandWidth(200)  # Set width to 200
        self.navigationInterface.setCollapsible(True)  # Allow collapsing

        # Set navigation bar font (normal weight)
        nav_font = QFont()
        nav_font.setWeight(QFont.Normal)  # Normal weight
        self.navigationInterface.setFont(nav_font)

        # Navigation bar style - compact layout
        self._update_nav_style()

        # Add language switcher button to bottom of navigation bar
        self._add_language_switcher()

    def systemTitleBarRect(self, size: QSize) -> QRect:
        """Restore system window buttons to top-left corner on macOS"""
        if sys.platform == "darwin":
            return QRect(0, 0 if self.isFullScreen() else 8, 75, size.height())
        return super().systemTitleBarRect(size)

    def _update_nav_style(self):
        """Update navigation bar style based on window height"""
        height = self.height()
        # Calculate menu item height based on window height (600px -> 24px, 900px -> 32px)
        item_height = max(24, min(32, int(height / 28)))
        font_size = max(11, min(13, int(height / 70)))

        self.navigationInterface.setStyleSheet(f"""
            * {{
                font-weight: normal;
            }}
            NavigationTreeWidget {{
                font-family: {UIConfig.FONT_FAMILY_SANS};
                font-size: {font_size}px;
                font-weight: normal;
            }}
            NavigationTreeWidget::item {{
                height: {item_height}px;
                margin: 0px 4px;
                padding: 0px 6px;
                border-radius: 4px;
                font-weight: 900;
            }}
            NavigationTreeWidget::item QLabel {{
                font-weight: 900;
            }}
            QLabel {{
                font-weight: 900;
            }}
            NavigationSeparator {{
                height: 1px;
                margin: 1px 8px;
            }}
        """)

    def resizeEvent(self, event):
        """Update navigation bar when window size changes"""
        super().resizeEvent(event)
        self._update_nav_style()

    def _apply_dark_background(self):
        """Apply custom background styling"""
        if isDarkTheme():
            # Dark theme - apply custom deep-black background
            if hasattr(self, "stackedWidget"):
                self.stackedWidget.setStyleSheet(f"""
                    StackedWidget {{
                        background-color: {UIConfig.DARK_BG};
                        border: 1px solid {UIConfig.DARK_BORDER};
                        border-right: none;
                        border-bottom: none;
                        border-top-left-radius: 10px;
                    }}
                """)

            # Navigation bar background
            if hasattr(self, "navigationInterface"):
                self._update_nav_style()
        else:
            # Light theme - clear custom styles and use defaults
            if hasattr(self, "stackedWidget"):
                self.stackedWidget.setStyleSheet("")
            if hasattr(self, "navigationInterface"):
                self._update_nav_style()

        # Update monitoring page stat card styling
        if hasattr(self, "monitor_page") and hasattr(
            self.monitor_page, "_apply_stat_card_theme"
        ):
            self.monitor_page._apply_stat_card_theme()

    def _add_language_switcher(self):
        """Add language switcher button to bottom of navigation bar"""
        # Language switcher button already added to bottom of navigation bar in _init_navigation
        pass

    def _on_language_switch(self):
        """Switch language (dynamic switch - no restart required)"""
        current_lang = _lang_manager.get_current_language()
        new_lang = "en_US" if current_lang == "zh_CN" else "zh_CN"

        # Switch language
        _lang_manager.set_language(new_lang)

        # Refresh all UI text
        self._refresh_all_ui_texts()

    def _refresh_all_ui_texts(self):
        """Refresh all UI text (dynamic language switch) - optimized version"""
        # 1. Update window title
        self.setWindowTitle(f"ConfigCode v{APP_VERSION}")

        # 2. Save currently selected page
        current_widget = self.stackedWidget.currentWidget()
        current_index = self.stackedWidget.currentIndex()

        # 3. Quickly replace navigation bar
        old_nav = self.navigationInterface
        self.navigationInterface = old_nav.__class__(self, True, True)
        self.hBoxLayout.replaceWidget(old_nav, self.navigationInterface)

        # Reinitialize navigation bar settings
        self.navigationInterface.setExpandWidth(200)
        self.navigationInterface.setCollapsible(True)
        nav_font = QFont()
        nav_font.setWeight(QFont.Normal)
        self.navigationInterface.setFont(nav_font)
        self._update_nav_style()

        # Re-add all navigation items
        self._init_navigation()

        # Remove old navigation bar
        old_nav.deleteLater()

        # 4. Immediately restore current page
        if current_index >= 0:
            self.stackedWidget.setCurrentIndex(current_index)

        # 5. Immediately expand navigation bar (no animation)
        self.navigationInterface.expand(useAni=False)

        # 6. Gently refresh current page — only invoke refresh method, no forced redraw
        if current_widget:
            # If page has refresh method, invoke it
            if hasattr(current_widget, "_refresh_ui_texts"):
                current_widget._refresh_ui_texts()

            # If page has load data method, reload data
            if hasattr(current_widget, "_load_data"):
                current_widget._load_data()

    def _init_navigation(self):
        # ===== Top toolbar area =====
        # Add home/status page
        self.home_page = HomePage(self)
        self.addSubInterface(self.home_page, FIF.HOME, tr("menu.home"))

        # ===== OpenCode configuration group =====
        # Provider page (merged custom and native Providers)
        self.provider_page = ProviderPage(self)
        self.provider_page._layout.insertWidget(1, OpenCodeLiveCard("provider"))
        self.addSubInterface(self.provider_page, FIF.PEOPLE, tr("menu.provider"))

        # Native Provider page (merged into Provider page)
        # self.native_provider_page = NativeProviderPage(self)
        # self.addSubInterface(
        #     self.native_provider_page, FIF.GLOBE, tr("menu.native_provider")
        # )

        # Model page
        self.model_page = ModelPage(self)
        self.addSubInterface(self.model_page, FIF.ROBOT, tr("menu.model"))

        # MCP page
        self.mcp_page = MCPPage(self)
        self.mcp_page._layout.insertWidget(1, OpenCodeLiveCard("mcp"))
        self.addSubInterface(self.mcp_page, FIF.CLOUD, tr("menu.mcp"))

        # OpenCode Agent page
        self.opencode_agent_page = OpenCodeAgentPage(self)
        self.opencode_agent_page._layout.insertWidget(1, OpenCodeLiveCard("agent"))
        self.addSubInterface(
            self.opencode_agent_page, FIF.COMMAND_PROMPT, tr("menu.agent")
        )

        # Permission page (includes permission settings and context compression)
        self.permission_page = PermissionPage(self)
        self.addSubInterface(
            self.permission_page, FIF.CERTIFICATE, tr("menu.permission")
        )

        # Skill page
        self.skill_page = SkillPage(self)
        self.skill_page._layout.insertWidget(1, OpenCodeLiveCard("skill"))
        self.addSubInterface(self.skill_page, FIF.BOOK_SHELF, tr("menu.skill"))

        # Plugin page (includes plugin management and Oh My OpenCode management)
        self.plugin_page = PluginPage(self)
        self.plugin_page._layout.insertWidget(1, OpenCodeLiveCard("plugin"))
        self.addSubInterface(self.plugin_page, FIF.APPLICATION, "Plugin")

        # Rules page
        self.rules_page = RulesPage(self)
        self.addSubInterface(self.rules_page, FIF.DOCUMENT, tr("menu.rules"))

        # ===== Tools group =====
        # Import Page
        self.import_page = ImportPage(self)
        self.addSubInterface(self.import_page, FIF.DOWNLOAD, tr("menu.import"))

        # CLI Export Page
        self.cli_export_page = CLIExportPage(self)
        self.addSubInterface(self.cli_export_page, FIF.SEND, tr("menu.export"))

        # Monitoring Page
        self.monitor_page = MonitorPage(self)
        self.addSubInterface(self.monitor_page, FIF.SPEED_HIGH, tr("menu.monitor"))

        # ===== Tools Menu =====
        self.navigationInterface.addSeparator()

        # Theme Toggle Button
        self.navigationInterface.addItem(
            routeKey="theme",
            icon=FIF.CONSTRACT,
            text=tr("menu.theme"),
            onClick=self._toggle_theme,
        )

        # Backup Button
        self.navigationInterface.addItem(
            routeKey="backup",
            icon=FIF.HISTORY,
            text=tr("menu.backup"),
            onClick=self._show_backup_dialog,
        )

        # Help Page
        self.help_page = HelpPage(self)
        self.addSubInterface(self.help_page, FIF.HELP, tr("menu.help"))

        # Language Toggle Button
        self.navigationInterface.addItem(
            routeKey="language",
            icon=FIF.GLOBE,
            text=tr("menu.language"),
            onClick=self._on_language_switch,
        )

        # Expand navigation bar by default (after all navigation items are added)
        QTimer.singleShot(100, lambda: self.navigationInterface.expand(useAni=False))

    def _show_backup_dialog(self):
        """Show backup management dialog"""
        dialog = BackupDialog(self, parent=self)
        dialog.exec_()

    def save_opencode_config(self):
        """Save OpenCode configuration"""
        success, jsonc_warning = ConfigManager.save_json(
            ConfigPaths.get_opencode_config(),
            self.opencode_config,
            backup_manager=self.backup_manager,
        )
        if success:
            self.notify_config_changed()
            if jsonc_warning and not getattr(self, "_opencode_jsonc_warned", False):
                self._opencode_jsonc_warned = True
                InfoBar.warning(
                    title="JSONC comments lost",
                    content="Original config file contained comments; comments were lost after saving. Original file has been automatically backed up.",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=8000,
                    parent=self,
                )
            return True
        return False

    def save_ohmyopencode_config(self):
        """Save Oh My OpenCode configuration"""
        success, jsonc_warning = ConfigManager.save_json(
            ConfigPaths.get_ohmyopencode_config(),
            self.ohmyopencode_config,
            backup_manager=self.backup_manager,
        )
        if success:
            self.notify_config_changed()
            if jsonc_warning and not getattr(self, "_ohmyopencode_jsonc_warned", False):
                self._ohmyopencode_jsonc_warned = True
                InfoBar.warning(
                    title="JSONC comments lost",
                    content="Original config file contained comments; comments were lost after saving. Original file has been automatically backed up.",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=8000,
                    parent=self,
                )
            return True
        return False

    def notify_config_changed(self):
        """Notify all pages that configuration has changed"""
        self.config_changed.emit()

    def _on_version_check(self, latest_version: str, release_url: str):
        """Version check callback"""
        if VersionChecker.compare_versions(APP_VERSION, latest_version):
            self.latest_version = latest_version
            self.release_url = release_url
            if self._version_info_bar:
                self._version_info_bar.close()

            info_bar = InfoBar(
                InfoBarIcon.INFORMATION,
                tr("dialog.new_version_found"),
                tr("dialog.new_version_available", version=latest_version),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                duration=-1,
                position=InfoBarPosition.TOP_RIGHT,
                parent=self,
            )
            info_bar.setCursor(Qt.PointingHandCursor)

            if isDarkTheme():
                info_bar.setCustomBackgroundColor("#E3F2FD", "#1A237E")
                info_bar.setStyleSheet(
                    """
                    InfoBar {
                        border: 1px solid #283593;
                        border-radius: 6px;
                    }
                    InfoBar > QLabel#titleLabel {
                        color: #BBDEFB;
                        font-weight: bold;
                    }
                    InfoBar > QLabel#contentLabel {
                        color: #E3F2FD;
                    }
                    """
                )
            else:
                info_bar.setCustomBackgroundColor("#FFF8E1", "#3E2723")
                info_bar.setStyleSheet(
                    """
                    InfoBar {
                        border: 1px solid #FFB74D;
                        border-radius: 6px;
                    }
                    InfoBar > QLabel#titleLabel {
                        color: #E65100;
                        font-weight: bold;
                    }
                    InfoBar > QLabel#contentLabel {
                        color: #BF360C;
                    }
                    """
                )

            def _open_release(event):
                # Click info bar to directly open release page
                if event.button() == Qt.LeftButton:
                    self._open_release_url()

            def _clear_info_bar():
                if self._version_info_bar is info_bar:
                    self._version_info_bar = None

            info_bar.mousePressEvent = _open_release
            info_bar.closedSignal.connect(_clear_info_bar)
            info_bar.show()
            self._version_info_bar = info_bar

    def _open_release_url(self):
        """Open version release page"""
        release_url = self.release_url or f"{GITHUB_URL}/releases"
        if release_url:
            QDesktopServices.openUrl(QUrl(release_url))

    def _refresh_file_hashes(self):
        """Refresh current config file hash"""
        self._opencode_file_hash = BackupManager.file_hash(
            ConfigPaths.get_opencode_config()
        )
        self._ohmy_file_hash = BackupManager.file_hash(
            ConfigPaths.get_ohmyopencode_config()
        )

    def _check_external_file_changes(self):
        """Detect if config files were modified externally"""
        oc_path = ConfigPaths.get_opencode_config()
        ohmy_path = ConfigPaths.get_ohmyopencode_config()
        current_oc_hash = BackupManager.file_hash(oc_path)
        current_ohmy_hash = BackupManager.file_hash(ohmy_path)

        if (
            self._opencode_file_hash
            and current_oc_hash
            and current_oc_hash != self._opencode_file_hash
        ):
            pending = self._external_change_pending.get("opencode")
            if pending == current_oc_hash:
                self._external_change_pending["opencode"] = None
                self._handle_external_change("OpenCode", oc_path)
            else:
                self._external_change_pending["opencode"] = current_oc_hash
        if (
            self._ohmy_file_hash
            and current_ohmy_hash
            and current_ohmy_hash != self._ohmy_file_hash
        ):
            pending = self._external_change_pending.get("ohmy")
            if pending == current_ohmy_hash:
                self._external_change_pending["ohmy"] = None
                self._handle_external_change("Oh My OpenCode", ohmy_path)
            else:
                self._external_change_pending["ohmy"] = current_ohmy_hash

        self._opencode_file_hash = current_oc_hash
        self._ohmy_file_hash = current_ohmy_hash

    def _handle_external_change(self, config_name: str, path: Path):
        """Handle external modification prompt"""
        msg = (
            f"{config_name} configuration file has been modified externally.\n\n"
            "Please choose how to proceed:\n"
            "• Click [OK] to reload file content (may overwrite current UI data)\n"
            "• Click [Cancel] to retain current UI data (file remains externally modified)"
        )
        dialog = FluentMessageBox(tr("dialog.config_file_changed"), msg, self)
        if dialog.exec_():
            # Reload and refresh hash
            if config_name == "OpenCode":
                new_config = ConfigManager.load_json(path) or {}
                issues = ConfigValidator.validate_opencode_config(new_config)
                errors = [i for i in issues if i["level"] == "error"]
                if errors:
                    msg = "\n".join(f"• {e['message']}" for e in errors[:8])
                    if len(errors) > 8:
                        msg += f"\n... and {len(errors) - 8} more errors"
                    InfoBar.error(
                        tr("common.error"),
                        tr("dialog.reload_failed", msg=msg),
                        parent=self,
                    )
                    return
                self.opencode_config = new_config
            else:
                self.ohmyopencode_config = ConfigManager.load_json(path) or {}
            self._refresh_file_hashes()
            self.notify_config_changed()
            if hasattr(self, "home_page"):
                self.home_page._load_stats()
            InfoBar.success(
                title="Reloaded",
                content=f"Loaded latest {config_name} configuration",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=5000,
                parent=self,
            )
        else:
            # Retain current in-memory state while backing up in-memory data
            if config_name == "OpenCode":
                self.backup_manager.backup_data(
                    path, self.opencode_config, tag="external-keep"
                )
            else:
                self.backup_manager.backup_data(
                    path, self.ohmyopencode_config, tag="external-keep"
                )
            InfoBar.warning(
                title="Retain current data",
                content=f"{config_name} not reloaded; current UI data remains unchanged",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=6000,
                parent=self,
            )

    def _toggle_theme(self):
        """Toggle dark/light theme (manual switch disables system-following)"""
        if isDarkTheme():
            setTheme(Theme.LIGHT)
            self._save_theme_preference("light")
        else:
            setTheme(Theme.DARK)
            self._save_theme_preference("dark")
        # Re-apply custom background after theme switch
        QTimer.singleShot(50, self._apply_dark_background)

    def _save_theme_preference(self, theme: str):
        """Save theme preference (dark/light/auto)"""
        try:
            config_dir = ConfigPaths.get_config_base_dir()
            config_dir.mkdir(parents=True, exist_ok=True)
            pref_path = ConfigPaths.get_app_file("ui")
            with open(pref_path, "w", encoding="utf-8") as f:
                json.dump({"theme": theme}, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def closeEvent(self, e):
        """Stop theme listener on window close"""
        if hasattr(self, "themeListener"):
            self.themeListener.terminate()
            self.themeListener.deleteLater()
        super().closeEvent(e)

    def _check_config_conflicts(self):
        """Detect config file conflicts (both .json and .jsonc present)"""
        conflicts = []

        # Check opencode config
        opencode_conflict = ConfigPaths.check_config_conflict("opencode")
        if opencode_conflict:
            conflicts.append(("OpenCode", "opencode", opencode_conflict))

        # Check oh-my-opencode config
        ohmy_conflict = ConfigPaths.check_config_conflict("oh-my-opencode")
        if ohmy_conflict:
            conflicts.append(("Oh My OpenCode", "oh-my-opencode", ohmy_conflict))

        if not conflicts:
            return

        # Delay dialog display until window fully initialized
        # Use lambda to capture conflicts
        QTimer.singleShot(200, lambda: self._show_conflict_dialog(conflicts))

    def _show_conflict_dialog(self, conflicts: list):
        """Show config file conflict dialog"""
        for config_name, base_name, (json_path, jsonc_path) in conflicts:
            json_info = ConfigPaths.get_config_file_info(json_path)
            jsonc_info = ConfigPaths.get_config_file_info(jsonc_path)

            msg = f"""Detected two configuration files for {config_name} simultaneously:

File {json_path.name}
   Size: {json_info.get("size_str", "Unknown")}
   Modified: {json_info.get("mtime_str", "Unknown")}

File {jsonc_path.name}
   Size: {jsonc_info.get("size_str", "Unknown")}
   Modified: {jsonc_info.get("mtime_str", "Unknown")}

[WARN] The current program prioritizes loading .jsonc files.

Please select the configuration file to use:
• Click 'OK' to use the .json file (delete .jsonc)
• Click 'Cancel' to use the .jsonc file (keep current state)"""

            dialog = FluentMessageBox(
                tr("dialog.config_file_conflict", config_name=config_name), msg, self
            )

            if dialog.exec_():
                # User chose .json; delete .jsonc
                try:
                    # First backup .jsonc
                    self.backup_manager.backup(jsonc_path, tag="conflict-backup")
                    # Delete .jsonc
                    jsonc_path.unlink()
                    InfoBar.success(
                        title="Configuration switched",
                        content=f"Deleted {jsonc_path.name}; will use {json_path.name}",
                        orient=Qt.Orientation.Horizontal,
                        isClosable=True,
                        position=InfoBarPosition.TOP_RIGHT,
                        duration=5000,
                        parent=self,
                    )
                except Exception as e:
                    InfoBar.error(
                        title="Deletion failed",
                        content=f"Failed to delete {jsonc_path.name}: {e}",
                        orient=Qt.Orientation.Horizontal,
                        isClosable=True,
                        position=InfoBarPosition.TOP_RIGHT,
                        duration=5000,
                        parent=self,
                    )
            else:
                # User chooses to keep current settings (use .jsonc)
                InfoBar.info(
                    title="Keep Current Settings",
                    content=f"Will continue using {jsonc_path.name}",
                    orient=Qt.Orientation.Horizontal,
                    isClosable=True,
                    position=InfoBarPosition.TOP_RIGHT,
                    duration=3000,
                    parent=self,
                )

    def _validate_config_on_startup(self):
        """Validate config file on startup"""
        issues = ConfigValidator.validate_opencode_config(self.opencode_config)
        errors = [i for i in issues if i["level"] == "error"]
        if not errors:
            # During startup, only show pop-ups for "errors" to avoid warnings like "provider is empty" or "optional field is empty" interrupting the flow
            return

        # Delay dialog display until window fully initialized
        QTimer.singleShot(500, lambda: self._show_validation_dialog(issues))

    def _show_validation_dialog(self, issues: List[Dict]):
        """Show configuration validation result dialog"""
        errors = [i for i in issues if i["level"] == "error"]
        warnings = [i for i in issues if i["level"] == "warning"]

        # Build message
        msg_lines = [tr("dialog.config_issues_detected") + "\n"]

        if errors:
            msg_lines.append(f"[ERROR] {len(errors)} {tr('dialog.errors_count')}")
            for e in errors[:8]:
                msg_lines.append(f"  • {e['message']}")
            if len(errors) > 8:
                msg_lines.append(tr("dialog.more_errors").format(count=len(errors) - 8))
            msg_lines.append("")

        if warnings:
            msg_lines.append(f"[WARN] {len(warnings)} {tr('dialog.warnings_count')}")
            for w in warnings[:8]:
                msg_lines.append(f"  • {w['message']}")
            if len(warnings) > 8:
                msg_lines.append(
                    tr("dialog.more_warnings").format(count=len(warnings) - 8)
                )

        msg_lines.append("\n" + tr("dialog.auto_fix_prompt"))

        # Create dialog
        dialog = FluentMessageBox(
            tr("dialog.config_format_check"), "\n".join(msg_lines), self
        )

        if dialog.exec_():
            # User clicks OK, execute fix
            self._fix_config()
        else:
            # User cancels, show warning
            InfoBar.warning(
                title=tr("dialog.config_issues_not_fixed"),
                content=tr("dialog.config_issues_warning"),
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=8000,
                parent=self,
            )

    def _fix_config(self):
        """Fix configuration file"""
        # Backup first
        self.backup_manager.backup(ConfigPaths.get_opencode_config(), tag="before-fix")

        # Execute fix
        fixed_config, fixes = ConfigValidator.fix_provider_structure(
            self.opencode_config
        )

        if fixes:
            self.opencode_config = fixed_config
            self.save_opencode_config()

            # Show fix result
            fix_msg = f"Completed {len(fixes)} fixes:\n" + "\n".join(
                f"• {f}" for f in fixes[:10]
            )
            if len(fixes) > 10:
                fix_msg += f"\n... and {len(fixes) - 10} more"

            InfoBar.success(
                title="Configuration Fixed",
                content=fix_msg,
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=10000,
                parent=self,
            )

            # Refresh homepage statistics
            if hasattr(self, "home_page"):
                self.home_page._load_stats()
        else:
            InfoBar.info(
                title="No Fix Required",
                content="Configuration structure is already correct",
                orient=Qt.Orientation.Horizontal,
                isClosable=True,
                position=InfoBarPosition.TOP_RIGHT,
                duration=5000,
                parent=self,
            )


# ==================== Oh My Agent Page ====================
class OhMyAgentPage(BasePage):
    """Oh My OpenCode Agent management page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("ohmyagent.title"), parent)
        self.main_window = main_window

        # Initialize group manager
        config_dir = ConfigPaths.get_config_base_dir()
        self.group_manager = AgentGroupManager(config_dir)

        self._setup_ui()
        self._load_data()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh data when configuration changes"""
        self._load_data()

    def _setup_ui(self):
        # Agent group selector
        self.group_widget = AgentGroupWidget(self.group_manager, self)
        self.group_widget.group_changed.connect(self._on_group_applied)
        self._layout.addWidget(self.group_widget)

        # Add separator
        separator = QFrame()
        separator.setFrameShape(QFrame.HLine)
        separator.setFrameShadow(QFrame.Sunken)
        self._layout.addWidget(separator)

        # Add info card
        info_card = SimpleCardWidget(self)
        info_layout = QHBoxLayout(info_card)
        info_layout.setContentsMargins(15, 10, 15, 10)

        info_icon = BodyLabel("Tip")
        info_icon.setFixedWidth(30)
        info_layout.addWidget(info_icon)

        info_text = CaptionLabel(tr("ohmyagent.group_tip"))
        info_text.setWordWrap(True)
        info_text.setTextColor(QColor(100, 100, 100), QColor(180, 180, 180))
        info_layout.addWidget(info_text, 1)

        self._layout.addWidget(info_card)

        # Toolbar
        toolbar = QHBoxLayout()

        self.add_btn = PrimaryPushButton(FIF.ADD, tr("ohmyagent.add_agent"), self)
        self.add_btn.clicked.connect(self._on_add)
        toolbar.addWidget(self.add_btn)

        self.preset_btn = PushButton(FIF.LIBRARY, tr("common.add_from_preset"), self)
        self.preset_btn.clicked.connect(self._on_add_preset)
        toolbar.addWidget(self.preset_btn)

        self.edit_btn = PushButton(FIF.EDIT, tr("common.edit"), self)
        self.edit_btn.clicked.connect(self._on_edit)
        toolbar.addWidget(self.edit_btn)

        self.delete_btn = PushButton(FIF.DELETE, tr("common.delete"), self)
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        self.bulk_model_label = BodyLabel(tr("ohmyagent.bulk_model"), self)
        toolbar.addWidget(self.bulk_model_label)
        self.bulk_model_combo = ComboBox(self)
        self.bulk_model_combo.setMinimumWidth(220)
        self.bulk_model_combo.currentIndexChanged.connect(self._on_bulk_model_changed)
        toolbar.addWidget(self.bulk_model_combo)

        toolbar.addStretch()
        self._layout.addLayout(toolbar)

        # Agent list
        self.table = TableWidget(self)
        self.table.setColumnCount(3)
        self.table.setHorizontalHeaderLabels(
            [tr("common.name"), tr("ohmyagent.model"), tr("common.description")]
        )
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        self._layout.addWidget(self.table)

    def _load_data(self):
        """Load Agent data"""
        self.table.setRowCount(0)
        config = self.main_window.ohmyopencode_config or {}
        agents = config.get("agents", {})

        # Add type check to prevent crash when agents field is not a dict
        if not isinstance(agents, dict):
            agents = {}

        models = self._get_available_models()
        self._refresh_bulk_model_combo(models)

        for name, data in agents.items():
            # Skip non-dict values
            if not isinstance(data, dict):
                continue

            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(name))

            model_combo = ComboBox(self.table)
            model_combo.addItems(models)
            current_model = data.get("model", "")
            if current_model:
                model_combo.setCurrentText(current_model)
            model_combo.currentIndexChanged.connect(
                partial(self._on_row_model_changed, name, model_combo)
            )
            self.table.setCellWidget(row, 1, model_combo)

            # Add tooltip to description column to show full content
            desc = data.get("description", "")
            if not desc:
                desc = PRESET_AGENTS.get(name, "")
            full_desc = format_ohmy_reference_text(name, desc, is_category=False)
            compact_desc = format_ohmy_compact_text(name, desc, is_category=False)
            desc_item = QTableWidgetItem(compact_desc)
            desc_item.setToolTip(full_desc)
            self.table.setItem(row, 2, desc_item)

    def _get_available_models(self) -> List[str]:
        registry = ModelRegistry(self.main_window.opencode_config)
        return registry.get_all_models()

    def _refresh_bulk_model_combo(self, models: List[str]) -> None:
        current = self.bulk_model_combo.currentText()
        self.bulk_model_combo.blockSignals(True)
        self.bulk_model_combo.clear()
        self.bulk_model_combo.addItem(tr("common.keep_all"))
        self.bulk_model_combo.addItems(models)
        if current:
            self.bulk_model_combo.setCurrentText(current)
        self.bulk_model_combo.blockSignals(False)

    def _on_row_model_changed(self, agent_name: str, combo: ComboBox) -> None:
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        agents = config.setdefault("agents", {})
        if agent_name not in agents:
            return
        agents[agent_name]["model"] = combo.currentText()
        self.main_window.save_ohmyopencode_config()

    def _on_bulk_model_changed(self) -> None:
        model = self.bulk_model_combo.currentText()
        if model == tr("common.keep_all"):
            return
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        agents = config.setdefault("agents", {})
        if not agents:
            return
        for name in agents.keys():
            agents[name]["model"] = model
        self.main_window.save_ohmyopencode_config()
        self._load_data()

    def _on_add(self):
        """Add Agent"""
        dialog = OhMyAgentDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(
                self.tr("common.success"), self.tr("ohmyagent.agent_added")
            )

    def _on_add_preset(self):
        """Add Agent from Preset"""
        dialog = PresetOhMyAgentDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(
                self.tr("common.success"), self.tr("ohmyagent.preset_agent_added")
            )

    def _on_edit(self):
        """Edit Agent"""
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Agent")
            )
            return

        name = self.table.item(row, 0).text()
        dialog = OhMyAgentDialog(self.main_window, agent_name=name, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(
                self.tr("common.success"), self.tr("ohmyagent.agent_updated")
            )

    def _on_delete(self):
        """Delete Agent"""
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Agent")
            )
            return

        name = self.table.item(row, 0).text()
        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            tr("dialog.confirm_delete_agent", name=name),
            self,
        )
        if w.exec_():
            config = self.main_window.ohmyopencode_config or {}
            if "agents" in config and name in config["agents"]:
                del config["agents"][name]
                self.main_window.save_ohmyopencode_config()
                self._load_data()
                self.show_success(
                    tr("common.success"), tr("dialog.agent_deleted", name=name)
                )

    def _on_group_applied(self, group_id: str):
        """Apply Agent Group"""
        try:
            # Get current configuration
            opencode_config = self.main_window.opencode_config or {}
            omo_config = self.main_window.ohmyopencode_config or {}

            # Check if Oh My OpenCode is installed
            has_omo = (
                hasattr(self.main_window, "ohmyopencode_config")
                and self.main_window.ohmyopencode_config is not None
            )

            # Apply group
            opencode_config, omo_config = self.group_manager.apply_group(
                group_id, opencode_config, omo_config
            )

            # Save configuration
            self.main_window.opencode_config = opencode_config
            self.main_window.save_opencode_config()

            # Save OMO configuration only if OMO is installed
            if has_omo:
                self.main_window.ohmyopencode_config = omo_config
                self.main_window.save_ohmyopencode_config()

            # Refresh display
            self._load_data()

            # Show success notification
            group = self.group_manager.get_group(group_id)
            if not group:
                # Try to retrieve from presets
                for preset in self.group_manager.get_presets():
                    if preset["id"] == group_id:
                        group = preset
                        break

            if group:
                self.show_success(
                    tr("common.success"),
                    tr("agent_group.dialog.apply_info_content").format(
                        name=group["name"]
                    ),
                )
        except Exception as e:
            self.show_error(tr("common.error"), f"Failed to apply group: {str(e)}")


class OhMyAgentDialog(BaseDialog):
    """Oh My Agent Edit Dialog"""

    def __init__(self, main_window, agent_name: str = None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.agent_name = agent_name
        self.is_edit = agent_name is not None

        self.setWindowTitle(
            tr("ohmyagent.dialog.edit_title")
            if self.is_edit
            else tr("ohmyagent.dialog.add_title")
        )
        self.setMinimumWidth(450)
        self._setup_ui()

        if self.is_edit:
            self._load_agent_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Agent Name
        name_layout = QHBoxLayout()
        name_layout.addWidget(BodyLabel(tr("ohmyagent.dialog.agent_key_label"), self))
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(tr("ohmyagent.dialog.agent_key_placeholder"))
        self.name_edit.setToolTip(get_tooltip("ohmyopencode_agent_name"))
        if self.is_edit:
            self.name_edit.setEnabled(False)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        # Bind model
        model_layout = QHBoxLayout()
        model_layout.addWidget(BodyLabel(tr("ohmyagent.dialog.model_label"), self))
        self.model_combo = ComboBox(self)
        self.model_combo.setToolTip(get_tooltip("ohmyopencode_agent_model"))
        self._load_models()
        model_layout.addWidget(self.model_combo)
        layout.addLayout(model_layout)

        # Description
        desc_label = BodyLabel(tr("common.description") + ":", self)
        desc_label.setToolTip(get_tooltip("ohmyopencode_agent_description"))
        layout.addWidget(desc_label)
        self.desc_edit = TextEdit(self)
        self.desc_edit.setPlaceholderText(tr("dialog.placeholder_agent_desc_detail"))
        self.desc_edit.setMaximumHeight(100)
        layout.addWidget(self.desc_edit)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _load_models(self):
        """Load available model list"""
        self.model_combo.clear()
        registry = ModelRegistry(self.main_window.opencode_config)
        models = registry.get_all_models()
        self.model_combo.addItems(models)

    def _load_agent_data(self):
        config = self.main_window.ohmyopencode_config or {}
        agent = config.get("agents", {}).get(self.agent_name, {})

        self.name_edit.setText(self.agent_name)

        model = agent.get("model", "")
        if model:
            self.model_combo.setCurrentText(model)

        self.desc_edit.setPlainText(agent.get("description", ""))

    def _on_save(self):
        name = self.name_edit.text().strip()
        if not name:
            InfoBar.error(
                tr("common.error"), tr("ohmyagent.dialog.key_required"), parent=self
            )
            return

        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        if "agents" not in config:
            config["agents"] = {}

        if not self.is_edit and name in config["agents"]:
            InfoBar.error(
                tr("common.error"),
                tr("ohmyagent.dialog.key_exists", name=name),
                parent=self,
            )
            return

        config["agents"][name] = {
            "model": self.model_combo.currentText(),
            "description": self.desc_edit.toPlainText().strip(),
        }

        self.main_window.save_ohmyopencode_config()
        self.accept()


class PresetOhMyAgentDialog(BaseDialog):
    """Preset Oh My Agent Selection Dialog"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window

        self.setWindowTitle(tr("ohmyagent.preset_dialog.title"))
        self.setMinimumWidth(500)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        layout.addWidget(SubtitleLabel(tr("ohmyagent.preset_dialog.subtitle"), self))

        # Preset List
        self.list_widget = ListWidget(self)
        for name, desc in PRESET_AGENTS.items():
            full_desc = format_ohmy_reference_text(name, desc, is_category=False)
            compact_desc = format_ohmy_compact_text(name, desc, is_category=False)
            item = QListWidgetItem(f"{name} - {compact_desc}")
            item.setToolTip(full_desc)
            self.list_widget.addItem(item)
        layout.addWidget(self.list_widget)

        # Bind model
        model_layout = QHBoxLayout()
        model_layout.addWidget(BodyLabel(tr("ohmyagent.dialog.model_label"), self))
        self.model_combo = ComboBox(self)
        self._load_models()
        model_layout.addWidget(self.model_combo)
        layout.addLayout(model_layout)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.add_btn = PrimaryPushButton(tr("common.add"), self)
        self.add_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.add_btn)

        layout.addLayout(btn_layout)

    def _load_models(self):
        self.model_combo.clear()
        registry = ModelRegistry(self.main_window.opencode_config)
        models = registry.get_all_models()
        self.model_combo.addItems(models)

    def _on_add(self):
        current = self.list_widget.currentItem()
        if not current:
            InfoBar.warning(
                tr("common.warning"),
                tr("ohmyagent.preset_dialog.select_preset"),
                parent=self,
            )
            return

        # Parse selected preset
        text = current.text()
        name = text.split(" - ")[0]
        desc = PRESET_AGENTS.get(name, "")

        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        if "agents" not in config:
            config["agents"] = {}

        if name in config["agents"]:
            InfoBar.warning(
                tr("common.warning"),
                tr("ohmyagent.preset_dialog.agent_exists", name=name),
                parent=self,
            )
            return

        config["agents"][name] = {
            "model": self.model_combo.currentText(),
            "description": desc,
        }

        self.main_window.save_ohmyopencode_config()
        self.accept()


# ==================== Category Page ====================
class CategoryPage(BasePage):
    """Category Management Page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("category.title"), parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_data()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh data when configuration changes"""
        self._load_data()

    def _setup_ui(self):
        # Toolbar
        toolbar = QHBoxLayout()

        self.add_btn = PrimaryPushButton(FIF.ADD, tr("category.add_category"), self)
        self.add_btn.clicked.connect(self._on_add)
        toolbar.addWidget(self.add_btn)

        self.preset_btn = PushButton(FIF.LIBRARY, tr("common.add_from_preset"), self)
        self.preset_btn.clicked.connect(self._on_add_preset)
        toolbar.addWidget(self.preset_btn)

        self.edit_btn = PushButton(FIF.EDIT, tr("common.edit"), self)
        self.edit_btn.clicked.connect(self._on_edit)
        toolbar.addWidget(self.edit_btn)

        self.delete_btn = PushButton(FIF.DELETE, tr("common.delete"), self)
        self.delete_btn.clicked.connect(self._on_delete)
        toolbar.addWidget(self.delete_btn)

        self.bulk_model_label = BodyLabel(tr("ohmyagent.bulk_model"), self)
        toolbar.addWidget(self.bulk_model_label)
        self.bulk_model_combo = ComboBox(self)
        self.bulk_model_combo.setMinimumWidth(220)
        self.bulk_model_combo.currentIndexChanged.connect(self._on_bulk_model_changed)
        toolbar.addWidget(self.bulk_model_combo)

        toolbar.addStretch()
        self._layout.addLayout(toolbar)

        # Category list
        self.table = TableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("common.name"),
                tr("category.bind_model").rstrip(":"),
                "Temperature",
                tr("common.description"),
            ]
        )
        # Adjust column widths: Name (20 chars), Temperature (12 chars), remaining space shared equally
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 160)  # Name: 20 chars ≈ 160px
        header.setSectionResizeMode(1, QHeaderView.Stretch)  # Model binding: share remaining space equally
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 100)  # Temperature: 12 chars ≈ 100px
        header.setSectionResizeMode(3, QHeaderView.Stretch)  # Description: share remaining space equally
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.doubleClicked.connect(self._on_edit)
        self._layout.addWidget(self.table)

    def _load_data(self):
        """Load Category data"""
        self.table.setRowCount(0)
        config = self.main_window.ohmyopencode_config or {}
        categories = config.get("categories", {})

        # Add type check to prevent crash when 'categories' field is not a dict
        if not isinstance(categories, dict):
            categories = {}

        models = self._get_available_models()
        self._refresh_bulk_model_combo(models)

        for name, data in categories.items():
            # Skip non-dict values
            if not isinstance(data, dict):
                continue

            row = self.table.rowCount()
            self.table.insertRow(row)
            self.table.setItem(row, 0, QTableWidgetItem(name))

            model_combo = ComboBox(self.table)
            model_combo.addItems(models)
            current_model = data.get("model", "")
            if current_model:
                model_combo.setCurrentText(current_model)
            model_combo.currentIndexChanged.connect(
                partial(self._on_row_model_changed, name, model_combo)
            )
            self.table.setCellWidget(row, 1, model_combo)

            self.table.setItem(
                row, 2, QTableWidgetItem(str(data.get("temperature", 0.7)))
            )
            # Add tooltip to description column to show full content
            desc = data.get("description", "")
            if not desc:
                desc = PRESET_CATEGORIES.get(name, {}).get("description", "")
            full_desc = format_ohmy_reference_text(name, desc, is_category=True)
            compact_desc = format_ohmy_compact_text(name, desc, is_category=True)
            desc_item = QTableWidgetItem(compact_desc)
            desc_item.setToolTip(full_desc)
            self.table.setItem(row, 3, desc_item)

    def _get_available_models(self) -> List[str]:
        registry = ModelRegistry(self.main_window.opencode_config)
        return registry.get_all_models()

    def _refresh_bulk_model_combo(self, models: List[str]) -> None:
        current = self.bulk_model_combo.currentText()
        self.bulk_model_combo.blockSignals(True)
        self.bulk_model_combo.clear()
        self.bulk_model_combo.addItem(tr("common.keep_all"))
        self.bulk_model_combo.addItems(models)
        if current:
            self.bulk_model_combo.setCurrentText(current)
        self.bulk_model_combo.blockSignals(False)

    def _on_row_model_changed(self, category_name: str, combo: ComboBox) -> None:
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        categories = config.setdefault("categories", {})
        if category_name not in categories:
            return
        categories[category_name]["model"] = combo.currentText()
        self.main_window.save_ohmyopencode_config()

    def _on_bulk_model_changed(self) -> None:
        model = self.bulk_model_combo.currentText()
        if model == tr("common.keep_all"):
            return
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        categories = config.setdefault("categories", {})
        if not categories:
            return
        for name in categories.keys():
            categories[name]["model"] = model
        self.main_window.save_ohmyopencode_config()
        self._load_data()

    def _on_add(self):
        dialog = CategoryDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(
                self.tr("common.success"), self.tr("category.category_added")
            )

    def _on_add_preset(self):
        dialog = PresetCategoryDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(
                self.tr("common.success"), self.tr("category.preset_category_added")
            )

    def _on_edit(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Category")
            )
            return

        name = self.table.item(row, 0).text()
        dialog = CategoryDialog(self.main_window, category_name=name, parent=self)
        if dialog.exec_():
            self._load_data()
            self.show_success(
                self.tr("common.success"), self.tr("category.category_updated")
            )

    def _on_delete(self):
        row = self.table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Category")
            )
            return

        name = self.table.item(row, 0).text()
        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            tr("dialog.confirm_delete_category", name=name),
            self,
        )
        if w.exec_():
            config = self.main_window.ohmyopencode_config or {}
            if "categories" in config and name in config["categories"]:
                del config["categories"][name]
                self.main_window.save_ohmyopencode_config()
                self._load_data()
                self.show_success(
                    tr("common.success"), tr("dialog.category_deleted", name=name)
                )


class CategoryDialog(BaseDialog):
    """Category Edit Dialog"""

    def __init__(self, main_window, category_name: str = None, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.category_name = category_name
        self.is_edit = category_name is not None

        self.setWindowTitle(
            "Edit Category" if self.is_edit else tr("category.add_category")
        )
        self.setMinimumWidth(450)
        self._setup_ui()

        if self.is_edit:
            self._load_category_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Category name
        name_layout = QHBoxLayout()
        name_layout.addWidget(BodyLabel(tr("category.category_name") + ":", self))
        self.name_edit = LineEdit(self)
        self.name_edit.setPlaceholderText(tr("dialog.placeholder_category_tags"))
        self.name_edit.setToolTip(get_tooltip("category_name"))
        if self.is_edit:
            self.name_edit.setEnabled(False)
        name_layout.addWidget(self.name_edit)
        layout.addLayout(name_layout)

        # Bind model
        model_layout = QHBoxLayout()
        model_layout.addWidget(BodyLabel(tr("category.bind_model"), self))
        self.model_combo = ComboBox(self)
        self.model_combo.setToolTip(get_tooltip("category_model"))
        self._load_models()
        model_layout.addWidget(self.model_combo)
        layout.addLayout(model_layout)

        # Temperature slider
        temp_layout = QHBoxLayout()
        temp_layout.addWidget(BodyLabel("Temperature:", self))
        self.temp_slider = Slider(Qt.Horizontal, self)
        self.temp_slider.setRange(0, 200)  # 0.0 - 2.0
        self.temp_slider.setValue(70)  # Default: 0.7
        self.temp_slider.setToolTip(get_tooltip("category_temperature"))
        self.temp_slider.valueChanged.connect(self._on_temp_changed)
        temp_layout.addWidget(self.temp_slider)
        self.temp_label = BodyLabel("0.7", self)
        self.temp_label.setMinimumWidth(40)
        temp_layout.addWidget(self.temp_label)
        layout.addLayout(temp_layout)

        # Description
        desc_label = BodyLabel(tr("skill.description") + ":", self)
        desc_label.setToolTip(get_tooltip("category_description"))
        layout.addWidget(desc_label)
        self.desc_edit = TextEdit(self)
        self.desc_edit.setPlaceholderText(tr("dialog.placeholder_category_desc"))
        self.desc_edit.setMaximumHeight(80)
        layout.addWidget(self.desc_edit)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.save_btn = PrimaryPushButton(tr("common.save"), self)
        self.save_btn.clicked.connect(self._on_save)
        btn_layout.addWidget(self.save_btn)

        layout.addLayout(btn_layout)

    def _on_temp_changed(self, value):
        self.temp_label.setText(f"{value / 100:.1f}")

    def _load_models(self):
        self.model_combo.clear()
        registry = ModelRegistry(self.main_window.opencode_config)
        models = registry.get_all_models()
        self.model_combo.addItems(models)

    def _load_category_data(self):
        config = self.main_window.ohmyopencode_config or {}
        category = config.get("categories", {}).get(self.category_name, {})

        self.name_edit.setText(self.category_name)

        model = category.get("model", "")
        if model:
            self.model_combo.setCurrentText(model)

        temp = category.get("temperature", 0.7)
        self.temp_slider.setValue(int(temp * 100))
        self.temp_label.setText(f"{temp:.1f}")

        self.desc_edit.setPlainText(category.get("description", ""))

    def _on_save(self):
        name = self.name_edit.text().strip()
        if not name:
            InfoBar.error(
                tr("common.error"), tr("dialog.enter_category_name"), parent=self
            )
            return

        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        if "categories" not in config:
            config["categories"] = {}

        if not self.is_edit and name in config["categories"]:
            InfoBar.error("Error", f'Category "{name}" already exists', parent=self)
            return

        config["categories"][name] = {
            "model": self.model_combo.currentText(),
            "temperature": round(self.temp_slider.value() / 100, 1),
            "description": self.desc_edit.toPlainText().strip(),
        }

        self.main_window.save_ohmyopencode_config()
        self.accept()


class PresetCategoryDialog(BaseDialog):
    """Preset Category selection dialog"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window

        self.setWindowTitle(tr("category.preset_dialog_title"))
        self.setMinimumWidth(500)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        layout.addWidget(SubtitleLabel(tr("category.select_preset_category"), self))

        # Preset List
        self.list_widget = ListWidget(self)
        for name, data in PRESET_CATEGORIES.items():
            temp = data.get("temperature", 0.7)
            desc = data.get("description", "")
            full_desc = format_ohmy_reference_text(name, desc, is_category=True)
            compact_desc = format_ohmy_compact_text(name, desc, is_category=True)
            item = QListWidgetItem(f"{name} (temp={temp}) - {compact_desc}")
            item.setToolTip(full_desc)
            self.list_widget.addItem(item)
        layout.addWidget(self.list_widget)

        # Bind model
        model_layout = QHBoxLayout()
        model_layout.addWidget(BodyLabel(tr("category.bind_model"), self))
        self.model_combo = ComboBox(self)
        self._load_models()
        model_layout.addWidget(self.model_combo)
        layout.addLayout(model_layout)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton(tr("common.cancel"), self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.add_btn = PrimaryPushButton(tr("model.add"), self)
        self.add_btn.clicked.connect(self._on_add)
        btn_layout.addWidget(self.add_btn)

        layout.addLayout(btn_layout)

    def _load_models(self):
        self.model_combo.clear()
        registry = ModelRegistry(self.main_window.opencode_config)
        models = registry.get_all_models()
        self.model_combo.addItems(models)

    def _on_add(self):
        current = self.list_widget.currentItem()
        if not current:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.select_preset_category"), parent=self
            )
            return

        text = current.text()
        name = text.split(" (temp=")[0]
        preset = PRESET_CATEGORIES.get(name, {})

        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config

        if "categories" not in config:
            config["categories"] = {}

        if name in config["categories"]:
            InfoBar.warning(
                tr("common.info"),
                tr("category.category_exists", name=name),
                parent=self,
            )
            return

        config["categories"][name] = {
            "model": self.model_combo.currentText(),
            "temperature": preset.get("temperature", 0.7),
            "description": preset.get("description", ""),
        }

        self.main_window.save_ohmyopencode_config()
        self.accept()


# ==================== Skill Discoverer ====================
@dataclass
class DiscoveredSkill:
    """Discovered Skill information"""

    name: str
    description: str
    path: Path
    source: (
        str  # 'opencode-global', 'opencode-project', 'claude-global', 'claude-project'
    )
    license_info: Optional[str] = None
    compatibility: Optional[str] = None
    metadata: Optional[Dict[str, str]] = None
    content: str = ""


class SkillDiscovery:
    """Skill Discoverer — Scan all paths to discover existing Skills"""

    # Skill search path configuration
    SKILL_PATHS = {
        "agents-global": Path.home() / ".agents" / "skills",
        "claude-global": Path.home() / ".claude" / "skills",
    }

    @classmethod
    def get_skill_paths(cls) -> Dict[str, Path]:
        """Skill search roots, honoring the configured base directory."""
        return {
            "opencode-global": ConfigPaths.get_config_base_dir() / "skills",
            **cls.SKILL_PATHS,
        }

    @staticmethod
    def get_project_paths() -> Dict[str, Path]:
        """Get project-level Skill paths"""
        cwd = Path.cwd()
        return {
            "opencode-project": cwd / ".opencode" / "skills",
            "agents-project": cwd / ".agents" / "skills",
            "claude-project": cwd / ".claude" / "skills",
        }

    @staticmethod
    def validate_skill_name(name: str) -> Tuple[bool, str]:
        """Validate whether the Skill name conforms to the specification.

        Rules:
        - 1-64 characters
        - lowercase alphanumeric + single hyphen separator
        - must not start or end with -
        - must not contain consecutive --

        Returns:
            (is_valid, error_message)
        """
        if not name:
            return False, "Name cannot be empty"
        if len(name) > 64:
            return False, "Name cannot exceed 64 characters"
        if not re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", name):
            return False, "Invalid name format: only lowercase letters, digits, and single hyphens as separators are allowed"
        return True, ""

    @staticmethod
    def validate_description(desc: str) -> Tuple[bool, str]:
        """Validate whether the description conforms to the specification.

        Rules: 1-1024 characters
        """
        if not desc:
            return False, "Description cannot be empty"
        if len(desc) > 1024:
            return False, "Description cannot exceed 1024 characters"
        return True, ""

    @staticmethod
    def parse_skill_file(skill_path: Path) -> Optional[DiscoveredSkill]:
        """Parse the SKILL.md file.

        Args:
            skill_path: Path to the SKILL.md file

        Returns:
            DiscoveredSkill object if parsing succeeds; None otherwise
        """
        if not skill_path.exists():
            return None

        try:
            content = skill_path.read_text(encoding="utf-8")
        except Exception:
            return None

        # Parse frontmatter
        frontmatter = {}
        body = content

        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                try:
                    # Simple YAML parser (no pyyaml dependency)
                    yaml_content = parts[1].strip()
                    for line in yaml_content.split("\n"):
                        line = line.strip()
                        if ":" in line and not line.startswith("#"):
                            key, value = line.split(":", 1)
                            key = key.strip()
                            value = value.strip().strip('"').strip("'")
                            # Handle metadata sub-object
                            if key == "metadata":
                                frontmatter["metadata"] = {}
                            elif key.startswith("  ") and "metadata" in frontmatter:
                                # Metadata sub-items
                                sub_key = key.strip()
                                frontmatter["metadata"][sub_key] = value
                            else:
                                frontmatter[key] = value
                    body = parts[2].strip()
                except Exception:
                    pass

        name = frontmatter.get("name", "")
        description = frontmatter.get("description", "")

        if not name or not description:
            return None

        # Determine source
        skill_dir = skill_path.parent
        source = "unknown"
        for src, base_path in SkillDiscovery.get_skill_paths().items():
            try:
                if skill_dir.is_relative_to(base_path):
                    source = src
                    break
            except (ValueError, TypeError):
                pass

        if source == "unknown":
            for src, base_path in SkillDiscovery.get_project_paths().items():
                try:
                    if skill_dir.is_relative_to(base_path):
                        source = src
                        break
                except (ValueError, TypeError):
                    pass

        return DiscoveredSkill(
            name=name,
            description=description,
            path=skill_path,
            source=source,
            license_info=frontmatter.get("license"),
            compatibility=frontmatter.get("compatibility"),
            metadata=frontmatter.get("metadata")
            if isinstance(frontmatter.get("metadata"), dict)
            else None,
            content=body,
        )

    @classmethod
    def discover_all(cls) -> List[DiscoveredSkill]:
        """Discover all Skills.

        Returns:
            List of discovered Skills
        """
        skills = []
        seen_names = set()

        # Merge all search paths
        all_paths = {**cls.get_skill_paths(), **cls.get_project_paths()}

        for source, base_path in all_paths.items():
            if not base_path.exists():
                continue

            # Iterate over subdirectories under the skills directory
            for skill_file in iter_skill_files(base_path):
                try:
                    skill = cls.parse_skill_file(skill_file)
                    if skill and skill.name not in seen_names:
                        skills.append(skill)
                        seen_names.add(skill.name)
                except Exception as e:
                    print(f"Failed to parse skill {skill_file.parent.name}: {e}")

        return skills

    @classmethod
    def get_skill_by_name(cls, name: str) -> Optional[DiscoveredSkill]:
        """Get Skill by name"""
        for skill in cls.discover_all():
            if skill.name == name:
                return skill
        return None


# ==================== Skill Marketplace ====================
class SkillMarket:
    """Skill Marketplace — Built-in list of commonly used Skills"""

    # Built-in Skills list (Anthropic official Skills only — verified functional)
    FEATURED_SKILLS = [
        # UI/UX and design categories
        {
            "name": "ui-ux-pro-max",
            "repo": "nextlevelbuilder/ui-ux-pro-max-skill",
            "description": "ui_ux_pro_max_desc",
            "category": "ui_ux",
            "tags": ["ui", "ux", "design", "frontend"],
            "subdir": ".claude/skills/ui-ux-pro-max",  # SKILL.md is in this subdirectory
        },
        {
            "name": "canvas-design",
            "repo": "anthropics/skills",
            "description": "canvas_design_desc",
            "category": "ui_ux",
            "tags": ["design", "canvas", "art"],
            "subdir": "skills/canvas-design",
        },
        {
            "name": "theme-factory",
            "repo": "anthropics/skills",
            "description": "theme_factory_desc",
            "category": "ui_ux",
            "tags": ["theme", "styling", "design"],
            "subdir": "skills/theme-factory",
        },
        {
            "name": "web-artifacts-builder",
            "repo": "anthropics/skills",
            "description": "web_artifacts_builder_desc",
            "category": "ui_ux",
            "tags": ["web", "react", "frontend"],
            "subdir": "skills/web-artifacts-builder",
        },
        # Development Tools
        {
            "name": "mcp-builder",
            "repo": "anthropics/skills",
            "description": "mcp_builder_desc",
            "category": "dev_tools",
            "tags": ["mcp", "server", "protocol"],
            "subdir": "skills/mcp-builder",
        },
        {
            "name": "webapp-testing",
            "repo": "anthropics/skills",
            "description": "webapp_testing_desc",
            "category": "testing",
            "tags": ["testing", "webapp", "automation"],
            "subdir": "skills/webapp-testing",
        },
        {
            "name": "skill-creator",
            "repo": "anthropics/skills",
            "description": "skill_creator_desc",
            "category": "dev_tools",
            "tags": ["skill", "creator", "development"],
            "subdir": "skills/skill-creator",
        },
        # Creative & Media
        {
            "name": "algorithmic-art",
            "repo": "anthropics/skills",
            "description": "algorithmic_art_desc",
            "category": "creative",
            "tags": ["art", "generative", "creative"],
            "subdir": "skills/algorithmic-art",
        },
        {
            "name": "slack-gif-creator",
            "repo": "anthropics/skills",
            "description": "slack_gif_creator_desc",
            "category": "creative",
            "tags": ["slack", "gif", "creative"],
            "subdir": "skills/slack-gif-creator",
        },
        # Documentation & Communication
        {
            "name": "doc-coauthoring",
            "repo": "anthropics/skills",
            "description": "doc_coauthoring_desc",
            "category": "documentation",
            "tags": ["documentation", "collaboration", "writing"],
            "subdir": "skills/doc-coauthoring",
        },
        {
            "name": "brand-guidelines",
            "repo": "anthropics/skills",
            "description": "brand_guidelines_desc",
            "category": "documentation",
            "tags": ["brand", "guidelines", "design"],
            "subdir": "skills/brand-guidelines",
        },
        {
            "name": "internal-comms",
            "repo": "anthropics/skills",
            "description": "internal_comms_desc",
            "category": "documentation",
            "tags": ["communication", "internal", "team"],
            "subdir": "skills/internal-comms",
        },
    ]

    @classmethod
    def get_all_skills(cls) -> List[Dict[str, Any]]:
        """Get all market Skills (translated)"""
        return [cls._translate_skill(s) for s in cls.FEATURED_SKILLS]

    @classmethod
    def _translate_skill(cls, skill: Dict[str, Any]) -> Dict[str, Any]:
        """Translate Skill data"""
        translated = skill.copy()
        translated["description"] = tr(f"skill.market_skills.{skill['description']}")
        translated["category"] = tr(f"skill.categories.{skill['category']}")
        return translated

    @classmethod
    def search_skills(cls, query: str) -> List[Dict[str, Any]]:
        """Search Skills"""
        query = query.lower()
        results = []
        for skill in cls.FEATURED_SKILLS:
            translated = cls._translate_skill(skill)
            if (
                query in skill["name"].lower()
                or query in translated["description"].lower()
                or any(query in tag for tag in skill["tags"])
            ):
                results.append(translated)
        return results

    @classmethod
    def get_by_category(cls, category: str) -> List[Dict[str, Any]]:
        """Get Skills by category"""
        all_skills = cls.get_all_skills()
        return [s for s in all_skills if s["category"] == category]

    @classmethod
    def get_categories(cls) -> List[str]:
        """Get all categories (translated)"""
        category_keys = set(s["category"] for s in cls.FEATURED_SKILLS)
        translated_categories = [tr(f"skill.categories.{key}") for key in category_keys]
        return sorted(translated_categories)


# ==================== Skill Market Dialog ====================
class SkillMarketDialog(MessageBoxBase):
    """Skill Market Dialog"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(tr("skill.market_dialog.title"), self)
        self.selected_skill = None

        # Search Box
        search_layout = QHBoxLayout()
        self.search_edit = LineEdit(self.widget)
        self.search_edit.setPlaceholderText(
            tr("skill.market_dialog.search_placeholder")
        )
        self.search_edit.textChanged.connect(self._on_search)
        search_layout.addWidget(self.search_edit)

        search_btn = PushButton(FIF.SEARCH, tr("common.search"), self.widget)
        search_btn.clicked.connect(self._on_search)
        search_layout.addWidget(search_btn)

        # Category Filter
        self.category_combo = ComboBox(self.widget)
        self.category_combo.addItem(tr("skill.market_dialog.category_all"))
        self.category_combo.addItems(SkillMarket.get_categories())
        self.category_combo.currentTextChanged.connect(self._on_category_changed)
        search_layout.addWidget(self.category_combo)

        # Skills Table
        self.table = TableWidget(self.widget)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("common.name"),
                tr("common.description"),
                tr("skill.market_dialog.category_label"),
                tr("skill.market_dialog.repo_label"),
            ]
        )
        # Set column widths: name adaptive, description stretch, category and repo fixed width
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.setColumnWidth(2, 100)  # Category column fixed at 100px
        self.table.setColumnWidth(3, 200)  # Repository column fixed at 200px
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setMinimumHeight(400)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)

        # Populate data
        self._load_skills(SkillMarket.get_all_skills())

        # Add "Browse more Skills" link
        browse_more_layout = QHBoxLayout()
        browse_more_layout.addStretch()

        # SkillsMP link
        skillsmp_label = HyperlinkLabel(self.widget)
        skillsmp_label.setUrl("https://skillsmp.com/")
        skillsmp_label.setText("Web SkillsMP.com")
        skillsmp_label.setToolTip("Visit SkillsMP.com to browse more community Skills")
        browse_more_layout.addWidget(skillsmp_label)

        browse_more_layout.addSpacing(20)

        # ComposioHQ link
        composio_label = HyperlinkLabel(self.widget)
        composio_label.setUrl("https://github.com/ComposioHQ/awesome-claude-skills")
        composio_label.setText("Web ComposioHQ Skills")
        composio_label.setToolTip("Visit ComposioHQ to browse more community Skills")
        browse_more_layout.addWidget(composio_label)

        browse_more_layout.addStretch()

        # Layout
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addLayout(search_layout)
        self.viewLayout.addWidget(self.table)
        self.viewLayout.addLayout(browse_more_layout)

        self.yesButton.setText(tr("skill.market_dialog.install_button"))
        self.yesButton.setEnabled(False)
        self.cancelButton.setText(tr("common.cancel"))

        self.widget.setMinimumWidth(800)
        self.widget.setMinimumHeight(600)

    def _load_skills(self, skills: List[Dict[str, Any]]):
        """Load Skills into table"""
        self.table.setRowCount(0)
        for skill in skills:
            row = self.table.rowCount()
            self.table.insertRow(row)

            self.table.setItem(row, 0, QTableWidgetItem(skill["name"]))
            self.table.setItem(row, 1, QTableWidgetItem(skill["description"]))
            self.table.setItem(row, 2, QTableWidgetItem(skill["category"]))
            self.table.setItem(row, 3, QTableWidgetItem(skill["repo"]))

    def _on_search(self):
        """Search Skills"""
        query = self.search_edit.text().strip()
        if query:
            skills = SkillMarket.search_skills(query)
        else:
            skills = SkillMarket.get_all_skills()
        self._load_skills(skills)

    def _on_category_changed(self, category: str):
        """Category filter"""
        if category == tr("skill.market_dialog.category_all"):
            skills = SkillMarket.get_all_skills()
        else:
            skills = SkillMarket.get_by_category(category)
        self._load_skills(skills)

    def _on_selection_changed(self):
        """Selection changed"""
        selected = self.table.selectedItems()
        if selected:
            row = selected[0].row()
            # Get skill name from selected row (column 0)
            skill_name = self.table.item(row, 0).text()
            # Find corresponding skill in market list (match by name, not repo)
            for skill in SkillMarket.get_all_skills():
                if skill["name"] == skill_name:
                    self.selected_skill = skill
                    break
            self.yesButton.setEnabled(True)
        else:
            self.selected_skill = None
            self.yesButton.setEnabled(False)

    def get_selected_skill(self) -> Optional[Dict[str, Any]]:
        """Get selected Skill"""
        return self.selected_skill


# ==================== Security Scanner ====================
class SkillSecurityScanner:
    """Skill Security Scanner - Detects Suspicious Code Patterns"""

    # Dangerous mode list
    DANGEROUS_PATTERNS = [
        {
            "pattern": r"os\.system\(",
            "level": "high",
            "description_key": "skill.security_dialog.risk_os_system",
        },
        {
            "pattern": r"subprocess\.(call|run|Popen)",
            "level": "high",
            "description_key": "skill.security_dialog.risk_subprocess",
        },
        {
            "pattern": r"eval\(",
            "level": "critical",
            "description_key": "skill.security_dialog.risk_eval",
        },
        {
            "pattern": r"exec\(",
            "level": "critical",
            "description_key": "skill.security_dialog.risk_exec",
        },
        {
            "pattern": r"__import__\(",
            "level": "medium",
            "description_key": "skill.security_dialog.risk_import",
        },
        {
            "pattern": r"os\.remove\(",
            "level": "high",
            "description_key": "skill.security_dialog.risk_remove",
        },
        {
            "pattern": r"shutil\.rmtree\(",
            "level": "high",
            "description_key": "skill.security_dialog.risk_rmtree",
        },
        {
            "pattern": r"requests\.(get|post|put|delete)",
            "level": "low",
            "description_key": "skill.security_dialog.risk_requests",
        },
        {
            "pattern": r"socket\.",
            "level": "medium",
            "description_key": "skill.security_dialog.risk_socket",
        },
    ]

    @classmethod
    def scan_skill(cls, skill_path: Path) -> Dict[str, Any]:
        """Scan Skill for security risks"""
        import re

        issues = []
        score = 100

        try:
            content = skill_path.read_text(encoding="utf-8")
            lines = content.split("\n")

            for pattern_info in cls.DANGEROUS_PATTERNS:
                pattern = pattern_info["pattern"]
                level = pattern_info["level"]
                description_key = pattern_info["description_key"]

                for line_num, line in enumerate(lines, 1):
                    if re.search(pattern, line):
                        issues.append(
                            {
                                "line": line_num,
                                "code": line.strip(),
                                "level": level,
                                "description_key": description_key,
                            }
                        )

                        # Deduct points
                        if level == "critical":
                            score -= 30
                        elif level == "high":
                            score -= 20
                        elif level == "medium":
                            score -= 10
                        elif level == "low":
                            score -= 5

            score = max(0, score)

            return {
                "score": score,
                "issues": issues,
                "level": cls._get_risk_level(score),
            }

        except Exception as e:
            return {
                "score": 0,
                "issues": [
                    {
                        "line": 0,
                        "code": "",
                        "level": "critical",
                        "description": f"Scan failed: {str(e)}",
                    }
                ],
                "level": "unknown",
            }

    @staticmethod
    def _get_risk_level(score: int) -> str:
        """Get risk level based on score"""
        if score >= 90:
            return "safe"
        elif score >= 70:
            return "low"
        elif score >= 50:
            return "medium"
        elif score >= 30:
            return "high"
        else:
            return "critical"


# ==================== Security Scan Dialog ====================
class SecurityScanDialog(MessageBoxBase):
    """Security Scan Results Dialog"""

    def __init__(self, scan_result: Dict[str, Any], skill_name: str, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(
            f"{tr('skill.security_dialog.title')} - {skill_name}", self
        )

        score = scan_result["score"]
        level = scan_result["level"]
        issues = scan_result["issues"]

        # Score and level
        score_layout = QHBoxLayout()
        score_label = TitleLabel(
            f"{tr('skill.security_dialog.score_label')} {score}/100", self.widget
        )
        score_layout.addWidget(score_label)

        level_colors = {
            "safe": "#4CAF50",
            "low": "#8BC34A",
            "medium": "#FF9800",
            "high": "#FF5722",
            "critical": "#F44336",
            "unknown": "#9E9E9E",
        }
        level_names = {
            "safe": tr("skill.security_dialog.level_safe"),
            "low": tr("skill.security_dialog.level_low"),
            "medium": tr("skill.security_dialog.level_medium"),
            "high": tr("skill.security_dialog.level_high"),
            "critical": tr("skill.security_dialog.level_critical"),
            "unknown": tr("skill.security_dialog.level_unknown"),
        }

        level_label = StrongBodyLabel(
            level_names.get(level, tr("skill.security_dialog.level_unknown")),
            self.widget,
        )
        level_label.setStyleSheet(f"color: {level_colors.get(level, '#9E9E9E')};")
        score_layout.addWidget(level_label)
        score_layout.addStretch()

        # Issue list
        if issues:
            issues_label = BodyLabel(
                f"{tr('skill.security_dialog.issues_found')} {len(issues)} {tr('skill.security_dialog.issues_count')}",
                self.widget,
            )
        else:
            issues_label = BodyLabel(tr("skill.security_dialog.no_issues"), self.widget)

        # Issue table
        self.table = TableWidget(self.widget)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(
            [
                tr("skill.security_dialog.table_line"),
                tr("skill.security_dialog.table_risk"),
                tr("skill.security_dialog.table_description"),
                tr("skill.security_dialog.table_code"),
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(300)

        for issue in issues:
            row = self.table.rowCount()
            self.table.insertRow(row)

            self.table.setItem(row, 0, QTableWidgetItem(str(issue["line"])))
            self.table.setItem(row, 1, QTableWidgetItem(issue["level"]))
            # Use translation key to get description
            description = tr(issue.get("description_key", ""))
            self.table.setItem(row, 2, QTableWidgetItem(description))
            self.table.setItem(row, 3, QTableWidgetItem(issue["code"]))

        # Layout
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addLayout(score_layout)
        self.viewLayout.addWidget(issues_label)
        self.viewLayout.addWidget(self.table)

        self.yesButton.setText(tr("skill.security_dialog.close_button"))
        self.cancelButton.hide()

        self.widget.setMinimumWidth(900)
        self.widget.setMinimumHeight(600)


# ==================== Skill Installer ====================
class SkillInstaller:
    """Skill Installer - Supports Installation from GitHub and Local Sources"""

    @staticmethod
    def _resolve_skill_target(
        skill_name: str, target_dir: Path
    ) -> Tuple[Optional[Path], str]:
        """Validate the skill name and resolve its install directory safely."""
        valid, message = SkillDiscovery.validate_skill_name(skill_name)
        if not valid:
            return None, f"Invalid skill name '{skill_name}': {message}"
        try:
            root = Path(target_dir).resolve()
            target = (root / skill_name).resolve()
        except OSError as exc:
            return None, f"Invalid target directory: {exc}"
        if target.parent != root:
            return None, f"Invalid skill name '{skill_name}': path escapes target directory"
        return target, ""

    @staticmethod
    def detect_default_branch(owner: str, repo: str) -> str:
        """Detect the default branch of a GitHub repository.

        Args:
            owner: GitHub username
            repo: Repository name

        Returns:
            Default branch name ('main' or 'master'); returns 'main' if detection fails.
        """
        import requests

        try:
            # Try to fetch repository info via GitHub API
            api_url = f"https://api.github.com/repos/{owner}/{repo}"
            response = requests.get(api_url, timeout=10)
            if response.status_code == 200:
                data = response.json()
                return data.get("default_branch", "main")
        except Exception:
            pass

        # If API fails, try detecting 'main' and 'master' branches
        for branch in ["main", "master"]:
            try:
                test_url = (
                    f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
                )
                response = requests.head(test_url, timeout=5)
                if response.status_code == 200:
                    return branch
            except Exception:
                continue

        # Default to 'main'
        return "main"

    @staticmethod
    def parse_source(source: str) -> Tuple[str, Dict[str, str]]:
        """Parse installation source.

        Args:
            source: GitHub URL / shorthand / local path

        Returns:
            (type, details dict)
            type: 'github', 'local'
        """
        import re

        # GitHub shorthand: user/repo
        if re.match(r"^[\w-]+/[\w-]+$", source):
            owner, repo = source.split("/")
            return "github", {
                "owner": owner,
                "repo": repo,
                "branch": "main",
                "url": f"https://github.com/{owner}/{repo}",
            }

        # Full GitHub URL
        if source.startswith("https://github.com/"):
            match = re.match(r"https://github\.com/([\w-]+)/([\w-]+)", source)
            if match:
                owner, repo = match.groups()
                return "github", {
                    "owner": owner,
                    "repo": repo,
                    "branch": "main",
                    "url": source,
                }

        # Local path
        if os.path.exists(source):
            return "local", {"path": source}

        raise ValueError(f"Unrecognized source format: {source}")

    @staticmethod
    def install_from_github(
        owner: str,
        repo: str,
        branch: str,
        target_dir: Path,
        subdir: str = None,
        progress_callback=None,
    ) -> Tuple[bool, str]:
        """Install Skill from GitHub

        Args:
            owner: GitHub username
            repo: Repository name
            branch: Branch name
            target_dir: Target directory (skills root directory)
            subdir: Subdirectory path (e.g., "skills/mcp-builder")
            progress_callback: Progress callback function

        Returns:
            (success, message)
        """
        import requests
        import zipfile
        import tempfile
        from datetime import datetime

        try:
            # 1. Download ZIP
            if progress_callback:
                progress_callback("Downloading...")

            zip_url = (
                f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
            )
            response = requests.get(zip_url, stream=True, timeout=30)

            # If 404, attempt to detect and use the correct branch
            if response.status_code == 404:
                if progress_callback:
                    progress_callback("Detecting branch...")
                detected_branch = SkillInstaller.detect_default_branch(owner, repo)
                if detected_branch != branch:
                    if progress_callback:
                        progress_callback(f"Using branch: {detected_branch}")
                    branch = detected_branch
                    zip_url = f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
                    response = requests.get(zip_url, stream=True, timeout=30)

            response.raise_for_status()

            # 2. Extract to temporary directory
            if progress_callback:
                progress_callback("Extracting...")

            with tempfile.TemporaryDirectory() as temp_dir:
                zip_path = Path(temp_dir) / "skill.zip"
                with open(zip_path, "wb") as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)

                with zipfile.ZipFile(zip_path, "r") as zip_ref:
                    zip_ref.extractall(temp_dir)

                # 3. Locate SKILL.md or SKILL.txt
                extracted_dir = Path(temp_dir) / f"{repo}-{branch}"

                # If a subdirectory is specified, search within it
                if subdir:
                    skill_dir = extracted_dir / subdir
                    if not skill_dir.exists():
                        return False, f"Subdirectory does not exist: {subdir}"
                else:
                    skill_dir = extracted_dir

                # Attempt to locate SKILL.md or SKILL.txt
                skill_file = None
                for filename in ["SKILL.md", "SKILL.txt"]:
                    potential_file = skill_dir / filename
                    if potential_file.exists():
                        skill_file = potential_file
                        break

                if not skill_file:
                    return (
                        False,
                        f"No SKILL.md or SKILL.txt file found{f' (in {subdir})' if subdir else ''}",
                    )

                # 4. Parse Skill name
                skill = SkillDiscovery.parse_skill_file(skill_file)
                if not skill:
                    return False, "SKILL file format error"

                # 5. Copy to target directory
                if progress_callback:
                    progress_callback("Installing...")

                skill_target, error = SkillInstaller._resolve_skill_target(
                    skill.name, target_dir
                )
                if skill_target is None:
                    return False, error
                if skill_target.exists():
                    shutil.rmtree(skill_target)

                shutil.copytree(skill_dir, skill_target)

                # 6. Retrieve latest commit hash
                commit_hash = None
                try:
                    api_url = (
                        f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}"
                    )
                    commit_response = requests.get(api_url, timeout=10)
                    if commit_response.status_code == 200:
                        commit_hash = commit_response.json()["sha"]
                except Exception:
                    pass

                # 7. Save metadata
                meta = {
                    "source": "github",
                    "owner": owner,
                    "repo": repo,
                    "branch": branch,
                    "url": f"https://github.com/{owner}/{repo}",
                    "installed_at": datetime.now().isoformat(),
                    "commit_hash": commit_hash,
                }

                # If a subdirectory is present, record it
                if subdir:
                    meta["subdir"] = subdir

                meta_file = skill_target / ".skill-meta.json"
                with open(meta_file, "w", encoding="utf-8") as f:
                    json.dump(meta, f, indent=2, ensure_ascii=False)

                if progress_callback:
                    progress_callback("Installation completed!")

                return True, f"Skill '{skill.name}' installed successfully"

        except requests.exceptions.RequestException as e:
            return False, f"Network error: {str(e)}"
        except Exception as e:
            return False, f"Installation failed: {str(e)}"

    @staticmethod
    def install_from_local(
        source_path: str, target_dir: Path, progress_callback=None
    ) -> Tuple[bool, str]:
        """Install Skill from local path

        Args:
            source_path: Local Skill directory path
            target_dir: Target directory (skills root directory)
            progress_callback: Progress callback function

        Returns:
            (success, message)
        """
        from datetime import datetime

        try:
            source = Path(source_path)
            if not source.exists():
                return False, f"Path does not exist: {source_path}"

            # Locate SKILL.md
            skill_md = source / "SKILL.md"
            if not skill_md.exists():
                return False, "SKILL.md file not found"

            # Parse Skill
            skill = SkillDiscovery.parse_skill_file(skill_md)
            if not skill:
                return False, "SKILL.md format error"

            # Copy to target directory
            if progress_callback:
                progress_callback("Copying...")

            skill_target, error = SkillInstaller._resolve_skill_target(
                skill.name, target_dir
            )
            if skill_target is None:
                return False, error
            if skill_target.exists():
                shutil.rmtree(skill_target)

            shutil.copytree(source, skill_target)

            # Save metadata
            meta = {
                "source": "local",
                "original_path": str(source.absolute()),
                "installed_at": datetime.now().isoformat(),
            }

            meta_file = skill_target / ".skill-meta.json"
            with open(meta_file, "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)

            if progress_callback:
                progress_callback("Installation completed!")

            return True, f"Skill '{skill.name}' installed successfully"

        except Exception as e:
            return False, f"Installation failed: {str(e)}"


# ==================== Skill Updater ====================
class SkillUpdater:
    """Skill Updater - Checks and Updates Skills"""

    @staticmethod
    def check_updates(skills: List[DiscoveredSkill]) -> List[Dict[str, Any]]:
        """Check for Skill updates

        Args:
            skills: List of Skills

        Returns:
            List of update information
        """
        import requests

        updates = []

        for skill in skills:
            meta_file = skill.path.parent / ".skill-meta.json"

            if not meta_file.exists():
                # Local Skill, no metadata available
                updates.append(
                    {
                        "skill": skill,
                        "has_update": False,
                        "current_commit": None,
                        "latest_commit": None,
                        "meta": None,
                        "status": "Local",
                    }
                )
                continue

            try:
                with open(meta_file, "r", encoding="utf-8") as f:
                    meta = json.load(f)

                if meta.get("source") != "github":
                    # Not from GitHub source
                    updates.append(
                        {
                            "skill": skill,
                            "has_update": False,
                            "current_commit": None,
                            "latest_commit": None,
                            "meta": meta,
                            "status": "Local",
                        }
                    )
                    continue

                # Retrieve latest commit
                owner = meta["owner"]
                repo = meta["repo"]
                branch = meta.get("branch", "main")

                api_url = (
                    f"https://api.github.com/repos/{owner}/{repo}/commits/{branch}"
                )
                response = requests.get(api_url, timeout=10)
                response.raise_for_status()

                latest_commit = response.json()["sha"]
                current_commit = meta.get("commit_hash")

                has_update = current_commit is None or current_commit != latest_commit

                updates.append(
                    {
                        "skill": skill,
                        "has_update": has_update,
                        "current_commit": current_commit[:7]
                        if current_commit
                        else "Unknown",
                        "latest_commit": latest_commit[:7],
                        "meta": meta,
                        "status": "Update available" if has_update else "Latest",
                    }
                )

            except Exception as e:
                print(f"Update check failed {skill.name}: {e}")
                updates.append(
                    {
                        "skill": skill,
                        "has_update": False,
                        "current_commit": None,
                        "latest_commit": None,
                        "meta": meta if "meta" in locals() else None,
                        "status": "Check failed",
                    }
                )

        return updates

    @staticmethod
    def update_skill(
        skill: DiscoveredSkill, meta: dict, progress_callback=None
    ) -> Tuple[bool, str]:
        """Update a single Skill

        Args:
            skill: Skill object
            meta: Metadata
            progress_callback: Progress callback

        Returns:
            (success, message)
        """
        if meta.get("source") != "github":
            return False, "Only Skills installed from GitHub can be updated"

        try:
            # Reinstall
            target_dir = skill.path.parent.parent  # skills root directory

            # Get subdirectory path (if any)
            subdir = meta.get("subdir", None)

            success, message = SkillInstaller.install_from_github(
                meta["owner"],
                meta["repo"],
                meta.get("branch", "main"),
                target_dir,
                subdir=subdir,
                progress_callback=progress_callback,
            )

            return success, message

        except Exception as e:
            return False, f"Update failed: {str(e)}"


# ==================== Skill Installation Dialog ====================
class SkillInstallDialog(MessageBoxBase):
    """Skill Installation Dialog"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel(tr("skill.install_dialog.title"), self)

        # Source input
        self.source_label = BodyLabel(
            tr("skill.install_dialog.source_label"), self.widget
        )
        self.source_edit = LineEdit(self.widget)
        self.source_edit.setPlaceholderText("vercel-labs/git-release")

        # Prompt message
        self.hint_label = CaptionLabel(
            tr("skill.install_dialog.format_hint"),
            self.widget,
        )

        # Installation location
        self.location_label = BodyLabel(
            tr("skill.install_dialog.location_label"), self.widget
        )
        self.location_combo = ComboBox(self.widget)
        self.location_combo.addItems(
            [
                tr("skill.install_dialog.location_opencode_global"),
                tr("skill.install_dialog.location_opencode_project"),
                tr("skill.install_dialog.location_claude_global"),
                tr("skill.install_dialog.location_claude_project"),
            ]
        )

        # Progress label
        self.progress_label = CaptionLabel("", self.widget)

        # Layout
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.source_label)
        self.viewLayout.addWidget(self.source_edit)
        self.viewLayout.addWidget(self.hint_label)
        self.viewLayout.addWidget(self.location_label)
        self.viewLayout.addWidget(self.location_combo)
        self.viewLayout.addWidget(self.progress_label)

        self.yesButton.setText(tr("skill.install_dialog.install_button"))
        self.cancelButton.setText(tr("common.cancel"))

        self.widget.setMinimumWidth(500)

    def get_source(self) -> str:
        return self.source_edit.text().strip()

    def get_target_dir(self) -> Path:
        loc_text = self.location_combo.currentText()
        if tr("skill.install_dialog.location_opencode_global") in loc_text:
            return ConfigPaths.get_config_base_dir() / "skills"
        elif tr("skill.install_dialog.location_opencode_project") in loc_text:
            return Path.cwd() / ".opencode" / "skills"
        elif tr("skill.install_dialog.location_claude_global") in loc_text:
            return Path.home() / ".claude" / "skills"
        else:
            return Path.cwd() / ".claude" / "skills"

    def update_progress(self, message: str):
        self.progress_label.setText(message)
        QApplication.processEvents()


# ==================== Skill Update Dialog ====================
class SkillUpdateDialog(MessageBoxBase):
    """Skill Update Dialog"""

    def __init__(self, updates: List[Dict[str, Any]], parent=None):
        super().__init__(parent)
        self.updates = updates
        self.titleLabel = SubtitleLabel(tr("skill.update_dialog.title"), self)

        # Statistics
        total = len(updates)
        has_update_count = sum(1 for u in updates if u["has_update"])
        self.info_label = BodyLabel(
            tr(
                "skill.update_dialog.info_text",
                total=total,
                has_update=has_update_count,
            ),
            self.widget,
        )

        # Table
        self.table = TableWidget(self.widget)
        self.table.setColumnCount(5)
        self.table.setHorizontalHeaderLabels(
            [
                tr("skill.update_dialog.table_select"),
                tr("skill.update_dialog.table_name"),
                tr("skill.update_dialog.table_current"),
                tr("skill.update_dialog.table_latest"),
                tr("skill.update_dialog.table_status"),
            ]
        )
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Fixed)
        self.table.horizontalHeader().resizeSection(0, 60)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeToContents
        )
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setMinimumHeight(300)

        # Populate data
        self.checkboxes = []
        for update in updates:
            row = self.table.rowCount()
            self.table.insertRow(row)

            # Checkbox
            checkbox_widget = QWidget()
            checkbox_layout = QHBoxLayout(checkbox_widget)
            checkbox_layout.setContentsMargins(0, 0, 0, 0)
            checkbox_layout.setAlignment(Qt.AlignCenter)
            checkbox = CheckBox()
            checkbox.setChecked(update["has_update"])
            checkbox.setEnabled(update["has_update"])
            # Ensure checkbox can receive mouse events
            checkbox_widget.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            checkbox_layout.addWidget(checkbox)
            self.checkboxes.append(checkbox)
            self.table.setCellWidget(row, 0, checkbox_widget)

            # Skill name
            self.table.setItem(row, 1, QTableWidgetItem(update["skill"].name))

            # Current version
            if update["current_commit"]:
                current = update["current_commit"]
            elif update["status"] == tr("skill.update_dialog.status_local"):
                current = tr("skill.update_dialog.status_local")
            else:
                current = tr("skill.update_dialog.status_unknown")
            self.table.setItem(row, 2, QTableWidgetItem(current))

            # Latest version
            if update["latest_commit"]:
                latest = update["latest_commit"]
            elif update["status"] == tr("skill.update_dialog.status_local"):
                latest = tr("skill.update_dialog.status_local")
            else:
                latest = "-"
            self.table.setItem(row, 3, QTableWidgetItem(latest))

            # Status
            self.table.setItem(row, 4, QTableWidgetItem(update["status"]))

        # Button layout
        btn_layout = QHBoxLayout()
        self.select_all_btn = PushButton(tr("common.select_all"), self.widget)
        self.select_all_btn.clicked.connect(self._on_select_all)
        btn_layout.addWidget(self.select_all_btn)

        self.deselect_all_btn = PushButton(tr("common.deselect_all"), self.widget)
        self.deselect_all_btn.clicked.connect(self._on_deselect_all)
        btn_layout.addWidget(self.deselect_all_btn)
        btn_layout.addStretch()

        # Layout
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.info_label)
        self.viewLayout.addWidget(self.table)
        self.viewLayout.addLayout(btn_layout)

        self.yesButton.setText(tr("skill.update_selected"))
        self.cancelButton.setText(tr("common.cancel"))

        self.widget.setMinimumWidth(700)
        self.widget.setMinimumHeight(500)

    def _on_select_all(self):
        for checkbox in self.checkboxes:
            if checkbox.isEnabled():
                checkbox.setChecked(True)

    def _on_deselect_all(self):
        for checkbox in self.checkboxes:
            checkbox.setChecked(False)

    def get_selected_updates(self) -> List[Dict[str, Any]]:
        """Get selected update items"""
        selected = []
        for i, checkbox in enumerate(self.checkboxes):
            if checkbox.isChecked():
                selected.append(self.updates[i])
        return selected


# ==================== Skill Page ====================
class SkillPage(BasePage):
    """Skill Management Page - Enhanced Edition

    Features:
    1. Skill Discovery & Browsing - Scans all paths to display existing skills (including Claude-compatible paths)
    2. Full Frontmatter Editing - Supports license, compatibility, and metadata
    3. Skill Preview & Editing - View and edit existing skills
    4. Global Permission Configuration - Configure permission.skill permissions
    5. Agent-Level Permission Configuration - Configure skill permissions for specific agents
    6. Skill Tool Disabling - Supports agent.tools.skill: false configuration
    """

    # Source display name mapping — uses translation keys
    SOURCE_LABELS = {
        "opencode-global": "skill.source_opencode_global",
        "opencode-project": "skill.source_opencode_project",
        "agents-global": "skill.source_agents_global",
        "agents-project": "skill.source_agents_project",
        "claude-global": "skill.source_claude_global",
        "claude-project": "skill.source_claude_project",
        "unknown": "skill.source_unknown",
    }

    def __init__(self, main_window, parent=None):
        super().__init__(tr("skill.title"), parent)
        self.main_window = main_window
        self._current_skill: Optional[DiscoveredSkill] = None
        self._setup_ui()
        self._load_all_data()

    def _setup_ui(self):
        # Use Pivot for tab switching
        self.pivot = Pivot(self)
        self._layout.addWidget(self.pivot)

        # Content area
        self.stacked_widget = QStackedWidget(self)
        self._layout.addWidget(self.stacked_widget, 1)

        # Create individual tab pages
        self._create_browse_tab()
        self._create_create_tab()
        self._create_permission_tab()

        # Add tab pages to Pivot
        self.pivot.addItem(
            routeKey="browse",
            text=tr("skill.browse"),
            onClick=lambda: self.stacked_widget.setCurrentIndex(0),
        )
        self.pivot.addItem(
            routeKey="create",
            text=tr("skill.create"),
            onClick=lambda: self.stacked_widget.setCurrentIndex(1),
        )
        self.pivot.addItem(
            routeKey="permission",
            text=tr("skill.permission"),
            onClick=lambda: self.stacked_widget.setCurrentIndex(2),
        )

        self.pivot.setCurrentItem("browse")

    def _load_all_data(self):
        """Load all data"""
        self._refresh_skill_list()
        self._load_permission_data()

    def _refresh_skill_list(self):
        """Refresh Skill list"""
        if hasattr(self, "skill_list"):
            self.skill_list.clear()
            skills = SkillDiscovery.discover_all()
            for skill in skills:
                source_key = self.SOURCE_LABELS.get(
                    skill.source, "skill.source_unknown"
                )
                source_label = tr(source_key)
                item = QListWidgetItem(f"{skill.name} ({source_label})")
                item.setData(Qt.UserRole, skill)
                self.skill_list.addItem(item)

    def _load_permission_data(self):
        """Load permission data"""
        if hasattr(self, "perm_table"):
            self.perm_table.setRowCount(0)
            config = self.main_window.opencode_config or {}
            permissions = config.get("permission", {}).get("skill", {})

            if isinstance(permissions, dict):
                for pattern, perm in permissions.items():
                    row = self.perm_table.rowCount()
                    self.perm_table.insertRow(row)
                    self.perm_table.setItem(row, 0, QTableWidgetItem(pattern))
                    self.perm_table.setItem(row, 1, QTableWidgetItem(perm))

    def _create_browse_tab(self):
        """Create Browse tab — left: Skill list, right: detail preview"""
        browse_widget = QWidget()
        browse_layout = QVBoxLayout(browse_widget)
        browse_layout.setContentsMargins(0, 16, 0, 0)

        # Use QSplitter to implement left-right split
        splitter = QSplitter(Qt.Orientation.Horizontal, browse_widget)

        # ===== Left: Skill list =====
        left_widget = QWidget()
        left_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 8, 0)

        left_layout.addWidget(SubtitleLabel(tr("skill.discovered_skills"), left_widget))
        left_layout.addWidget(
            CaptionLabel(
                tr("skill.scan_description"),
                left_widget,
            )
        )

        # Toolbar — FlowLayout keeps buttons at full width and wraps them
        # instead of clipping their labels when the left pane is narrow.
        toolbar = FlowLayout()
        toolbar.setSpacing(8)

        market_btn = PrimaryPushButton(
            FIF.MARKET, tr("skill.skill_market"), left_widget
        )
        market_btn.clicked.connect(self._on_open_market)
        toolbar.addWidget(market_btn)

        install_btn = PushButton(FIF.DOWNLOAD, tr("skill.install_skill"), left_widget)
        install_btn.clicked.connect(self._on_install_skill)
        toolbar.addWidget(install_btn)

        update_btn = PushButton(FIF.UPDATE, tr("skill.check_updates"), left_widget)
        update_btn.clicked.connect(self._on_check_updates)
        toolbar.addWidget(update_btn)

        refresh_btn = PushButton(FIF.SYNC, tr("skill.refresh"), left_widget)
        refresh_btn.clicked.connect(self._refresh_skill_list)
        toolbar.addWidget(refresh_btn)

        left_layout.addLayout(toolbar)

        # Skill list
        self.skill_list = ListWidget(left_widget)
        self.skill_list.itemClicked.connect(self._on_skill_selected)
        # Ensure vertical scrollbar is visible
        self.skill_list.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        left_layout.addWidget(self.skill_list, 1)

        # Path description
        path_info = CaptionLabel(
            tr("skill.search_paths"),
            left_widget,
        )
        left_layout.addWidget(path_info)

        # ===== Right: Skill detail preview =====
        right_widget = QWidget()
        right_widget.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(8, 0, 0, 0)

        right_layout.addWidget(SubtitleLabel(tr("skill.skill_details"), right_widget))

        # Detail card
        detail_card = SimpleCardWidget(right_widget)
        detail_layout = QVBoxLayout(detail_card)
        detail_layout.setContentsMargins(16, 12, 16, 12)
        detail_layout.setSpacing(8)

        self.detail_name = StrongBodyLabel(tr("skill.select_to_view"), detail_card)
        detail_layout.addWidget(self.detail_name)

        self.detail_desc = CaptionLabel("", detail_card)
        self.detail_desc.setWordWrap(True)
        detail_layout.addWidget(self.detail_desc)

        # Metadata
        meta_layout = QHBoxLayout()
        self.detail_source = CaptionLabel("", detail_card)
        meta_layout.addWidget(self.detail_source)
        self.detail_license = CaptionLabel("", detail_card)
        meta_layout.addWidget(self.detail_license)
        self.detail_compat = CaptionLabel("", detail_card)
        meta_layout.addWidget(self.detail_compat)
        meta_layout.addStretch()
        detail_layout.addLayout(meta_layout)

        self.detail_path = CaptionLabel("", detail_card)
        self.detail_path.setWordWrap(True)
        detail_layout.addWidget(self.detail_path)

        right_layout.addWidget(detail_card)

        # Content preview
        right_layout.addWidget(
            BodyLabel(tr("skill.content_preview") + ":", right_widget)
        )
        self.detail_content = TextEdit(right_widget)
        self.detail_content.setReadOnly(True)
        self.detail_content.setPlaceholderText(tr("dialog.placeholder_skill_select"))
        right_layout.addWidget(self.detail_content, 1)

        # Action Buttons
        btn_layout = QHBoxLayout()
        self.edit_skill_btn = PushButton(FIF.EDIT, tr("common.edit"), right_widget)
        self.edit_skill_btn.clicked.connect(self._on_edit_skill)
        self.edit_skill_btn.setEnabled(False)
        btn_layout.addWidget(self.edit_skill_btn)

        self.scan_skill_btn = PushButton(
            FIF.CERTIFICATE, tr("skill.scan_security"), right_widget
        )
        self.scan_skill_btn.clicked.connect(self._on_scan_skill)
        self.scan_skill_btn.setEnabled(False)
        btn_layout.addWidget(self.scan_skill_btn)

        self.delete_skill_btn = PushButton(
            FIF.DELETE, tr("common.delete"), right_widget
        )
        self.delete_skill_btn.clicked.connect(self._on_delete_skill)
        self.delete_skill_btn.setEnabled(False)
        btn_layout.addWidget(self.delete_skill_btn)

        self.open_folder_btn = PushButton(
            FIF.FOLDER, tr("skill.open_directory"), right_widget
        )
        self.open_folder_btn.clicked.connect(self._on_open_skill_folder)
        self.open_folder_btn.setEnabled(False)
        btn_layout.addWidget(self.open_folder_btn)

        btn_layout.addStretch()
        right_layout.addLayout(btn_layout)

        # Add to splitter
        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setSizes([350, 450])

        browse_layout.addWidget(splitter, 1)
        self.stacked_widget.addWidget(browse_widget)

    def _on_skill_selected(self, item):
        """Show detail when a Skill is selected"""
        skill = item.data(Qt.UserRole)
        if not skill:
            return

        self._current_skill = skill
        self.detail_name.setText(skill.name)
        self.detail_desc.setText(skill.description)
        source_key = self.SOURCE_LABELS.get(skill.source, "skill.source_unknown")
        self.detail_source.setText(f"{tr('skill.skill_source')}: {tr(source_key)}")
        self.detail_license.setText(
            f"{tr('skill.skill_license')}: {skill.license_info}"
            if skill.license_info
            else ""
        )
        self.detail_compat.setText(
            f"Compatibility: {skill.compatibility}" if skill.compatibility else ""
        )
        self.detail_path.setText(f"{tr('skill.skill_path')}: {skill.path}")
        self.detail_content.setText(skill.content)

        # Enable action buttons
        self.edit_skill_btn.setEnabled(True)
        self.scan_skill_btn.setEnabled(True)
        self.delete_skill_btn.setEnabled(True)
        self.open_folder_btn.setEnabled(True)

    def _on_edit_skill(self):
        """Edit the selected Skill"""
        if not self._current_skill:
            return

        # Switch to Create tab and populate data
        self.pivot.setCurrentItem("create")
        self.stacked_widget.setCurrentIndex(1)

        self.create_name_edit.setText(self._current_skill.name)
        self.create_desc_edit.setText(self._current_skill.description)
        self.create_license_edit.setText(self._current_skill.license_info or "")
        self.create_compat_edit.setText(self._current_skill.compatibility or "")
        self.create_content_edit.setText(self._current_skill.content)

        # Set save location based on path
        path_str = str(self._current_skill.path)
        if ".claude" in path_str:
            if str(Path.home()) in path_str:
                self.create_loc_combo.setCurrentText("Claude global (~/.claude/skills/)")
            else:
                self.create_loc_combo.setCurrentText("Claude project (.claude/skills/)")
        else:
            if str(Path.home()) in path_str:
                self.create_loc_combo.setCurrentText(
                    "OpenCode global (~/.config/opencode/skills/)"
                )
            else:
                self.create_loc_combo.setCurrentText(
                    "OpenCode project (.opencode/skills/)"
                )

    def _on_delete_skill(self):
        """Delete the selected Skill"""
        if not self._current_skill:
            return

        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            f"{tr('skill.delete_confirm', name=self._current_skill.name)}\n{tr('skill.skill_path')}: {self._current_skill.path}",
            self,
        )
        if w.exec_():
            try:
                skill_dir = self._current_skill.path.parent
                shutil.rmtree(skill_dir)
                self.show_success(
                    self.tr("common.success"),
                    self.tr(
                        "skill.skill_deleted_detail", name=self._current_skill.name
                    ),
                )
                self._current_skill = None
                self._refresh_skill_list()
                self._clear_detail()
            except Exception as e:
                self.show_error("Error", f"Deletion failed: {e}")

    def _on_open_skill_folder(self):
        """Open Skill directory"""
        if not self._current_skill:
            return

        folder = self._current_skill.path.parent
        if folder.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def _clear_detail(self):
        """Clear details display"""
        self.detail_name.setText(tr("skill.select_to_view"))
        self.detail_desc.setText("")
        self.detail_source.setText("")
        self.detail_license.setText("")
        self.detail_compat.setText("")
        self.detail_path.setText("")
        self.detail_content.setText("")
        self.edit_skill_btn.setEnabled(False)
        self.scan_skill_btn.setEnabled(False)
        self.delete_skill_btn.setEnabled(False)
        self.open_folder_btn.setEnabled(False)

    def _create_create_tab(self):
        """Create Skill creation/editing tab"""
        create_widget = QWidget()
        create_layout = QVBoxLayout(create_widget)
        create_layout.setContentsMargins(0, 16, 0, 0)

        create_layout.addWidget(
            SubtitleLabel(tr("skill.create_tab.title"), create_widget)
        )
        create_layout.addWidget(
            CaptionLabel(
                tr("skill.create_tab.subtitle"),
                create_widget,
            )
        )

        # Basic Information Card
        basic_card = SimpleCardWidget(create_widget)
        basic_layout = QVBoxLayout(basic_card)
        basic_layout.setContentsMargins(16, 12, 16, 12)
        basic_layout.setSpacing(12)

        # Skill name
        name_layout = QHBoxLayout()
        name_layout.addWidget(BodyLabel(tr("skill.create_tab.name_label"), basic_card))
        self.create_name_edit = LineEdit(basic_card)
        self.create_name_edit.setPlaceholderText(
            tr("skill.create_tab.name_placeholder")
        )
        self.create_name_edit.setToolTip(get_tooltip("skill_name"))
        name_layout.addWidget(self.create_name_edit)
        basic_layout.addLayout(name_layout)

        # Description
        desc_layout = QHBoxLayout()
        desc_layout.addWidget(BodyLabel(tr("skill.create_tab.desc_label"), basic_card))
        self.create_desc_edit = LineEdit(basic_card)
        self.create_desc_edit.setPlaceholderText(tr("dialog.placeholder_skill_desc"))
        desc_layout.addWidget(self.create_desc_edit)
        basic_layout.addLayout(desc_layout)

        # License
        license_layout = QHBoxLayout()
        license_layout.addWidget(BodyLabel(tr("skill.license") + ":", basic_card))
        self.create_license_edit = LineEdit(basic_card)
        self.create_license_edit.setPlaceholderText(tr("dialog.placeholder_license"))
        license_layout.addWidget(self.create_license_edit)
        basic_layout.addLayout(license_layout)

        # Compatibility
        compat_layout = QHBoxLayout()
        compat_layout.addWidget(
            BodyLabel(tr("skill.create_tab.compat_label"), basic_card)
        )
        self.create_compat_edit = LineEdit(basic_card)
        self.create_compat_edit.setPlaceholderText(tr("dialog.placeholder_tags"))
        compat_layout.addWidget(self.create_compat_edit)
        basic_layout.addLayout(compat_layout)

        # Save Location
        loc_layout = QHBoxLayout()
        loc_layout.addWidget(
            BodyLabel(tr("skill.create_tab.location_label"), basic_card)
        )
        self.create_loc_combo = ComboBox(basic_card)
        self.create_loc_combo.addItems(
            [
                tr("skill.create_tab.location_opencode_global"),
                tr("skill.create_tab.location_opencode_project"),
                tr("skill.create_tab.location_claude_global"),
                tr("skill.create_tab.location_claude_project"),
            ]
        )
        loc_layout.addWidget(self.create_loc_combo)
        loc_layout.addStretch()
        basic_layout.addLayout(loc_layout)

        create_layout.addWidget(basic_card)

        # Content Editing
        create_layout.addWidget(
            BodyLabel(tr("skill.create_tab.content_label"), create_widget)
        )
        self.create_content_edit = TextEdit(create_widget)
        self.create_content_edit.setPlaceholderText(
            tr("skill.create_tab.content_placeholder")
        )
        create_layout.addWidget(self.create_content_edit, 1)

        # Buttons
        btn_layout = QHBoxLayout()
        save_btn = PrimaryPushButton(
            FIF.SAVE, tr("skill.create_tab.save_button"), create_widget
        )
        save_btn.clicked.connect(self._on_save_skill)
        btn_layout.addWidget(save_btn)

        clear_btn = PushButton(
            FIF.DELETE, tr("skill.create_tab.clear_button"), create_widget
        )
        clear_btn.clicked.connect(self._on_clear_create_form)
        btn_layout.addWidget(clear_btn)

        btn_layout.addStretch()
        create_layout.addLayout(btn_layout)

        self.stacked_widget.addWidget(create_widget)

    def _on_save_skill(self):
        """Save Skill"""
        name = self.create_name_edit.text().strip()
        desc = self.create_desc_edit.text().strip()
        license_info = self.create_license_edit.text().strip()
        compat = self.create_compat_edit.text().strip()
        content = self.create_content_edit.toPlainText().strip()

        # Validation
        valid, msg = SkillDiscovery.validate_skill_name(name)
        if not valid:
            self.show_error("Invalid Name", msg)
            return

        valid, msg = SkillDiscovery.validate_description(desc)
        if not valid:
            self.show_error("Invalid Description", msg)
            return

        # Determine Save Path
        loc_text = self.create_loc_combo.currentText()
        if "OpenCode Global" in loc_text:
            base_path = ConfigPaths.get_config_base_dir() / "skills"
        elif "OpenCode Project" in loc_text:
            base_path = Path.cwd() / ".opencode" / "skills"
        elif "Claude Global" in loc_text:
            base_path = Path.home() / ".claude" / "skills"
        else:
            base_path = Path.cwd() / ".claude" / "skills"

        skill_dir = base_path / name
        skill_file = skill_dir / "SKILL.md"

        # Build frontmatter
        frontmatter_lines = [
            f"name: {name}",
            f"description: {desc}",
        ]
        if license_info:
            frontmatter_lines.append(f"license: {license_info}")
        if compat:
            frontmatter_lines.append(f"compatibility: {compat}")

        frontmatter = "\n".join(frontmatter_lines)

        # Default Content
        if not content:
            content = "## What I do\n\n- Describe functionality\n\n## Instructions\n\n- Specific instructions"

        skill_content = f"---\n{frontmatter}\n---\n\n{content}\n"

        try:
            skill_dir.mkdir(parents=True, exist_ok=True)
            with open(skill_file, "w", encoding="utf-8") as f:
                f.write(skill_content)

            self.show_success(
                self.tr("common.success"),
                self.tr("skill.skill_saved_detail", path=str(skill_file)),
            )
            self._refresh_skill_list()
            self._on_clear_create_form()
        except Exception as e:
            self.show_error("Error", f"Save failed: {e}")

    def _on_clear_create_form(self):
        """Clear creation form"""
        self.create_name_edit.clear()
        self.create_desc_edit.clear()
        self.create_license_edit.clear()
        self.create_compat_edit.clear()
        self.create_content_edit.clear()
        self._current_skill = None

    def _create_permission_tab(self):
        """Create permission configuration tab"""
        perm_widget = QWidget()
        perm_layout = QVBoxLayout(perm_widget)
        perm_layout.setContentsMargins(0, 16, 0, 0)

        # Use QSplitter to implement left-right split
        splitter = QSplitter(Qt.Orientation.Horizontal, perm_widget)

        # ===== Left: Global Permission Configuration =====
        left_widget = QWidget()
        left_layout = QVBoxLayout(left_widget)
        left_layout.setContentsMargins(0, 0, 8, 0)

        left_layout.addWidget(
            SubtitleLabel(tr("skill.permission_tab.global_title"), left_widget)
        )
        left_layout.addWidget(
            CaptionLabel(tr("skill.permission_tab.global_subtitle"), left_widget)
        )

        # Toolbar
        toolbar = QHBoxLayout()
        add_perm_btn = PrimaryPushButton(
            FIF.ADD, tr("skill.permission_tab.add_button"), left_widget
        )
        add_perm_btn.clicked.connect(self._on_add_permission)
        toolbar.addWidget(add_perm_btn)

        del_perm_btn = PushButton(
            FIF.DELETE, tr("skill.permission_tab.delete_button"), left_widget
        )
        del_perm_btn.clicked.connect(self._on_delete_permission)
        toolbar.addWidget(del_perm_btn)

        toolbar.addStretch()
        left_layout.addLayout(toolbar)

        # Permission Table
        self.perm_table = TableWidget(left_widget)
        self.perm_table.setColumnCount(2)
        self.perm_table.setHorizontalHeaderLabels(
            [tr("skill.pattern"), tr("skill.permission")]
        )
        self.perm_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.perm_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.perm_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.perm_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.perm_table.itemSelectionChanged.connect(self._on_perm_selected)
        left_layout.addWidget(self.perm_table, 1)

        # Editing Area
        edit_card = SimpleCardWidget(left_widget)
        edit_layout = QVBoxLayout(edit_card)
        edit_layout.setContentsMargins(12, 8, 12, 8)

        pattern_layout = QHBoxLayout()
        pattern_layout.addWidget(
            BodyLabel(tr("skill.permission_tab.pattern_label"), edit_card)
        )
        self.perm_pattern_edit = LineEdit(edit_card)
        self.perm_pattern_edit.setPlaceholderText(
            tr("dialog.placeholder_allow_pattern")
        )
        self.perm_pattern_edit.setToolTip(get_tooltip("skill_pattern"))
        pattern_layout.addWidget(self.perm_pattern_edit)
        edit_layout.addLayout(pattern_layout)

        perm_sel_layout = QHBoxLayout()
        perm_sel_layout.addWidget(
            BodyLabel(tr("skill.permission_tab.permission_label"), edit_card)
        )
        self.perm_level_combo = ComboBox(edit_card)
        self.perm_level_combo.addItems(["allow", "ask", "deny"])
        self.perm_level_combo.setToolTip(get_tooltip("skill_permission"))
        perm_sel_layout.addWidget(self.perm_level_combo)
        perm_sel_layout.addStretch()
        edit_layout.addLayout(perm_sel_layout)

        save_perm_btn = PrimaryPushButton(
            tr("skill.permission_tab.save_permission"), edit_card
        )
        save_perm_btn.clicked.connect(self._on_save_permission)
        edit_layout.addWidget(save_perm_btn)

        left_layout.addWidget(edit_card)

        # ===== Right: Agent-level Configuration =====
        right_widget = QWidget()
        right_layout = QVBoxLayout(right_widget)
        right_layout.setContentsMargins(8, 0, 0, 0)

        right_layout.addWidget(
            SubtitleLabel(tr("skill.permission_tab.agent_level_title"), right_widget)
        )
        right_layout.addWidget(
            CaptionLabel(tr("skill.permission_tab.agent_level_subtitle"), right_widget)
        )

        # Agent Selection
        agent_layout = QHBoxLayout()
        agent_layout.addWidget(
            BodyLabel(tr("skill.permission_tab.select_agent"), right_widget)
        )
        self.agent_combo = ComboBox(right_widget)
        self.agent_combo.addItems(["task", "plan", "code", "summarize"])
        self.agent_combo.currentTextChanged.connect(self._on_agent_changed)
        agent_layout.addWidget(self.agent_combo)
        agent_layout.addStretch()
        right_layout.addLayout(agent_layout)

        # Disable Skill Tools
        self.disable_skill_check = CheckBox(
            tr("skill.permission_tab.disable_skill_tool") + " (tools.skill: false)",
            right_widget,
        )
        self.disable_skill_check.stateChanged.connect(self._on_disable_skill_changed)
        right_layout.addWidget(self.disable_skill_check)

        # Agent Permission Override
        right_layout.addWidget(
            BodyLabel(
                tr("skill.permission_tab.agent_skill_permission") + ":", right_widget
            )
        )
        self.agent_perm_table = TableWidget(right_widget)
        self.agent_perm_table.setColumnCount(2)
        self.agent_perm_table.setHorizontalHeaderLabels(
            [tr("skill.pattern"), tr("skill.permission")]
        )
        self.agent_perm_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch
        )
        self.agent_perm_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.agent_perm_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        right_layout.addWidget(self.agent_perm_table, 1)

        # Edit Agent Permissions
        agent_edit_card = SimpleCardWidget(right_widget)
        agent_edit_layout = QVBoxLayout(agent_edit_card)
        agent_edit_layout.setContentsMargins(12, 8, 12, 8)

        agent_pattern_layout = QHBoxLayout()
        agent_pattern_layout.addWidget(BodyLabel(tr("rules.pattern"), agent_edit_card))
        self.agent_perm_pattern_edit = LineEdit(agent_edit_card)
        self.agent_perm_pattern_edit.setPlaceholderText(
            tr("dialog.placeholder_deny_pattern")
        )
        agent_pattern_layout.addWidget(self.agent_perm_pattern_edit)
        agent_edit_layout.addLayout(agent_pattern_layout)

        agent_perm_layout = QHBoxLayout()
        agent_perm_layout.addWidget(BodyLabel(tr("rules.permission"), agent_edit_card))
        self.agent_perm_level_combo = ComboBox(agent_edit_card)
        self.agent_perm_level_combo.addItems(["allow", "ask", "deny"])
        agent_perm_layout.addWidget(self.agent_perm_level_combo)
        agent_perm_layout.addStretch()
        agent_edit_layout.addLayout(agent_perm_layout)

        agent_btn_layout = QHBoxLayout()
        add_agent_perm_btn = PushButton(FIF.ADD, tr("common.add"), agent_edit_card)
        add_agent_perm_btn.clicked.connect(self._on_add_agent_permission)
        agent_btn_layout.addWidget(add_agent_perm_btn)

        del_agent_perm_btn = PushButton(
            FIF.DELETE, tr("common.delete"), agent_edit_card
        )
        del_agent_perm_btn.clicked.connect(self._on_delete_agent_permission)
        agent_btn_layout.addWidget(del_agent_perm_btn)
        agent_btn_layout.addStretch()
        agent_edit_layout.addLayout(agent_btn_layout)

        right_layout.addWidget(agent_edit_card)

        splitter.addWidget(left_widget)
        splitter.addWidget(right_widget)
        splitter.setSizes([400, 400])

        perm_layout.addWidget(splitter, 1)
        self.stacked_widget.addWidget(perm_widget)

    def _on_add_permission(self):
        """Add New Permission"""
        self.perm_pattern_edit.clear()
        self.perm_level_combo.setCurrentText("ask")

    def _on_delete_permission(self):
        """Delete Selected Permission"""
        row = self.perm_table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"),
                tr("common.please_select_first", item=tr("permission.title")),
            )
            return

        pattern = self.perm_table.item(row, 0).text()
        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            tr("dialog.confirm_delete_permission", pattern=pattern),
            self,
        )
        if w.exec_():
            config = self.main_window.opencode_config or {}
            skill_perms = config.get("permission", {}).get("skill", {})
            if isinstance(skill_perms, dict) and pattern in skill_perms:
                del skill_perms[pattern]
                self.main_window.save_opencode_config()
                self._load_permission_data()
                self.show_success(
                    tr("common.success"),
                    tr("rules.permission_deleted", pattern=pattern),
                )

    def _on_perm_selected(self):
        """Populate Editor When Permission Is Selected"""
        row = self.perm_table.currentRow()
        if row >= 0:
            pattern_item = self.perm_table.item(row, 0)
            perm_item = self.perm_table.item(row, 1)
            if pattern_item:
                self.perm_pattern_edit.setText(pattern_item.text())
            if perm_item:
                self.perm_level_combo.setCurrentText(perm_item.text())

    def _on_save_permission(self):
        """Save Permission"""
        pattern = self.perm_pattern_edit.text().strip()
        if not pattern:
            self.show_warning(
                self.tr("common.info"), self.tr("common.please_enter_pattern")
            )
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "permission" not in config:
            config["permission"] = {}
        if "skill" not in config["permission"] or not isinstance(
            config["permission"]["skill"], dict
        ):
            config["permission"]["skill"] = {}

        config["permission"]["skill"][pattern] = self.perm_level_combo.currentText()
        self.main_window.save_opencode_config()
        self._load_permission_data()
        self.show_success(
            tr("common.success"),
            tr("rules.permission_saved", pattern=pattern),
        )

    def _on_agent_changed(self, agent_name: str):
        """Load Agent Configuration When Switching Agent"""
        self._load_agent_skill_config(agent_name)

    def _load_agent_skill_config(self, agent_name: str):
        """Load Skill Configuration for Specified Agent"""
        config = self.main_window.opencode_config or {}
        agent_config = config.get("agent", {}).get(agent_name, {})

        # Load tools.skill Status
        tools = agent_config.get("tools", {})
        skill_enabled = tools.get("skill", True)
        self.disable_skill_check.setChecked(skill_enabled is False)

        # Load Agent Permission Overrides
        self.agent_perm_table.setRowCount(0)
        agent_perms = agent_config.get("permission", {}).get("skill", {})
        if isinstance(agent_perms, dict):
            for pattern, perm in agent_perms.items():
                row = self.agent_perm_table.rowCount()
                self.agent_perm_table.insertRow(row)
                self.agent_perm_table.setItem(row, 0, QTableWidgetItem(pattern))
                self.agent_perm_table.setItem(row, 1, QTableWidgetItem(perm))

    def _on_disable_skill_changed(self, state):
        """Handle Disable Skill Tool State Change"""
        agent_name = self.agent_combo.currentText()
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "agent" not in config:
            config["agent"] = {}
        if agent_name not in config["agent"]:
            config["agent"][agent_name] = {}
        if "tools" not in config["agent"][agent_name]:
            config["agent"][agent_name]["tools"] = {}

        if state == Qt.Checked:
            config["agent"][agent_name]["tools"]["skill"] = False
        else:
            # Remove Config to Use Default
            if "skill" in config["agent"][agent_name]["tools"]:
                del config["agent"][agent_name]["tools"]["skill"]

        self.main_window.save_opencode_config()

    def _on_add_agent_permission(self):
        """Add Agent Permission Override"""
        pattern = self.agent_perm_pattern_edit.text().strip()
        if not pattern:
            self.show_warning(
                self.tr("common.info"), self.tr("common.please_enter_pattern")
            )
            return

        agent_name = self.agent_combo.currentText()
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        if "agent" not in config:
            config["agent"] = {}
        if agent_name not in config["agent"]:
            config["agent"][agent_name] = {}
        if "permission" not in config["agent"][agent_name]:
            config["agent"][agent_name]["permission"] = {}
        if "skill" not in config["agent"][agent_name]["permission"]:
            config["agent"][agent_name]["permission"]["skill"] = {}

        config["agent"][agent_name]["permission"]["skill"][pattern] = (
            self.agent_perm_level_combo.currentText()
        )
        self.main_window.save_opencode_config()
        self._load_agent_skill_config(agent_name)
        self.show_success(
            tr("common.success"),
            tr("rules.agent_permission_added", agent=agent_name, pattern=pattern),
        )

    def _on_delete_agent_permission(self):
        """Delete Agent Permission Override"""
        row = self.agent_perm_table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"),
                tr("common.please_select_first", item=tr("permission.title")),
            )
            return

        pattern = self.agent_perm_table.item(row, 0).text()
        agent_name = self.agent_combo.currentText()

        config = self.main_window.opencode_config or {}
        agent_perms = (
            config.get("agent", {})
            .get(agent_name, {})
            .get("permission", {})
            .get("skill", {})
        )

        if isinstance(agent_perms, dict) and pattern in agent_perms:
            del agent_perms[pattern]
            self.main_window.save_opencode_config()
            self._load_agent_skill_config(agent_name)
            self.show_success(
                tr("common.success"),
                tr("rules.permission_deleted", pattern=pattern),
            )

    def _on_open_market(self):
        """Open Skill Market"""
        dialog = SkillMarketDialog(self)
        if dialog.exec_():
            skill = dialog.get_selected_skill()
            if skill:
                # Pop up Installation Location Selection Dialog
                install_dialog = SkillInstallDialog(self)

                # Display actual Skill name instead of repository name
                skill_display_name = f"{skill['name']} (from {skill['repo']})"
                install_dialog.source_edit.setText(skill_display_name)
                install_dialog.source_edit.setReadOnly(True)

                if install_dialog.exec_():
                    target_dir = install_dialog.get_target_dir()

                    try:
                        # Ensure target directory exists
                        target_dir.mkdir(parents=True, exist_ok=True)

                        # Install from market
                        owner, repo_name = skill["repo"].split("/")
                        # Get subdirectory path (if any)
                        subdir = skill.get("subdir", None)

                        # Auto-detect branch (main or master)
                        branch = SkillInstaller.detect_default_branch(owner, repo_name)

                        # Update progress prompt
                        install_dialog.update_progress(f"Installing {skill['name']}...")

                        success, message = SkillInstaller.install_from_github(
                            owner,
                            repo_name,
                            branch,
                            target_dir,
                            subdir=subdir,
                            progress_callback=install_dialog.update_progress,
                        )

                        if success:
                            self.show_success("Success", message)
                            self._refresh_skill_list()
                        else:
                            self.show_error("Failed", message)

                    except Exception as e:
                        self.show_error("Error", f"Installation failed: {str(e)}")

    def _on_scan_skill(self):
        """Scan selected Skill"""
        if not self._current_skill:
            return

        try:
            # Scan Skill
            scan_result = SkillSecurityScanner.scan_skill(self._current_skill.path)

            # Display scan results
            dialog = SecurityScanDialog(scan_result, self._current_skill.name, self)
            dialog.exec_()

        except Exception as e:
            self.show_error("Error", f"Scan failed: {str(e)}")

    def _on_install_skill(self):
        """Install Skill"""
        dialog = SkillInstallDialog(self)
        if dialog.exec_():
            source = dialog.get_source()
            target_dir = dialog.get_target_dir()

            if not source:
                self.show_warning(
                    self.tr("common.info"), self.tr("common.please_enter_source")
                )
                return

            try:
                # Ensure target directory exists
                target_dir.mkdir(parents=True, exist_ok=True)

                # Parse source
                source_type, details = SkillInstaller.parse_source(source)

                # Install
                if source_type == "github":
                    success, message = SkillInstaller.install_from_github(
                        details["owner"],
                        details["repo"],
                        details["branch"],
                        target_dir,
                        progress_callback=dialog.update_progress,
                    )
                else:
                    success, message = SkillInstaller.install_from_local(
                        details["path"],
                        target_dir,
                        progress_callback=dialog.update_progress,
                    )

                if success:
                    self.show_success("Success", message)
                    self._refresh_skill_list()
                else:
                    self.show_error("Failed", message)

            except ValueError as e:
                self.show_error("Error", str(e))
            except Exception as e:
                self.show_error("Error", f"Installation failed: {str(e)}")

    def _on_check_updates(self):
        """Check for updates"""
        # Get all Skills
        skills = SkillDiscovery.discover_all()

        if not skills:
            self.show_warning("Prompt", "No Skills found")
            return

        # Show progress dialog
        progress = ProgressDialog("Checking for updates...", self)
        progress.show()
        QApplication.processEvents()

        try:
            # Check for updates
            updates = SkillUpdater.check_updates(skills)

            progress.close()

            # Show update dialog
            update_dialog = SkillUpdateDialog(updates, self)
            if update_dialog.exec_():
                selected = update_dialog.get_selected_updates()

                if not selected:
                    self.show_warning("Prompt", "No Skills selected")
                    return

                # Update selected Skills
                self._update_selected_skills(selected)

        except Exception as e:
            progress.close()
            self.show_error("Error", f"Update check failed: {str(e)}")

    def _update_selected_skills(self, selected_updates: List[Dict[str, Any]]):
        """Update selected Skills"""
        total = len(selected_updates)
        success_count = 0
        failed_skills = []

        # Create progress dialog
        progress = ProgressDialog(f"Updating Skills (0/{total})...", self)
        progress.show()
        QApplication.processEvents()

        for i, update in enumerate(selected_updates):
            skill = update["skill"]
            meta = update["meta"]

            progress.setLabelText(f"Updating {skill.name} ({i + 1}/{total})...")
            QApplication.processEvents()

            success, message = SkillUpdater.update_skill(skill, meta)

            if success:
                success_count += 1
            else:
                failed_skills.append(f"{skill.name}: {message}")

        progress.close()

        # Display results
        if success_count == total:
            self.show_success("Success", f"Successfully updated {success_count} Skills")
        elif success_count > 0:
            failed_msg = "\n".join(failed_skills)
            self.show_warning(
                "Partial success",
                f"Successfully updated {success_count}, failed {len(failed_skills)}\n\nFailure details:\n{failed_msg}",
            )
        else:
            failed_msg = "\n".join(failed_skills)
            self.show_error("Failed", f"All updates failed\n\nDetails:\n{failed_msg}")

        # Refresh list
        self._refresh_skill_list()


# ==================== Progress Dialog ====================
class ProgressDialog(MessageBoxBase):
    """Simple progress dialog - Fluent style"""

    def __init__(self, message: str, parent=None):
        super().__init__(parent)
        self.titleLabel = SubtitleLabel("Please wait", self)

        self.label = BodyLabel(message, self.widget)
        self.viewLayout.addWidget(self.titleLabel)
        self.viewLayout.addWidget(self.label)

        # Hide button
        self.yesButton.hide()
        self.cancelButton.hide()

        self.widget.setMinimumWidth(350)
        self.widget.setMinimumHeight(100)

    def setLabelText(self, text: str):
        self.label.setText(text)
        QApplication.processEvents()


# ==================== Rules Page ====================
class RulesPage(BasePage):
    """Rules/Instructions management and AGENTS.md editing page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("rules.title"), parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        # Instructions configuration card
        inst_card = self.add_card(tr("rules.instructions_config"))
        inst_layout = inst_card.layout()
        inst_layout.setSpacing(12)

        inst_layout.addWidget(
            BodyLabel(tr("rules.instructions_description"), inst_card)
        )

        # Instructions list
        self.inst_list = ListWidget(inst_card)
        self.inst_list.setMaximumHeight(120)
        inst_layout.addWidget(self.inst_list)

        # Add input
        add_layout = QHBoxLayout()
        add_layout.setSpacing(8)
        self.inst_path_edit = LineEdit(inst_card)
        self.inst_path_edit.setPlaceholderText(tr("rules.file_path_placeholder"))
        self.inst_path_edit.setFixedHeight(36)
        add_layout.addWidget(self.inst_path_edit)

        add_btn = PushButton(FIF.ADD, tr("common.add"), inst_card)
        add_btn.setFixedHeight(36)
        add_btn.clicked.connect(self._on_add_instruction)
        add_layout.addWidget(add_btn)

        del_btn = PushButton(FIF.DELETE, tr("common.delete"), inst_card)
        del_btn.setFixedHeight(36)
        del_btn.clicked.connect(self._on_delete_instruction)
        add_layout.addWidget(del_btn)

        inst_layout.addLayout(add_layout)

        # Shortcut paths
        quick_layout = QHBoxLayout()
        quick_layout.setSpacing(8)
        quick_layout.addWidget(BodyLabel(tr("rules.quick"), inst_card))
        for path in ["CONTRIBUTING.md", "docs/*.md", ".cursor/rules/*.md"]:
            btn = PushButton(path, inst_card)
            btn.setFixedHeight(32)
            btn.clicked.connect(lambda checked, p=path: self.inst_path_edit.setText(p))
            quick_layout.addWidget(btn)
        quick_layout.addStretch()
        inst_layout.addLayout(quick_layout)

        # Save button
        save_inst_btn = PrimaryPushButton(tr("rules.save_instructions"), inst_card)
        save_inst_btn.setFixedHeight(36)
        save_inst_btn.clicked.connect(self._on_save_instructions)
        inst_layout.addWidget(save_inst_btn)

        # AGENTS.md editing card
        agents_card = self.add_card(tr("rules.agents_md_edit"))
        agents_layout = agents_card.layout()
        agents_layout.setSpacing(12)

        # Location selection
        loc_layout = QHBoxLayout()
        loc_layout.setSpacing(12)
        loc_layout.addWidget(BodyLabel(tr("rules.edit_location"), agents_card))
        self.global_radio = RadioButton(tr("rules.global"), agents_card)
        self.global_radio.setChecked(True)
        self.global_radio.clicked.connect(self._load_agents_md)
        loc_layout.addWidget(self.global_radio)
        self.project_radio = RadioButton(tr("rules.project"), agents_card)
        self.project_radio.clicked.connect(self._load_agents_md)
        loc_layout.addWidget(self.project_radio)
        loc_layout.addStretch()
        agents_layout.addLayout(loc_layout)

        # Path display
        self.path_label = CaptionLabel("", agents_card)
        agents_layout.addWidget(self.path_label)

        # Editor
        self.agents_edit = TextEdit(agents_card)
        self.agents_edit.setMinimumHeight(200)
        agents_layout.addWidget(self.agents_edit)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(8)
        save_btn = PrimaryPushButton(tr("rules.save_agents_md"), agents_card)
        save_btn.setFixedHeight(36)
        save_btn.clicked.connect(self._on_save_agents_md)
        btn_layout.addWidget(save_btn)

        reload_btn = PushButton(tr("rules.reload"), agents_card)
        reload_btn.setFixedHeight(36)
        reload_btn.clicked.connect(self._load_agents_md)
        btn_layout.addWidget(reload_btn)

        template_btn = PushButton(tr("rules.use_template"), agents_card)
        template_btn.setFixedHeight(36)
        template_btn.clicked.connect(self._use_template)
        btn_layout.addWidget(template_btn)

        btn_layout.addStretch()
        agents_layout.addLayout(btn_layout)

        self._layout.addStretch()

        # Initial loading
        self._load_agents_md()

    def _load_data(self):
        """Load Instructions list"""
        self.inst_list.clear()
        config = self.main_window.opencode_config or {}
        instructions = config.get("instructions", [])
        for path in instructions:
            self.inst_list.addItem(path)

    def _on_add_instruction(self):
        path = self.inst_path_edit.text().strip()
        if not path:
            self.show_warning(
                self.tr("common.info"), self.tr("common.please_enter_file_path")
            )
            return

        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        instructions = config.setdefault("instructions", [])
        if path not in instructions:
            instructions.append(path)
            self._load_data()
            self.inst_path_edit.setText("")

    def _on_delete_instruction(self):
        current = self.inst_list.currentItem()
        if not current:
            self.show_warning(
                tr("common.info"),
                tr("common.please_select_first", item=tr("skill.path")),
            )
            return

        path = current.text()
        config = self.main_window.opencode_config or {}
        instructions = config.get("instructions", [])
        if path in instructions:
            instructions.remove(path)
            self._load_data()

    def _on_save_instructions(self):
        self.main_window.save_opencode_config()
        self.show_success(tr("common.success"), tr("rules.instructions_saved"))

    def _get_agents_path(self) -> Path:
        if self.global_radio.isChecked():
            return ConfigPaths.get_config_base_dir() / tr("rules.agents_md")
        else:
            return Path.cwd() / tr("rules.agents_md")

    def _load_agents_md(self):
        path = self._get_agents_path()
        self.path_label.setText(f"{tr('rules.path_label')}: {path}")

        if path.exists():
            try:
                with open(path, "r", encoding="utf-8") as f:
                    content = f.read()
                self.agents_edit.setPlainText(content)
            except Exception as e:
                self.agents_edit.setPlainText(f"# {tr('rules.read_failed')}: {e}")
        else:
            self.agents_edit.setPlainText(tr("rules.agents_md_not_exist"))

    def _on_save_agents_md(self):
        path = self._get_agents_path()
        content = self.agents_edit.toPlainText()

        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            self.show_success(
                tr("common.success"),
                tr("rules.agents_md_saved", path=str(path)),
            )
        except Exception as e:
            self.show_error(tr("common.error"), tr("rules.save_failed", error=str(e)))

    def _use_template(self):
        template = """# Project Rules

This is a project-specific rules file for OpenCode.

## Project Structure
- `src/` - Source code
- `tests/` - Test files
- `docs/` - Documentation

## Code Standards
- Use TypeScript with strict mode enabled
- Follow existing code patterns
- Write tests for new features

## Conventions
- Use meaningful variable names
- Add comments for complex logic
- Keep functions small and focused
"""
        self.agents_edit.setPlainText(template)


# ==================== Compaction Page ====================
class CompactionPage(BasePage):
    """Context compaction configuration page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("compaction.title"), parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        # Info card
        desc_card = self.add_card(tr("compaction.card_title"))
        desc_layout = desc_card.layout()

        desc_layout.addWidget(
            BodyLabel(
                tr("compaction.description"),
                desc_card,
            )
        )

        # auto option
        self.auto_check = CheckBox(tr("compaction.auto_compress"), desc_card)
        self.auto_check.setChecked(True)
        desc_layout.addWidget(self.auto_check)

        # prune option
        self.prune_check = CheckBox(tr("compaction.prune_old_output"), desc_card)
        self.prune_check.setChecked(True)
        desc_layout.addWidget(self.prune_check)

        # Save button
        save_btn = PrimaryPushButton(tr("compaction.save_settings"), desc_card)
        save_btn.clicked.connect(self._on_save)
        desc_layout.addWidget(save_btn)

        # Config preview card
        preview_card = self.add_card(tr("compaction.preview"))
        preview_layout = preview_card.layout()

        self.preview_edit = TextEdit(preview_card)
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setMaximumHeight(150)
        preview_layout.addWidget(self.preview_edit)

        self._layout.addStretch()

        # Connect signals to update preview
        self.auto_check.stateChanged.connect(self._update_preview)
        self.prune_check.stateChanged.connect(self._update_preview)

    def _load_data(self):
        """Load Compaction configuration"""
        config = self.main_window.opencode_config or {}
        compaction = config.get("compaction", {})

        self.auto_check.setChecked(compaction.get("auto", True))
        self.prune_check.setChecked(compaction.get("prune", True))

        self._update_preview()

    def _update_preview(self):
        """Update config preview"""
        import json

        config = {
            "compaction": {
                "auto": self.auto_check.isChecked(),
                "prune": self.prune_check.isChecked(),
            }
        }
        self.preview_edit.setPlainText(json.dumps(config, indent=2, ensure_ascii=False))

    def _on_save(self):
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        config["compaction"] = {
            "auto": self.auto_check.isChecked(),
            "prune": self.prune_check.isChecked(),
        }

        self.main_window.save_opencode_config()
        self._update_preview()
        self.show_success(tr("common.success"), tr("compaction.settings_saved"))


# ==================== Monitoring Page ====================
class MonitorPage(BasePage):
    """Site/model availability and latency monitoring page"""

    result_ready = pyqtSignal(object)

    def __init__(self, main_window, parent=None):
        super().__init__(tr("monitor.title"), parent)
        self.title_label.hide()
        self.main_window = main_window
        # Monitoring data storage: target_id -> deque[MonitorResult]
        self._history: Dict[str, Deque[MonitorResult]] = {}
        # Monitoring target list
        self._targets: List[MonitorTarget] = []
        # Polling timer
        self._poll_timer: Optional[QTimer] = None
        # Polling status
        self._is_polling = False
        # Row index mapping
        self._row_index: Dict[str, int] = {}
        # Thread pool
        self._executor = ThreadPoolExecutor(max_workers=6)
        # Polling timeout control
        self._pending_targets: Dict[str, float] = {}
        self._timeout_timer: Optional[QTimer] = None
        self._request_timeout_sec = 15
        # Enable conversation latency test - disabled by default, must be started manually
        self._chat_test_enabled = False
        self._setup_ui()
        self._load_targets()
        # Auto-start polling (Ping detection always runs; conversation latency test is controlled by button)
        self._start_polling()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)
        self.result_ready.connect(self._on_single_result)

    def _on_config_changed(self):
        """Reload targets on configuration change"""
        self._load_targets()
        self._refresh_ui()

    def _toggle_chat_test(self):
        """Toggle conversation latency test state - Start/Stop button (controls only conversation latency, not other monitoring)"""
        self._chat_test_enabled = not self._chat_test_enabled
        if self._chat_test_enabled:
            # Start conversation latency test
            self.monitor_toggle_btn.setText(tr("monitor.stop_monitoring"))
            self.monitor_toggle_btn.setIcon(FIF.PAUSE)
            self.monitor_toggle_btn.setToolTip(tr("monitor.stop_tooltip"))
        else:
            # Stop conversation latency test
            self.monitor_toggle_btn.setText(tr("monitor.start_monitoring"))
            self.monitor_toggle_btn.setIcon(FIF.PLAY)
            self.monitor_toggle_btn.setToolTip(tr("monitor.start_tooltip"))
        # Immediately execute one detection to reflect state change
        self._do_poll()

    def _stop_polling(self):
        """Stop polling"""
        if self._poll_timer:
            self._poll_timer.stop()
        if self._timeout_timer:
            self._timeout_timer.stop()
        self._is_polling = False
        self.poll_status_label.setText("")

    def _setup_ui(self):
        """Build monitoring page UI"""
        self._build_compact_summary()
        self._build_table()

    def _build_compact_summary(self):
        """Build summary section - compact card-style design"""
        wrapper = QWidget(self)
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(0, 8, 0, 8)
        wrapper_layout.setSpacing(8)

        # First row: summary cards
        stats_row = QHBoxLayout()
        stats_row.setSpacing(8)

        # Store card references for theme-switching updates
        self._stat_cards: List[QFrame] = []
        self._stat_labels: List[CaptionLabel] = []

        # Summary card style
        def create_stat_card(icon, label_text, value_text, color="#58a6ff"):
            card = QFrame()
            card.setFrameShape(QFrame.StyledPanel)
            card.setFixedSize(95, 50)
            self._stat_cards.append(card)

            layout = QVBoxLayout(card)
            layout.setContentsMargins(8, 4, 8, 4)
            layout.setSpacing(2)

            # Value row (with icons)
            value_row = QHBoxLayout()
            value_row.setSpacing(4)

            icon_label = QLabel()
            icon_label.setPixmap(icon.icon().pixmap(12, 12))
            value_row.addWidget(icon_label)

            value = StrongBodyLabel(value_text)
            value.setStyleSheet(f"color: {color}; font-size: 14px;")
            value_row.addWidget(value)
            value_row.addStretch()
            layout.addLayout(value_row)

            # Label
            label = CaptionLabel(label_text)
            label.setStyleSheet("font-size: 10px;")
            self._stat_labels.append(label)
            layout.addWidget(label)

            return card, value

        # Availability
        card, self.availability_value = create_stat_card(
            FIF.ACCEPT, tr("monitor.availability_rate"), "—", "#3fb950"
        )
        stats_row.addWidget(card)

        # Exception count
        card, self.error_count_value = create_stat_card(
            FIF.CANCEL, tr("monitor.error_count"), "0", "#f85149"
        )
        stats_row.addWidget(card)

        # Conversation latency
        card, self.chat_latency_value = create_stat_card(
            FIF.CHAT, tr("monitor.chat_latency"), "—", "#58a6ff"
        )
        stats_row.addWidget(card)

        # Ping latency
        card, self.ping_latency_value = create_stat_card(
            FIF.WIFI, tr("monitor.ping"), "—", "#58a6ff"
        )
        stats_row.addWidget(card)

        # Target count
        card, self.target_count_value = create_stat_card(
            FIF.TAG, tr("monitor.target_count"), "0", "#e6edf3"
        )
        stats_row.addWidget(card)

        # Last detection
        card, self.last_checked_value = create_stat_card(
            FIF.HISTORY, tr("monitor.last_checked_short"), "—", "#7d8590"
        )
        card.setFixedSize(110, 50)
        stats_row.addWidget(card)

        # Apply initial theme style
        self._apply_stat_card_theme()

        stats_row.addStretch()

        # Place buttons and status on the right side of the stats row
        self.manual_check_btn = PrimaryPushButton(
            FIF.SYNC, tr("monitor.check"), wrapper
        )
        self.manual_check_btn.setFixedSize(80, 32)
        self.manual_check_btn.clicked.connect(self._do_poll)
        stats_row.addWidget(self.manual_check_btn)

        # Start/Stop button — defaults to "Start"
        self.monitor_toggle_btn = PushButton(FIF.PLAY, tr("monitor.start"), wrapper)
        self.monitor_toggle_btn.setFixedSize(80, 32)
        self.monitor_toggle_btn.setToolTip(tr("monitor.toggle_tooltip"))
        self.monitor_toggle_btn.clicked.connect(self._toggle_chat_test)
        stats_row.addWidget(self.monitor_toggle_btn)

        self.poll_status_label = CaptionLabel("", wrapper)
        self.poll_status_label.setStyleSheet("color: #f0883e; font-weight: bold;")
        self.poll_status_label.setMinimumWidth(50)
        stats_row.addWidget(self.poll_status_label)

        wrapper_layout.addLayout(stats_row)
        self._layout.addWidget(wrapper)

    def _build_table(self):
        """Build detail table"""
        # Add directly to page, no card wrapper, consistent with other pages
        self.detail_table = TableWidget(self)
        self.detail_table.setContentsMargins(0, 0, 0, 0)
        self.detail_table.setViewportMargins(0, 0, 0, 0)
        self.detail_table.setColumnCount(7)
        self.detail_table.setHorizontalHeaderLabels(
            [
                tr("monitor.model_provider"),
                tr("monitor.status"),
                tr("monitor.availability_rate"),
                tr("monitor.chat_latency"),
                tr("monitor.ping_latency"),
                tr("monitor.last_check"),
                tr("monitor.history"),
            ]
        )
        header = self.detail_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 90)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 96)
        header.setSectionResizeMode(3, QHeaderView.Fixed)
        header.resizeSection(3, 120)
        header.setSectionResizeMode(4, QHeaderView.Fixed)
        header.resizeSection(4, 120)
        header.setSectionResizeMode(5, QHeaderView.Fixed)
        header.resizeSection(5, 100)
        header.setSectionResizeMode(6, QHeaderView.Fixed)
        header.resizeSection(6, 200)
        self.detail_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.detail_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.detail_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.detail_table.verticalHeader().setDefaultSectionSize(32)
        self._layout.addWidget(self.detail_table, 1)

    def _load_targets(self):
        """Load monitoring targets from config"""
        self._targets.clear()
        config = self.main_window.opencode_config or {}
        providers = config.get("provider", {})

        for provider_key, provider_data in providers.items():
            if not isinstance(provider_data, dict):
                continue
            provider_name = provider_data.get("name", provider_key)
            options = provider_data.get("options", {})
            base_url = _safe_base_url(
                options.get("baseURL", "") or provider_data.get("baseURL", "")
            )
            api_key_raw = options.get("apiKey", "") or provider_data.get("apiKey", "")
            api_key = _resolve_env_value(api_key_raw) if api_key_raw else ""

            models = provider_data.get("models", {})
            for model_id, model_data in models.items():
                if not isinstance(model_data, dict):
                    continue
                model_name = model_data.get("name", model_id)
                target = MonitorTarget(
                    provider_key=provider_key,
                    provider_name=provider_name,
                    base_url=base_url,
                    api_key=api_key,
                    model_id=model_id,
                    model_name=model_name,
                )
                self._targets.append(target)
                # Initialize history
                if target.target_id not in self._history:
                    self._history[target.target_id] = deque(
                        maxlen=MONITOR_HISTORY_LIMIT
                    )

        self._refresh_ui()

    def _start_polling(self):
        """Start polling timer"""
        if self._poll_timer is None:
            self._poll_timer = QTimer(self)
            self._poll_timer.timeout.connect(self._do_poll)
        self._poll_timer.start(MONITOR_POLL_INTERVAL_MS)
        # Execute once immediately
        QTimer.singleShot(200, self._do_poll)

    def _do_poll(self):
        """Perform one polling round (concurrent requests)"""
        if self._is_polling:
            return
        if not self._targets:
            self.poll_status_label.setText(tr("monitor.no_targets"))
            return
        self._is_polling = True
        self.poll_status_label.setText(tr("monitor.checking"))
        self._mark_all_pending()

        self._pending_targets = {t.target_id: time.time() for t in self._targets}
        self._start_timeout_timer()

        remaining = len(self._targets)
        if remaining == 0:
            self._is_polling = False
            self.poll_status_label.setText("")
            return

        def _done_callback(target_id: str, future):
            nonlocal remaining
            try:
                result = future.result()
            except Exception as e:
                result = MonitorResult(
                    target_id=target_id,
                    status="error",
                    latency_ms=None,
                    ping_ms=None,
                    checked_at=datetime.now(),
                    message=str(e)[:50],
                )
            if target_id in self._pending_targets:
                self._pending_targets.pop(target_id, None)
            self.result_ready.emit(result)
            remaining -= 1
            if remaining == 0:
                QTimer.singleShot(0, self._on_poll_done)

        # Prevent blocking
        QTimer.singleShot(60000, self._on_poll_done)

        for target in self._targets:
            future = self._executor.submit(self._check_target, target)
            future.add_done_callback(
                lambda f, tid=target.target_id: _done_callback(tid, f)
            )

    def _on_poll_done(self):
        """Polling completed"""
        self._is_polling = False
        self.poll_status_label.setText("")
        self._stop_timeout_timer()
        self._refresh_summary()

    def _start_timeout_timer(self):
        """Start timeout detection timer"""
        if self._timeout_timer is None:
            self._timeout_timer = QTimer(self)
            self._timeout_timer.timeout.connect(self._check_pending_timeouts)
        self._timeout_timer.start(1000)

    def _stop_timeout_timer(self):
        """Stop timeout detection timer"""
        if self._timeout_timer is not None:
            self._timeout_timer.stop()

    def _check_pending_timeouts(self):
        """Check and mark timed-out requests"""
        if not self._pending_targets:
            return
        now_ts = time.time()
        timed_out = [
            tid
            for tid, start_ts in self._pending_targets.items()
            if now_ts - start_ts > self._request_timeout_sec
        ]
        for tid in timed_out:
            self._pending_targets.pop(tid, None)
            result = MonitorResult(
                target_id=tid,
                status="error",
                latency_ms=None,
                ping_ms=None,
                checked_at=datetime.now(),
                message="Request timeout",
            )
            self._on_single_result(result)
        if not self._pending_targets:
            self._on_poll_done()

    def _on_single_result(self, result: MonitorResult):
        """Process single result and refresh row immediately"""
        history = self._history.get(result.target_id)
        if history is not None:
            history.append(result)
        self._update_table_row(result.target_id)

    def _mark_all_pending(self):
        """Mark all rows as pending detection"""
        for target in self._targets:
            self._update_table_row(target.target_id, pending=True)

    def _refresh_summary(self):
        """Refresh summary statistics"""
        # Compute statistics
        total_availability = []
        total_chat_latency = []
        total_ping_latency = []
        error_count = 0
        last_checked: Optional[datetime] = None

        for target in self._targets:
            history = self._history.get(target.target_id, deque())
            if history:
                avail = _calc_availability(history)
                if avail is not None:
                    total_availability.append(avail)
                latest = history[-1]
                if latest.latency_ms is not None:
                    total_chat_latency.append(latest.latency_ms)
                if latest.ping_ms is not None:
                    total_ping_latency.append(latest.ping_ms)
                if latest.status in ("failed", "error"):
                    error_count += 1
                if last_checked is None or latest.checked_at > last_checked:
                    last_checked = latest.checked_at

        # Availability — color-coded by value
        if total_availability:
            avg_avail = sum(total_availability) / len(total_availability)
            self.availability_value.setText(f"{avg_avail:.1f}%")
            if avg_avail >= 90:
                color = "#3fb950"  # Green
            elif avg_avail >= 70:
                color = "#f0883e"  # Orange
            else:
                color = "#f85149"  # Red
            self.availability_value.setStyleSheet(f"color: {color}; font-size: 14px;")
        else:
            self.availability_value.setText("—")
            self.availability_value.setStyleSheet("color: #7d8590; font-size: 14px;")

        # Chat latency — color-coded by value
        if total_chat_latency:
            avg_chat = sum(total_chat_latency) // len(total_chat_latency)
            self.chat_latency_value.setText(f"{avg_chat}ms")
            if avg_chat <= 1000:
                color = "#3fb950"  # Green if ≤ 1s
            elif avg_chat <= 3000:
                color = "#58a6ff"  # Blue <= 3s
            elif avg_chat <= 6000:
                color = "#f0883e"  # Orange <= 6s
            else:
                color = "#f85149"  # Red > 6s
            self.chat_latency_value.setStyleSheet(f"color: {color}; font-size: 14px;")
        else:
            self.chat_latency_value.setText("—")
            self.chat_latency_value.setStyleSheet("color: #7d8590; font-size: 14px;")

        # Ping latency - color-coded by value
        if total_ping_latency:
            avg_ping = sum(total_ping_latency) // len(total_ping_latency)
            self.ping_latency_value.setText(f"{avg_ping}ms")
            if avg_ping <= 100:
                color = "#3fb950"  # Green <= 100ms
            elif avg_ping <= 300:
                color = "#58a6ff"  # Blue <= 300ms
            elif avg_ping <= 500:
                color = "#f0883e"  # Orange <= 500ms
            else:
                color = "#f85149"  # Red > 500ms
            self.ping_latency_value.setStyleSheet(f"color: {color}; font-size: 14px;")
        else:
            self.ping_latency_value.setText("—")
            self.ping_latency_value.setStyleSheet("color: #7d8590; font-size: 14px;")

        # Error count - color-coded by value
        self.error_count_value.setText(str(error_count))
        if error_count == 0:
            self.error_count_value.setStyleSheet("color: #3fb950; font-size: 14px;")
        elif error_count <= 2:
            self.error_count_value.setStyleSheet("color: #f0883e; font-size: 14px;")
        else:
            self.error_count_value.setStyleSheet("color: #f85149; font-size: 14px;")

        if last_checked:
            self.last_checked_value.setText(last_checked.strftime("%H:%M:%S"))
        else:
            self.last_checked_value.setText("—")

    def _check_target(self, target: MonitorTarget) -> MonitorResult:
        """Check availability and latency of a single target"""
        checked_at = datetime.now()
        origin = _extract_origin(target.base_url)

        # Ping detection
        ping_ms = _measure_ping(origin) if origin else None

        # Chat latency detection
        latency_ms: Optional[int] = None
        status = "no_config"
        message = ""

        if not getattr(self, "_chat_test_enabled", True):
            # Chat test paused; status determined by Ping result
            if not target.base_url:
                message = "baseURL not configured"
            elif ping_ms is not None:
                status = "operational"
                message = "Chat test paused (Ping OK)"
            elif origin:
                status = "error"
                message = "Ping failed"
            else:
                status = "no_config"
                message = "No valid host configured"
        elif not target.base_url:
            message = "baseURL not configured"
        elif not target.api_key:
            message = "apiKey not configured"
        else:
            # Send minimal request
            try:
                url = _build_chat_url(target.base_url)
                if not url:
                    raise ValueError("Invalid baseURL")
                payload = json.dumps(
                    {
                        "model": target.model_id,
                        "messages": [{"role": "user", "content": "hi"}],
                        "max_tokens": 1,
                    }
                ).encode("utf-8")
                req = urllib.request.Request(
                    url,
                    data=payload,
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {target.api_key}",
                    },
                    method="POST",
                )
                start = time.time()
                with urllib.request.urlopen(req, timeout=30) as resp:
                    resp.read()
                latency_ms = int((time.time() - start) * 1000)
                if latency_ms <= DEGRADED_THRESHOLD_MS:
                    status = "operational"
                    message = "OK"
                else:
                    status = "degraded"
                    message = f"High latency ({latency_ms}ms)"
            except urllib.error.HTTPError as e:
                status = "failed"
                message = "Authentication failed" if e.code in (401, 403) else f"HTTP {e.code}"
            except urllib.error.URLError as e:
                status = "error"
                message = f"Connection failed: {e.reason}"
            except Exception as e:
                status = "error"
                message = str(e)[:50]

        return MonitorResult(
            target_id=target.target_id,
            status=status,
            latency_ms=latency_ms,
            ping_ms=ping_ms,
            checked_at=checked_at,
            message=message,
        )

    def _apply_stat_card_theme(self):
        """Theme style for the statistics card"""
        if isDarkTheme():
            card_style = """
                QFrame {
                    background-color: #161b22;
                    border: 1px solid #30363d;
                    border-radius: 6px;
                }
            """
            label_color = "#7d8590"
        else:
            card_style = """
                QFrame {
                    background-color: #ffffff;
                    border: 1px solid #d0d7de;
                    border-radius: 6px;
                }
            """
            label_color = "#57606a"

        for card in self._stat_cards:
            card.setStyleSheet(card_style)

        for label in self._stat_labels:
            label.setStyleSheet(f"color: {label_color}; font-size: 10px;")

    def _refresh_ui(self):
        """Refresh all UI components"""
        # Update target count
        self.target_count_value.setText(str(len(self._targets)))
        self._refresh_summary()
        self._update_table()

    def _build_history_bar(self, history: Deque[MonitorResult]) -> QWidget:
        """Build history bar widget"""
        container = QWidget(self)
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)

        max_points = 24
        points = list(history)[-max_points:]
        if not points:
            points = []

        for _ in range(max_points - len(points)):
            points.insert(
                0, MonitorResult("", "no_config", None, None, datetime.now(), "")
            )

        for item in points:
            color = STATUS_COLORS.get(item.status, "#9AA4B2")
            block = QLabel(container)
            block.setFixedSize(6, 10)
            block.setStyleSheet(f"background: {color}; border-radius: 1px;")
            block.setToolTip(
                f"{tr(STATUS_LABELS.get(item.status, 'monitor.status_error'))}: {item.checked_at.strftime('%H:%M:%S')}"
            )
            layout.addWidget(block)

        return container

    def _update_table(self):
        """Update details table"""
        self.detail_table.setRowCount(0)

        self._row_index.clear()
        for target in self._targets:
            history = self._history.get(target.target_id, deque())
            row = self.detail_table.rowCount()
            self.detail_table.insertRow(row)
            self._row_index[target.target_id] = row

            # Target name
            target_name = f"{target.provider_name}/{target.model_name}"
            self.detail_table.setItem(row, 0, QTableWidgetItem(target_name))

            self._fill_row_from_history(row, history)

    def _update_table_row(self, target_id: str, pending: bool = False):
        """Update single row by target_id"""
        row = self._row_index.get(target_id)
        if row is None:
            return
        history = self._history.get(target_id, deque())
        self._fill_row_from_history(row, history, pending=pending)

    def _fill_row_from_history(
        self,
        row: int,
        history: Deque[MonitorResult],
        pending: bool = False,
    ) -> None:
        """Fill table row"""
        if pending:
            status_item = QTableWidgetItem(f"● {tr('monitor.checking')}")
            status_item.setForeground(QColor("#9AA4B2"))
            self.detail_table.setItem(row, 1, status_item)
            self.detail_table.setItem(row, 2, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 3, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 4, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 5, QTableWidgetItem("—"))
            self.detail_table.setCellWidget(row, 6, self._build_history_bar(history))
            self.detail_table.update()
            return

        if history:
            latest = history[-1]
            # Status
            status_label = tr(STATUS_LABELS.get(latest.status, "monitor.status_error"))
            status_item = QTableWidgetItem(f"● {status_label}")
            status_item.setForeground(
                QColor(STATUS_COLORS.get(latest.status, "#9AA4B2"))
            )
            status_item.setToolTip(latest.message)
            self.detail_table.setItem(row, 1, status_item)

            # Availability — color-coded by value
            avail = _calc_availability(history)
            avail_item = QTableWidgetItem(f"{avail:.1f}%" if avail is not None else "—")
            if avail is not None:
                if avail >= 90:
                    avail_item.setForeground(QColor("#3fb950"))
                elif avail >= 70:
                    avail_item.setForeground(QColor("#f0883e"))
                else:
                    avail_item.setForeground(QColor("#f85149"))
            self.detail_table.setItem(row, 2, avail_item)

            # Chat latency — color-coded by value
            chat_item = QTableWidgetItem(_format_latency(latest.latency_ms))
            if latest.latency_ms is not None:
                if latest.latency_ms <= 1000:
                    chat_item.setForeground(QColor("#3fb950"))
                elif latest.latency_ms <= 3000:
                    chat_item.setForeground(QColor("#58a6ff"))
                elif latest.latency_ms <= 6000:
                    chat_item.setForeground(QColor("#f0883e"))
                else:
                    chat_item.setForeground(QColor("#f85149"))
            self.detail_table.setItem(row, 3, chat_item)

            # Ping latency - color-coded by value
            ping_item = QTableWidgetItem(_format_latency(latest.ping_ms))
            if latest.ping_ms is not None:
                if latest.ping_ms <= 100:
                    ping_item.setForeground(QColor("#3fb950"))
                elif latest.ping_ms <= 300:
                    ping_item.setForeground(QColor("#58a6ff"))
                elif latest.ping_ms <= 500:
                    ping_item.setForeground(QColor("#f0883e"))
                else:
                    ping_item.setForeground(QColor("#f85149"))
            self.detail_table.setItem(row, 4, ping_item)

            # Last check
            self.detail_table.setItem(
                row, 5, QTableWidgetItem(latest.checked_at.strftime("%H:%M:%S"))
            )

            # History bar
            self.detail_table.setCellWidget(row, 6, self._build_history_bar(history))
        else:
            # No data
            self.detail_table.setItem(row, 1, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 2, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 3, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 4, QTableWidgetItem("—"))
            self.detail_table.setItem(row, 5, QTableWidgetItem("—"))
            self.detail_table.setCellWidget(row, 6, self._build_history_bar(deque()))

        self.detail_table.update()


class JsonTomlHighlighter(QSyntaxHighlighter):
    """JSON/TOML syntax highlighting"""

    def __init__(self, document, is_dark: bool, prefer_toml: bool = False):
        super().__init__(document)
        self._is_dark = is_dark
        self._prefer_toml = prefer_toml
        self._rules = []
        self._init_rules()

    def _make_format(self, color: QColor, bold: bool = False) -> QTextCharFormat:
        fmt = QTextCharFormat()
        fmt.setForeground(color)
        if bold:
            fmt.setFontWeight(QFont.Bold)
        return fmt

    def _init_rules(self) -> None:
        if self._is_dark:
            key_color = QColor("#7AA2F7")
            string_color = QColor("#9ECE6A")
            number_color = QColor("#E0AF68")
            boolean_color = QColor("#7DCFFF")
            null_color = QColor("#F7768E")
            bracket_level_colors = [
                QColor("#C0CAF5"),
                QColor("#B4F9F8"),
                QColor("#BB9AF7"),
                QColor("#F7768E"),
            ]
            section_color = QColor("#FF9E64")
        else:
            key_color = QColor("#1F4AA1")
            string_color = QColor("#1A7F37")
            number_color = QColor("#B26A00")
            boolean_color = QColor("#006D77")
            null_color = QColor("#B00020")
            bracket_level_colors = [
                QColor("#4B4B4B"),
                QColor("#0077B6"),
                QColor("#6A4C93"),
                QColor("#9B2226"),
            ]
            section_color = QColor("#A65D00")

        self._bracket_colors = bracket_level_colors

        string_fmt = self._make_format(string_color)
        number_fmt = self._make_format(number_color)
        boolean_fmt = self._make_format(boolean_color, bold=True)
        null_fmt = self._make_format(null_color, bold=True)
        key_fmt = self._make_format(key_color, bold=True)
        section_fmt = self._make_format(section_color, bold=True)

        def add_rule(pattern: str, fmt: QTextCharFormat, flags=None) -> None:
            regex = QRegularExpression(pattern)
            if flags:
                regex.setPatternOptions(flags)
            self._rules.append((regex, fmt))

        add_rule(r'"[^"\\]*(?:\\.[^"\\]*)*"', string_fmt)
        add_rule(r"'[^'\\]*(?:\\.[^'\\]*)*'", string_fmt)
        add_rule(r"\b-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?\b", number_fmt)
        add_rule(
            r"\b(true|false)\b", boolean_fmt, QRegularExpression.CaseInsensitiveOption
        )
        add_rule(r"\b(null|none)\b", null_fmt, QRegularExpression.CaseInsensitiveOption)
        add_rule(r'"[^"\\]*(?:\\.[^"\\]*)*"(?=\s*[:=])', key_fmt)
        add_rule(r"'[^'\\]*(?:\\.[^'\\]*)*'(?=\s*=)", key_fmt)
        add_rule(r"\b[A-Za-z0-9_\-\.]+(?=\s*=)", key_fmt)
        add_rule(r"^\s*\[[^\]]+\]", section_fmt)

        # Bracket level coloring: level determined by character prefix (max 4 levels)
        for level, color in enumerate(bracket_level_colors, start=1):
            prefix = r"[^\{\}\[\]\(\)]*" * (level - 1)
            add_rule(rf"{prefix}[\{{\[\(]", self._make_format(color))
            add_rule(rf"{prefix}[\}}\]\)]", self._make_format(color))

    def highlightBlock(self, text: str) -> None:
        for regex, fmt in self._rules:
            it = regex.globalMatch(text)
            while it.hasNext():
                match = it.next()
                start = match.capturedStart()
                length = match.capturedLength()
                if start >= 0 and length > 0:
                    self.setFormat(start, length, fmt)

        # Character-by-character processing for bracket level coloring
        if not text:
            return
        depth = self.previousBlockState()
        if depth < 0:
            depth = 0
        colors = self._bracket_colors or []
        color_count = len(colors)
        if color_count == 0:
            return

        for i, ch in enumerate(text):
            if ch in "{[(":
                depth += 1
                color = colors[(depth - 1) % color_count]
                self.setFormat(i, 1, self._make_format(color))
            elif ch in "}])":
                color = colors[(depth - 1) % color_count] if depth > 0 else colors[0]
                self.setFormat(i, 1, self._make_format(color))
                if depth > 0:
                    depth -= 1

        self.setCurrentBlockState(depth)


def _find_matching_bracket(text: str, index: int) -> Optional[int]:
    if index < 0 or index >= len(text):
        return None
    pairs = {"(": ")", ")": "(", "[": "]", "]": "[", "{": "}", "}": "{"}
    char = text[index]
    if char not in pairs:
        return None
    if char in "([{":
        target = pairs[char]
        depth = 0
        for i in range(index + 1, len(text)):
            current = text[i]
            if current == char:
                depth += 1
            elif current == target:
                if depth == 0:
                    return i
                depth -= 1
        return None
    target = pairs[char]
    depth = 0
    for i in range(index - 1, -1, -1):
        current = text[i]
        if current == char:
            depth += 1
        elif current == target:
            if depth == 0:
                return i
            depth -= 1
    return None


def apply_bracket_match_highlight(text_edit: QTextEdit, is_dark: bool) -> None:
    text = text_edit.toPlainText()
    if not text:
        text_edit.setExtraSelections([])
        return

    cursor = text_edit.textCursor()
    pos = cursor.position()
    candidates = [pos - 1, pos]
    match_index = None
    active_index = None
    for idx in candidates:
        if 0 <= idx < len(text) and text[idx] in "()[]{}":
            active_index = idx
            match_index = _find_matching_bracket(text, idx)
            if match_index is not None:
                break

    if active_index is None or match_index is None:
        text_edit.setExtraSelections([])
        return

    fmt = QTextCharFormat()
    if is_dark:
        fmt.setBackground(QColor(255, 255, 255, 50))
    else:
        fmt.setBackground(QColor(0, 0, 0, 35))
    fmt.setFontWeight(QFont.Bold)

    selections = []
    for idx in (active_index, match_index):
        sel = QTextEdit.ExtraSelection()
        sel.format = fmt
        sel_cursor = text_edit.textCursor()
        sel_cursor.setPosition(idx)
        sel_cursor.movePosition(QTextCursor.Right, QTextCursor.KeepAnchor, 1)
        sel.cursor = sel_cursor
        selections.append(sel)

    text_edit.setExtraSelections(selections)


# ==================== Syntax Highlighter ====================
class ConfigSyntaxHighlighter(QSyntaxHighlighter):
    """Configuration file syntax highlighter - supports JSON/TOML/ENV formats"""

    def __init__(self, parent=None, language: str = "json"):
        super().__init__(parent)
        self.language = language
        self._setup_formats()
        self._setup_rules()

    def _setup_formats(self):
        """Set highlight formats"""
        # Detect dark theme
        is_dark = isDarkTheme()

        # String format (green)
        self.string_format = QTextCharFormat()
        self.string_format.setForeground(
            QColor("#98C379") if is_dark else QColor("#50A14F")
        )

        # Number format (orange)
        self.number_format = QTextCharFormat()
        self.number_format.setForeground(
            QColor("#D19A66") if is_dark else QColor("#986801")
        )

        # Keyword format (purple) - true/false/null
        self.keyword_format = QTextCharFormat()
        self.keyword_format.setForeground(
            QColor("#C678DD") if is_dark else QColor("#A626A4")
        )

        # Key name format (blue)
        self.key_format = QTextCharFormat()
        self.key_format.setForeground(
            QColor("#61AFEF") if is_dark else QColor("#4078F2")
        )

        # Comment format (gray)
        self.comment_format = QTextCharFormat()
        self.comment_format.setForeground(
            QColor("#5C6370") if is_dark else QColor("#A0A1A7")
        )
        self.comment_format.setFontItalic(True)

        # Bracket format (yellow)
        self.bracket_format = QTextCharFormat()
        self.bracket_format.setForeground(
            QColor("#E5C07B") if is_dark else QColor("#C18401")
        )

        # Equals/colon format (white/black)
        self.operator_format = QTextCharFormat()
        self.operator_format.setForeground(
            QColor("#ABB2BF") if is_dark else QColor("#383A42")
        )

    def _setup_rules(self):
        """Set highlighting rules"""
        self.rules = []

        if self.language == "json":
            # JSON key name "key":
            self.rules.append((r'"[^"]*"\s*:', self.key_format))
            # JSON string value
            self.rules.append((r':\s*"[^"]*"', self.string_format))
            # Number
            self.rules.append((r"\b-?\d+\.?\d*\b", self.number_format))
            # Keyword
            self.rules.append((r"\b(true|false|null)\b", self.keyword_format))
            # Bracket
            self.rules.append((r"[\[\]{}]", self.bracket_format))

        elif self.language == "toml":
            # TOML comment
            self.rules.append((r"#.*$", self.comment_format))
            # TOML section name [section]
            self.rules.append((r"\[[\w.]+\]", self.key_format))
            # TOML key name
            self.rules.append((r"^[\w_]+\s*=", self.key_format))
            # TOML string
            self.rules.append((r'"[^"]*"', self.string_format))
            # Number
            self.rules.append((r"\b-?\d+\.?\d*\b", self.number_format))
            # Keyword
            self.rules.append((r"\b(true|false)\b", self.keyword_format))

        elif self.language == "env":
            # ENV comment
            self.rules.append((r"#.*$", self.comment_format))
            # ENV key name
            self.rules.append((r"^[A-Z_][A-Z0-9_]*(?==)", self.key_format))
            # ENV value
            self.rules.append((r"=.*$", self.string_format))

    def highlightBlock(self, text: str):
        """Highlight text block"""
        for pattern, fmt in self.rules:
            for match in re.finditer(pattern, text, re.MULTILINE):
                start = match.start()
                length = match.end() - start
                self.setFormat(start, length, fmt)


# ==================== CLI Export Page ====================
class CLIExportPage(BasePage):
    """CLI Tool Export Page - Export OpenCode configuration to Claude Code, Codex CLI, Gemini CLI"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("cli_export.title"), parent)
        self.main_window = main_window
        self.export_manager = CLIExportManager()
        self._selected_provider = None
        self._selected_provider_name = None
        # Claude has 4 model fields
        self._claude_models = {
            "main": "",  # ANTHROPIC_MODEL
            "haiku": "",  # ANTHROPIC_DEFAULT_HAIKU_MODEL
            "sonnet": "",  # ANTHROPIC_DEFAULT_SONNET_MODEL
            "opus": "",  # ANTHROPIC_DEFAULT_OPUS_MODEL
        }
        self._selected_models = {"claude": "", "codex": "", "gemini": ""}
        self._cli_status = {}  # Cache CLI status
        self._use_common_config = {"codex": False, "gemini": False}
        self._common_config_snippets = {"codex": "", "gemini": ""}
        self._highlighters = {}  # Syntax highlighter cache
        self._setup_ui_v2()
        # Delayed CLI status refresh to avoid blocking during initialization
        QTimer.singleShot(100, self._refresh_cli_status)
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh page on config change"""
        self._refresh_providers()
        self._refresh_cli_status()
        self._update_preview()

    def _setup_ui_v2(self):
        """Set up UI layout - compact tab design"""
        # ===== Top Section: Title + Provider Selection + CLI Status =====
        top_card = self.add_card("")
        top_layout = top_card.layout()

        # Intro text
        intro_label = CaptionLabel(
            tr("cli_export.description"),
            top_card,
        )
        intro_label.setStyleSheet("color: #888; margin-bottom: 4px;")
        top_layout.addWidget(intro_label)

        # Provider selection row + CLI status
        provider_row = QHBoxLayout()
        provider_row.setSpacing(12)

        provider_label = BodyLabel("Provider:", top_card)
        provider_row.addWidget(provider_label)

        self.provider_combo = ComboBox(top_card)
        self.provider_combo.setFixedWidth(180)
        self.provider_combo.setFixedHeight(32)
        self.provider_combo.currentTextChanged.connect(self._on_provider_changed)
        provider_row.addWidget(self.provider_combo)

        # Configuration status
        self.config_status_label = BodyLabel("", top_card)
        provider_row.addWidget(self.config_status_label)

        self.fix_config_btn = PushButton(FIF.EDIT, tr("cli_export.fix"), top_card)
        self.fix_config_btn.setFixedHeight(28)
        self.fix_config_btn.clicked.connect(self._go_to_provider_edit)
        self.fix_config_btn.setVisible(False)
        provider_row.addWidget(self.fix_config_btn)

        provider_row.addStretch()

        # CLI status label (compact display)
        cli_label = CaptionLabel("CLI:", top_card)
        provider_row.addWidget(cli_label)

        self.claude_chip = QLabel("Claude ...", top_card)
        self.claude_chip.setStyleSheet(
            "padding: 2px 6px; border-radius: 8px; background: rgba(128,128,128,0.2); font-size: 11px;"
        )
        provider_row.addWidget(self.claude_chip)

        self.codex_chip = QLabel("Codex ...", top_card)
        self.codex_chip.setStyleSheet(
            "padding: 2px 6px; border-radius: 8px; background: rgba(128,128,128,0.2); font-size: 11px;"
        )
        provider_row.addWidget(self.codex_chip)

        self.gemini_chip = QLabel("Gemini ...", top_card)
        self.gemini_chip.setStyleSheet(
            "padding: 2px 6px; border-radius: 8px; background: rgba(128,128,128,0.2); font-size: 11px;"
        )
        provider_row.addWidget(self.gemini_chip)

        refresh_btn = ToolButton(FIF.SYNC, top_card)
        refresh_btn.setToolTip(tr("cli_export.refresh_detection"))
        refresh_btn.clicked.connect(self._refresh_cli_status)
        provider_row.addWidget(refresh_btn)

        top_layout.addLayout(provider_row)

        # ===== Main Tab: Grouped by CLI Tool =====
        main_card = self.add_card("")
        main_layout = main_card.layout()

        # Main tab switch
        self.main_pivot = Pivot(main_card)
        self.main_pivot.addItem(
            routeKey="claude", text=tr("cli_export.tab_claude_code")
        )
        self.main_pivot.addItem(routeKey="codex", text=tr("cli_export.tab_codex"))
        self.main_pivot.addItem(routeKey="gemini", text=tr("cli_export.tab_gemini"))
        self.main_pivot.setCurrentItem("claude")
        self.main_pivot.currentItemChanged.connect(self._on_main_tab_changed)
        main_layout.addWidget(self.main_pivot)

        # Stacked widget
        self.main_stack = QStackedWidget(main_card)

        # Claude tab
        self.claude_tab = self._create_claude_tab_widget(main_card)
        self.main_stack.addWidget(self.claude_tab)

        # Codex tab
        self.codex_tab = self._create_codex_tab_widget(main_card)
        self.main_stack.addWidget(self.codex_tab)

        # Gemini tab
        self.gemini_tab = self._create_gemini_tab_widget(main_card)
        self.main_stack.addWidget(self.gemini_tab)

        main_layout.addWidget(self.main_stack, 1)

        # ===== Bottom Action Bar =====
        bottom_row = QHBoxLayout()
        bottom_row.setSpacing(12)

        self.batch_export_btn = PrimaryPushButton(
            FIF.SEND, tr("cli_export.batch_export_all"), main_card
        )
        self.batch_export_btn.clicked.connect(self._on_batch_export)
        bottom_row.addWidget(self.batch_export_btn)

        bottom_row.addStretch()

        self.backup_info_label = CaptionLabel(
            tr("cli_export.latest_backup_none"), main_card
        )
        bottom_row.addWidget(self.backup_info_label)

        view_backup_btn = PushButton(
            FIF.FOLDER, tr("cli_export.view_backup"), main_card
        )
        view_backup_btn.clicked.connect(self._view_backups)
        bottom_row.addWidget(view_backup_btn)

        restore_btn = PushButton(
            FIF.HISTORY, tr("cli_export.restore_backup"), main_card
        )
        restore_btn.clicked.connect(self._restore_backup)
        bottom_row.addWidget(restore_btn)

        main_layout.addLayout(bottom_row)

        # Initialize data
        self._refresh_providers()

    def _create_claude_tab_widget(self, parent) -> QWidget:
        """Create Claude Code tab page"""
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Model Configuration Area (Compact)
        model_frame = QFrame(widget)
        model_frame.setStyleSheet(
            "QFrame { background: rgba(128,128,128,0.05); border: 1px solid rgba(128,128,128,0.1); border-radius: 6px; }"
        )
        model_layout = QVBoxLayout(model_frame)
        model_layout.setContentsMargins(12, 8, 12, 8)
        model_layout.setSpacing(6)

        model_title = StrongBodyLabel(tr("cli_export.export_config_title"), model_frame)
        model_layout.addWidget(model_title)

        # Base URL Row
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        url_row.addWidget(CaptionLabel(tr("cli_export.base_url") + ":", model_frame))
        self.claude_base_url_edit = LineEdit(model_frame)
        self.claude_base_url_edit.setPlaceholderText(
            tr("cli_export.from_provider_config")
        )
        self.claude_base_url_edit.setFixedHeight(28)
        self.claude_base_url_edit.textChanged.connect(lambda: self._update_preview())
        url_row.addWidget(self.claude_base_url_edit, 1)
        model_layout.addLayout(url_row)

        # Editable Combobox Style
        editable_combo_style = """
            QComboBox {
                background-color: rgba(128, 128, 128, 0.1);
                border: 1px solid rgba(128, 128, 128, 0.2);
                border-radius: 4px;
                padding: 4px 8px;
                font-size: 12px;
                color: #e6edf3;
            }
            QComboBox:hover {
                border-color: rgba(128, 128, 128, 0.4);
            }
            QComboBox::drop-down {
                border: none;
                width: 20px;
            }
            QComboBox QAbstractItemView {
                background-color: #2d2d2d;
                border: 1px solid rgba(128, 128, 128, 0.3);
                selection-background-color: rgba(33, 150, 243, 0.3);
                color: #e6edf3;
            }
            QComboBox QAbstractItemView::item {
                color: #e6edf3;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: rgba(128, 128, 128, 0.2);
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: rgba(33, 150, 243, 0.3);
            }
        """

        # 2x2 Grid - Model Selection (Using Native QComboBox with Edit Support)
        grid = QGridLayout()
        grid.setSpacing(8)

        grid.addWidget(
            CaptionLabel(tr("cli_export.main_model") + ":", model_frame), 0, 0
        )
        self.claude_main_model_combo = QNativeComboBox(model_frame)
        self.claude_main_model_combo.setFixedSize(200, 30)
        self.claude_main_model_combo.setEditable(True)
        self.claude_main_model_combo.setStyleSheet(editable_combo_style)
        self.claude_main_model_combo.currentTextChanged.connect(
            lambda t: self._on_claude_model_changed("main", t)
        )
        grid.addWidget(self.claude_main_model_combo, 0, 1)

        grid.addWidget(CaptionLabel("Haiku:", model_frame), 0, 2)
        self.claude_haiku_combo = QNativeComboBox(model_frame)
        self.claude_haiku_combo.setFixedSize(200, 30)
        self.claude_haiku_combo.setEditable(True)
        self.claude_haiku_combo.setStyleSheet(editable_combo_style)
        self.claude_haiku_combo.currentTextChanged.connect(
            lambda t: self._on_claude_model_changed("haiku", t)
        )
        grid.addWidget(self.claude_haiku_combo, 0, 3)

        grid.addWidget(CaptionLabel("Sonnet:", model_frame), 1, 0)
        self.claude_sonnet_combo = QNativeComboBox(model_frame)
        self.claude_sonnet_combo.setFixedSize(200, 30)
        self.claude_sonnet_combo.setEditable(True)
        self.claude_sonnet_combo.setStyleSheet(editable_combo_style)
        self.claude_sonnet_combo.currentTextChanged.connect(
            lambda t: self._on_claude_model_changed("sonnet", t)
        )
        grid.addWidget(self.claude_sonnet_combo, 1, 1)

        grid.addWidget(CaptionLabel("Opus:", model_frame), 1, 2)
        self.claude_opus_combo = QNativeComboBox(model_frame)
        self.claude_opus_combo.setFixedSize(200, 30)
        self.claude_opus_combo.setEditable(True)
        self.claude_opus_combo.setStyleSheet(editable_combo_style)
        self.claude_opus_combo.currentTextChanged.connect(
            lambda t: self._on_claude_model_changed("opus", t)
        )
        grid.addWidget(self.claude_opus_combo, 1, 3)

        grid.setColumnStretch(4, 1)
        model_layout.addLayout(grid)

        hint = CaptionLabel(tr("cli_export.model_hint_full"), model_frame)
        hint.setStyleSheet("color: #666;")
        model_layout.addWidget(hint)

        layout.addWidget(model_frame)

        # Configuration Preview
        preview_frame = QFrame(widget)
        preview_frame.setStyleSheet(
            "QFrame { background: rgba(128,128,128,0.05); border: 1px solid rgba(128,128,128,0.1); border-radius: 6px; }"
        )
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(12, 8, 12, 8)
        preview_layout.setSpacing(4)

        header = QHBoxLayout()
        header.addWidget(
            StrongBodyLabel(tr("cli_export.preview_title_claude"), preview_frame)
        )
        header.addStretch()

        format_btn = ToolButton(FIF.ALIGNMENT, preview_frame)
        format_btn.setToolTip(tr("cli_export.format_json"))
        format_btn.clicked.connect(lambda: self._format_preview_for("claude"))
        header.addWidget(format_btn)

        export_btn = PrimaryPushButton(FIF.SEND, tr("cli_export.export"), preview_frame)
        export_btn.setFixedWidth(80)
        export_btn.clicked.connect(lambda: self._on_single_export("claude"))
        header.addWidget(export_btn)

        preview_layout.addLayout(header)

        self.claude_preview_text = PlainTextEdit(preview_frame)
        self.claude_preview_text.setReadOnly(True)
        self.claude_preview_text.setStyleSheet(
            "PlainTextEdit { font-family: Consolas, Monaco, monospace; font-size: 11px; background: rgba(20,20,20,0.9); color: #ABB2BF; border: none; border-radius: 4px; padding: 6px; }"
        )
        preview_layout.addWidget(self.claude_preview_text, 1)

        self._highlighters["claude"] = ConfigSyntaxHighlighter(
            self.claude_preview_text.document(), "json"
        )

        layout.addWidget(preview_frame, 1)
        return widget

    def _create_codex_tab_widget(self, parent) -> QWidget:
        """Create Codex CLI Tab"""
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Model Configuration
        model_frame = QFrame(widget)
        model_frame.setStyleSheet(
            "QFrame { background: rgba(128,128,128,0.05); border: 1px solid rgba(128,128,128,0.1); border-radius: 6px; }"
        )
        model_layout = QVBoxLayout(model_frame)
        model_layout.setContentsMargins(12, 8, 12, 8)
        model_layout.setSpacing(6)

        model_title = StrongBodyLabel(tr("cli_export.export_config_title"), model_frame)
        model_layout.addWidget(model_title)

        # Base URL Row
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        url_row.addWidget(CaptionLabel(tr("cli_export.base_url") + ":", model_frame))
        self.codex_base_url_edit = LineEdit(model_frame)
        self.codex_base_url_edit.setPlaceholderText(
            tr("cli_export.from_provider_config")
        )
        self.codex_base_url_edit.setFixedHeight(28)
        self.codex_base_url_edit.textChanged.connect(lambda: self._update_preview())
        url_row.addWidget(self.codex_base_url_edit, 1)
        model_layout.addLayout(url_row)

        # Editable Combobox Style
        editable_combo_style = """
            QComboBox {
                background-color: rgba(128, 128, 128, 0.1);
                border: 1px solid rgba(128, 128, 128, 0.2);
                border-radius: 4px;
                padding: 4px 8px;
                font-size: 12px;
                color: #e6edf3;
            }
            QComboBox:hover {
                border-color: rgba(128, 128, 128, 0.4);
            }
            QComboBox::drop-down {
                border: none;
                width: 20px;
            }
            QComboBox QAbstractItemView {
                background-color: #2d2d2d;
                border: 1px solid rgba(128, 128, 128, 0.3);
                selection-background-color: rgba(33, 150, 243, 0.3);
                color: #e6edf3;
            }
            QComboBox QAbstractItemView::item {
                color: #e6edf3;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: rgba(128, 128, 128, 0.2);
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: rgba(33, 150, 243, 0.3);
            }
        """

        # Model Selection Row
        model_row = QHBoxLayout()
        model_row.setSpacing(12)

        model_row.addWidget(CaptionLabel(tr("cli_export.model") + ":", model_frame))
        self.codex_model_combo = QNativeComboBox(model_frame)
        self.codex_model_combo.setFixedSize(200, 30)
        self.codex_model_combo.setEditable(True)
        self.codex_model_combo.setStyleSheet(editable_combo_style)
        self.codex_model_combo.currentTextChanged.connect(
            lambda t: self._on_model_changed("codex", t)
        )
        model_row.addWidget(self.codex_model_combo)

        hint = CaptionLabel(tr("cli_export.model_hint_simple"), model_frame)
        hint.setStyleSheet("color: #666;")
        model_row.addWidget(hint)

        model_row.addStretch()

        self.codex_common_check = CheckBox(
            tr("cli_export.write_common_config"), model_frame
        )
        self.codex_common_check.stateChanged.connect(
            lambda s: self._on_common_config_toggle("codex", s == Qt.Checked)
        )
        model_row.addWidget(self.codex_common_check)

        edit_btn = HyperlinkButton("", tr("cli_export.edit"), model_frame)
        edit_btn.clicked.connect(lambda: self._edit_common_config("codex"))
        model_row.addWidget(edit_btn)

        model_layout.addLayout(model_row)
        layout.addWidget(model_frame)

        # Configuration Preview (Dual Files)
        preview_frame = QFrame(widget)
        preview_frame.setStyleSheet(
            "QFrame { background: rgba(128,128,128,0.05); border: 1px solid rgba(128,128,128,0.1); border-radius: 6px; }"
        )
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(12, 8, 12, 8)
        preview_layout.setSpacing(4)

        header = QHBoxLayout()
        header.addWidget(
            StrongBodyLabel(tr("cli_export.preview_title_codex"), preview_frame)
        )
        header.addStretch()

        format_btn = ToolButton(FIF.ALIGNMENT, preview_frame)
        format_btn.setToolTip(tr("cli_export.format_json"))
        format_btn.clicked.connect(lambda: self._format_preview_for("codex"))
        header.addWidget(format_btn)

        export_btn = PrimaryPushButton(FIF.SEND, tr("cli_export.export"), preview_frame)
        export_btn.setFixedWidth(80)
        export_btn.clicked.connect(lambda: self._on_single_export("codex"))
        header.addWidget(export_btn)

        preview_layout.addLayout(header)

        # Sub-tabs
        self.codex_sub_pivot = Pivot(preview_frame)
        self.codex_sub_pivot.addItem(routeKey="auth", text="auth.json")
        self.codex_sub_pivot.addItem(routeKey="config", text="config.toml")
        self.codex_sub_pivot.setCurrentItem("auth")
        preview_layout.addWidget(self.codex_sub_pivot)

        self.codex_sub_stack = QStackedWidget(preview_frame)

        self.codex_auth_text = PlainTextEdit(preview_frame)
        self.codex_auth_text.setReadOnly(True)
        self.codex_auth_text.setStyleSheet(
            "PlainTextEdit { font-family: Consolas, Monaco, monospace; font-size: 11px; background: rgba(20,20,20,0.9); color: #ABB2BF; border: none; border-radius: 4px; padding: 6px; }"
        )
        self.codex_sub_stack.addWidget(self.codex_auth_text)

        self.codex_config_text = PlainTextEdit(preview_frame)
        self.codex_config_text.setReadOnly(True)
        self.codex_config_text.setStyleSheet(
            "PlainTextEdit { font-family: Consolas, Monaco, monospace; font-size: 11px; background: rgba(20,20,20,0.9); color: #ABB2BF; border: none; border-radius: 4px; padding: 6px; }"
        )
        self.codex_sub_stack.addWidget(self.codex_config_text)

        self.codex_sub_pivot.currentItemChanged.connect(
            lambda k: self.codex_sub_stack.setCurrentIndex(0 if k == "auth" else 1)
        )
        preview_layout.addWidget(self.codex_sub_stack, 1)

        self._highlighters["codex_auth"] = ConfigSyntaxHighlighter(
            self.codex_auth_text.document(), "json"
        )
        self._highlighters["codex_config"] = ConfigSyntaxHighlighter(
            self.codex_config_text.document(), "toml"
        )

        layout.addWidget(preview_frame, 1)
        return widget

    def _create_gemini_tab_widget(self, parent) -> QWidget:
        """Create Gemini CLI Tab"""
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Model Configuration
        model_frame = QFrame(widget)
        model_frame.setStyleSheet(
            "QFrame { background: rgba(128,128,128,0.05); border: 1px solid rgba(128,128,128,0.1); border-radius: 6px; }"
        )
        model_layout = QVBoxLayout(model_frame)
        model_layout.setContentsMargins(12, 8, 12, 8)
        model_layout.setSpacing(6)

        model_title = StrongBodyLabel(tr("cli_export.export_config_title"), model_frame)
        model_layout.addWidget(model_title)

        # Base URL Row
        url_row = QHBoxLayout()
        url_row.setSpacing(8)
        url_row.addWidget(CaptionLabel(tr("cli_export.base_url") + ":", model_frame))
        self.gemini_base_url_edit = LineEdit(model_frame)
        self.gemini_base_url_edit.setPlaceholderText(
            tr("cli_export.from_provider_config")
        )
        self.gemini_base_url_edit.setFixedHeight(28)
        self.gemini_base_url_edit.textChanged.connect(lambda: self._update_preview())
        url_row.addWidget(self.gemini_base_url_edit, 1)
        model_layout.addLayout(url_row)

        # Editable Combobox Style
        editable_combo_style = """
            QComboBox {
                background-color: rgba(128, 128, 128, 0.1);
                border: 1px solid rgba(128, 128, 128, 0.2);
                border-radius: 4px;
                padding: 4px 8px;
                font-size: 12px;
                color: #e6edf3;
            }
            QComboBox:hover {
                border-color: rgba(128, 128, 128, 0.4);
            }
            QComboBox::drop-down {
                border: none;
                width: 20px;
            }
            QComboBox QAbstractItemView {
                background-color: #2d2d2d;
                border: 1px solid rgba(128, 128, 128, 0.3);
                selection-background-color: rgba(33, 150, 243, 0.3);
                color: #e6edf3;
            }
            QComboBox QAbstractItemView::item {
                color: #e6edf3;
                padding: 4px 8px;
            }
            QComboBox QAbstractItemView::item:hover {
                background-color: rgba(128, 128, 128, 0.2);
            }
            QComboBox QAbstractItemView::item:selected {
                background-color: rgba(33, 150, 243, 0.3);
            }
        """

        # Model Selection Row
        model_row = QHBoxLayout()
        model_row.setSpacing(12)

        model_row.addWidget(CaptionLabel(tr("cli_export.model") + ":", model_frame))
        self.gemini_model_combo = QNativeComboBox(model_frame)
        self.gemini_model_combo.setFixedSize(200, 30)
        self.gemini_model_combo.setEditable(True)
        self.gemini_model_combo.setStyleSheet(editable_combo_style)
        self.gemini_model_combo.currentTextChanged.connect(
            lambda t: self._on_model_changed("gemini", t)
        )
        model_row.addWidget(self.gemini_model_combo)

        hint = CaptionLabel(tr("cli_export.model_hint_simple"), model_frame)
        hint.setStyleSheet("color: #666;")
        model_row.addWidget(hint)

        model_row.addStretch()

        self.gemini_common_check = CheckBox(
            tr("cli_export.write_common_config"), model_frame
        )
        self.gemini_common_check.stateChanged.connect(
            lambda s: self._on_common_config_toggle("gemini", s == Qt.Checked)
        )
        model_row.addWidget(self.gemini_common_check)

        edit_btn = HyperlinkButton("", tr("cli_export.edit"), model_frame)
        edit_btn.clicked.connect(lambda: self._edit_common_config("gemini"))
        model_row.addWidget(edit_btn)

        model_layout.addLayout(model_row)
        layout.addWidget(model_frame)

        # Configuration Preview (Dual Files)
        preview_frame = QFrame(widget)
        preview_frame.setStyleSheet(
            "QFrame { background: rgba(128,128,128,0.05); border: 1px solid rgba(128,128,128,0.1); border-radius: 6px; }"
        )
        preview_layout = QVBoxLayout(preview_frame)
        preview_layout.setContentsMargins(12, 8, 12, 8)
        preview_layout.setSpacing(4)

        header = QHBoxLayout()
        header.addWidget(
            StrongBodyLabel(tr("cli_export.preview_title_codex"), preview_frame)
        )
        header.addStretch()

        format_btn = ToolButton(FIF.ALIGNMENT, preview_frame)
        format_btn.setToolTip(tr("cli_export.format_json"))
        format_btn.clicked.connect(lambda: self._format_preview_for("gemini"))
        header.addWidget(format_btn)

        export_btn = PrimaryPushButton(FIF.SEND, tr("cli_export.export"), preview_frame)
        export_btn.setFixedWidth(80)
        export_btn.clicked.connect(lambda: self._on_single_export("gemini"))
        header.addWidget(export_btn)

        preview_layout.addLayout(header)

        # Sub-tabs
        self.gemini_sub_pivot = Pivot(preview_frame)
        self.gemini_sub_pivot.addItem(routeKey="env", text=".env")
        self.gemini_sub_pivot.addItem(routeKey="settings", text="settings.json")
        self.gemini_sub_pivot.setCurrentItem("env")
        preview_layout.addWidget(self.gemini_sub_pivot)

        self.gemini_sub_stack = QStackedWidget(preview_frame)

        self.gemini_env_text = PlainTextEdit(preview_frame)
        self.gemini_env_text.setReadOnly(True)
        self.gemini_env_text.setStyleSheet(
            "PlainTextEdit { font-family: Consolas, Monaco, monospace; font-size: 11px; background: rgba(20,20,20,0.9); color: #ABB2BF; border: none; border-radius: 4px; padding: 6px; }"
        )
        self.gemini_sub_stack.addWidget(self.gemini_env_text)

        self.gemini_settings_text = PlainTextEdit(preview_frame)
        self.gemini_settings_text.setReadOnly(True)
        self.gemini_settings_text.setStyleSheet(
            "PlainTextEdit { font-family: Consolas, Monaco, monospace; font-size: 11px; background: rgba(20,20,20,0.9); color: #ABB2BF; border: none; border-radius: 4px; padding: 6px; }"
        )
        self.gemini_sub_stack.addWidget(self.gemini_settings_text)

        self.gemini_sub_pivot.currentItemChanged.connect(
            lambda k: self.gemini_sub_stack.setCurrentIndex(0 if k == "env" else 1)
        )
        preview_layout.addWidget(self.gemini_sub_stack, 1)

        self._highlighters["gemini_env"] = ConfigSyntaxHighlighter(
            self.gemini_env_text.document(), "env"
        )
        self._highlighters["gemini_settings"] = ConfigSyntaxHighlighter(
            self.gemini_settings_text.document(), "json"
        )

        layout.addWidget(preview_frame, 1)
        return widget

    def _on_main_tab_changed(self, route_key: str):
        """Main Tab Switch"""
        tab_index = {"claude": 0, "codex": 1, "gemini": 2}.get(route_key, 0)
        self.main_stack.setCurrentIndex(tab_index)
        self._update_preview()

    def _format_preview_for(self, cli_type: str):
        """Format Preview for Specified CLI"""
        if cli_type == "claude":
            text = self.claude_preview_text.toPlainText()
            try:
                data = json.loads(text)
                self.claude_preview_text.setPlainText(
                    json.dumps(data, indent=2, ensure_ascii=False)
                )
            except:
                pass
        elif cli_type == "codex":
            text = self.codex_auth_text.toPlainText()
            try:
                data = json.loads(text)
                self.codex_auth_text.setPlainText(
                    json.dumps(data, indent=2, ensure_ascii=False)
                )
            except:
                pass
        elif cli_type == "gemini":
            text = self.gemini_settings_text.toPlainText()
            try:
                data = json.loads(text)
                self.gemini_settings_text.setPlainText(
                    json.dumps(data, indent=2, ensure_ascii=False)
                )
            except:
                pass

    def _refresh_providers(self):
        """Refresh Provider List"""
        self.provider_combo.clear()
        config = getattr(self.main_window, "opencode_config", {})
        if not isinstance(config, dict):
            config = {}
        providers = config.get("provider", {})
        if not isinstance(providers, dict):
            providers = {}

        if not providers:
            self.provider_combo.addItem(tr("cli_export.no_provider"))
            return

        for name in providers.keys():
            self.provider_combo.addItem(name)

        # Select First
        if self.provider_combo.count() > 0:
            self.provider_combo.setCurrentIndex(0)

    def _on_provider_changed(self, provider_name: str):
        """Provider Selection Changed"""
        # Some signal scenarios may pass non-string arguments; unify compatibility conversion
        if provider_name is None:
            provider_name = ""
        if not isinstance(provider_name, str):
            provider_name = str(provider_name)

        if not provider_name or provider_name == tr("cli_export.no_provider"):
            self._selected_provider = None
            self._selected_provider_name = None
            self._update_config_status(None)
            self._update_models([])
            # Clear Base URL Input Field
            self.claude_base_url_edit.setText("")
            self.codex_base_url_edit.setText("")
            self.gemini_base_url_edit.setText("")
            return

        # Show Detecting Status
        self.config_status_label.setText(tr("cli_export.detecting_config"))
        self.config_status_label.setStyleSheet("color: #FFA726; font-weight: bold;")
        self.fix_config_btn.setVisible(False)
        # Remove processEvents call to avoid blocking
        # QApplication.processEvents()

        config = getattr(self.main_window, "opencode_config", {})
        if not isinstance(config, dict):
            config = {}
        providers = config.get("provider", {})
        if not isinstance(providers, dict):
            providers = {}
        provider = providers.get(provider_name, {})
        if not isinstance(provider, dict):
            provider = {}
        self._selected_provider = provider
        self._selected_provider_name = provider_name

        # Update Base URL Input Field — Retrieved from Provider Configuration
        options = provider.get("options", {})
        if not isinstance(options, dict):
            options = {}
        base_url = provider.get("baseURL", "") or options.get("baseURL", "")
        if base_url is None:
            base_url = ""
        if not isinstance(base_url, str):
            base_url = str(base_url)
        self.claude_base_url_edit.setText(base_url)
        self.codex_base_url_edit.setText(base_url)
        self.gemini_base_url_edit.setText(base_url)

        # Delayed Configuration Status Update (Simulate Detection Process)
        QTimer.singleShot(300, lambda: self._update_config_status(provider))

        # Update Model List — Retrieved from provider.models
        models = provider.get("models", {})
        if not isinstance(models, dict):
            models = {}
        model_list = []
        for model_id, model_config in models.items():
            model_name = model_id
            if isinstance(model_config, dict):
                model_name = model_config.get("name", model_id)
            elif isinstance(model_config, str) and model_config.strip():
                model_name = model_config
            model_list.append((model_id, model_name))

        self._update_models(model_list)
        self._update_preview()

    def _update_config_status(self, provider: Optional[Dict]):
        """Update Configuration Completeness Status"""
        if provider is None:
            self.config_status_label.setText("")
            self.config_status_label.setStyleSheet("")
            self.fix_config_btn.setVisible(False)
            return

        # Validate Provider configuration
        result = self.export_manager.validate_provider(provider)

        if result.valid:
            self.config_status_label.setText(tr("cli_export.config_complete"))
            self.config_status_label.setStyleSheet("color: #4CAF50; font-weight: bold;")
            self.fix_config_btn.setVisible(False)
        else:
            error_text = "[X] " + ", ".join(result.errors[:2])
            self.config_status_label.setText(error_text)
            self.config_status_label.setStyleSheet("color: #F44336; font-weight: bold;")
            self.fix_config_btn.setVisible(True)

    def _update_models(self, model_list: List[Tuple[str, str]]):
        """Update all Model combo boxes"""
        # Update the 4 Claude model combo boxes
        for combo in [
            self.claude_main_model_combo,
            self.claude_haiku_combo,
            self.claude_sonnet_combo,
            self.claude_opus_combo,
        ]:
            combo.clear()
            combo.addItem(tr("cli_export.leave_empty"), "")
            for model_id, model_name in model_list:
                display_text = model_name if model_name != model_id else model_id
                combo.addItem(display_text, model_id)

        # Update Codex and Gemini model combo boxes
        for combo in [self.codex_model_combo, self.gemini_model_combo]:
            combo.clear()
            if not model_list:
                combo.addItem(tr("cli_export.no_model"), "")
            else:
                for model_id, model_name in model_list:
                    display_text = model_name if model_name != model_id else model_id
                    combo.addItem(display_text, model_id)

        # Set default selection
        if self.codex_model_combo.count() > 0:
            self.codex_model_combo.setCurrentIndex(0)
        if self.gemini_model_combo.count() > 0:
            self.gemini_model_combo.setCurrentIndex(0)

    def _on_claude_model_changed(self, field: str, text: str):
        """Claude model selection changed - supports custom input"""
        # Directly update preview using the current text of the ComboBox
        self._update_preview()

    def _on_model_changed(self, cli_type: str, text: str):
        """Codex/Gemini model selection changed - supports custom input"""
        # Directly update preview using the current text of the ComboBox
        self._update_preview()

    def _refresh_cli_status(self):
        """Refresh CLI tool detection status"""
        # First show the detecting status
        for cli_type, chip in [
            ("claude", self.claude_chip),
            ("codex", self.codex_chip),
            ("gemini", self.gemini_chip),
        ]:
            chip.setText(f"{cli_type.capitalize()} ...")
            chip.setStyleSheet(
                "padding: 2px 6px; border-radius: 8px; background: rgba(255,167,38,0.3); font-size: 11px; color: #FFA726;"
            )

        # Perform detection
        self._cli_status = self.export_manager.detect_cli_tools()

        # Update status display
        chip_map = {
            "claude": self.claude_chip,
            "codex": self.codex_chip,
            "gemini": self.gemini_chip,
        }
        for cli_type, status in self._cli_status.items():
            chip = chip_map.get(cli_type)
            if chip:
                if status.installed:
                    chip.setText(f"{cli_type.capitalize()} [OK]")
                    chip.setStyleSheet(
                        "padding: 2px 6px; border-radius: 8px; background: rgba(76,175,80,0.3); font-size: 11px; color: #4CAF50;"
                    )
                else:
                    chip.setText(f"{cli_type.capitalize()} [X]")
                    chip.setStyleSheet(
                        "padding: 2px 6px; border-radius: 8px; background: rgba(158,158,158,0.3); font-size: 11px; color: #9E9E9E;"
                    )

        # Update backup information
        self._update_backup_info()

    def _update_backup_info(self):
        """Update backup information display"""
        all_backups = []
        for cli_type in ["claude", "codex", "gemini"]:
            backups = self.export_manager.backup_manager.list_backups(cli_type)
            all_backups.extend(backups)

        if all_backups:
            # Sort by time and keep only the latest
            all_backups.sort(key=lambda x: x.created_at, reverse=True)
            latest = all_backups[0]
            time_str = latest.created_at.strftime("%Y-%m-%d %H:%M:%S")
            self.backup_info_label.setText(
                tr(
                    "cli_export.latest_backup",
                    time_str=time_str,
                    cli_type=latest.cli_type,
                )
            )
        else:
            self.backup_info_label.setText(tr("cli_export.latest_backup_none"))

    def _update_preview(self):
        """Update config preview"""
        if self._selected_provider is None or not isinstance(
            self._selected_provider, dict
        ):
            # Clear all previews
            self.claude_preview_text.setPlainText(
                tr("cli_export.select_provider_first")
            )
            self.codex_auth_text.setPlainText(tr("cli_export.select_provider_first"))
            self.codex_config_text.setPlainText(tr("cli_export.select_provider_first"))
            self.gemini_env_text.setPlainText(tr("cli_export.select_provider_first"))
            self.gemini_settings_text.setPlainText(
                tr("cli_export.select_provider_first")
            )
            return

        try:
            generator = self.export_manager.config_generator

            # Create a temporary provider copy using the user-provided base_url
            claude_provider = dict(self._selected_provider)
            claude_base_url = self.claude_base_url_edit.text().strip()
            if claude_base_url:
                claude_provider["baseURL"] = claude_base_url

            codex_provider = dict(self._selected_provider)
            codex_base_url = self.codex_base_url_edit.text().strip()
            if codex_base_url:
                codex_provider["baseURL"] = codex_base_url

            gemini_provider = dict(self._selected_provider)
            gemini_base_url = self.gemini_base_url_edit.text().strip()
            if gemini_base_url:
                gemini_provider["baseURL"] = gemini_base_url

            # Get user-provided model (supports custom input)
            # If tr("cli_export.leave_empty"), treat as empty string
            DEFAULT_PLACEHOLDER = tr("cli_export.leave_empty")
            claude_main_model = self.claude_main_model_combo.currentText().strip()
            if claude_main_model == DEFAULT_PLACEHOLDER:
                claude_main_model = ""
            claude_haiku_model = self.claude_haiku_combo.currentText().strip()
            if claude_haiku_model == DEFAULT_PLACEHOLDER:
                claude_haiku_model = ""
            claude_sonnet_model = self.claude_sonnet_combo.currentText().strip()
            if claude_sonnet_model == DEFAULT_PLACEHOLDER:
                claude_sonnet_model = ""
            claude_opus_model = self.claude_opus_combo.currentText().strip()
            if claude_opus_model == DEFAULT_PLACEHOLDER:
                claude_opus_model = ""

            # Update Claude preview
            claude_config = generator.generate_claude_config(
                claude_provider, claude_main_model if claude_main_model else None
            )
            # Add additional model mappings (only if values exist)
            if claude_haiku_model:
                claude_config["env"]["ANTHROPIC_DEFAULT_HAIKU_MODEL"] = (
                    claude_haiku_model
                )
            if claude_sonnet_model:
                claude_config["env"]["ANTHROPIC_DEFAULT_SONNET_MODEL"] = (
                    claude_sonnet_model
                )
            if claude_opus_model:
                claude_config["env"]["ANTHROPIC_DEFAULT_OPUS_MODEL"] = claude_opus_model

            claude_preview = json.dumps(claude_config, indent=2, ensure_ascii=False)
            self.claude_preview_text.setPlainText(claude_preview)

            # Get Codex model (supports custom input)
            codex_model = self.codex_model_combo.currentText().strip()

            # Update Codex preview
            auth = generator.generate_codex_auth(codex_provider)
            config_toml = generator.generate_codex_config(codex_provider, codex_model)
            self.codex_auth_text.setPlainText(
                json.dumps(auth, indent=2, ensure_ascii=False)
            )
            self.codex_config_text.setPlainText(config_toml)

            # Get Gemini model (supports custom input)
            gemini_model = self.gemini_model_combo.currentText().strip()

            # Update Gemini Preview
            env_map = generator.generate_gemini_env(gemini_provider, gemini_model)
            settings = generator.generate_gemini_settings()
            env_content = "\n".join(f"{k}={v}" for k, v in env_map.items())
            self.gemini_env_text.setPlainText(env_content)
            self.gemini_settings_text.setPlainText(
                json.dumps(settings, indent=2, ensure_ascii=False)
            )

        except Exception as e:
            error_msg = tr("cli_export.preview_generation_failed", e=str(e))
            self.claude_preview_text.setPlainText(error_msg)
            self.codex_auth_text.setPlainText(error_msg)
            self.codex_config_text.setPlainText(error_msg)
            self.gemini_env_text.setPlainText(error_msg)
            self.gemini_settings_text.setPlainText(error_msg)

    def _on_common_config_toggle(self, cli_type: str, checked: bool):
        """Toggle Common Configuration Switch"""
        self._use_common_config[cli_type] = checked

    def _edit_common_config(self, cli_type: str):
        """Edit Common Configuration"""
        dialog = CommonConfigEditDialog(
            cli_type, self._common_config_snippets.get(cli_type, ""), self
        )
        if dialog.exec_() == QDialog.Accepted:
            self._common_config_snippets[cli_type] = dialog.get_config()
            InfoBar.success(
                title=tr("cli_export.save_success"),
                content=tr("cli_export.common_config_updated"),
                parent=self,
                duration=2000,
            )

    def _on_single_export(self, cli_type: str):
        """Export Single CLI Tool"""
        if self._selected_provider is None:
            self.show_error(
                tr("cli_export.export_failed"), tr("cli_export.select_provider_first")
            )
            return

        # Validate Configuration
        result = self.export_manager.validate_provider(self._selected_provider)
        if not result.valid:
            self.show_error(
                tr("cli_export.config_incomplete"), "\n".join(result.errors)
            )
            return

        # Create a temporary provider copy using the user-provided base_url
        export_provider = dict(self._selected_provider)

        if cli_type == "claude":
            base_url = self.claude_base_url_edit.text().strip()
            model = self.claude_main_model_combo.currentText().strip()
        elif cli_type == "codex":
            base_url = self.codex_base_url_edit.text().strip()
            model = self.codex_model_combo.currentText().strip()
        elif cli_type == "gemini":
            base_url = self.gemini_base_url_edit.text().strip()
            model = self.gemini_model_combo.currentText().strip()
        else:
            self.show_error(
                tr("cli_export.export_failed"),
                tr("cli_export.unknown_cli_type", cli_type=cli_type),
            )
            return

        if base_url:
            export_provider["baseURL"] = base_url

        try:
            if cli_type == "claude":
                export_result = self.export_manager.export_to_claude(
                    export_provider, model
                )
            elif cli_type == "codex":
                export_result = self.export_manager.export_to_codex(
                    export_provider, model
                )
            elif cli_type == "gemini":
                export_result = self.export_manager.export_to_gemini(
                    export_provider, model
                )

            if export_result.success:
                files_str = ", ".join(str(f.name) for f in export_result.files_written)
                self.show_success(
                    tr("cli_export.export_success"),
                    tr(
                        "cli_export.exported_to",
                        cli_type=cli_type.upper(),
                        files_str=files_str,
                    ),
                )
                self._update_backup_info()
            else:
                self.show_error(
                    tr("cli_export.export_failed"),
                    export_result.error_message or tr("cli_export.unknown_error"),
                )
                # Attempt to Restore Backup
                if export_result.backup_path:
                    self.export_manager.backup_manager.restore_backup(
                        export_result.backup_path, cli_type
                    )
                    self.show_warning(
                        tr("cli_export.restored"), tr("cli_export.auto_restored")
                    )
        except Exception as e:
            self.show_error("Export Failed", str(e))

    def _on_batch_export(self):
        """Batch Export"""
        if self._selected_provider is None:
            self.show_error(
                tr("cli_export.export_failed"), tr("cli_export.select_provider_first")
            )
            return

        # Validate Configuration
        result = self.export_manager.validate_provider(self._selected_provider)
        if not result.valid:
            self.show_error(
                tr("cli_export.config_incomplete"), "\n".join(result.errors)
            )
            return

        # Get Installed CLI Tools
        cli_status = self.export_manager.detect_cli_tools()
        targets = [
            cli_type for cli_type, status in cli_status.items() if status.installed
        ]

        if not targets:
            self.show_warning(
                tr("cli_export.no_available_targets"), tr("cli_export.no_cli_detected")
            )
            return

        # Create provider copies for each CLI tool with user-provided base_url
        # And obtain user-provided model names
        models = {
            "claude": self.claude_main_model_combo.currentText().strip(),
            "codex": self.codex_model_combo.currentText().strip(),
            "gemini": self.gemini_model_combo.currentText().strip(),
        }

        # Perform batch export — export each tool individually using its own base_url
        results = []
        for cli_type in targets:
            export_provider = dict(self._selected_provider)
            if cli_type == "claude":
                base_url = self.claude_base_url_edit.text().strip()
            elif cli_type == "codex":
                base_url = self.codex_base_url_edit.text().strip()
            elif cli_type == "gemini":
                base_url = self.gemini_base_url_edit.text().strip()
            else:
                base_url = ""

            if base_url:
                export_provider["baseURL"] = base_url

            try:
                if cli_type == "claude":
                    export_result = self.export_manager.export_to_claude(
                        export_provider, models.get("claude", "")
                    )
                elif cli_type == "codex":
                    export_result = self.export_manager.export_to_codex(
                        export_provider, models.get("codex", "")
                    )
                elif cli_type == "gemini":
                    export_result = self.export_manager.export_to_gemini(
                        export_provider, models.get("gemini", "")
                    )
                else:
                    continue
                results.append(export_result)
            except Exception as e:
                results.append(ExportResult.fail(cli_type, str(e)))

        # Aggregate Results
        successful = sum(1 for r in results if r.success)
        failed = len(results) - successful

        # Display results
        if failed == 0:
            self.show_success(
                tr("cli_export.batch_export_success"),
                tr("cli_export.exported_to_count", successful=successful),
            )
        else:
            failed_msgs = [r.error_message for r in results if not r.success]
            self.show_warning(
                tr("cli_export.partial_export_failed"),
                tr(
                    "cli_export.success_failed_count",
                    successful=successful,
                    failed=failed,
                )
                + "\n"
                + "\n".join(failed_msgs[:3]),
            )

        self._update_backup_info()

    def _go_to_provider_edit(self):
        """Navigate to Provider Edit Page"""
        # Switch to Provider Page
        self.main_window.switchTo(self.main_window.provider_page)

    def _view_backups(self):
        """View Backups"""
        backup_dir = self.export_manager.backup_manager.backup_dir
        if backup_dir.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(backup_dir)))
        else:
            self.show_warning(
                tr("cli_export.no_backup"), tr("cli_export.backup_dir_not_exist")
            )

    def _restore_backup(self):
        """Restore Backup"""
        # Show Backup Selection Dialog
        dialog = CLIBackupRestoreDialog(self.export_manager.backup_manager, self)
        if dialog.exec_() == QDialog.Accepted:
            self.show_success(
                tr("cli_export.restore_success"), tr("cli_export.backup_restored")
            )
            self._refresh_cli_status()


class CLIBackupRestoreDialog(QDialog):
    """CLI Backup Restore Dialog"""

    def __init__(self, backup_manager: CLIBackupManager, parent=None):
        super().__init__(parent)
        self.backup_manager = backup_manager
        self.setWindowTitle("Restore Backup")
        self.setMinimumSize(500, 400)
        self._setup_ui()
        self._load_backups()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Description
        layout.addWidget(BodyLabel(tr("backup.select_backup")))

        # Backup List
        self.backup_table = TableWidget(self)
        self.backup_table.setColumnCount(3)
        self.backup_table.setHorizontalHeaderLabels(
            [tr("backup.cli_type"), tr("backup.backup_time"), tr("backup.file")]
        )
        header = self.backup_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.setSectionResizeMode(2, QHeaderView.Stretch)
        self.backup_table.setColumnWidth(0, 100)
        self.backup_table.setColumnWidth(1, 160)
        self.backup_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.backup_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.backup_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.backup_table)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        cancel_btn = PushButton(tr("common.cancel"), self)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        restore_btn = PrimaryPushButton(tr("backup.restore"), self)
        restore_btn.clicked.connect(self._on_restore)
        btn_layout.addWidget(restore_btn)

        layout.addLayout(btn_layout)

    def _load_backups(self):
        """Load Backup List"""
        all_backups = []
        for cli_type in ["claude", "codex", "gemini"]:
            backups = self.backup_manager.list_backups(cli_type)
            all_backups.extend(backups)

        # Sort by Time
        all_backups.sort(key=lambda x: x.created_at, reverse=True)

        self.backup_table.setRowCount(len(all_backups))
        self._backups = all_backups

        for row, backup in enumerate(all_backups):
            self.backup_table.setItem(row, 0, QTableWidgetItem(backup.cli_type))
            self.backup_table.setItem(
                row,
                1,
                QTableWidgetItem(backup.created_at.strftime("%Y-%m-%d %H:%M:%S")),
            )
            self.backup_table.setItem(row, 2, QTableWidgetItem(", ".join(backup.files)))

    def _on_restore(self):
        """Restore execution"""
        selected = self.backup_table.selectedItems()
        if not selected:
            return

        row = selected[0].row()
        backup = self._backups[row]

        try:
            success = self.backup_manager.restore_backup(backup.path, backup.cli_type)
            if success:
                self.accept()
            else:
                InfoBar.error(title="Restore failed", content="Unable to restore backup", parent=self)
        except Exception as e:
            InfoBar.error(title="Restore failed", content=str(e), parent=self)


class CommonConfigEditDialog(QDialog):
    """General configuration edit dialog"""

    def __init__(self, cli_type: str, initial_config: str = "", parent=None):
        super().__init__(parent)
        self.cli_type = cli_type
        self.initial_config = initial_config
        self.setWindowTitle(f"Edit {cli_type.upper()} General Configuration")
        self.setMinimumSize(600, 450)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Description
        if self.cli_type == "codex":
            hint_text = (
                "Edit Codex general configuration (TOML format); these settings will be merged into config.toml"
            )
            placeholder = """# Example general configuration
model_reasoning_effort = "high"
disable_response_storage = true

[history]
persistence = true
max_entries = 1000"""
            language = "toml"
        else:  # gemini
            hint_text = "Edit Gemini general configuration (ENV format); these settings will be merged into .env file"
            placeholder = """# Example general configuration
GEMINI_TIMEOUT=30000
GEMINI_MAX_RETRIES=3"""
            language = "env"

        layout.addWidget(BodyLabel(hint_text))

        # Configuration editor
        self.config_edit = PlainTextEdit(self)
        self.config_edit.setPlainText(self.initial_config or placeholder)
        self.config_edit.setMinimumHeight(300)
        self.config_edit.setStyleSheet("""
            PlainTextEdit {
                font-family: "Consolas", "Monaco", "Courier New", monospace;
                font-size: 12px;
                background-color: rgba(30, 30, 30, 0.9);
                color: #ABB2BF;
                border: 1px solid rgba(128, 128, 128, 0.3);
                border-radius: 6px;
                padding: 8px;
            }
        """)
        layout.addWidget(self.config_edit)

        # Add syntax highlighting
        self._highlighter = ConfigSyntaxHighlighter(
            self.config_edit.document(), language
        )

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        cancel_btn = PushButton(tr("common.cancel"), self)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        save_btn = PrimaryPushButton(tr("common.save"), self)
        save_btn.clicked.connect(self.accept)
        btn_layout.addWidget(save_btn)

        layout.addLayout(btn_layout)

    def get_config(self) -> str:
        """Get edited configuration"""
        return self.config_edit.toPlainText()


# ==================== Import Page ====================
class ImportPage(BasePage):
    """External configuration import page"""

    def __init__(self, main_window, parent=None):
        super().__init__(tr("import.title"), parent)
        self.main_window = main_window
        self.import_service = ImportService()
        self._last_converted: Optional[Dict[str, Any]] = None
        self._setup_ui()

    def _setup_ui(self):
        # Detected configuration card
        detect_card = self.add_card(tr("cli_export.detected_configs"))
        detect_card.setStyleSheet(
            "SimpleCardWidget { background-color: transparent; border: none; }"
        )
        detect_layout = detect_card.layout()

        # Refresh button
        refresh_btn = PrimaryPushButton(
            FIF.SYNC, tr("cli_export.refresh_detection"), detect_card
        )
        refresh_btn.clicked.connect(self._refresh_scan)
        detect_layout.addWidget(refresh_btn)

        # Manually select file
        manual_layout = QHBoxLayout()
        manual_layout.addWidget(BodyLabel(tr("import.manual_select"), detect_card))
        self.manual_source_combo = ComboBox(detect_card)
        self.manual_source_combo.addItems(
            [
                "Claude Code Settings",
                "Claude Providers",
                "Codex Config",
                "Gemini Config",
                "CC-Switch Config",
            ]
        )
        manual_layout.addWidget(self.manual_source_combo)

        manual_btn = PushButton(FIF.FOLDER, tr("common.select_file"), detect_card)
        manual_btn.clicked.connect(self._select_manual_file)
        manual_layout.addWidget(manual_btn)
        manual_layout.addStretch()
        detect_layout.addLayout(manual_layout)

        # Configuration list
        self.config_table = TableWidget(detect_card)
        self.config_table.setColumnCount(3)
        self.config_table.setHorizontalHeaderLabels(
            [tr("import.source"), tr("import.config_path"), tr("import.status")]
        )
        # Set column widths: first column 25 chars, third column 15 chars, second column auto-fill
        header = self.config_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        self.config_table.setColumnWidth(0, 180)  # Approximately 25 characters
        self.config_table.setColumnWidth(2, 100)  # Approximately 15 characters
        self.config_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.config_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.config_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.config_table.itemSelectionChanged.connect(self._on_select)
        self.config_table.setMinimumHeight(320)
        self.config_table.setMaximumHeight(520)
        detect_layout.addWidget(self.config_table)

        # Preview card
        preview_card = self.add_card(tr("import.preview_card_title"))
        preview_card.setStyleSheet(
            "SimpleCardWidget { background-color: transparent; border: none; }"
        )
        preview_layout = preview_card.layout()
        preview_layout.addWidget(
            BodyLabel(tr("import.preview_card_description"), preview_card)
        )
        preview_layout = preview_card.layout()
        preview_layout.addWidget(
            BodyLabel("Click 'Preview Conversion' to view side-by-side comparison in the popup dialog.", preview_card)
        )

        # Buttons
        btn_layout = QHBoxLayout()

        preview_btn = PushButton(tr("import.preview_convert"), preview_card)
        preview_btn.clicked.connect(self._preview_convert)
        btn_layout.addWidget(preview_btn)

        import_btn = PrimaryPushButton(tr("import.import_to_opencode"), preview_card)
        import_btn.clicked.connect(self._import_selected)
        btn_layout.addWidget(import_btn)

        confirm_btn = PushButton(tr("import.confirm_mapping"), preview_card)
        confirm_btn.clicked.connect(self._confirm_mapping)
        btn_layout.addWidget(confirm_btn)

        btn_layout.addStretch()
        preview_layout.addLayout(btn_layout)

        self._layout.addStretch()

        # Initial scan
        self._refresh_scan()

    def _refresh_scan(self):
        """Refresh external config scan"""
        self.config_table.setRowCount(0)
        results = self.import_service.scan_external_configs()

        for key, info in results.items():
            row = self.config_table.rowCount()
            self.config_table.insertRow(row)
            self.config_table.setItem(row, 0, QTableWidgetItem(key))
            path_item = QTableWidgetItem(info["path"])
            path_item.setToolTip(info["path"])
            self.config_table.setItem(row, 1, path_item)
            status = tr("import.detected") if info["exists"] else "Not found"
            self.config_table.setItem(row, 2, QTableWidgetItem(status))

    def _select_manual_file(self):
        """Manually select configuration file"""
        source = self.manual_source_combo.currentText()
        if not source:
            return

        file_filter = tr("import.config_files")
        path, _ = QFileDialog.getOpenFileName(
            self, tr("import.select_config_file"), "", file_filter
        )
        if not path:
            return

        source_map = {
            "Claude Code Settings": "claude",
            "Claude Providers": "claude_providers",
            "Codex Config": "codex",
            "Gemini Config": "gemini",
            "CC-Switch Config": "ccswitch",
        }
        source_key = source_map.get(source)
        if not source_key:
            return

        ConfigPaths.set_import_path(source_key, Path(path))
        self._refresh_scan()

    def _on_select(self):
        """Record current selection when a configuration is selected"""
        row = self.config_table.currentRow()
        if row < 0:
            return

        self._last_converted = None

    def _preview_convert(self):
        """Preview conversion result"""
        row = self.config_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), tr("import.select_config_to_convert"))
            return

        source = self.config_table.item(row, 0).text()
        results = self.import_service.scan_external_configs()

        if source in results and results[source]["data"]:
            source_type = results[source].get("type", "")
            converted = self.import_service.convert_to_opencode(
                source_type, results[source]["data"]
            )
            if not converted:
                self.show_warning(
                    self.tr("common.info"), self.tr("common.cannot_convert_format")
                )
                return

            import json

            self._last_converted = converted

            dialog = BaseDialog(self)
            dialog.setWindowTitle("Config conversion preview")
            dialog.setMinimumSize(900, 520)

            layout = QVBoxLayout(dialog)
            layout.setSpacing(12)

            columns_layout = QHBoxLayout()
            columns_layout.setSpacing(12)

            left_layout = QVBoxLayout()
            left_layout.addWidget(SubtitleLabel("Original config", dialog))
            source_edit = TextEdit(dialog)
            source_edit.setReadOnly(True)
            source_edit.setPlainText(
                json.dumps(results[source]["data"], indent=2, ensure_ascii=False)
            )
            left_layout.addWidget(source_edit)

            right_layout = QVBoxLayout()
            right_layout.addWidget(SubtitleLabel(tr("import.converted_config"), dialog))
            convert_edit = TextEdit(dialog)
            convert_edit.setReadOnly(True)
            convert_edit.setPlainText(
                json.dumps(converted, indent=2, ensure_ascii=False)
            )
            right_layout.addWidget(convert_edit)

            is_dark = isDarkTheme()
            dialog._preview_highlighters = [
                JsonTomlHighlighter(
                    source_edit.document(), is_dark, prefer_toml=source_type == "codex"
                ),
                JsonTomlHighlighter(convert_edit.document(), is_dark),
            ]

            def update_source_match():
                apply_bracket_match_highlight(source_edit, is_dark)

            def update_convert_match():
                apply_bracket_match_highlight(convert_edit, is_dark)

            source_edit.cursorPositionChanged.connect(update_source_match)
            convert_edit.cursorPositionChanged.connect(update_convert_match)
            update_source_match()
            update_convert_match()

            columns_layout.addLayout(left_layout, 1)
            columns_layout.addLayout(right_layout, 1)
            layout.addLayout(columns_layout, 1)

            close_btn = PrimaryPushButton("Close", dialog)
            close_btn.clicked.connect(dialog.accept)
            layout.addWidget(close_btn, alignment=Qt.AlignRight)

            dialog.exec_()
        else:
            self.show_warning(
                self.tr("common.info"), self.tr("common.config_not_exist_or_empty")
            )

    def _import_selected(self):
        """Import selected configuration"""
        row = self.config_table.currentRow()
        if row < 0:
            self.show_warning(tr("common.info"), "Please select a config to import first")
            return

        source = self.config_table.item(row, 0).text()
        results = self.import_service.scan_external_configs()

        if source not in results or not results[source]["data"]:
            self.show_warning(
                self.tr("common.info"), self.tr("common.config_not_exist_or_empty")
            )
            return

        source_type = results[source].get("type", "")
        converted = self.import_service.convert_to_opencode(
            source_type, results[source]["data"]
        )

        if not converted:
            self.show_warning(
                self.tr("common.info"), self.tr("common.cannot_convert_format")
            )
            return

        # Open confirmation mapping dialog
        dialog = ImportMappingDialog(self.main_window, converted, parent=self)
        if not dialog.exec_():
            return
        confirmed = dialog.get_confirmed_config()
        if not confirmed:
            self.show_warning(
                self.tr("common.info"), self.tr("common.no_valid_import_config")
            )
            return

        self._apply_import(source, confirmed)

    def _apply_import(self, source: str, converted: Dict[str, Any]):
        """Apply imported configuration"""
        # Confirm import
        provider_count = len(converted.get("provider", {}))
        perm_count = len(converted.get("permission", {}))

        w = FluentMessageBox(
            "Confirm import",
            f"The following configs will be imported:\n• Provider: {provider_count}\n• Permissions: {perm_count}\n\nContinue?",
            self,
        )
        if not w.exec_():
            return

        # Merge configuration
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        for provider_name, provider_data in converted.get("provider", {}).items():
            if provider_name in config.get("provider", {}):
                w2 = FluentMessageBox(
                    "Conflict", f'Provider "{provider_name}" already exists. Overwrite?', self
                )
                if not w2.exec_():
                    continue
            config.setdefault("provider", {})[provider_name] = provider_data

        for tool, perm in converted.get("permission", {}).items():
            config.setdefault("permission", {})[tool] = perm

        # Save
        if self.main_window.save_opencode_config():
            self.show_success(
                self.tr("common.success"),
                self.tr("import.config_imported", source=source),
            )

    def _confirm_mapping(self):
        """Manually confirm mapping"""
        if not self._last_converted:
            self.show_warning(tr("common.info"), "Please preview conversion result first")
            return
        dialog = ImportMappingDialog(
            self.main_window, self._last_converted, parent=self
        )
        if not dialog.exec_():
            return
        confirmed = dialog.get_confirmed_config()
        if not confirmed:
            self.show_warning(
                self.tr("common.info"), self.tr("common.no_valid_import_config")
            )
            return
        self._apply_import("Manual confirmation", confirmed)


# ==================== Backup dialog ====================
class ImportMappingDialog(BaseDialog):
    """Import mapping confirmation dialog (required fields only)"""

    def __init__(self, main_window, converted: Dict[str, Any], parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.converted = converted or {}
        self._confirmed: Dict[str, Any] = {}

        self.setWindowTitle("Confirm import mapping")
        self.setMinimumWidth(560)
        self.setFixedHeight(520)
        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        layout.addWidget(SubtitleLabel("Please confirm required fields", self))

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        scroll_container = QWidget(scroll)
        scroll_layout = QVBoxLayout(scroll_container)
        scroll_layout.setSpacing(12)
        scroll_layout.setContentsMargins(0, 0, 0, 0)

        providers = self.converted.get("provider", {})
        if not providers:
            scroll_layout.addWidget(
                BodyLabel(tr("import.no_provider_detected"), scroll_container)
            )
        else:
            self.provider_edits = {}
            for provider_key, provider_data in providers.items():
                card = SimpleCardWidget(scroll_container)
                card_layout = QVBoxLayout(card)
                card_layout.setSpacing(8)

                card_layout.addWidget(
                    StrongBodyLabel(f"Provider: {provider_key}", card)
                )

                name_layout = QHBoxLayout()
                name_layout.addWidget(BodyLabel(tr("model.model_name") + ":", card))
                name_edit = LineEdit(card)
                name_edit.setText(provider_data.get("name", ""))
                name_layout.addWidget(name_edit)
                card_layout.addLayout(name_layout)

                key_layout = QHBoxLayout()
                key_layout.addWidget(BodyLabel(tr("cli_export.api_key") + ":", card))
                key_edit = LineEdit(card)
                key_edit.setText(provider_data.get("options", {}).get("apiKey", ""))
                key_layout.addWidget(key_edit)
                card_layout.addLayout(key_layout)

                url_layout = QHBoxLayout()
                url_layout.addWidget(BodyLabel("BaseURL:", card))
                url_edit = LineEdit(card)
                url_edit.setText(provider_data.get("options", {}).get("baseURL", ""))
                url_layout.addWidget(url_edit)
                card_layout.addLayout(url_layout)

                self.provider_edits[provider_key] = {
                    "name": name_edit,
                    "apiKey": key_edit,
                    "baseURL": url_edit,
                }

                scroll_layout.addWidget(card)

        scroll_layout.addStretch()
        scroll.setWidget(scroll_container)
        layout.addWidget(scroll, 1)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        cancel_btn = PushButton(tr("common.cancel"), self)
        cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(cancel_btn)

        ok_btn = PrimaryPushButton("Confirm import", self)
        ok_btn.clicked.connect(self._on_confirm)
        btn_layout.addWidget(ok_btn)

        layout.addLayout(btn_layout)

    def _on_confirm(self):
        providers = {}
        for provider_key, edits in getattr(self, "provider_edits", {}).items():
            name = edits["name"].text().strip()
            api_key = edits["apiKey"].text().strip()
            base_url = edits["baseURL"].text().strip()
            if not name and not api_key and not base_url:
                continue
            original = self.converted.get("provider", {}).get(provider_key, {})
            providers[provider_key] = {
                "npm": original.get("npm", ""),
                "name": name,
                "options": {
                    "apiKey": api_key,
                    "baseURL": base_url,
                },
                "models": original.get("models", {}),
            }

        self._confirmed = {
            "provider": providers,
            "permission": self.converted.get("permission", {}),
        }
        self.accept()

    def get_confirmed_config(self) -> Dict[str, Any]:
        return self._confirmed


class BackupDialog(BaseDialog):
    """Backup and Restore Dialog"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.backup_manager = main_window.backup_manager

        self.setWindowTitle(tr("backup.title"))
        self.setMinimumSize(600, 400)
        self._setup_ui()
        self._load_backups()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Toolbar
        toolbar = QHBoxLayout()

        backup_opencode_btn = PrimaryPushButton(
            FIF.SAVE, tr("backup.backup_opencode"), self
        )
        backup_opencode_btn.clicked.connect(self._backup_opencode)
        toolbar.addWidget(backup_opencode_btn)

        backup_ohmy_btn = PushButton(FIF.SAVE, tr("backup.backup_ohmyopencode"), self)
        backup_ohmy_btn.clicked.connect(self._backup_ohmyopencode)
        toolbar.addWidget(backup_ohmy_btn)

        toolbar.addStretch()

        refresh_btn = PushButton(FIF.SYNC, tr("backup.refresh"), self)
        refresh_btn.clicked.connect(self._load_backups)
        toolbar.addWidget(refresh_btn)

        open_dir_btn = PushButton(FIF.FOLDER, tr("backup.open_backup_dir"), self)
        open_dir_btn.clicked.connect(self._open_backup_dir)
        toolbar.addWidget(open_dir_btn)

        preview_btn = PushButton(FIF.VIEW, tr("backup.preview_content"), self)
        preview_btn.clicked.connect(self._preview_backup)
        toolbar.addWidget(preview_btn)

        layout.addLayout(toolbar)

        # Backup List
        layout.addWidget(SubtitleLabel(tr("backup.backup_list"), self))

        self.backup_table = TableWidget(self)
        self.backup_table.setColumnCount(4)
        self.backup_table.setHorizontalHeaderLabels(
            [
                tr("backup.config_file"),
                tr("backup.time"),
                tr("backup.tag"),
                tr("backup.path"),
            ]
        )
        # Set column widths: config file fixed, time fixed, label expanded, path adaptive
        header = self.backup_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 150)  # Config file column: 120 → 150
        header.setSectionResizeMode(1, QHeaderView.Fixed)
        header.resizeSection(1, 160)  # Time column: 150 → 160
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 120)  # Label column: 80 → 120 (expanded for full display)
        header.setSectionResizeMode(3, QHeaderView.Stretch)  # Path column: adaptive width

        self.backup_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.backup_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.backup_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.backup_table)

        # Action Buttons
        btn_layout = QHBoxLayout()

        restore_btn = PrimaryPushButton(tr("backup.restore_selected"), self)
        restore_btn.clicked.connect(self._restore_backup)
        btn_layout.addWidget(restore_btn)

        delete_btn = PushButton(FIF.DELETE, tr("backup.delete_backup"), self)
        delete_btn.clicked.connect(self._delete_backup)
        btn_layout.addWidget(delete_btn)

        btn_layout.addStretch()

        close_btn = PushButton(tr("backup.close"), self)
        close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(close_btn)

        layout.addLayout(btn_layout)

    def _load_backups(self):
        """Load Backup List"""
        self.backup_table.setRowCount(0)
        backups = self.backup_manager.list_backups()

        for backup in backups:
            row = self.backup_table.rowCount()
            self.backup_table.insertRow(row)
            self.backup_table.setItem(row, 0, QTableWidgetItem(backup["name"]))
            self.backup_table.setItem(row, 1, QTableWidgetItem(backup["timestamp"]))
            self.backup_table.setItem(row, 2, QTableWidgetItem(backup["tag"]))

            # Path column: display full path, set tooltip
            path_str = str(backup["path"])
            path_item = QTableWidgetItem(path_str)
            path_item.setToolTip(path_str)  # Show full path on mouse hover
            self.backup_table.setItem(row, 3, path_item)

    def _backup_opencode(self):
        """Backup OpenCode Configuration"""
        path = self.backup_manager.backup(
            ConfigPaths.get_opencode_config(), tag="manual"
        )
        if path:
            InfoBar.success(
                tr("common.success"), tr("backup.backed_up_to", path=path), parent=self
            )
            self._load_backups()
        else:
            InfoBar.error(tr("common.error"), tr("dialog.backup_failed"), parent=self)

    def _backup_ohmyopencode(self):
        """Backup Oh My OpenCode Configuration"""
        path = self.backup_manager.backup(
            ConfigPaths.get_ohmyopencode_config(), tag="manual"
        )
        if path:
            InfoBar.success(
                tr("common.success"), tr("backup.backed_up_to", path=path), parent=self
            )
            self._load_backups()
        else:
            InfoBar.error(tr("common.error"), tr("dialog.backup_failed"), parent=self)

    def _open_backup_dir(self):
        """Open Backup Directory"""
        backup_dir = str(self.backup_manager.backup_dir)
        if backup_dir:
            QDesktopServices.openUrl(QUrl.fromLocalFile(backup_dir))

    def _preview_backup(self):
        """Preview Selected Backup Content"""
        row = self.backup_table.currentRow()
        if row < 0:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.select_backup_first"), parent=self
            )
            return
        backup_path = Path(self.backup_table.item(row, 3).text())
        if not backup_path.exists():
            InfoBar.error(
                tr("common.error"), tr("dialog.backup_file_not_exist"), parent=self
            )
            return
        try:
            with open(backup_path, "r", encoding="utf-8") as f:
                content = f.read()
        except Exception as e:
            InfoBar.error("Error", f"Failed to read backup content: {e}", parent=self)
            return

        dialog = BaseDialog(self)
        dialog.setWindowTitle("Backup Content Preview")
        dialog.setMinimumSize(700, 500)
        layout = QVBoxLayout(dialog)
        layout.setSpacing(12)
        text_edit = TextEdit(dialog)
        text_edit.setReadOnly(True)
        text_edit.setPlainText(content)
        layout.addWidget(text_edit)
        close_btn = PrimaryPushButton("Close", dialog)
        close_btn.clicked.connect(dialog.accept)
        layout.addWidget(close_btn)
        dialog.exec_()

    def _restore_backup(self):
        """Restore Backup"""
        row = self.backup_table.currentRow()
        if row < 0:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.select_backup_first"), parent=self
            )
            return

        backup_path = Path(self.backup_table.item(row, 3).text())
        config_name = self.backup_table.item(row, 0).text()

        # Determine target path
        if "opencode" in config_name and "oh-my" not in config_name:
            target_path = ConfigPaths.get_opencode_config()
        else:
            target_path = ConfigPaths.get_ohmyopencode_config()

        w = FluentMessageBox(
            "Confirm Restore",
            f"Are you sure you want to restore this backup?\nCurrent configuration will be overwritten (auto backup will be performed first).",
            self,
        )
        if w.exec_():
            if self.backup_manager.restore(backup_path, target_path):
                InfoBar.success(
                    tr("common.success"), tr("dialog.backup_restored"), parent=self
                )
                # Reload configuration
                if target_path == ConfigPaths.get_opencode_config():
                    self.main_window.opencode_config = ConfigManager.load_json(
                        target_path
                    )
                else:
                    self.main_window.ohmyopencode_config = ConfigManager.load_json(
                        target_path
                    )
            else:
                InfoBar.error(
                    tr("common.error"), tr("dialog.restore_failed"), parent=self
                )

    def _delete_backup(self):
        """Delete Backup"""
        row = self.backup_table.currentRow()
        if row < 0:
            InfoBar.warning(
                tr("common.hint"), tr("dialog.select_backup_first"), parent=self
            )
            return

        backup_path = Path(self.backup_table.item(row, 3).text())

        w = FluentMessageBox(
            tr("common.confirm_delete_title"), tr("dialog.confirm_delete_backup"), self
        )
        if w.exec_():
            if self.backup_manager.delete_backup(backup_path):
                InfoBar.success(
                    tr("common.success"), tr("dialog.backup_deleted"), parent=self
                )
                self._load_backups()
            else:
                InfoBar.error(
                    tr("common.error"), tr("dialog.delete_failed"), parent=self
                )


# ==================== Plugin Management ====================
@dataclass
class PluginConfig:
    """Plugin configuration data class"""

    name: str  # Plugin name (npm package name or filename)
    version: str  # Version number (npm plugin)
    type: str  # Type: npm / local
    source: str  # Source: npm package name / local file path
    enabled: bool  # Enabled status
    description: str  # Description
    homepage: str  # Home page link
    installed_at: str  # Installation time


def _plugin_base(entry) -> str:
    """Package name without version or source, keeping any @scope."""
    if isinstance(entry, (list, tuple)):
        entry = entry[0] if entry else ""
    entry = str(entry)
    head, sep, _ = entry[1:].partition("@")
    return entry[:1] + head


class PluginManager:
    """Plugin manager"""

    @staticmethod
    def get_installed_plugins(config: Dict[str, Any]) -> List[PluginConfig]:
        """Get list of installed plugins"""
        plugins: List[PluginConfig] = []

        # 1. Read npm plugins from the plugin field in opencode.json
        plugin_list = config.get("plugin", [])
        if isinstance(plugin_list, list):
            for plugin_entry in plugin_list:
                if isinstance(plugin_entry, (list, tuple)) and plugin_entry:
                    plugin_entry = plugin_entry[0]  # [package, options]
                if isinstance(plugin_entry, str):
                    # Parse package name and version (e.g., opencode-skills@0.1.0)
                    if "@" in plugin_entry and not plugin_entry.startswith("@"):
                        # Regular package with version
                        parts = plugin_entry.rsplit("@", 1)
                        name = parts[0]
                        version = parts[1] if len(parts) > 1 else "latest"
                    elif plugin_entry.startswith("@") and plugin_entry.count("@") > 1:
                        # Scoped package with version (e.g., @my-org/plugin@1.0.0)
                        parts = plugin_entry.rsplit("@", 1)
                        name = parts[0]
                        version = parts[1] if len(parts) > 1 else "latest"
                    else:
                        # No version specified
                        name = plugin_entry
                        version = "latest"

                    plugins.append(
                        PluginConfig(
                            name=name,
                            version=version,
                            type="npm",
                            source=plugin_entry,
                            enabled=True,
                            description="",
                            homepage="",
                            installed_at="",
                        )
                    )

        # 2. Scan local plugin directory (not implemented yet, to be added later)
        # TODO: Scan ~/.config/opencode/plugins/ and .opencode/plugins/

        return plugins

    @staticmethod
    def install_npm_plugin(
        config: Dict[str, Any], package_name: str, version: str = ""
    ) -> bool:
        """Install npm plugin"""
        try:
            # Build full package name (with version)
            if version and version != "latest":
                full_name = f"{package_name}@{version}"
            else:
                full_name = package_name

            # Read plugin array
            if "plugin" not in config:
                config["plugin"] = []

            plugin_list = config["plugin"]
            if not isinstance(plugin_list, list):
                plugin_list = []
                config["plugin"] = plugin_list

            # Check if already exists (compare without version)
            base_name = _plugin_base(package_name)
            for i, existing in enumerate(plugin_list):
                if isinstance(existing, str):
                    existing_base = _plugin_base(existing)
                    if existing_base == base_name:
                        # Already exists, update version
                        plugin_list[i] = full_name
                        return True

            # Does not exist, add new plugin
            plugin_list.append(full_name)
            return True

        except Exception as e:
            print(f"Plugin installation failed: {e}")
            return False

    @staticmethod
    def uninstall_plugin(config: Dict[str, Any], plugin: PluginConfig) -> bool:
        """Uninstall plugin"""
        try:
            if plugin.type == "npm":
                # Remove from plugin array
                plugin_list = config.get("plugin", [])
                if isinstance(plugin_list, list):
                    # Remove matching plugin (ignore version)
                    base_name = _plugin_base(plugin.name)
                    config["plugin"] = [
                        p
                        for p in plugin_list
                        if _plugin_base(p) != base_name
                    ]
                    return True
            elif plugin.type == "local":
                # TODO: Delete local files and metadata
                pass

            return False

        except Exception as e:
            print(f"Plugin uninstallation failed: {e}")
            return False

    @staticmethod
    def check_npm_version(package_name: str) -> str:
        """Check the latest version of an npm package"""
        try:
            import requests

            url = f"https://registry.npmjs.org/{package_name}/latest"
            response = requests.get(url, timeout=5)
            if response.status_code == 200:
                data = response.json()
                return data.get("version", "")
        except Exception as e:
            print(f"Version check failed: {e}")

        return ""


# Preset plugin marketplace
PRESET_PLUGINS = [
    {
        "name": "opencode-skills",
        "display_name": "OpenCode Skills",
        "description": "Automatically discovers and registers Skills as dynamic tools, supporting the Anthropic Agent Skills specification",
        "npm_package": "opencode-skills",
        "homepage": "https://github.com/malhashemi/opencode-skills",
        "category": "Tool Enhancement",
    },
    {
        "name": "opencode-sessions",
        "display_name": "OpenCode Sessions",
        "description": "Multi-Agent collaboration and workflow orchestration, supporting turn-based discussion and parallel exploration",
        "npm_package": "opencode-sessions",
        "homepage": "https://github.com/malhashemi/opencode-sessions",
        "category": "Collaboration Enhancement",
    },
    {
        "name": "opencode-helicone-session",
        "display_name": "Helicone Session",
        "description": "Automatically injects Helicone session IDs and names for LLM request grouping and tracing",
        "npm_package": "opencode-helicone-session",
        "homepage": "",
        "category": "Monitoring & Tracing",
    },
    {
        "name": "opencode-wakatime",
        "display_name": "WakaTime",
        "description": "Code time tracking, automatically records coding time and project statistics",
        "npm_package": "opencode-wakatime",
        "homepage": "",
        "category": "Monitoring & Tracing",
    },
]


class PluginPage(BasePage):
    """Plugin management page - includes plugin management and Oh My OpenCode management"""

    def __init__(self, main_window, parent=None):
        super().__init__("Plugin Management", parent)
        self.main_window = main_window
        self._setup_ui()
        self._load_plugins()
        # Connect config change signal
        self.main_window.config_changed.connect(self._on_config_changed)

    def _on_config_changed(self):
        """Refresh data when configuration changes"""
        self._load_plugins()
        self._load_ohmy_data()

    def _setup_ui(self):
        """Initialize UI"""
        # Tab switching
        self.pivot = Pivot(self)
        self.pivot.addItem(routeKey="plugins", text="Plugin Management")
        self.pivot.addItem(routeKey="ohmyopencode", text="Oh My OpenCode")
        self.pivot.setCurrentItem("plugins")
        self.pivot.currentItemChanged.connect(self._on_tab_changed)
        self._layout.addWidget(self.pivot)

        # Stacked widget
        self.stack = QStackedWidget(self)

        # Plugin Management Page
        self.plugins_widget = self._create_plugins_widget()
        self.stack.addWidget(self.plugins_widget)

        # Oh My OpenCode Management Page
        self.ohmy_widget = self._create_ohmy_widget()
        self.stack.addWidget(self.ohmy_widget)

        self._layout.addWidget(self.stack, 1)

    def _on_tab_changed(self, route_key: str):
        """Switch tabs"""
        if route_key == "plugins":
            self.stack.setCurrentIndex(0)
        else:
            self.stack.setCurrentIndex(1)
            self._load_ohmy_data()

    def _create_plugins_widget(self) -> QWidget:
        """Create plugin management widget"""
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Top button bar
        btn_layout = QHBoxLayout()

        # Search Box
        self.search_edit = SearchLineEdit(widget)
        self.search_edit.setPlaceholderText("Search plugins...")
        self.search_edit.setFixedWidth(300)
        self.search_edit.textChanged.connect(self._on_search)
        btn_layout.addWidget(self.search_edit)

        btn_layout.addStretch()

        # Install plugin button
        self.install_btn = PrimaryPushButton("+ Install Plugin", widget)
        self.install_btn.clicked.connect(self._on_install)
        btn_layout.addWidget(self.install_btn)

        # Check for updates button
        self.check_update_btn = PushButton("Refresh Check for Updates", widget)
        self.check_update_btn.clicked.connect(self._on_check_updates)
        btn_layout.addWidget(self.check_update_btn)

        # Plugin marketplace button
        self.market_btn = PushButton("Market Plugin Marketplace", widget)
        self.market_btn.clicked.connect(self._on_open_market)
        btn_layout.addWidget(self.market_btn)

        layout.addLayout(btn_layout)

        # Plugin list table
        self.table = TableWidget(widget)
        self.table.setColumnCount(6)
        self.table.setHorizontalHeaderLabels(
            ["Plugin Name", "Version", "Type", "Status", "Description", "Actions"]
        )
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            5, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)

        return widget

    def _create_ohmy_widget(self) -> QWidget:
        """Create Oh My OpenCode management widget - uses tabs to switch between Agent and Category"""
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Top status bar
        status_row = QHBoxLayout()
        self.ohmy_status_label = BodyLabel("Detecting...", widget)
        status_row.addWidget(self.ohmy_status_label)
        status_row.addStretch()

        # Enable/Disable Button
        self.ohmy_enable_btn = PushButton("Enable Plugin", widget)
        self.ohmy_enable_btn.clicked.connect(self._on_toggle_ohmy_enable)
        status_row.addWidget(self.ohmy_enable_btn)

        # Refresh button
        self.ohmy_refresh_btn = PushButton(FIF.SYNC, "Refresh Status", widget)
        self.ohmy_refresh_btn.clicked.connect(self._on_refresh_ohmy_status)
        status_row.addWidget(self.ohmy_refresh_btn)

        # Configuration Button
        self.ohmy_config_btn = PushButton("Open Config File", widget)
        self.ohmy_config_btn.clicked.connect(self._on_config_ohmy)
        status_row.addWidget(self.ohmy_config_btn)

        layout.addLayout(status_row)

        # Agent/Category Tab Switching
        self.ohmy_pivot = Pivot(widget)
        self.ohmy_pivot.addItem(routeKey="agent", text=tr("ohmyagent.title"))
        self.ohmy_pivot.addItem(routeKey="category", text=tr("category.title"))
        self.ohmy_pivot.setCurrentItem("agent")
        self.ohmy_pivot.currentItemChanged.connect(self._on_ohmy_tab_changed)
        layout.addWidget(self.ohmy_pivot)

        # Stacked widget
        self.ohmy_stack = QStackedWidget(widget)

        # Agent Management Page
        self.ohmy_agent_widget = self._create_ohmy_agent_widget(widget)
        self.ohmy_stack.addWidget(self.ohmy_agent_widget)

        # Category Management Page
        self.ohmy_category_widget = self._create_ohmy_category_widget(widget)
        self.ohmy_stack.addWidget(self.ohmy_category_widget)

        layout.addWidget(self.ohmy_stack, 1)

        # Initialize Status
        self._ohmy_installed = False
        self._ohmy_enabled = False

        return widget

    def _on_toggle_ohmy_enable(self):
        """Toggle Oh My OpenCode enable status"""
        config = self.main_window.opencode_config
        if config is None:
            config = {}
            self.main_window.opencode_config = config

        # Detect whether plugin or plugins field is used
        if "plugin" in config:
            field_name = "plugin"
        else:
            field_name = "plugins"

        plugins = config.get(field_name) or []
        if not isinstance(plugins, list):
            plugins = []

        if self._ohmy_enabled:
            # Disable: remove oh-my-opencode from plugins
            new_plugins = []
            for plugin in plugins:
                if isinstance(plugin, str):
                    # Compare after removing hyphen
                    plugin_normalized = plugin.lower().replace("-", "")
                    if "ohmyopencode" not in plugin_normalized:
                        new_plugins.append(plugin)
                elif isinstance(plugin, dict):
                    plugin_name = plugin.get("name", "") or plugin.get("package", "")
                    plugin_normalized = plugin_name.lower().replace("-", "")
                    if "ohmyopencode" not in plugin_normalized:
                        new_plugins.append(plugin)
                else:
                    new_plugins.append(plugin)
            config[field_name] = new_plugins
            self.main_window.save_opencode_config()
            self.show_success("Success", "Oh My OpenCode is disabled")
        elif self._ohmy_installed:
            # Installed but not enabled: add to plugins
            plugins.append("oh-my-opencode")
            config[field_name] = plugins
            self.main_window.save_opencode_config()
            self.show_success("Success", "Oh My OpenCode is enabled")
        else:
            # Not installed: prompt to install
            self.show_warning(
                "Prompt",
                "Please install oh-my-opencode plugin via npm first:\nnpm install -g oh-my-opencode",
            )

        # Refresh status
        self._load_ohmy_data()

    def _on_refresh_ohmy_status(self):
        """Refresh Oh My OpenCode status"""
        # Reload opencode configuration
        from pathlib import Path

        opencode_path = ConfigPaths.get_opencode_config()
        if opencode_path.exists():
            self.main_window.opencode_config = ConfigManager.load_json(opencode_path)

        # Reload ohmyopencode configuration
        ohmy_path = ConfigPaths.get_ohmyopencode_config()
        if ohmy_path.exists():
            self.main_window.ohmyopencode_config = ConfigManager.load_json(ohmy_path)

        # Refresh display
        self._load_ohmy_data()
        self.show_success("Success", "Status refreshed")

    def _on_ohmy_tab_changed(self, route_key: str):
        """Switch Oh My OpenCode tab page"""
        if route_key == "agent":
            self.ohmy_stack.setCurrentIndex(0)
        else:
            self.ohmy_stack.setCurrentIndex(1)

    def _create_ohmy_agent_widget(self, parent) -> QWidget:
        """Create Agent management widget"""
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Agent toolbar
        agent_toolbar = QHBoxLayout()

        self.ohmy_add_agent_btn = PrimaryPushButton(
            FIF.ADD, tr("ohmyagent.add_agent"), widget
        )
        self.ohmy_add_agent_btn.clicked.connect(self._on_add_ohmy_agent)
        agent_toolbar.addWidget(self.ohmy_add_agent_btn)

        self.ohmy_preset_btn = PushButton(
            FIF.LIBRARY, tr("common.add_from_preset"), widget
        )
        self.ohmy_preset_btn.clicked.connect(self._on_add_ohmy_preset)
        agent_toolbar.addWidget(self.ohmy_preset_btn)

        self.ohmy_edit_btn = PushButton(FIF.EDIT, tr("common.edit"), widget)
        self.ohmy_edit_btn.clicked.connect(self._on_edit_ohmy_agent)
        agent_toolbar.addWidget(self.ohmy_edit_btn)

        self.ohmy_delete_btn = PushButton(FIF.DELETE, tr("common.delete"), widget)
        self.ohmy_delete_btn.clicked.connect(self._on_delete_ohmy_agent)
        agent_toolbar.addWidget(self.ohmy_delete_btn)

        # Batch bind models
        agent_toolbar.addWidget(BodyLabel(tr("ohmyagent.bulk_model"), widget))
        self.ohmy_bulk_model_combo = ComboBox(widget)
        self.ohmy_bulk_model_combo.setMinimumWidth(220)
        self.ohmy_bulk_model_combo.currentIndexChanged.connect(
            self._on_ohmy_bulk_model_changed
        )
        agent_toolbar.addWidget(self.ohmy_bulk_model_combo)

        agent_toolbar.addStretch()
        layout.addLayout(agent_toolbar)

        # Agent list
        self.ohmy_agent_table = TableWidget(widget)
        self.ohmy_agent_table.setColumnCount(3)
        self.ohmy_agent_table.setHorizontalHeaderLabels(
            [tr("common.name"), tr("ohmyagent.model"), tr("common.description")]
        )
        self.ohmy_agent_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.Stretch
        )
        self.ohmy_agent_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.ohmy_agent_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.ohmy_agent_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ohmy_agent_table.doubleClicked.connect(self._on_edit_ohmy_agent)
        layout.addWidget(self.ohmy_agent_table, 1)

        return widget

    def _create_ohmy_category_widget(self, parent) -> QWidget:
        """Create Category management widget"""
        widget = QWidget(parent)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 8, 0, 0)
        layout.setSpacing(8)

        # Category toolbar
        category_toolbar = QHBoxLayout()

        self.ohmy_add_category_btn = PrimaryPushButton(
            FIF.ADD, tr("category.add_category"), widget
        )
        self.ohmy_add_category_btn.clicked.connect(self._on_add_ohmy_category)
        category_toolbar.addWidget(self.ohmy_add_category_btn)

        self.ohmy_category_preset_btn = PushButton(
            FIF.LIBRARY, tr("common.add_from_preset"), widget
        )
        self.ohmy_category_preset_btn.clicked.connect(self._on_add_ohmy_category_preset)
        category_toolbar.addWidget(self.ohmy_category_preset_btn)

        self.ohmy_category_edit_btn = PushButton(FIF.EDIT, tr("common.edit"), widget)
        self.ohmy_category_edit_btn.clicked.connect(self._on_edit_ohmy_category)
        category_toolbar.addWidget(self.ohmy_category_edit_btn)

        self.ohmy_category_delete_btn = PushButton(
            FIF.DELETE, tr("common.delete"), widget
        )
        self.ohmy_category_delete_btn.clicked.connect(self._on_delete_ohmy_category)
        category_toolbar.addWidget(self.ohmy_category_delete_btn)

        # Batch bind models
        category_toolbar.addWidget(BodyLabel(tr("ohmyagent.bulk_model"), widget))
        self.ohmy_category_bulk_model_combo = ComboBox(widget)
        self.ohmy_category_bulk_model_combo.setMinimumWidth(220)
        self.ohmy_category_bulk_model_combo.currentIndexChanged.connect(
            self._on_ohmy_category_bulk_model_changed
        )
        category_toolbar.addWidget(self.ohmy_category_bulk_model_combo)

        category_toolbar.addStretch()
        layout.addLayout(category_toolbar)

        # Category list
        self.ohmy_category_table = TableWidget(widget)
        self.ohmy_category_table.setColumnCount(4)
        self.ohmy_category_table.setHorizontalHeaderLabels(
            [
                tr("common.name"),
                tr("ohmyagent.model"),
                "Temperature",
                tr("common.description"),
            ]
        )
        # Adjust column widths
        header = self.ohmy_category_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.Fixed)
        header.resizeSection(0, 160)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.Fixed)
        header.resizeSection(2, 100)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.ohmy_category_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.ohmy_category_table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.ohmy_category_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.ohmy_category_table.doubleClicked.connect(self._on_edit_ohmy_category)
        layout.addWidget(self.ohmy_category_table, 1)

        return widget

    def _load_ohmy_data(self):
        """Load Oh My OpenCode data"""
        # Detect oh-my-opencode installation and enabled status
        config_path = ConfigPaths.get_ohmyopencode_config()
        ohmy_installed = config_path.exists()  # Config file exists = installed

        # Detect enabled status: whether "oh-my-opencode" is in the plugins array
        # Note: Both "oh-my-opencode" and "ohmyopencode" spellings must be checked
        # Note: Field name may be "plugins" (plural) or "plugin" (singular)
        ohmy_enabled = False
        config = self.main_window.opencode_config or {}
        plugins = config.get("plugins") or config.get("plugin") or []
        if isinstance(plugins, list):
            for plugin in plugins:
                if isinstance(plugin, str):
                    # Strip hyphens for comparison to support both spellings
                    plugin_normalized = plugin.lower().replace("-", "")
                    if "ohmyopencode" in plugin_normalized:
                        ohmy_enabled = True
                        break
                elif isinstance(plugin, dict):
                    plugin_name = plugin.get("name", "") or plugin.get("package", "")
                    plugin_normalized = plugin_name.lower().replace("-", "")
                    if "ohmyopencode" in plugin_normalized:
                        ohmy_enabled = True
                        break

        # Display different messages based on installation and enabled status
        if ohmy_installed and ohmy_enabled:
            self.ohmy_status_label.setText("[OK] Installed and enabled")
            self.ohmy_status_label.setStyleSheet("color: #4CAF50;")
            self.ohmy_enable_btn.setText("Disable plugin")
            self.ohmy_enable_btn.setEnabled(True)
        elif ohmy_installed and not ohmy_enabled:
            self.ohmy_status_label.setText("[WARN] Installed but not enabled")
            self.ohmy_status_label.setStyleSheet("color: #ff9800;")
            self.ohmy_enable_btn.setText("Enable Plugin")
            self.ohmy_enable_btn.setEnabled(True)
        elif not ohmy_installed and ohmy_enabled:
            self.ohmy_status_label.setText("[ERROR] Configuration error: enabled but config file missing")
            self.ohmy_status_label.setStyleSheet("color: #f44336;")
            self.ohmy_enable_btn.setText("Disable plugin")
            self.ohmy_enable_btn.setEnabled(True)
        else:
            self.ohmy_status_label.setText("[ERROR] Not installed")
            self.ohmy_status_label.setStyleSheet("color: #f44336;")
            self.ohmy_enable_btn.setText("Install plugin")
            self.ohmy_enable_btn.setEnabled(True)

        # Save status for button usage
        self._ohmy_installed = ohmy_installed
        self._ohmy_enabled = ohmy_enabled

        # Load Agent data
        self._load_ohmy_agents()

        # Load Category data
        self._load_ohmy_categories()

    def _get_ohmy_available_models(self) -> List[str]:
        """Get the list of available models"""
        registry = ModelRegistry(self.main_window.opencode_config)
        return registry.get_all_models()

    def _on_ohmy_bulk_model_changed(self):
        """Bulk modify Agent models"""
        model = self.ohmy_bulk_model_combo.currentText()
        if model == tr("common.keep_all"):
            return
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        agents = config.setdefault("agents", {})
        if not agents:
            return
        for name in agents.keys():
            agents[name]["model"] = model
        self.main_window.save_ohmyopencode_config()
        self._load_ohmy_agents()

    def _on_ohmy_category_bulk_model_changed(self):
        """Bulk modify Category models"""
        model = self.ohmy_category_bulk_model_combo.currentText()
        if model == tr("common.keep_all"):
            return
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        categories = config.setdefault("categories", {})
        if not categories:
            return
        for name in categories.keys():
            categories[name]["model"] = model
        self.main_window.save_ohmyopencode_config()
        self._load_ohmy_categories()

    def _load_ohmy_agents(self):
        """Load Oh My Agent data"""
        self.ohmy_agent_table.setRowCount(0)
        config = self.main_window.ohmyopencode_config or {}
        agents = config.get("agents", {})

        if not isinstance(agents, dict):
            agents = {}

        # Refresh the bulk model combo box
        models = self._get_ohmy_available_models()
        current = self.ohmy_bulk_model_combo.currentText()
        self.ohmy_bulk_model_combo.blockSignals(True)
        self.ohmy_bulk_model_combo.clear()
        self.ohmy_bulk_model_combo.addItem(tr("common.keep_all"))
        self.ohmy_bulk_model_combo.addItems(models)
        if current:
            self.ohmy_bulk_model_combo.setCurrentText(current)
        self.ohmy_bulk_model_combo.blockSignals(False)

        for name, data in agents.items():
            if not isinstance(data, dict):
                continue

            row = self.ohmy_agent_table.rowCount()
            self.ohmy_agent_table.insertRow(row)
            self.ohmy_agent_table.setItem(row, 0, QTableWidgetItem(name))

            # Model combo box
            model_combo = ComboBox(self.ohmy_agent_table)
            model_combo.addItems(models)
            current_model = data.get("model", "")
            if current_model:
                model_combo.setCurrentText(current_model)
            model_combo.currentIndexChanged.connect(
                partial(self._on_ohmy_agent_model_changed, name, model_combo)
            )
            self.ohmy_agent_table.setCellWidget(row, 1, model_combo)

            desc = data.get("description", "")
            if not desc:
                desc = PRESET_AGENTS.get(name, "")
            full_desc = format_ohmy_reference_text(name, desc, is_category=False)
            compact_desc = format_ohmy_compact_text(name, desc, is_category=False)
            desc_item = QTableWidgetItem(compact_desc)
            desc_item.setToolTip(full_desc)
            self.ohmy_agent_table.setItem(row, 2, desc_item)

    def _on_ohmy_agent_model_changed(self, agent_name: str, combo: ComboBox):
        """Agent model changed"""
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        agents = config.setdefault("agents", {})
        if agent_name not in agents:
            return
        agents[agent_name]["model"] = combo.currentText()
        self.main_window.save_ohmyopencode_config()

    def _load_ohmy_categories(self):
        """Load Oh My Category data"""
        self.ohmy_category_table.setRowCount(0)
        config = self.main_window.ohmyopencode_config or {}
        categories = config.get("categories", {})

        if not isinstance(categories, dict):
            categories = {}

        # Refresh the bulk model combo box
        models = self._get_ohmy_available_models()
        current = self.ohmy_category_bulk_model_combo.currentText()
        self.ohmy_category_bulk_model_combo.blockSignals(True)
        self.ohmy_category_bulk_model_combo.clear()
        self.ohmy_category_bulk_model_combo.addItem(tr("common.keep_all"))
        self.ohmy_category_bulk_model_combo.addItems(models)
        if current:
            self.ohmy_category_bulk_model_combo.setCurrentText(current)
        self.ohmy_category_bulk_model_combo.blockSignals(False)

        for name, data in categories.items():
            if not isinstance(data, dict):
                continue

            row = self.ohmy_category_table.rowCount()
            self.ohmy_category_table.insertRow(row)
            self.ohmy_category_table.setItem(row, 0, QTableWidgetItem(name))

            # Model combo box
            model_combo = ComboBox(self.ohmy_category_table)
            model_combo.addItems(models)
            current_model = data.get("model", "")
            if current_model:
                model_combo.setCurrentText(current_model)
            model_combo.currentIndexChanged.connect(
                partial(self._on_ohmy_category_model_changed, name, model_combo)
            )
            self.ohmy_category_table.setCellWidget(row, 1, model_combo)

            self.ohmy_category_table.setItem(
                row, 2, QTableWidgetItem(str(data.get("temperature", 0.7)))
            )

            desc = data.get("description", "")
            if not desc:
                desc = PRESET_CATEGORIES.get(name, {}).get("description", "")
            full_desc = format_ohmy_reference_text(name, desc, is_category=True)
            compact_desc = format_ohmy_compact_text(name, desc, is_category=True)
            desc_item = QTableWidgetItem(compact_desc)
            desc_item.setToolTip(full_desc)
            self.ohmy_category_table.setItem(row, 3, desc_item)

    def _on_ohmy_category_model_changed(self, category_name: str, combo: ComboBox):
        """Category model changed"""
        config = self.main_window.ohmyopencode_config
        if config is None:
            config = {}
            self.main_window.ohmyopencode_config = config
        categories = config.setdefault("categories", {})
        if category_name not in categories:
            return
        categories[category_name]["model"] = combo.currentText()
        self.main_window.save_ohmyopencode_config()

    def _on_config_ohmy(self):
        """Configure Oh My OpenCode"""
        # Open oh-my-opencode.json configuration file
        config_path = ConfigPaths.get_ohmyopencode_config()
        if config_path.exists():
            import subprocess
            import sys

            if sys.platform == "win32":
                subprocess.Popen(["notepad", str(config_path)])
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(config_path)])
            else:
                subprocess.Popen(["xdg-open", str(config_path)])
        else:
            self.show_warning("Prompt", "Configuration file does not exist. Please install the Oh My OpenCode plugin first.")

    def _on_add_ohmy_agent(self):
        """Add Oh My Agent"""
        dialog = OhMyAgentDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_ohmy_agents()
            self.show_success(tr("common.success"), tr("ohmyagent.agent_added"))

    def _on_add_ohmy_preset(self):
        """Add Oh My Agent from preset"""
        dialog = PresetOhMyAgentDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_ohmy_agents()
            self.show_success(tr("common.success"), tr("ohmyagent.preset_agent_added"))

    def _on_edit_ohmy_agent(self):
        """Edit Oh My Agent"""
        row = self.ohmy_agent_table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Agent")
            )
            return

        name = self.ohmy_agent_table.item(row, 0).text()
        dialog = OhMyAgentDialog(self.main_window, agent_name=name, parent=self)
        if dialog.exec_():
            self._load_ohmy_agents()
            self.show_success(tr("common.success"), tr("ohmyagent.agent_updated"))

    def _on_delete_ohmy_agent(self):
        """Delete Oh My Agent"""
        row = self.ohmy_agent_table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Agent")
            )
            return

        name = self.ohmy_agent_table.item(row, 0).text()
        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            tr("dialog.confirm_delete_agent", name=name),
            self,
        )
        if w.exec_():
            config = self.main_window.ohmyopencode_config or {}
            if "agents" in config and name in config["agents"]:
                del config["agents"][name]
                self.main_window.save_ohmyopencode_config()
                self._load_ohmy_agents()
                self.show_success(
                    tr("common.success"), tr("dialog.agent_deleted", name=name)
                )

    def _on_add_ohmy_category(self):
        """Add Oh My Category"""
        dialog = CategoryDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_ohmy_categories()
            self.show_success(tr("common.success"), tr("category.category_added"))

    def _on_add_ohmy_category_preset(self):
        """Add Oh My Category from preset"""
        dialog = PresetCategoryDialog(self.main_window, parent=self)
        if dialog.exec_():
            self._load_ohmy_categories()
            self.show_success(
                tr("common.success"), tr("category.preset_category_added")
            )

    def _on_edit_ohmy_category(self):
        """Edit Oh My Category"""
        row = self.ohmy_category_table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Category")
            )
            return

        name = self.ohmy_category_table.item(row, 0).text()
        dialog = CategoryDialog(self.main_window, category_name=name, parent=self)
        if dialog.exec_():
            self._load_ohmy_categories()
            self.show_success(tr("common.success"), tr("category.category_updated"))

    def _on_delete_ohmy_category(self):
        """Delete Oh My Category"""
        row = self.ohmy_category_table.currentRow()
        if row < 0:
            self.show_warning(
                tr("common.info"), tr("common.please_select_first", item="Category")
            )
            return

        name = self.ohmy_category_table.item(row, 0).text()
        w = FluentMessageBox(
            tr("common.confirm_delete_title"),
            tr("dialog.confirm_delete_category", name=name),
            self,
        )
        if w.exec_():
            config = self.main_window.ohmyopencode_config or {}
            if "categories" in config and name in config["categories"]:
                del config["categories"][name]
                self.main_window.save_ohmyopencode_config()
                self._load_ohmy_categories()
                self.show_success(
                    tr("common.success"), tr("dialog.category_deleted", name=name)
                )

    def _load_plugins(self):
        """Load plugin list"""
        self.table.setRowCount(0)
        config = self.main_window.opencode_config or {}
        plugins = PluginManager.get_installed_plugins(config)

        for plugin in plugins:
            row = self.table.rowCount()
            self.table.insertRow(row)

            # Plugin name
            self.table.setItem(row, 0, QTableWidgetItem(plugin.name))

            # Version
            self.table.setItem(row, 1, QTableWidgetItem(plugin.version))

            # Type
            type_text = "npm" if plugin.type == "npm" else "Local"
            self.table.setItem(row, 2, QTableWidgetItem(type_text))

            # Status
            status_text = "[OK] Enabled" if plugin.enabled else "[ERROR] Disabled"
            self.table.setItem(row, 3, QTableWidgetItem(status_text))

            # Description
            self.table.setItem(row, 4, QTableWidgetItem(plugin.description))

            # Action Buttons
            btn_widget = QWidget()
            btn_layout = QHBoxLayout(btn_widget)
            btn_layout.setContentsMargins(4, 4, 4, 4)
            btn_layout.setSpacing(4)

            # Uninstall button
            uninstall_btn = PushButton("Delete", btn_widget)
            uninstall_btn.setFixedSize(32, 28)
            uninstall_btn.setToolTip("Uninstall plugin")
            uninstall_btn.clicked.connect(
                lambda checked, p=plugin: self._on_uninstall(p)
            )
            btn_layout.addWidget(uninstall_btn)

            self.table.setCellWidget(row, 5, btn_widget)

    def _on_search(self, text: str):
        """Search plugins"""
        text = text.lower()
        for row in range(self.table.rowCount()):
            name = self.table.item(row, 0).text().lower()
            desc = self.table.item(row, 4).text().lower()
            should_show = text in name or text in desc
            self.table.setRowHidden(row, not should_show)

    def _on_install(self):
        """Install plugin"""
        dialog = PluginInstallDialog(self.main_window, self)
        if dialog.exec():
            self._load_plugins()

    def _on_uninstall(self, plugin: PluginConfig):
        """Uninstall plugin"""
        w = FluentMessageBox(
            "Confirm uninstall",
            f"Are you sure you want to uninstall the plugin {plugin.name}?\n\nNote: OpenCode requires a restart to take effect.",
            self,
        )
        if w.exec_():
            config = self.main_window.opencode_config or {}
            if PluginManager.uninstall_plugin(config, plugin):
                self.main_window.save_opencode_config()
                InfoBar.success("Success", f"Plugin {plugin.name} has been uninstalled", parent=self)
                self._load_plugins()
            else:
                InfoBar.error("Failed", "Failed to uninstall plugin", parent=self)

    def _on_check_updates(self):
        """Check for updates"""
        InfoBar.info("Prompt", "Checking for updates...", parent=self)
        # TODO: Implement update check logic
        pass

    def _on_open_market(self):
        """Open plugin marketplace"""
        dialog = PluginMarketDialog(self.main_window, self)
        if dialog.exec():
            self._load_plugins()


class PluginInstallDialog(BaseDialog):
    """Plugin installation dialog"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.setWindowTitle("Install plugin")
        self.setFixedWidth(500)
        self._setup_ui()

    def _setup_ui(self):
        """Initialize UI"""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Installation method selection
        method_label = BodyLabel("Installation method: ", self)
        layout.addWidget(method_label)

        self.npm_radio = RadioButton("Install from npm", self)
        self.npm_radio.setChecked(True)
        self.npm_radio.toggled.connect(self._on_method_changed)
        layout.addWidget(self.npm_radio)

        self.local_radio = RadioButton("Install from local file", self)
        self.local_radio.toggled.connect(self._on_method_changed)
        layout.addWidget(self.local_radio)

        # npm installation area
        self.npm_widget = QWidget(self)
        npm_layout = QVBoxLayout(self.npm_widget)
        npm_layout.setContentsMargins(0, 0, 0, 0)

        npm_label = BodyLabel("npm package name: ", self)
        npm_layout.addWidget(npm_label)

        self.npm_edit = LineEdit(self)
        self.npm_edit.setPlaceholderText(
            "e.g., opencode-skills or opencode-skills@0.1.0"
        )
        npm_layout.addWidget(self.npm_edit)

        hint_label = CaptionLabel("Supports regular and scoped packages (e.g., @my-org/plugin)", self)
        hint_label.setTextColor(QColor(150, 150, 150), QColor(150, 150, 150))
        npm_layout.addWidget(hint_label)

        layout.addWidget(self.npm_widget)

        # Local file installation area
        self.local_widget = QWidget(self)
        local_layout = QVBoxLayout(self.local_widget)
        local_layout.setContentsMargins(0, 0, 0, 0)

        local_label = BodyLabel("Local file: ", self)
        local_layout.addWidget(local_label)

        file_layout = QHBoxLayout()
        self.file_edit = LineEdit(self)
        self.file_edit.setPlaceholderText("Select .js or .ts file")
        self.file_edit.setReadOnly(True)
        file_layout.addWidget(self.file_edit)

        self.browse_btn = PushButton("Browse...", self)
        self.browse_btn.clicked.connect(self._on_browse_file)
        file_layout.addWidget(self.browse_btn)

        local_layout.addLayout(file_layout)
        layout.addWidget(self.local_widget)

        self.local_widget.hide()

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.cancel_btn = PushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)

        self.install_btn = PrimaryPushButton("Install", self)
        self.install_btn.clicked.connect(self._on_install)
        btn_layout.addWidget(self.install_btn)

        layout.addLayout(btn_layout)

    def _on_method_changed(self):
        """Installation method changed"""
        if self.npm_radio.isChecked():
            self.npm_widget.show()
            self.local_widget.hide()
        else:
            self.npm_widget.hide()
            self.local_widget.show()

    def _on_browse_file(self):
        """Browse files"""
        from PyQt5.QtWidgets import QFileDialog

        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select plugin file", "", "JavaScript/TypeScript Files (*.js *.ts)"
        )
        if file_path:
            self.file_edit.setText(file_path)

    def _on_install(self):
        """Install plugin"""
        if self.npm_radio.isChecked():
            # npm installation
            package_name = self.npm_edit.text().strip()
            if not package_name:
                InfoBar.error("Error", "Please enter the npm package name", parent=self)
                return

            # Parse package name and version
            if "@" in package_name and not package_name.startswith("@"):
                # Regular package with version
                parts = package_name.rsplit("@", 1)
                name = parts[0]
                version = parts[1] if len(parts) > 1 else ""
            elif package_name.startswith("@") and package_name.count("@") > 1:
                # Scoped package with version
                parts = package_name.rsplit("@", 1)
                name = parts[0]
                version = parts[1] if len(parts) > 1 else ""
            else:
                name = package_name
                version = ""

            config = self.main_window.opencode_config or {}
            if PluginManager.install_npm_plugin(config, name, version):
                self.main_window.save_opencode_config()
                InfoBar.success(
                    "Success",
                    f"Plugin {package_name} has been added to the configuration\n\nOpenCode will automatically install it on the next startup",
                    parent=self,
                )
                self.accept()
            else:
                InfoBar.error("Failed", "Failed to install plugin", parent=self)

        else:
            # Local file installation
            file_path = self.file_edit.text().strip()
            if not file_path:
                InfoBar.error("Error", "Please select a plugin file", parent=self)
                return

            InfoBar.info("Prompt", "Local plugin installation is not yet implemented", parent=self)


class PluginMarketDialog(BaseDialog):
    """Plugin market dialog"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.setWindowTitle("Plugin Market")
        self.setFixedSize(800, 600)
        self._setup_ui()
        self._load_market()

    def _setup_ui(self):
        """Initialize UI"""
        layout = QVBoxLayout(self)
        layout.setSpacing(16)

        # Title
        title_label = SubtitleLabel("Preset plugins", self)
        layout.addWidget(title_label)

        # Plugin list
        self.table = TableWidget(self)
        self.table.setColumnCount(4)
        self.table.setHorizontalHeaderLabels(["Plugin Name", "Category", "Description", "Actions"])
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.horizontalHeader().setSectionResizeMode(
            2, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            3, QHeaderView.ResizeMode.ResizeToContents
        )
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)

        # Close button
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self.close_btn = PrimaryPushButton("Close", self)
        self.close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(self.close_btn)

        layout.addLayout(btn_layout)

    def _load_market(self):
        """Load plugin market"""
        self.table.setRowCount(0)

        for plugin_info in PRESET_PLUGINS:
            row = self.table.rowCount()
            self.table.insertRow(row)

            # Plugin name
            name_item = QTableWidgetItem(plugin_info["display_name"])
            self.table.setItem(row, 0, name_item)

            # Category
            category_item = QTableWidgetItem(plugin_info["category"])
            self.table.setItem(row, 1, category_item)

            # Description
            desc_item = QTableWidgetItem(plugin_info["description"])
            self.table.setItem(row, 2, desc_item)

            # Action Buttons
            btn_widget = QWidget()
            btn_layout = QHBoxLayout(btn_widget)
            btn_layout.setContentsMargins(4, 4, 4, 4)
            btn_layout.setSpacing(4)

            # Install button
            install_btn = PrimaryPushButton("Install", btn_widget)
            install_btn.setFixedSize(60, 28)
            install_btn.clicked.connect(
                lambda checked, info=plugin_info: self._on_install_from_market(info)
            )
            btn_layout.addWidget(install_btn)

            self.table.setCellWidget(row, 3, btn_widget)

    def _on_install_from_market(self, plugin_info: Dict[str, Any]):
        """Install plugin from market"""
        package_name = plugin_info["npm_package"]

        config = self.main_window.opencode_config or {}
        if PluginManager.install_npm_plugin(config, package_name, ""):
            self.main_window.save_opencode_config()
            InfoBar.success(
                "Success",
                f"Plugin {plugin_info['display_name']} has been added to the configuration\n\nOpenCode will automatically install it on the next startup",
                parent=self,
            )
        else:
            InfoBar.error("Failed", "Failed to install plugin", parent=self)


# ==================== Entry Point ====================
def main():
    # Suppress Qt font enumeration warnings
    import os

    os.environ["QT_LOGGING_RULES"] = "qt.qpa.fonts.warning=false"

    # Enable high DPI support
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_UseHighDpiPixmaps)

    app = QApplication(sys.argv)
    app.setApplicationName("ConfigCode")
    app.setApplicationVersion(APP_VERSION)

    # Load theme preference on startup (default: dark)
    theme_mode = "dark"
    try:
        pref_path = ConfigPaths.get_app_file("ui")
        if pref_path.exists():
            with open(pref_path, "r", encoding="utf-8") as f:
                pref_data = json.load(f)
            if isinstance(pref_data, dict):
                theme_mode = pref_data.get("theme", "dark")
    except Exception:
        theme_mode = "dark"

    if theme_mode == "light":
        setTheme(Theme.LIGHT)
    elif theme_mode == "auto":
        setTheme(Theme.AUTO)
    else:
        setTheme(Theme.DARK)
    setThemeColor("#2979FF")

    # Set global font — optimized font stack
    font = QFont()
    font.setFamilies(
        [
            "-apple-system",
            "BlinkMacSystemFont",
            "Segoe UI",
            "Roboto",
            "Microsoft YaHei UI",
            "Microsoft YaHei UI",
            "PingFang SC",
        ]
    )
    font.setPointSize(10)
    app.setFont(font)

    # Apply global styles
    app.setStyleSheet(UIConfig.get_stylesheet())

    window = MainWindow()

    # Ensure window is displayed on screen
    window.show()
    window.raise_()
    window.activateWindow()

    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
