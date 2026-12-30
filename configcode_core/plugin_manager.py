from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class PluginConfig:
    """Plugin configuration data class"""

    name: str
    version: str
    type: str
    source: str
    enabled: bool
    description: str
    homepage: str
    installed_at: str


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

        plugin_list = config.get("plugin", [])
        if isinstance(plugin_list, list):
            for plugin_entry in plugin_list:
                if isinstance(plugin_entry, (list, tuple)) and plugin_entry:
                    plugin_entry = plugin_entry[0]  # [package, options]
                if isinstance(plugin_entry, str):
                    if "@" in plugin_entry and not plugin_entry.startswith("@"):
                        parts = plugin_entry.rsplit("@", 1)
                        name = parts[0]
                        version = parts[1] if len(parts) > 1 else "latest"
                    elif plugin_entry.startswith("@") and plugin_entry.count("@") > 1:
                        parts = plugin_entry.rsplit("@", 1)
                        name = parts[0]
                        version = parts[1] if len(parts) > 1 else "latest"
                    else:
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

        return plugins

    @staticmethod
    def install_npm_plugin(
        config: Dict[str, Any], package_name: str, version: str = ""
    ) -> bool:
        """Install npm plugin"""
        try:
            if version and version != "latest":
                full_name = f"{package_name}@{version}"
            else:
                full_name = package_name

            if "plugin" not in config:
                config["plugin"] = []

            plugin_list = config["plugin"]
            if not isinstance(plugin_list, list):
                plugin_list = []
                config["plugin"] = plugin_list

            base_name = _plugin_base(package_name)
            for i, existing in enumerate(plugin_list):
                if isinstance(existing, str):
                    existing_base = _plugin_base(existing)
                    if existing_base == base_name:
                        plugin_list[i] = full_name
                        return True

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
                plugin_list = config.get("plugin", [])
                if isinstance(plugin_list, list):
                    base_name = _plugin_base(plugin.name)
                    config["plugin"] = [
                        p
                        for p in plugin_list
                        if _plugin_base(p) != base_name
                    ]
                    return True
            elif plugin.type == "local":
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
