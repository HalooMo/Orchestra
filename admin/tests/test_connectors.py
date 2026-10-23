"""Connector registry + vault + HTTP API (step 1)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.vault import (  # noqa: E402
    FileVault,
    connector_secret_ref,
)


@pytest.fixture
def file_vault(tmp_path: Path) -> FileVault:
    return FileVault(tmp_path / "vault")


@pytest.fixture
def registry(file_vault: FileVault, tmp_path: Path) -> ConnectorRegistry:
    return ConnectorRegistry(
        file_vault, path=tmp_path / "connectors.json"
    )


def test_create_list_get_secret_hidden(registry: ConnectorRegistry, file_vault: FileVault):
    rec = registry.create(
        connector_id="telegram_main",
        type="messenger",
        auth_kind="bot_token",
        action_whitelist=["send_message"],
        secret="bot-secret-1",
        capabilities={"tools": True, "inbound": True},
        display_name="Telegram",
    )
    assert rec.connector_id == "telegram_main"
    assert rec.secret_ref == connector_secret_ref("telegram_main")
    pub = rec.to_public_dict()
    assert "bot-secret" not in str(pub)
    assert pub["has_secret"] is True
    stored = file_vault.get(rec.secret_ref)
    assert stored is not None
    assert '"bot_token": "bot-secret-1"' in stored or '"bot_token":"bot-secret-1"' in stored
    assert "bot-secret-1" in (registry.get_secret("telegram_main") or "")

    listed = registry.list()
    assert len(listed) == 1
    assert registry.get("telegram_main") is not None


def test_reject_empty_whitelist_and_bad_id(registry: ConnectorRegistry):
    with pytest.raises(ValueError, match="action_whitelist"):
        registry.create(
            connector_id="ok_id",
            type="api",
            auth_kind="api_key",
            action_whitelist=[],
            secret="x",
        )
    with pytest.raises(ValueError, match="connector_id"):
        registry.create(
            connector_id="Bad-Id",
            type="api",
            auth_kind="api_key",
            action_whitelist=["ping"],
            secret="x",
        )
    with pytest.raises(ValueError, match="secret"):
        registry.create(
            connector_id="ok_id",
            type="api",
            auth_kind="api_key",
            action_whitelist=["ping"],
            secret="",
        )


def test_duplicate_and_persist(file_vault: FileVault, tmp_path: Path):
    path = tmp_path / "connectors.json"
    reg = ConnectorRegistry(file_vault, path=path)
    reg.create(
        connector_id="mail_api",
        type="api",
        auth_kind="api_key",
        action_whitelist=["list", "send"],
        secret="key-1",
    )
    with pytest.raises(ValueError, match="already exists"):
        reg.create(
            connector_id="mail_api",
            type="api",
            auth_kind="api_key",
            action_whitelist=["list"],
            secret="key-2",
        )

    reg2 = ConnectorRegistry(file_vault, path=path)
    assert reg2.get("mail_api") is not None
    secret = reg2.get_secret("mail_api") or ""
    assert "key-1" in secret
    assert "api_key" in secret


def test_patch_set_secret_delete(registry: ConnectorRegistry, file_vault: FileVault):
    registry.create(
        connector_id="gcal",
        type="oauth_app",
        auth_kind="oauth",
        action_whitelist=["list_events"],
        secret="refresh-old",
        oauth={
            "authorize_url": "https://example.com/auth",
            "token_url": "https://example.com/token",
            "client_id": "cid",
            "scopes": ["calendar"],
        },
    )
    registry.update(
        "gcal",
        action_whitelist=["list_events", "create_event"],
        status="disabled",
    )
    rec = registry.get("gcal")
    assert rec is not None
    assert rec.status == "disabled"
    assert rec.action_whitelist == ["list_events", "create_event"]
    assert rec.oauth is not None
    assert rec.oauth["client_id"] == "cid"

    registry.set_secret("gcal", "refresh-new")
    stored = file_vault.get(rec.secret_ref) or ""
    assert "client_secret" in stored
    assert "refresh-new" in stored

    registry.delete("gcal")
    assert registry.get("gcal") is None
    assert file_vault.get(rec.secret_ref) is None


@pytest.mark.asyncio
async def test_http_connectors_api(tmp_path: Path):
    from fastapi.testclient import TestClient

    from admin.api import create_app
    from admin.settings import MainSettings
    from admin.vault import FileVault

    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    vault = FileVault(tmp_path / "vault")
    settings = MainSettings(
        worker_runtime="subprocess",
        main_token="tok",
        vault="file",
    )
    app = create_app(
        dry_run=True,
        notes_path=notes,
        settings=settings,
        start_orchestrator=False,
        vault=vault,
        connectors_path=tmp_path / "connectors.json",
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(app) as client:
        denied = client.post(
            "/v1/connectors",
            json={
                "connector_id": "x",
                "type": "api",
                "auth_kind": "api_key",
                "action_whitelist": ["ping"],
                "secret": "s",
            },
        )
        assert denied.status_code == 401

        created = client.post(
            "/v1/connectors",
            headers=headers,
            json={
                "connector_id": "echo_api",
                "type": "api",
                "auth_kind": "api_key",
                "action_whitelist": ["echo"],
                "secret": "super-secret",
                "capabilities": {"tools": True, "inbound": False},
            },
        )
        assert created.status_code == 200, created.text
        body = created.json()["connector"]
        assert body["connector_id"] == "echo_api"
        assert "super-secret" not in created.text
        assert body["secret_ref"] == "Orchestra/connectors/echo_api"

        listed = client.get("/v1/connectors", headers=headers)
        assert listed.status_code == 200
        assert len(listed.json()["connectors"]) == 1

        patched = client.patch(
            "/v1/connectors/echo_api",
            headers=headers,
            json={"status": "disabled"},
        )
        assert patched.status_code == 200
        assert patched.json()["connector"]["status"] == "disabled"

        rotated = client.put(
            "/v1/connectors/echo_api/secret",
            headers=headers,
            json={"secret": "rotated"},
        )
        assert rotated.status_code == 200
        stored = vault.get("Orchestra/connectors/echo_api") or ""
        assert "rotated" in stored
        assert "api_key" in stored

        deleted = client.delete("/v1/connectors/echo_api", headers=headers)
        assert deleted.status_code == 200
        assert client.get("/v1/connectors/echo_api", headers=headers).status_code == 404
        assert vault.get("Orchestra/connectors/echo_api") is None


@pytest.mark.skipif(sys.platform != "win32", reason="Credential Manager is Windows-only")
def test_credential_manager_vault_roundtrip():
    from admin.vault import CredentialManagerVault

    vault = CredentialManagerVault()
    ref = "Orchestra/connectors/_test_orchestra_vault"
    try:
        vault.put(ref, "cm-secret-value")
        assert vault.get(ref) == "cm-secret-value"
    finally:
        vault.delete(ref)
    assert vault.get(ref) is None


def test_connector_execute_echo_and_whitelist(registry: ConnectorRegistry):
    from admin.connector_runtime import execute_connector_action
    from admin.main_service import MainService

    registry.create(
        connector_id="any_api",
        type="custom_provider",
        auth_kind="api_key",
        action_whitelist=["echo"],
        secret="sekrit",
    )
    result = execute_connector_action(
        registry,
        connector_id="any_api",
        action="echo",
        params={"hello": "world"},
    )
    assert result["params"] == {"hello": "world"}
    assert result["secret_present"] is True
    assert "sekrit" not in str(result)

    with pytest.raises(PermissionError, match="whitelist"):
        execute_connector_action(
            registry, connector_id="any_api", action="send", params={}
        )

    svc = MainService(dry_run=True, connectors=registry)
    ok = svc.handle(
        {
            "request_id": "r1",
            "action": "connector_execute",
            "connector_id": "any_api",
            "connector_action": "echo",
            "params": {"x": 1},
        }
    )
    assert ok["status"] == "success"
    assert ok["result"]["params"] == {"x": 1}

    bad = svc.handle(
        {
            "request_id": "r2",
            "action": "connector_execute",
            "connector_id": "any_api",
            "connector_action": "nope",
            "params": {},
        }
    )
    assert bad["status"] == "failed"
    assert "whitelist" in bad["error"]

    listed = svc.handle(
        {
            "request_id": "r3",
            "action": "connector_list",
        }
    )
    assert listed["status"] == "success"
    assert listed["action"] == "connector_list"
    ids = {c["connector_id"] for c in listed["connectors"]}
    assert "any_api" in ids


@pytest.mark.asyncio
async def test_connector_tool_via_http(tmp_path: Path):
    import json
    import types

    from fastapi.testclient import TestClient

    ORCHESTRA = Path(__file__).resolve().parents[2]
    OPENMANUS = ORCHESTRA / "OpenManus"
    for root in (str(ORCHESTRA), str(OPENMANUS)):
        if root not in sys.path:
            sys.path.insert(0, root)

    # Avoid importing app.tool.__init__ (optional search deps).
    tool_pkg = types.ModuleType("app.tool")
    tool_pkg.__path__ = [str(OPENMANUS / "app" / "tool")]
    sys.modules["app.tool"] = tool_pkg

    from admin.api import create_app
    from admin.settings import MainSettings
    from admin.vault import FileVault
    from app.tool.connector_tool import ConnectorTool
    from app.tool.main_transport import HttpTransport

    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    vault = FileVault(tmp_path / "vault")
    settings = MainSettings(worker_runtime="subprocess", vault="file")
    app = create_app(
        dry_run=True,
        notes_path=notes,
        settings=settings,
        start_orchestrator=False,
        vault=vault,
        connectors_path=tmp_path / "connectors.json",
    )
    with TestClient(app) as client:
        created = client.post(
            "/v1/connectors",
            json={
                "connector_id": "echo_svc",
                "type": "messenger",
                "auth_kind": "bot_token",
                "action_whitelist": ["echo"],
                "secret": "bot-tok",
            },
        )
        assert created.status_code == 200, created.text

        transport = HttpTransport("http://test", http_client=client, timeout=5)
        tool = ConnectorTool().bind_transport(transport)

        listed = await tool.execute(operation="list")
        assert listed.error is None, listed.error
        list_data = json.loads(listed.output)
        assert list_data["action"] == "connector_list"
        assert any(c["connector_id"] == "echo_svc" for c in list_data["connectors"])

        out = await tool.execute(
            operation="execute",
            connector_id="echo_svc",
            action="echo",
            params={"msg": "hi"},
        )
        assert out.error is None, out.error
        data = json.loads(out.output)
        assert data["result"]["params"]["msg"] == "hi"
        assert "bot-tok" not in out.output

        # Backward compat: omit operation, still execute.
        legacy = await tool.execute(
            connector_id="echo_svc",
            action="echo",
            params={"msg": "legacy"},
        )
        assert legacy.error is None, legacy.error

        denied = await tool.execute(
            operation="execute",
            connector_id="echo_svc",
            action="send_message",
            params={},
        )
        assert denied.error
        assert "whitelist" in denied.error.lower()
