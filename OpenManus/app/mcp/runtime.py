"""McpRuntime: attach/detach profile MCP via local + remote adapters."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from app.mcp.adapters.base import (
    McpStatusEntry,
    is_local_transport,
    is_remote_transport,
    transport_of,
)
from app.mcp.adapters.local import LocalMcpAdapter
from app.mcp.adapters.remote import RemoteMcpAdapter

logger = logging.getLogger(__name__)

_BROWSER_USE_ALIASES = frozenset({"browser_use"})


def _browser_use_disabled() -> bool:
    return (os.getenv("OPENMANUS_DISABLE_BROWSER_USE") or "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


class McpRuntime:
    """Single facade for profile MCP (stdio/sse local, remote via Main)."""

    def __init__(
        self,
        local: LocalMcpAdapter,
        remote: RemoteMcpAdapter,
    ) -> None:
        self.local = local
        self.remote = remote
        self._attached: Dict[str, Dict[str, Any]] = {}

    @classmethod
    def for_manus(cls, manus: Any, mcp_connector: Any = None) -> "McpRuntime":
        return cls(LocalMcpAdapter(manus), RemoteMcpAdapter(mcp_connector))

    async def attach(self, profile_mcp_servers: Dict[str, Dict[str, Any]]) -> None:
        """Attach all profile MCP servers; never raises (fail-soft)."""
        try:
            servers = dict(profile_mcp_servers or {})
            self._attached = servers
            local_map: Dict[str, Dict[str, Any]] = {}
            remote_map: Dict[str, Dict[str, Any]] = {}
            disable_bu = _browser_use_disabled()
            for alias, cfg in servers.items():
                if not isinstance(cfg, dict):
                    continue
                alias_s = str(alias)
                cfg_id = str(cfg.get("id") or alias_s).strip()
                if disable_bu and (
                    alias_s in _BROWSER_USE_ALIASES or cfg_id in _BROWSER_USE_ALIASES
                ):
                    logger.info(
                        "Skipping browser_use MCP (OPENMANUS_DISABLE_BROWSER_USE set)"
                    )
                    self.local.mark_skipped(
                        alias_s,
                        "stdio",
                        "disabled by OPENMANUS_DISABLE_BROWSER_USE",
                    )
                    continue
                t = transport_of(cfg)
                if is_local_transport(t):
                    local_map[alias_s] = cfg
                elif is_remote_transport(t):
                    remote_map[alias_s] = cfg
            self.remote.connect_all(remote_map)
            await self.local.connect_all(local_map)
            ok = [s["alias"] for s in self.status() if s.get("ok")]
            fail = [s["alias"] for s in self.status() if not s.get("ok")]
            logger.info("MCP attach done: ok=%s fail=%s", ok, fail)
        except Exception as exc:  # noqa: BLE001
            logger.error("MCP attach failed (agent continues): %s", exc)

    async def detach(self) -> None:
        await self.local.disconnect_all()
        self.remote.clear()
        self._attached.clear()

    def status(self) -> List[McpStatusEntry]:
        return self.local.status() + self.remote.status()

    def prompt_block(self) -> str:
        """Text block for LLM context (wire into daemon in step 5)."""
        lines = ["[MCP available]"]
        for entry in self.status():
            alias = entry.get("alias") or ""
            transport = entry.get("transport") or ""
            ok = entry.get("ok", False)
            if not ok:
                err = entry.get("error") or "error"
                lines.append(f"- {alias}: {transport} FAILED ({err})")
                continue
            if transport == "remote":
                cid = entry.get("connector_id") or "?"
                lines.append(
                    f"- {alias}: remote connector_id={cid} → mcp_connector"
                )
            else:
                lines.append(f"- {alias}: {transport} (local MCP tools)")
        if len(lines) == 1:
            lines.append("- (none)")
        return "\n".join(lines)
