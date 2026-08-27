"""Pluggable capabilities: live tools, auth-gated integrations, and stubs."""

from jarvis_orchestrator.capabilities.catalog import (
    all_capabilities,
    execute,
    heal_all,
    list_public,
    probe_boot_messages,
)

__all__ = [
    "all_capabilities",
    "execute",
    "heal_all",
    "list_public",
    "probe_boot_messages",
]
