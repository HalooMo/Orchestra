"""MCPClients.disconnect must not raise CancelledError / cancel-scope errors."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.tool.mcp import MCPClients  # noqa: E402


@pytest.mark.asyncio
async def test_disconnect_swallows_cancelled_error():
    clients = MCPClients()
    stack = AsyncMock()
    stack.aclose = AsyncMock(side_effect=asyncio.CancelledError())
    clients.sessions["browser_use"] = object()
    clients.exit_stacks["browser_use"] = stack

    await clients.disconnect("browser_use")

    assert "browser_use" not in clients.sessions
    assert "browser_use" not in clients.exit_stacks
    stack.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_disconnect_all_continues_after_one_failure():
    clients = MCPClients()
    bad = AsyncMock()
    bad.aclose = AsyncMock(side_effect=RuntimeError("cancel scope mismatch"))
    good = AsyncMock()
    good.aclose = AsyncMock(return_value=None)
    clients.sessions["a"] = object()
    clients.sessions["b"] = object()
    clients.exit_stacks["a"] = bad
    clients.exit_stacks["b"] = good

    await clients.disconnect("")

    assert clients.sessions == {}
    assert clients.exit_stacks == {}
