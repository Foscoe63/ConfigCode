from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple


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
            "icon": "⚡",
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
            "icon": "⚙️",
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
            "icon": "🚀",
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
            "icon": "💎",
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
            "icon": "🎨",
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
            "icon": "🔧",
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
        self, name: str, description: str, agents: Dict, icon: str = "📁"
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
                    icon=group.get("icon", "📁"),
                    agents=group["agents"],
                )
                return group_id
            else:
                # Create new group
                return self.create_group(
                    name=group["name"],
                    description=group["description"],
                    agents=group["agents"],
                    icon=group.get("icon", "📁"),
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
