"""RemoteMcpAdapter → mcp_connector.set_remote_servers."""

from __future__ import annotations

import sys
from pathlib import Path

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.mcp.adapters.remote import RemoteMcpAdapter  # noqa: E402
from app.tool.mcp_connector import McpConnector  # noqa: E402


def test_registers_transport_remote_and_endpoint():
    conn = McpConnector()
    adapter = RemoteMcpAdapter(conn)
    adapter.connect_all(
        {
            "hf": {
                "transport": "remote",
                "endpoint": "https://mcp.example/mcp",
                "connector_id": "hf_main",
            },
            "fetch": {"transport": "stdio", "command": "uvx"},
        }
    )
    assert len(conn.remote_servers) == 1
    assert conn.remote_servers[0]["connector_id"] == "hf_main"
    assert conn.remote_servers[0]["url"] == "https://mcp.example/mcp"
    assert any(s["alias"] == "hf" and s["ok"] for s in adapter.status())


def test_missing_connector_id_status_error():
    conn = McpConnector()
    adapter = RemoteMcpAdapter(conn)
    adapter.connect_all(
        {
            "bad": {
                "type": "remote",
                "url": "https://x/mcp",
            }
        }
    )
    assert conn.remote_servers == []
    assert adapter.status()[0]["ok"] is False
