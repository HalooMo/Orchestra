"""LocalMcpAdapter connect/skip/fail-soft."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.mcp.adapters.local import LocalMcpAdapter  # noqa: E402


class _Host:
    def __init__(self) -> None:
        self.connect_mcp_server = AsyncMock()
        self.disconnect_mcp_server = AsyncMock()


@pytest.mark.asyncio
async def test_stdio_connects():
    host = _Host()
    adapter = LocalMcpAdapter(host)
    await adapter.connect(
        "fetch",
        {
            "transport": "stdio",
            "command": "uvx",
            "args": ["mcp-server-fetch"],
            "tool_prefix": True,
        },
    )
    host.connect_mcp_server.assert_awaited_once()
    kwargs = host.connect_mcp_server.await_args
    assert kwargs.args[0] == "uvx"
    assert kwargs.kwargs.get("use_stdio") is True
    assert adapter.status()[0]["ok"] is True


@pytest.mark.asyncio
async def test_sse_connects():
    host = _Host()
    adapter = LocalMcpAdapter(host)
    await adapter.connect(
        "srv",
        {"transport": "sse", "endpoint": "http://127.0.0.1:9/sse"},
    )
    host.connect_mcp_server.assert_awaited_once_with(
        "http://127.0.0.1:9/sse", "srv"
    )


@pytest.mark.asyncio
async def test_remote_skipped():
    host = _Host()
    adapter = LocalMcpAdapter(host)
    await adapter.connect(
        "hf",
        {
            "transport": "remote",
            "url": "https://example/mcp",
            "connector_id": "x",
        },
    )
    host.connect_mcp_server.assert_not_called()
    assert adapter.status() == []


@pytest.mark.asyncio
async def test_fail_soft():
    host = _Host()
    host.connect_mcp_server = AsyncMock(side_effect=RuntimeError("boom"))
    adapter = LocalMcpAdapter(host)
    await adapter.connect(
        "bad",
        {"type": "stdio", "command": "nope"},
    )
    st = adapter.status()
    assert len(st) == 1
    assert st[0]["ok"] is False
    assert "boom" in (st[0].get("error") or "")
