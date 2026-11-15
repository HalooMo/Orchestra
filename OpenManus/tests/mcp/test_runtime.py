"""McpRuntime attach split + prompt_block."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.mcp.adapters.local import LocalMcpAdapter  # noqa: E402
from app.mcp.adapters.remote import RemoteMcpAdapter  # noqa: E402
from app.mcp.runtime import McpRuntime  # noqa: E402
from app.tool.mcp_connector import McpConnector  # noqa: E402


class _Host:
    def __init__(self) -> None:
        self.connect_mcp_server = AsyncMock()
        self.disconnect_mcp_server = AsyncMock()


@pytest.mark.asyncio
async def test_attach_splits_local_and_remote():
    host = _Host()
    conn = McpConnector()
    runtime = McpRuntime(LocalMcpAdapter(host), RemoteMcpAdapter(conn))
    await runtime.attach(
        {
            "fetch": {
                "transport": "stdio",
                "command": "uvx",
                "args": ["mcp-server-fetch"],
                "tool_prefix": True,
            },
            "higgsfield": {
                "transport": "remote",
                "url": "https://mcp.higgsfield.ai/mcp",
                "connector_id": "higgsfield_main",
            },
        }
    )
    host.connect_mcp_server.assert_awaited_once()
    args, kwargs = host.connect_mcp_server.await_args
    assert args[0] == "uvx"
    assert args[1] == "fetch"
    assert kwargs.get("stdio_args") == ["mcp-server-fetch"]
    assert len(conn.remote_servers) == 1
    assert conn.remote_servers[0]["connector_id"] == "higgsfield_main"
    block = runtime.prompt_block()
    assert "higgsfield" in block
    assert "mcp_connector" in block
    assert "fetch" in block


@pytest.mark.asyncio
async def test_local_fail_soft_still_registers_remote():
    host = _Host()
    host.connect_mcp_server = AsyncMock(side_effect=RuntimeError("nope"))
    conn = McpConnector()
    runtime = McpRuntime(LocalMcpAdapter(host), RemoteMcpAdapter(conn))
    await runtime.attach(
        {
            "bad": {"type": "stdio", "command": "x"},
            "hf": {
                "type": "remote",
                "url": "https://x/mcp",
                "connector_id": "c1",
            },
        }
    )
    assert len(conn.remote_servers) == 1
    statuses = {s["alias"]: s for s in runtime.status()}
    assert statuses["bad"]["ok"] is False
    assert statuses["hf"]["ok"] is True


@pytest.mark.asyncio
async def test_attach_never_raises_on_adapter_explosion():
    class BoomRemote(RemoteMcpAdapter):
        def connect_all(self, servers):  # noqa: ANN001
            raise RuntimeError("remote boom")

    host = _Host()
    runtime = McpRuntime(LocalMcpAdapter(host), BoomRemote())
    await runtime.attach(
        {
            "hf": {
                "transport": "remote",
                "url": "https://x/mcp",
                "connector_id": "c1",
            }
        }
    )
    # Agent must continue; no exception.


@pytest.mark.asyncio
async def test_reconnect_failed_does_not_retry_local_stdio():
    """Stdio reconnect poisons anyio cancel scopes — must never re-spawn on claim."""
    host = _Host()
    host.connect_mcp_server = AsyncMock(side_effect=RuntimeError("down"))
    runtime = McpRuntime(LocalMcpAdapter(host), RemoteMcpAdapter())
    await runtime.attach(
        {"tavily": {"transport": "stdio", "command": "uvx", "args": ["tavily"]}}
    )
    assert host.connect_mcp_server.await_count == 1
    await runtime.reconnect_failed()
    await runtime.reconnect_failed()
    # Still only the initial attach attempt — no reconnect spawn.
    assert host.connect_mcp_server.await_count == 1
    statuses = {s["alias"]: s for s in runtime.status()}
    assert statuses["tavily"]["ok"] is False


@pytest.mark.asyncio
async def test_detach_swallows_disconnect_errors():
    host = _Host()
    host.disconnect_mcp_server = AsyncMock(side_effect=asyncio.CancelledError())
    runtime = McpRuntime(LocalMcpAdapter(host), RemoteMcpAdapter())
    await runtime.attach({})
    runtime._attached = {"x": {"transport": "stdio", "command": "c"}}
    # Must not raise CancelledError out of detach.
    await runtime.detach()
    assert runtime._attached == {}
