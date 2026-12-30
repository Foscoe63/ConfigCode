from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional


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
