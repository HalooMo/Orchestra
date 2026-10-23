"""Remote MCP over streamable HTTP (Main-side). One session per connector_id."""

from __future__ import annotations

import asyncio
import atexit
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

IDLE_SECONDS = 300.0  # 5 minutes
DEFAULT_CALL_TIMEOUT = 300.0


def _import_streamable_client():
    try:
        from mcp.client.streamable_http import streamablehttp_client as client

        return client
    except ImportError:
        from mcp.client.streamable_http import streamable_http_client as client

        return client


def content_to_text(result: Any) -> str:
    """Flatten MCP CallToolResult content to text (URLs / text only)."""
    parts: List[str] = []
    content = getattr(result, "content", None) or []
    for item in content:
        text = getattr(item, "text", None)
        if isinstance(text, str) and text.strip():
            parts.append(text)
            continue
        itype = getattr(item, "type", None) or type(item).__name__
        mime = getattr(item, "mimeType", None) or getattr(item, "mime_type", None)
        if itype == "image" or mime and str(mime).startswith("image/"):
            parts.append(f"[image mime={mime or 'unknown'}]")
        elif itype == "audio" or mime and str(mime).startswith("audio/"):
            parts.append(f"[audio mime={mime or 'unknown'}]")
        else:
            data = getattr(item, "data", None)
            if data is None:
                parts.append(str(item))
    if getattr(result, "isError", False) or getattr(result, "is_error", False):
        err = "\n".join(parts) if parts else "MCP tool returned isError"
        raise RuntimeError(err)
    return "\n".join(parts) if parts else ""


def tools_to_public(tools: Any) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for tool in tools or []:
        out.append(
            {
                "name": getattr(tool, "name", None),
                "description": getattr(tool, "description", None),
                "inputSchema": getattr(tool, "inputSchema", None)
                or getattr(tool, "input_schema", None),
            }
        )
    return out


@dataclass
class _SessionEntry:
    connector_id: str
    url: str
    token: str
    session: Any
    exit_stack: Any
    last_used: float = field(default_factory=time.time)


class McpRemotePool:
    """Keep at most one live MCP session per connector_id; cache tools/list until process exit."""

    def __init__(self, *, idle_seconds: float = IDLE_SECONDS) -> None:
        self.idle_seconds = float(idle_seconds)
        self._lock = threading.Lock()
        self._entries: Dict[str, _SessionEntry] = {}
        self._tools_cache: Dict[str, List[Dict[str, Any]]] = {}
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run_loop, name="mcp-remote-pool", daemon=True
        )
        self._thread.start()
        atexit.register(self.shutdown)

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def _submit(self, coro: Any, *, timeout: float = DEFAULT_CALL_TIMEOUT) -> Any:
        fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
        return fut.result(timeout=timeout)

    def shutdown(self) -> None:
        try:
            self._submit(self._close_all(), timeout=30.0)
        except Exception:  # noqa: BLE001
            logger.exception("mcp remote pool shutdown close failed")
        try:
            self._loop.call_soon_threadsafe(self._loop.stop)
        except Exception:  # noqa: BLE001
            pass

    async def _close_all(self) -> None:
        for cid in list(self._entries.keys()):
            await self._close_entry(cid)

    async def _close_entry(self, connector_id: str) -> None:
        entry = self._entries.pop(connector_id, None)
        if entry is None:
            return
        try:
            await entry.exit_stack.aclose()
        except Exception:  # noqa: BLE001
            logger.warning("Failed closing MCP session %s", connector_id, exc_info=True)

    async def _ensure_session(
        self, connector_id: str, url: str, token: str
    ) -> Any:
        now = time.time()
        entry = self._entries.get(connector_id)
        if (
            entry is not None
            and entry.url == url
            and entry.token == token
            and (now - entry.last_used) < self.idle_seconds
        ):
            entry.last_used = now
            return entry.session

        if entry is not None:
            await self._close_entry(connector_id)

        from contextlib import AsyncExitStack

        from mcp import ClientSession

        streamablehttp_client = _import_streamable_client()
        stack = AsyncExitStack()
        headers = {"Authorization": f"Bearer {token}"}
        streams = await stack.enter_async_context(
            streamablehttp_client(url, headers=headers)
        )
        read, write = streams[0], streams[1]
        session = await stack.enter_async_context(ClientSession(read, write))
        await session.initialize()
        self._entries[connector_id] = _SessionEntry(
            connector_id=connector_id,
            url=url,
            token=token,
            session=session,
            exit_stack=stack,
            last_used=now,
        )
        return session

    def list_tools(
        self,
        *,
        connector_id: str,
        url: str,
        token: str,
        force_refresh: bool = False,
    ) -> List[Dict[str, Any]]:
        cid = (connector_id or "").strip()
        endpoint = (url or "").strip()
        if not cid or not endpoint:
            raise ValueError("connector_id and url are required")
        if not force_refresh:
            with self._lock:
                cached = self._tools_cache.get(cid)
            if cached is not None:
                return cached

        tools = self._submit(
            self._list_tools_async(cid, endpoint, token),
            timeout=DEFAULT_CALL_TIMEOUT,
        )
        with self._lock:
            self._tools_cache[cid] = tools
        return tools

    async def _list_tools_async(
        self, connector_id: str, url: str, token: str
    ) -> List[Dict[str, Any]]:
        session = await self._ensure_session(connector_id, url, token)
        result = await session.list_tools()
        return tools_to_public(getattr(result, "tools", None))

    def call_tool(
        self,
        *,
        connector_id: str,
        url: str,
        token: str,
        tool: str,
        arguments: Optional[Dict[str, Any]] = None,
        timeout: float = DEFAULT_CALL_TIMEOUT,
    ) -> str:
        cid = (connector_id or "").strip()
        endpoint = (url or "").strip()
        name = (tool or "").strip()
        if not cid or not endpoint:
            raise ValueError("connector_id and url are required")
        if not name:
            raise ValueError("tool is required")
        return self._submit(
            self._call_tool_async(
                cid, endpoint, token, name, arguments if isinstance(arguments, dict) else {}
            ),
            timeout=timeout,
        )

    async def _call_tool_async(
        self,
        connector_id: str,
        url: str,
        token: str,
        tool: str,
        arguments: Dict[str, Any],
    ) -> str:
        session = await self._ensure_session(connector_id, url, token)
        result = await session.call_tool(tool, arguments)
        return content_to_text(result)

    def drop_session(self, connector_id: str) -> None:
        """Close live session (e.g. after token refresh). Tools cache kept."""
        cid = (connector_id or "").strip()
        if not cid:
            return
        try:
            self._submit(self._close_entry(cid), timeout=30.0)
        except Exception:  # noqa: BLE001
            logger.warning("drop_session failed for %s", cid, exc_info=True)


_default_pool: Optional[McpRemotePool] = None
_default_pool_lock = threading.Lock()


def get_mcp_remote_pool() -> McpRemotePool:
    global _default_pool
    with _default_pool_lock:
        if _default_pool is None:
            _default_pool = McpRemotePool()
        return _default_pool
