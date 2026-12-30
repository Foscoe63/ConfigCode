from __future__ import annotations

import base64
import json
import platform
import shlex
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

from .config_paths import ConfigPaths

# paramiko is an optional dependency: remote functionality will be unavailable if not installed
try:
    import paramiko  # pyright: ignore[reportMissingModuleSource]
except Exception:  # pragma: no cover - fallback when optional dependency import fails
    paramiko = None


ConfigType = Literal["opencode", "oh-my-opencode", "auth"]


@dataclass
class RemoteServer:
    """Remote server connection information.

    Field descriptions:
    - host: Server address
    - port: SSH port, default 22
    - username: Login username
    - auth_type: Authentication type, 'password' or 'key'
    - password: Password (stored in plaintext in memory only; encoding recommended for persistence)
    - key_path: Private key path (local path)
    - nickname: Server nickname (for UI display)
    - custom_config_path: Custom remote config directory path (optional)
    """

    host: str
    port: int = 22
    username: str = ""
    auth_type: Literal["password", "key"] = "password"
    password: Optional[str] = None
    key_path: Optional[str] = None
    nickname: str = ""
    custom_config_path: Optional[str] = None

    def unique_id(self) -> str:
        """Return server unique ID for use as connection pool index."""
        return f"{self.username}@{self.host}:{self.port}"

    def to_dict(self, encode_password: bool = True) -> Dict[str, Any]:
        """Serialize to dict, optionally base64-encoding the password for storage."""
        data = asdict(self)
        if encode_password and data.get("password"):
            raw = data["password"].encode("utf-8")
            data["password"] = base64.b64encode(raw).decode("utf-8")
            data["password_encoded"] = True
        else:
            data["password_encoded"] = False
        return data

    @staticmethod
    def from_dict(data: Dict[str, Any], decode_password: bool = True) -> "RemoteServer":
        """Deserialize from dict to RemoteServer."""
        parsed = dict(data or {})
        encoded = bool(parsed.pop("password_encoded", False))

        if decode_password and encoded and parsed.get("password"):
            try:
                parsed["password"] = base64.b64decode(parsed["password"]).decode(
                    "utf-8"
                )
            except Exception:
                # On decode failure, retain original value instead of raising an error to prevent entire list from becoming unusable due to legacy data
                pass

        return RemoteServer(
            host=parsed.get("host", ""),
            port=int(parsed.get("port", 22) or 22),
            username=parsed.get("username", ""),
            auth_type=parsed.get("auth_type", "password"),
            password=parsed.get("password"),
            key_path=parsed.get("key_path"),
            nickname=parsed.get("nickname", ""),
            custom_config_path=parsed.get("custom_config_path"),
        )


class RemoteManager:
    """Remote OpenCode Configuration Manager (based on SSH/paramiko)."""

    _CONFIG_FILENAME_MAP: Dict[str, str] = {
        "opencode": "opencode.json",
        "opencode.json": "opencode.json",
        "oh-my-opencode": "oh-my-opencode.json",
        "ohmyopencode": "oh-my-opencode.json",
        "oh-my-opencode.json": "oh-my-opencode.json",
        "auth": "auth.json",
        "auth.json": "auth.json",
    }

    def __init__(self, timeout: int = 10):
        self.timeout = timeout
        self._clients: Dict[str, Any] = {}

    @staticmethod
    def _ensure_paramiko() -> None:
        """Ensure paramiko is available."""
        if paramiko is None:
            raise RuntimeError(
                "paramiko is not installed; remote management functionality is unavailable. Please run: pip install paramiko"
            )

    @staticmethod
    def _normalize_config_type(config_type: str) -> str:
        """Normalize config type and return corresponding filename."""
        key = (config_type or "").strip().lower()
        if key not in RemoteManager._CONFIG_FILENAME_MAP:
            raise ValueError(
                f"Unsupported config type: {config_type}. Supported types: opencode, oh-my-opencode, auth"
            )
        return RemoteManager._CONFIG_FILENAME_MAP[key]

    def _connect_auth(self, client: Any, server: RemoteServer) -> None:
        """Establish SSH connection based on authentication method."""
        if server.auth_type == "key":
            if not server.key_path:
                raise ValueError("key_path must be provided when using key-based authentication")

            key_path = Path(server.key_path).expanduser()
            if not key_path.exists():
                raise FileNotFoundError(f"Private key file not found: {key_path}")

            client.connect(
                hostname=server.host,
                port=server.port,
                username=server.username,
                key_filename=str(key_path),
                timeout=self.timeout,
                look_for_keys=False,
                allow_agent=False,
            )
            return

        if server.auth_type == "password":
            if not server.password:
                raise ValueError("password must be provided when using password-based authentication")

            client.connect(
                hostname=server.host,
                port=server.port,
                username=server.username,
                password=server.password,
                timeout=self.timeout,
                look_for_keys=False,
                allow_agent=False,
            )
            return

        raise ValueError(f"Unsupported auth_type: {server.auth_type}")

    def connect(self, server: RemoteServer) -> Tuple[bool, str]:
        """Connect to remote server."""
        try:
            self._ensure_paramiko()
            key = server.unique_id()

            # Reuse existing connection if already connected
            if key in self._clients:
                transport = self._clients[key].get_transport()
                if transport and transport.is_active():
                    return True, "Connected (reusing existing connection)"
                self.disconnect(server)

            pm = paramiko
            if pm is None:
                raise RuntimeError("paramiko unavailable")

            client = pm.SSHClient()
            client.set_missing_host_key_policy(pm.AutoAddPolicy())
            self._connect_auth(client, server)
            self._clients[key] = client
            return True, "Connection successful"
        except Exception as e:
            return False, f"Connection failed: {e}"

    def disconnect(self, server: RemoteServer) -> None:
        """Disconnect from a single server."""
        key = server.unique_id()
        client = self._clients.pop(key, None)
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def disconnect_all(self) -> None:
        """Disconnect all connections."""
        for key, client in list(self._clients.items()):
            try:
                client.close()
            except Exception:
                pass
            self._clients.pop(key, None)

    def test_connection(self, server: RemoteServer) -> Tuple[bool, str]:
        """Test remote connection availability."""
        ok, msg = self.connect(server)
        if not ok:
            return False, msg

        try:
            code, out, err = self._exec(server, "echo OCCM_REMOTE_OK")
            if code == 0 and out.strip() == "OCCM_REMOTE_OK":
                return True, "Connection test successful"
            return False, f"Connection test failed: {err or out}"
        except Exception as e:
            return False, f"Connection test exception: {e}"

    def _get_client(self, server: RemoteServer) -> Any:
        """Get available client; automatically reconnect if unavailable."""
        self._ensure_paramiko()
        key = server.unique_id()

        client = self._clients.get(key)
        if client:
            transport = client.get_transport()
            if transport and transport.is_active():
                return client

        ok, msg = self.connect(server)
        if not ok:
            raise ConnectionError(msg)

        return self._clients[key]

    def _exec(self, server: RemoteServer, command: str) -> Tuple[int, str, str]:
        """Execute remote command and return (exit_code, stdout, stderr)."""
        client = self._get_client(server)
        stdin, stdout, stderr = client.exec_command(command, timeout=self.timeout)
        # Explicitly close stdin to prevent blocking in some scenarios
        try:
            stdin.close()
        except Exception:
            pass

        out = stdout.read().decode("utf-8", errors="replace")
        err = stderr.read().decode("utf-8", errors="replace")
        code = stdout.channel.recv_exit_status()
        return code, out, err

    def _expand_remote_path(self, server: RemoteServer, path: str) -> str:
        """Expand ~ in remote paths."""
        quoted = shlex.quote(path)
        cmd = f'python3 -c "import os; print(os.path.expanduser({quoted}))"'
        code, out, err = self._exec(server, cmd)
        if code == 0 and out.strip():
            return out.strip()

        # Fall back to shell-based method when python3 is unavailable
        shell_cmd = f"sh -lc 'eval echo {shlex.quote(path)}'"
        code2, out2, err2 = self._exec(server, shell_cmd)
        if code2 == 0 and out2.strip():
            return out2.strip()

        raise RuntimeError(f"Remote path expansion failed: {err or err2 or out or out2}")

    def _get_remote_config_dir(self, server: RemoteServer) -> str:
        """Get remote config directory.

        Rules:
        1) If server.custom_config_path exists, use it with priority
        2) Otherwise, default to Linux path ~/.config/opencode
        """
        base = server.custom_config_path or "~/.config/opencode"

        # Linux is the primary target platform; for other systems, issue a warning but still attempt execution
        if platform.system().lower().startswith("win"):
            # Local platform being Windows does not affect remote paths; keep comment to clarify cross-platform invocation
            pass

        return self._expand_remote_path(server, base)

    def _get_remote_config_path(self, server: RemoteServer, config_type: str) -> str:
        """Get full remote config file path based on config type."""
        filename = self._normalize_config_type(config_type)
        base_dir = self._get_remote_config_dir(server)
        return f"{base_dir.rstrip('/')}/{filename}"

    def read_remote_config(
        self, server: RemoteServer, config_type: str
    ) -> Dict[str, Any]:
        """Read remote config file (opencode/oh-my-opencode/auth)."""
        try:
            remote_path = self._get_remote_config_path(server, config_type)
            client = self._get_client(server)
            sftp = client.open_sftp()
            try:
                with sftp.open(remote_path, "r") as fp:
                    content = fp.read().decode("utf-8", errors="replace")
            finally:
                sftp.close()

            if not content.strip():
                return {}

            return json.loads(content)
        except FileNotFoundError:
            raise FileNotFoundError(f"Remote config file not found: {config_type}")
        except json.JSONDecodeError as e:
            raise ValueError(f"Remote config file JSON parsing failed: {e}")
        except Exception as e:
            raise RuntimeError(f"Failed to read remote config: {e}")

    def write_remote_config(
        self, server: RemoteServer, config_type: str, data: Dict[str, Any]
    ) -> bool:
        """Write remote config file."""
        if not isinstance(data, dict):
            raise ValueError("Write failed: data must be a dict")

        try:
            remote_path = self._get_remote_config_path(server, config_type)
            remote_dir = str(Path(remote_path).parent).replace("\\", "/")

            # Ensure remote directory exists
            mk_cmd = f"mkdir -p {shlex.quote(remote_dir)}"
            code, _, err = self._exec(server, mk_cmd)
            if code != 0:
                raise RuntimeError(f"Failed to create remote directory: {err}")

            payload = json.dumps(data, indent=2, ensure_ascii=False)
            client = self._get_client(server)
            sftp = client.open_sftp()
            try:
                with sftp.open(remote_path, "w") as fp:
                    fp.write(payload)
            finally:
                sftp.close()

            return True
        except Exception as e:
            raise RuntimeError(f"Failed to write remote config: {e}")

    def create_remote_backup(self, server: RemoteServer) -> str:
        """Create remote backup (package current config files into a timestamped archive)."""
        try:
            config_dir = self._get_remote_config_dir(server)
            backup_dir = f"{config_dir.rstrip('/')}/backups"
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")

            # Only backup existing files to avoid cp errors
            cmd = (
                f"mkdir -p {shlex.quote(backup_dir)} && "
                f"for f in opencode.json oh-my-opencode.json auth.json; do "
                f"if [ -f {shlex.quote(config_dir)}/$f ]; then "
                f"cp {shlex.quote(config_dir)}/$f {shlex.quote(backup_dir)}/$f.{timestamp}.bak; "
                f"fi; "
                f"done"
            )
            code, _, err = self._exec(server, cmd)
            if code != 0:
                raise RuntimeError(err or "Unknown error")

            return backup_dir
        except Exception as e:
            raise RuntimeError(f"Failed to create remote backup: {e}")

    def list_remote_backups(self, server: RemoteServer) -> List[Dict[str, Any]]:
        """List remote backup files."""
        try:
            config_dir = self._get_remote_config_dir(server)
            backup_dir = f"{config_dir.rstrip('/')}/backups"

            client = self._get_client(server)
            sftp = client.open_sftp()
            try:
                try:
                    attrs = sftp.listdir_attr(backup_dir)
                except FileNotFoundError:
                    return []

                items: List[Dict[str, Any]] = []
                for attr in attrs:
                    name = attr.filename
                    if not name.endswith(".bak"):
                        continue
                    items.append(
                        {
                            "name": name,
                            "path": f"{backup_dir}/{name}",
                            "size": attr.st_size,
                            "mtime": datetime.fromtimestamp(attr.st_mtime).strftime(
                                "%Y-%m-%d %H:%M:%S"
                            ),
                        }
                    )

                items.sort(key=lambda x: x["mtime"], reverse=True)
                return items
            finally:
                sftp.close()
        except Exception as e:
            raise RuntimeError(f"Failed to list remote backups: {e}")

    def get_remote_opencode_status(self, server: RemoteServer) -> Dict[str, Any]:
        """Check the remote OpenCode runtime status."""
        result: Dict[str, Any] = {
            "connected": False,
            "opencode_installed": False,
            "version": None,
            "process_running": False,
            "processes": [],
            "config_dir": None,
            "config_dir_exists": False,
            "error": None,
        }

        try:
            ok, msg = self.test_connection(server)
            if not ok:
                result["error"] = msg
                return result

            result["connected"] = True

            config_dir = self._get_remote_config_dir(server)
            result["config_dir"] = config_dir

            # Detect whether the configuration directory exists
            code, _, _ = self._exec(server, f"test -d {shlex.quote(config_dir)}")
            result["config_dir_exists"] = code == 0

            # Detect the opencode command
            cmd_version = (
                "sh -lc 'command -v opencode >/dev/null 2>&1 && opencode --version'"
            )
            code, out, _ = self._exec(server, cmd_version)
            if code == 0 and out.strip():
                result["opencode_installed"] = True
                result["version"] = out.strip().splitlines()[0]

            # Detect the process
            cmd_proc = "sh -lc 'pgrep -fa opencode || true'"
            _, out_proc, _ = self._exec(server, cmd_proc)
            process_lines = [
                line.strip() for line in out_proc.splitlines() if line.strip()
            ]
            result["processes"] = process_lines
            result["process_running"] = len(process_lines) > 0
            return result
        except Exception as e:
            result["error"] = f"Failed to check remote status: {e}"
            return result


class RemoteServerStore:
    """Local storage for remote server list."""

    def __init__(self, store_path: Optional[Path] = None):
        self.store_path = (
            store_path
            if store_path is not None
            else ConfigPaths.get_config_base_dir() / "occm-servers.json"
        )

    def _load_raw(self) -> List[Dict[str, Any]]:
        """Load raw server list data."""
        try:
            if not self.store_path.exists():
                return []
            with open(self.store_path, "r", encoding="utf-8") as f:
                data = json.load(f)

            if isinstance(data, list):
                return data
            return []
        except Exception:
            # To ensure availability, return an empty list on read failure; let the upper layer decide whether to prompt
            return []

    def _save_raw(self, items: List[Dict[str, Any]]) -> bool:
        """Save raw server list data."""
        try:
            self.store_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.store_path, "w", encoding="utf-8") as f:
                json.dump(items, f, indent=2, ensure_ascii=False)
            return True
        except Exception:
            return False

    def list_servers(self, decode_password: bool = True) -> List[RemoteServer]:
        """List all servers."""
        servers: List[RemoteServer] = []
        for item in self._load_raw():
            try:
                servers.append(
                    RemoteServer.from_dict(item, decode_password=decode_password)
                )
            except Exception:
                # A single-item exception does not affect reading of other items
                continue
        return servers

    def add_server(self, server: RemoteServer) -> bool:
        """Add a server; reject duplicates if the unique ID already exists."""
        try:
            items = self._load_raw()
            existing = [RemoteServer.from_dict(i, decode_password=False) for i in items]
            if any(s.unique_id() == server.unique_id() for s in existing):
                return False

            items.append(server.to_dict(encode_password=True))
            return self._save_raw(items)
        except Exception:
            return False

    def remove_server(self, unique_id: str) -> bool:
        """Remove a server by unique ID."""
        try:
            items = self._load_raw()
            new_items: List[Dict[str, Any]] = []
            removed = False

            for item in items:
                server = RemoteServer.from_dict(item, decode_password=False)
                if server.unique_id() == unique_id:
                    removed = True
                    continue
                new_items.append(item)

            if not removed:
                return False
            return self._save_raw(new_items)
        except Exception:
            return False

    def update_server(self, unique_id: str, server: RemoteServer) -> bool:
        """Update a server by unique ID."""
        try:
            items = self._load_raw()
            updated = False
            result_items: List[Dict[str, Any]] = []

            for item in items:
                old = RemoteServer.from_dict(item, decode_password=False)
                if old.unique_id() == unique_id:
                    result_items.append(server.to_dict(encode_password=True))
                    updated = True
                else:
                    result_items.append(item)

            if not updated:
                return False
            return self._save_raw(result_items)
        except Exception:
            return False
