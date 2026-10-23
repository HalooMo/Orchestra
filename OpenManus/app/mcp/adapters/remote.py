"""Remote MCP adapter: register servers on mcp_connector (Main owns sessions)."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from app.mcp.adapters.base import (
    McpStatusEntry,
    is_remote_transport,
    status_err,
    status_ok,
    transport_of,
)

logger = logging.getLogger(__name__)


class RemoteMcpAdapter:
    """Push remote profile entries into McpConnector.set_remote_servers."""

    def __init__(self, mcp_connector: Any = None) -> None:
        self._connector = mcp_connector
        self._status: Dict[str, McpStatusEntry] = {}

    def bind_connector(self, mcp_connector: Any) -> None:
        self._connector = mcp_connector

    def status(self) -> List[McpStatusEntry]:
        return list(self._status.values())

    def connect_all(self, servers: Dict[str, Dict[str, Any]]) -> None:
        """Filter remote entries, validate, register on connector."""
        self._status.clear()
        remote_map: Dict[str, Dict[str, Any]] = {}
        for alias, cfg in (servers or {}).items():
            if not isinstance(cfg, dict):
                continue
            alias_s = str(alias)
            transport = transport_of(cfg)
            if not is_remote_transport(transport):
                continue
            endpoint = str(cfg.get("url") or cfg.get("endpoint") or "").strip()
            connector_id = str(cfg.get("connector_id") or "").strip()
            if not connector_id:
                self._status[alias_s] = status_err(
                    alias_s,
                    "remote",
                    "connector_id is required for remote MCP",
                )
                continue
            if not endpoint:
                self._status[alias_s] = status_err(
                    alias_s,
                    "remote",
                    "url/endpoint is required for remote MCP",
                )
                continue
            # Normalized shape for mcp_connector (type + url).
            remote_map[alias_s] = {
                **cfg,
                "type": "remote",
                "transport": "remote",
                "url": endpoint,
                "endpoint": endpoint,
                "connector_id": connector_id,
            }
            self._status[alias_s] = status_ok(
                alias_s, "remote", connector_id=connector_id
            )
            logger.info(
                "Remote MCP registered (via Main mcp_connector): %s connector_id=%s",
                alias_s,
                connector_id,
            )

        if self._connector is not None and hasattr(
            self._connector, "set_remote_servers"
        ):
            self._connector.set_remote_servers(remote_map)
        elif remote_map:
            logger.warning(
                "Remote MCP entries present but mcp_connector missing; "
                "skipped %s",
                list(remote_map),
            )
            for alias_s in remote_map:
                self._status[alias_s] = status_err(
                    alias_s,
                    "remote",
                    "mcp_connector not available (no Main transport?)",
                )

    def clear(self) -> None:
        if self._connector is not None and hasattr(
            self._connector, "set_remote_servers"
        ):
            self._connector.set_remote_servers({})
        self._status.clear()
