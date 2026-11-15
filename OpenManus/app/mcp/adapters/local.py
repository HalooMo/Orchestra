"""Local MCP adapter: stdio / sse via Manus.connect_mcp_server."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Dict, List, Optional

from app.mcp.adapters.base import (
    McpStatusEntry,
    is_local_transport,
    is_remote_transport,
    status_err,
    status_ok,
    transport_of,
)

logger = logging.getLogger(__name__)


class LocalMcpAdapter:
    """Connect profile stdio/sse MCP servers onto a Manus instance (fail-soft)."""

    def __init__(self, host: Any) -> None:
        self._host = host
        self._status: Dict[str, McpStatusEntry] = {}

    def status(self) -> List[McpStatusEntry]:
        return list(self._status.values())

    def mark_skipped(self, alias: str, transport: str, reason: str) -> None:
        self._status[alias] = status_err(alias, transport, reason)

    async def connect(self, alias: str, cfg: Dict[str, Any]) -> None:
        transport = transport_of(cfg)
        if is_remote_transport(transport):
            return
        if not is_local_transport(transport):
            self._status[alias] = status_err(
                alias, transport or "unknown", f"unsupported local transport {transport!r}"
            )
            return
        try:
            if transport == "sse":
                url = str(cfg.get("url") or cfg.get("endpoint") or "").strip()
                if not url:
                    raise ValueError("sse requires url/endpoint")
                await self._host.connect_mcp_server(url, alias)
            else:
                command = str(cfg.get("command") or "").strip()
                if not command:
                    raise ValueError("stdio requires command")
                prefix = cfg.get("tool_prefix")
                if prefix is None:
                    prefix = True
                env = cfg.get("env") or None
                if env is not None and not isinstance(env, dict):
                    env = None
                await self._host.connect_mcp_server(
                    command,
                    alias,
                    use_stdio=True,
                    stdio_args=list(cfg.get("args") or []),
                    tool_name_prefix=bool(prefix),
                    stdio_env=env,
                )
            self._status[alias] = status_ok(alias, transport)
            logger.info("Local MCP connected (%s): %s", transport, alias)
        except BaseException as exc:  # noqa: BLE001 — CancelledError must not kill daemon
            logger.error("Failed local MCP %s: %s", alias, exc)
            self._status[alias] = status_err(alias, transport, str(exc))
            # Swallowing CancelledError leaves Task cancelled → next await dies.
            if isinstance(exc, asyncio.CancelledError):
                task = asyncio.current_task()
                uncancel = getattr(task, "uncancel", None) if task else None
                if callable(uncancel):
                    while getattr(task, "cancelling", lambda: 0)():
                        uncancel()

    async def connect_all(self, servers: Dict[str, Dict[str, Any]]) -> None:
        for alias, cfg in (servers or {}).items():
            if not isinstance(cfg, dict):
                continue
            await self.connect(str(alias), cfg)

    async def disconnect(self, alias: str) -> None:
        await self._host.disconnect_mcp_server(alias)
        self._status.pop(alias, None)

    async def disconnect_all(self) -> None:
        # Empty server_id disconnects all MCP clients on Manus.
        try:
            await self._host.disconnect_mcp_server("")
        except BaseException as exc:  # noqa: BLE001 — CancelledError on stdio aclose
            logger.warning("disconnect_all host error (continuing): %s", exc)
        self._status.clear()
