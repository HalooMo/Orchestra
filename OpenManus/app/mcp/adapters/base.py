"""Shared MCP adapter status shape."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, TypedDict


class McpStatusEntry(TypedDict, total=False):
    alias: str
    transport: str
    ok: bool
    error: Optional[str]
    connector_id: Optional[str]


def status_ok(alias: str, transport: str, **extra: Any) -> McpStatusEntry:
    entry: McpStatusEntry = {"alias": alias, "transport": transport, "ok": True}
    entry.update(extra)  # type: ignore[typeddict-item]
    return entry


def status_err(
    alias: str, transport: str, error: str, **extra: Any
) -> McpStatusEntry:
    entry: McpStatusEntry = {
        "alias": alias,
        "transport": transport,
        "ok": False,
        "error": error,
    }
    entry.update(extra)  # type: ignore[typeddict-item]
    return entry


def transport_of(cfg: Dict[str, Any]) -> str:
    return (
        str(cfg.get("transport") or cfg.get("type") or "").strip().lower()
    )


def is_remote_transport(transport: str) -> bool:
    return transport in {"remote", "http"}


def is_local_transport(transport: str) -> bool:
    return transport in {"stdio", "sse"}
