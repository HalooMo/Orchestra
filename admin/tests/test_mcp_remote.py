"""Main mcp_list / mcp_execute + agent mcp_connector (mocked pool)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"
for _root in (ORCHESTRA_ROOT, OPENMANUS_ROOT):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.connector_credentials import CredentialResolver  # noqa: E402
from admin.main_service import (  # noqa: E402
    HIGGSFIELD_CONNECTOR_ID,
    HIGGSFIELD_MCP_SERVERS_TEMPLATE,
    MainService,
    write_worker_profile,
)
from admin.vault import FileVault  # noqa: E402


class FakePool:
    def __init__(self) -> None:
        self.list_calls = []
        self.call_calls = []
        self.dropped = []
        self._tools = [
            {
                "name": "generate_image",
                "description": "demo",
                "inputSchema": {"type": "object"},
            }
        ]

    def list_tools(self, *, connector_id, url, token, force_refresh=False):
        self.list_calls.append(
            {
                "connector_id": connector_id,
                "url": url,
                "token": token,
                "force_refresh": force_refresh,
            }
        )
        return list(self._tools)

    def call_tool(self, *, connector_id, url, token, tool, arguments=None, timeout=300.0):
        self.call_calls.append(
            {
                "connector_id": connector_id,
                "url": url,
                "token": token,
                "tool": tool,
                "arguments": arguments or {},
            }
        )
        return "https://cdn.example/asset.png"

    def drop_session(self, connector_id: str) -> None:
        self.dropped.append(connector_id)


@pytest.fixture
def service(tmp_path: Path):
    vault = FileVault(tmp_path / "vault")
    regs = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    resolver = CredentialResolver()
    regs.create(
        connector_id=HIGGSFIELD_CONNECTOR_ID,
        type="mcp_remote",
        auth_kind="oauth",
        action_whitelist=["mcp_list", "mcp_call"],
        secret=json.dumps(
            {
                "client_secret": "cs",
                "refresh_token": "rt",
                "access_token": "access-token-1",
            }
        ),
        oauth={
            "authorize_url": "https://auth.example/authorize",
            "token_url": "https://auth.example/token",
            "client_id": "cid",
            "scopes": ["openid"],
            "redirect_uri": "http://127.0.0.1:8000/v1/oauth/callback",
            "mcp_url": "https://mcp.higgsfield.ai/mcp",
        },
    )
    # Prefer cached access without hitting token endpoint.
    resolver.cache_access(HIGGSFIELD_CONNECTOR_ID, "access-token-1", expires_in=3600)
    pool = FakePool()
    svc = MainService(
        dry_run=True,
        connectors=regs,
        credential_resolver=resolver,
        mcp_pool=pool,  # type: ignore[arg-type]
        agents_root=tmp_path / "agents",
    )
    return svc, pool, regs


def test_mcp_list_prefers_url_from_message(service):
    svc, pool, _regs = service
    reply = svc.handle(
        {
            "request_id": "r1",
            "action": "mcp_list",
            "connector_id": HIGGSFIELD_CONNECTOR_ID,
            "url": "https://from-mcp-json.example/mcp",
        }
    )
    assert reply["status"] == "success"
    assert reply["url"] == "https://from-mcp-json.example/mcp"
    assert reply["tools"][0]["name"] == "generate_image"
    assert pool.list_calls[0]["url"] == "https://from-mcp-json.example/mcp"
    assert pool.list_calls[0]["token"] == "access-token-1"

    # Second list still hits pool in this fake (cache is inside real pool);
    # Main always calls pool.list_tools which caches internally.
    reply2 = svc.handle(
        {
            "request_id": "r2",
            "action": "mcp_list",
            "connector_id": HIGGSFIELD_CONNECTOR_ID,
            "url": "https://from-mcp-json.example/mcp",
        }
    )
    assert reply2["status"] == "success"
    assert len(pool.list_calls) == 2


def test_mcp_list_fallback_connector_mcp_url(service):
    svc, pool, _regs = service
    reply = svc.handle(
        {
            "request_id": "r3",
            "action": "mcp_list",
            "connector_id": HIGGSFIELD_CONNECTOR_ID,
        }
    )
    assert reply["status"] == "success"
    assert reply["url"] == "https://mcp.higgsfield.ai/mcp"
    assert pool.list_calls[-1]["url"] == "https://mcp.higgsfield.ai/mcp"


def test_mcp_execute(service):
    svc, pool, _regs = service
    reply = svc.handle(
        {
            "request_id": "r4",
            "action": "mcp_execute",
            "connector_id": HIGGSFIELD_CONNECTOR_ID,
            "url": "https://from-mcp-json.example/mcp",
            "tool": "generate_image",
            "arguments": {"prompt": "a cat"},
        }
    )
    assert reply["status"] == "success"
    assert reply["result"] == "https://cdn.example/asset.png"
    assert pool.call_calls[0]["tool"] == "generate_image"
    assert pool.call_calls[0]["arguments"] == {"prompt": "a cat"}


def test_write_profile_include_higgsfield_mcp(tmp_path: Path):
    root = write_worker_profile(
        "content_creator",
        {
            "description": "content",
            "rules": "rules",
            "tools": ["terminate", "mcp_connector"],
            "include_higgsfield_mcp": True,
        },
        agents_root=tmp_path,
    )
    mcp = json.loads((root / "mcp.json").read_text(encoding="utf-8"))
    assert mcp["mcpServers"] == HIGGSFIELD_MCP_SERVERS_TEMPLATE


@pytest.mark.asyncio
async def test_mcp_connector_tool(service):
    from app.tool.mcp_connector import McpConnector

    svc, _pool, _regs = service

    class LocalTransport:
        def request(self, message):
            return svc.handle(message)

    tool = McpConnector().bind_transport(LocalTransport())
    tool.set_remote_servers(
        {
            "higgsfield": {
                "type": "remote",
                "url": "https://from-mcp-json.example/mcp",
                "connector_id": HIGGSFIELD_CONNECTOR_ID,
            }
        }
    )
    listed = await tool.execute(operation="list", connector_id=HIGGSFIELD_CONNECTOR_ID)
    assert listed.error is None
    assert "generate_image" in str(listed.output)

    executed = await tool.execute(
        operation="execute",
        connector_id=HIGGSFIELD_CONNECTOR_ID,
        tool="generate_image",
        arguments={"prompt": "hi"},
    )
    assert executed.error is None
    assert "asset.png" in str(executed.output)
