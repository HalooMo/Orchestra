"""MCP catalog load + profile ref/legacy resolve (steps 0–2)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = OPENMANUS_ROOT.parent
for _root in (ORCHESTRA_ROOT, OPENMANUS_ROOT):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from app.mcp.resolve import (  # noqa: E402
    McpCatalogError,
    load_catalog,
    remote_only_legacy_map,
    resolve_agent_mcp,
    resolve_mcp_servers,
    server_def_to_legacy_dict,
)


def test_load_real_catalog():
    servers = load_catalog()
    assert "higgsfield" in servers
    assert servers["higgsfield"]["transport"] == "remote"
    assert servers["higgsfield"]["connector_id"] == "higgsfield_main"
    assert "browser_use" in servers
    assert "github" in servers
    assert servers["github"]["connector_id"] == "github_main"
    assert servers["github"]["endpoint"].startswith("https://api.githubcopilot.com/")


def test_resolve_ref_github():
    resolved = resolve_mcp_servers(
        {"github": {"ref": "github"}},
        catalog=load_catalog(),
    )
    defn = resolved["github"]
    assert defn.transport == "remote"
    assert defn.connector_id == "github_main"
    assert defn.auth == "oauth"


def test_resolve_ref_higgsfield():
    resolved = resolve_mcp_servers(
        {"higgsfield": {"ref": "higgsfield"}},
        catalog=load_catalog(),
    )
    assert "higgsfield" in resolved
    defn = resolved["higgsfield"]
    assert defn.transport == "remote"
    assert defn.connector_id == "higgsfield_main"
    assert defn.endpoint.endswith("/mcp")
    assert defn.source == "catalog"
    legacy = server_def_to_legacy_dict(defn)
    assert legacy["type"] == "remote"
    assert legacy["url"] == defn.endpoint
    assert legacy["connector_id"] == "higgsfield_main"


def test_alias_differs_from_catalog_id():
    resolved = resolve_mcp_servers(
        {"hf": {"ref": "higgsfield"}},
        catalog=load_catalog(),
    )
    assert "hf" in resolved
    assert resolved["hf"].id == "higgsfield"
    assert resolved["hf"].alias == "hf"


def test_enabled_false_omitted():
    catalog = {
        "x": {
            "id": "x",
            "transport": "stdio",
            "command": "echo",
            "auth": "none",
        }
    }
    resolved = resolve_mcp_servers(
        {"x": {"ref": "x", "enabled": False}},
        catalog=catalog,
    )
    assert resolved == {}


def test_ref_plus_legacy_errors():
    catalog = load_catalog()
    with pytest.raises(McpCatalogError, match="either 'ref' or legacy"):
        resolve_mcp_servers(
            {
                "higgsfield": {
                    "ref": "higgsfield",
                    "type": "remote",
                    "url": "https://example.com",
                }
            },
            catalog=catalog,
        )


def test_unknown_ref_errors():
    with pytest.raises(McpCatalogError, match="unknown MCP ref"):
        resolve_mcp_servers({"a": {"ref": "no_such"}}, catalog={})


def test_legacy_inline():
    resolved = resolve_mcp_servers(
        {
            "custom": {
                "type": "remote",
                "url": "https://mcp.example/mcp",
                "auth": "oauth",
                "connector_id": "ex_main",
            }
        },
        catalog={},
    )
    assert resolved["custom"].source == "legacy"
    assert resolved["custom"].transport == "remote"
    assert resolved["custom"].connector_id == "ex_main"


def test_http_transport_becomes_remote():
    resolved = resolve_mcp_servers(
        {
            "g": {
                "transport": "http",
                "endpoint": "https://api.example/mcp",
                "auth": "oauth",
                "connector_id": "g_main",
            }
        },
        catalog={},
    )
    assert resolved["g"].transport == "remote"


def test_secret_field_rejected_in_catalog(tmp_path: Path):
    path = tmp_path / "cat.json"
    path.write_text(
        json.dumps(
            {
                "servers": {
                    "bad": {
                        "transport": "stdio",
                        "command": "x",
                        "api_key": "secret",
                    }
                }
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(McpCatalogError, match="secret field"):
        load_catalog(path)


def test_resolve_agent_mcp_manus_refs():
    resolved = resolve_agent_mcp("manus")
    assert "higgsfield" in resolved
    assert resolved["higgsfield"].connector_id == "higgsfield_main"
    assert "browser_use" in resolved
    assert resolved["browser_use"].command == "uvx"
    assert "fetch" in resolved
    assert resolved["fetch"].args == ["mcp-server-fetch"]
    assert "rapidocr" in resolved
    assert resolved["rapidocr"].transport == "stdio"
    assert resolved["rapidocr"].command == "uvx"
    assert resolved["rapidocr"].args == ["--with", "mcp<2", "rapidocr-mcp"]
    assert resolved["rapidocr"].tool_prefix is True
    assert resolved["rapidocr"].env.get("RAPIDOCR_LANG") == "en"
    # Doc MCPs stay on doc_worker — keep orchestrator context lean.
    assert "kitchensink" not in resolved
    assert "kitchensink_xl" not in resolved
    assert "kitchensink_ppt" not in resolved
    remote = remote_only_legacy_map(resolved)
    assert "higgsfield" in remote
    assert remote["higgsfield"]["type"] == "remote"
    assert "rapidocr" not in remote


def test_catalog_has_rapidocr():
    servers = load_catalog()
    assert "rapidocr" in servers
    assert servers["rapidocr"]["transport"] == "stdio"
    assert servers["rapidocr"]["args"] == ["--with", "mcp<2", "rapidocr-mcp"]
    assert servers["rapidocr"]["env"]["RAPIDOCR_LANG"] == "en"


def test_resolve_agent_mcp_doc_worker_has_kitchensink():
    resolved = resolve_agent_mcp("doc_worker")
    assert "kitchensink" in resolved
    assert "kitchensink_xl" in resolved
    assert "kitchensink_ppt" in resolved
    assert "yandex" in resolved
    assert resolved["kitchensink"].args == ["kitchensink4word"]
    assert resolved["kitchensink_xl"].args == ["kitchensink4xl"]


def test_resolve_agent_mcp_programmer_has_fetch():
    resolved = resolve_agent_mcp("programmer")
    assert "fetch" in resolved
    assert resolved["fetch"].transport == "stdio"
    assert resolved["fetch"].command == "uvx"
    assert "github" in resolved
    assert resolved["github"].connector_id == "github_main"
    assert resolved["github"].transport == "remote"


def test_env_from_merges_getenv(monkeypatch):
    monkeypatch.setenv("BROWSER_USE_API_KEY", "k1")
    monkeypatch.delenv("BU_CDP_URL", raising=False)
    resolved = resolve_mcp_servers(
        {"browser_use": {"ref": "browser_use"}},
        catalog=load_catalog(),
    )
    assert resolved["browser_use"].env.get("BROWSER_USE_API_KEY") == "k1"
    assert "BU_CDP_URL" not in resolved["browser_use"].env
