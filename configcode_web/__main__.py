from __future__ import annotations

# pyright: reportMissingImports=false

import argparse
import os
import secrets
import webbrowser
from pathlib import Path

from nicegui import ui

# When NiceGUI reload=True, this module is re-imported via multiprocessing,
# child processes cannot re-parse arguments, so parameters are passed via environment variables.
_is_mp_child = os.environ.get("_CONFIGCODE_MP_CHILD") == "1"

if not _is_mp_child:
    _parser = argparse.ArgumentParser(description="ConfigCode Web")
    _parser.add_argument("--port", type=int, default=8080)
    _parser.add_argument("--host", type=str, default="127.0.0.1")
    _parser.add_argument("--no-auth", action="store_true")
    _parser.add_argument("--debug", action="store_true")
    _parser.add_argument(
        "--config-dir",
        type=str,
        default="",
        help="Custom config directory path (default: ~/.config/opencode/)",
    )
    _parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Do not automatically open browser on startup",
    )
    _args = _parser.parse_args()
    os.environ["_CONFIGCODE_MP_CHILD"] = "1"
    os.environ["_CONFIGCODE_HOST"] = _args.host
    os.environ["_CONFIGCODE_PORT"] = str(_args.port)
    os.environ["_CONFIGCODE_NO_AUTH"] = "1" if _args.no_auth else ""
    os.environ["_CONFIGCODE_DEBUG"] = "1" if _args.debug else ""
    os.environ["_CONFIGCODE_NO_BROWSER"] = "1" if _args.no_browser else ""
    # --config-dir > environment variable OPENCODE_CONFIG_DIR > default
    _cfg_dir = _args.config_dir or os.environ.get("OPENCODE_CONFIG_DIR", "")
    os.environ["_CONFIGCODE_CONFIG_DIR"] = _cfg_dir

# Read environment variables
_host = os.environ.get("_CONFIGCODE_HOST", "127.0.0.1")
_port = int(os.environ.get("_CONFIGCODE_PORT", "8080"))
_no_auth = bool(os.environ.get("_CONFIGCODE_NO_AUTH"))
_debug = bool(os.environ.get("_CONFIGCODE_DEBUG"))
_no_browser = bool(os.environ.get("_CONFIGCODE_NO_BROWSER"))
_cfg_dir = os.environ.get("_CONFIGCODE_CONFIG_DIR", "")

# Apply custom config path before importing app modules so path-dependent
# singletons (i18n, theme, auth) initialize against the right directory.
if _cfg_dir:
    _resolved_cfg_dir = Path(_cfg_dir).expanduser().resolve()
    _resolved_cfg_dir.mkdir(parents=True, exist_ok=True)
    os.environ["OPENCODE_CONFIG_DIR"] = str(_resolved_cfg_dir)
    from configcode_core import ConfigPaths  # type: ignore

    ConfigPaths.set_config_base_dir(_resolved_cfg_dir)

from .app import configure_app  # noqa: E402

auth_manager = configure_app(no_auth=_no_auth, debug=_debug)

if not _is_mp_child and auth_manager is not None:
    generated_password = auth_manager.ensure_admin_password()
    if generated_password:
        print("\n[ConfigCode Web] First-time startup has generated admin password — please save it immediately:")
        print(f"[ConfigCode Web] Admin password: {generated_password}\n")

if not _is_mp_child:
    from configcode_core import ConfigPaths as _CP  # type: ignore

    print(f"[ConfigCode Web] Config directory: {_CP.get_config_base_dir()}")
    print(f"[ConfigCode Web] Access URL: http://{_host}:{_port}")

# Automatically open browser
if not _is_mp_child and not _no_browser:
    import threading

    def _open_browser() -> None:
        import time

        time.sleep(1.5)
        webbrowser.open(f"http://{_host}:{_port}")

    threading.Thread(target=_open_browser, daemon=True).start()

_storage_secret = auth_manager.jwt_secret if auth_manager else secrets.token_urlsafe(48)

ui.run(
    host=_host,
    port=_port,
    reload=_debug,
    show=False,
    storage_secret=_storage_secret,
)
