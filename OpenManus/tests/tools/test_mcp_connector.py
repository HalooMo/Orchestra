"""mcp_connector tool unit tests (no live Higgsfield)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = OPENMANUS_ROOT.parent
for _root in (str(OPENMANUS_ROOT), str(ORCHESTRA_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)

from app.tool.mcp_connector import McpConnector  # noqa: E402


class FakeTransport:
    def __init__(self, replies=None):
        self.messages = []
        self.replies = list(replies or [])

    def request(self, message):
        self.messages.append(message)
        if self.replies:
            return self.replies.pop(0)
        return {
            "request_id": message.get("request_id"),
            "status": "success",
            "action": message.get("action"),
            "connector_id": message.get("connector_id"),
            "url": message.get("url"),
            "tools": [{"name": "t1", "description": "d", "inputSchema": {}}],
            "result": "ok",
        }


@pytest.mark.asyncio
async def test_without_main_unavailable():
    tool = McpConnector()
    result = await tool.execute(operation="list", connector_id="higgsfield_main")
    assert result.error
    assert "Main" in result.error


@pytest.mark.asyncio
async def test_list_and_execute_send_url_from_mcp_json():
    transport = FakeTransport()
    tool = McpConnector().bind_transport(transport)
    tool.set_remote_servers(
        {
            "higgsfield": {
                "type": "remote",
                "url": "https://mcp.higgsfield.ai/mcp",
                "connector_id": "higgsfield_main",
            }
        }
    )
    listed = await tool.execute(operation="list", connector_id="higgsfield_main")
    assert listed.error is None
    assert transport.messages[0]["action"] == "mcp_list"
    assert transport.messages[0]["url"] == "https://mcp.higgsfield.ai/mcp"

    executed = await tool.execute(
        operation="execute",
        connector_id="higgsfield_main",
        tool="generate",
        arguments={"prompt": "x"},
    )
    assert executed.error is None
    assert transport.messages[1]["action"] == "mcp_execute"
    assert transport.messages[1]["tool"] == "generate"


@pytest.mark.asyncio
async def test_raw_error_from_main():
    transport = FakeTransport(
        replies=[{"request_id": "x", "status": "failed", "error": "boom raw"}]
    )
    tool = McpConnector().bind_transport(transport)
    result = await tool.execute(operation="list", connector_id="higgsfield_main")
    assert result.error == "boom raw"
