"""Page registration entry point — unified registration of all business pages"""

from __future__ import annotations

from ..auth import AuthManager as WebAuth

from . import (
    agent,
    backup,
    category,
    cli_export,
    compaction,
    help_page,
    home,
    import_page,
    mcp,
    model,
    monitor,
    native_provider,
    permission,
    plugin,
    provider,
    remote,
    rules,
    skill,
)

# All page modules (each module must expose the register_page(auth) function)
_PAGE_MODULES = [
    home,
    provider,
    native_provider,
    model,
    mcp,
    agent,
    category,
    permission,
    skill,
    plugin,
    rules,
    compaction,
    import_page,
    cli_export,
    monitor,
    backup,
    remote,
    help_page,
]


def register_all_pages(auth: WebAuth | None) -> None:
    """Register all business page routes"""
    for mod in _PAGE_MODULES:
        mod.register_page(auth)
