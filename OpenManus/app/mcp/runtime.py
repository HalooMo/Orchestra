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
        # alias → reconnect attempts (cap so flaky stdio like tavily cannot kill daemon)
        self._reconnect_attempts: Dict[str, int] = {}
        self._max_reconnect_attempts = 2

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
        """Tear down all MCP (process shutdown). Fail-soft — never raises."""
        try:
            await self.local.disconnect_all()
        except BaseException as exc:  # noqa: BLE001
            logger.warning("mcp local disconnect_all failed: %s", exc)
        try:
            self.remote.clear()
        except Exception as exc:  # noqa: BLE001
            logger.warning("mcp remote clear failed: %s", exc)
        self._attached.clear()

    async def reconnect_failed(self) -> None:
        """Re-register failed *remote* MCP only.

        Never re-spawns local stdio (tavily/browser_use/…): anyio cancel scopes from
        a failed stdio reconnect poison Task-1 and kill the next await (LongMemory).
        Failed stdio stay FAILED until process restart.
        """
        try:
            await self._reconnect_failed_inner()
        except BaseException as exc:  # noqa: BLE001
            logger.warning("mcp reconnect_failed aborted: %s", exc)

    async def _reconnect_failed_inner(self) -> None:
        servers = dict(self._attached or {})
        if not servers:
            return
        by_alias = {str(s.get("alias")): s for s in self.status()}
        remote_retry: Dict[str, Dict[str, Any]] = {}
        skipped_local: List[str] = []
        for alias, cfg in servers.items():
            if not isinstance(cfg, dict):
                continue
            alias_s = str(alias)
            entry = by_alias.get(alias_s) or {}
            if entry.get("ok"):
                self._reconnect_attempts.pop(alias_s, None)
                continue
            t = transport_of(cfg)
            if is_local_transport(t):
                # Do not retry stdio — see reconnect_failed docstring.
                skipped_local.append(alias_s)
                self._reconnect_attempts[alias_s] = self._max_reconnect_attempts
                continue
            if is_remote_transport(t):
                remote_retry[alias_s] = cfg
        if remote_retry:
            all_remote = {
                a: c
                for a, c in servers.items()
                if isinstance(c, dict) and is_remote_transport(transport_of(c))
            }
            try:
                self.remote.connect_all(all_remote)
            except Exception as exc:  # noqa: BLE001
                logger.warning("mcp remote reconnect failed: %s", exc)
        if skipped_local or remote_retry:
            logger.debug(
                "MCP reconnect_failed: skip_local=%s remote=%s",
                skipped_local,
                list(remote_retry),
            )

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
