from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, Optional, Tuple

from .opencode_v2 import from_app, to_app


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
        try:
            # Automatically back up current file before saving
            if backup_manager and path.exists():
                backup_manager.backup(path, tag="before-save")

            # Detect if file is JSONC (contains comments)
            if path.exists() and ConfigManager.has_jsonc_comments(path):
                jsonc_warning = True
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
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data_to_save, f, indent=2, ensure_ascii=False)
            return True, jsonc_warning
        except Exception as e:
            print(f"Save failed {path}: {e}")
            return False, jsonc_warning
