"""Step 4: vault blobs, credential resolver, OAuth start/callback/refresh."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.connector_credentials import CredentialResolver  # noqa: E402
from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.connector_runtime import execute_connector_action  # noqa: E402
from admin.connector_secrets import (  # noqa: E402
    decode_secret_blob,
    encode_secret_blob,
)
from admin.vault import FileVault  # noqa: E402


def test_encode_decode_and_legacy_plain():
    api = encode_secret_blob("api_key", "k1")
    assert json.loads(api) == {"api_key": "k1"}
    assert decode_secret_blob("legacy-key", "api_key") == {"api_key": "legacy-key"}
    assert decode_secret_blob(api, "api_key") == {"api_key": "k1"}

    bot = encode_secret_blob("bot_token", "tok")
    assert decode_secret_blob(bot, "bot_token")["bot_token"] == "tok"
    assert decode_secret_blob("plain-bot", "bot_token")["bot_token"] == "plain-bot"

    oauth = encode_secret_blob(
        "oauth",
        json.dumps({"client_secret": "cs", "refresh_token": "rt"}),
    )
    blob = decode_secret_blob(oauth, "oauth")
    assert blob["client_secret"] == "cs"
    assert blob["refresh_token"] == "rt"


def test_api_key_resolve_and_rotate(tmp_path: Path):
    vault = FileVault(tmp_path / "vault")
    reg = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    resolver = CredentialResolver()
    reg.create(
        connector_id="http_api",
        type="api",
        auth_kind="api_key",
        action_whitelist=["echo"],
        secret="key-one",
    )
    creds = resolver.resolve(reg, "http_api")
    assert creds.token == "key-one"
    assert creds.token_kind == "api_key"

    reg.set_secret("http_api", "key-two")
    assert resolver.resolve(reg, "http_api").token == "key-two"

    out = execute_connector_action(
        reg, connector_id="http_api", action="echo", resolver=resolver
    )
    assert out["secret_present"] is True
    assert out["token_kind"] == "api_key"
    assert "key-two" not in str(out)


def test_bot_token_send_message(tmp_path: Path):
    vault = FileVault(tmp_path / "vault")
    reg = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    resolver = CredentialResolver()
    reg.create(
        connector_id="bot_a",
        type="messenger",
        auth_kind="bot_token",
        action_whitelist=["send_message"],
        secret="bot-xyz",
        capabilities={"tools": True, "inbound": True},
    )
    from admin.connector_runtime import deliver_inbound_reply

    out = deliver_inbound_reply(
        reg, connector_id="bot_a", text="hello", resolver=resolver
    )
    assert out["delivered"] is True
    assert out["token_kind"] == "bot_token"
    assert "bot-xyz" not in str(out)


def test_oauth_start_callback_refresh_and_whoami(tmp_path: Path):
    calls: list[tuple[str, dict]] = []

    def fake_http(url: str, form: dict) -> dict:
        calls.append((url, dict(form)))
        if form.get("grant_type") == "authorization_code":
            assert form["code"] == "auth-code"
            assert form["client_secret"] == "cs-secret"
            return {
                "access_token": "access-1",
                "refresh_token": "refresh-1",
                "expires_in": 3600,
            }
        if form.get("grant_type") == "refresh_token":
            assert form["refresh_token"] == "refresh-1"
            return {
                "access_token": "access-2",
                "refresh_token": "refresh-1",
                "expires_in": 3600,
            }
        raise AssertionError(f"unexpected form: {form}")

    vault = FileVault(tmp_path / "vault")
    reg = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    resolver = CredentialResolver(http_post_form=fake_http)
    reg.create(
        connector_id="oauth_demo",
        type="oauth_demo",
        auth_kind="oauth",
        action_whitelist=["whoami", "echo"],
        secret="cs-secret",
        oauth={
            "authorize_url": "https://auth.example/authorize",
            "token_url": "https://auth.example/token",
            "client_id": "client-1",
            "scopes": ["openid", "profile"],
            "redirect_uri": "http://127.0.0.1:8000/v1/oauth/callback",
        },
    )

    started = resolver.begin_oauth(reg, "oauth_demo")
    assert "state=" in started["authorize_url"]
    assert "client_id=client-1" in started["authorize_url"]
    assert started["redirect_uri"].endswith("/v1/oauth/callback")

    done = resolver.complete_oauth_callback(
        reg, code="auth-code", state=started["state"]
    )
    assert done["status"] == "success"
    assert done["has_refresh_token"] is True
    blob = decode_secret_blob(reg.get_secret("oauth_demo") or "", "oauth")
    assert blob["refresh_token"] == "refresh-1"
    assert blob["client_secret"] == "cs-secret"
    assert "cs-secret" not in str(done)

    # Cached access from callback — no refresh call yet for whoami.
    calls.clear()
    out = execute_connector_action(
        reg,
        connector_id="oauth_demo",
        action="whoami",
        resolver=resolver,
    )
    assert out["authenticated"] is True
    assert out["token_kind"] == "access_token"
    assert calls == []

    # Force refresh by clearing cache.
    resolver.clear_access("oauth_demo")
    creds = resolver.resolve(reg, "oauth_demo")
    assert creds.token == "access-2"
    assert any(c[1].get("grant_type") == "refresh_token" for c in calls)


def test_oauth_refresh_failure_sets_status_error(tmp_path: Path):
    def boom(url: str, form: dict) -> dict:
        raise RuntimeError("token down")

    vault = FileVault(tmp_path / "vault")
    reg = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    resolver = CredentialResolver(http_post_form=boom)
    reg.create(
        connector_id="oauth_bad",
        type="oauth_demo",
        auth_kind="oauth",
        action_whitelist=["whoami"],
        secret=json.dumps(
            {"client_secret": "cs", "refresh_token": "rt"}
        ),
        oauth={
            "authorize_url": "https://auth.example/authorize",
            "token_url": "https://auth.example/token",
            "client_id": "client-1",
        },
    )
    with pytest.raises(RuntimeError, match="refresh failed"):
        resolver.resolve(reg, "oauth_bad")
    assert reg.get("oauth_bad").status == "error"


@pytest.mark.asyncio
async def test_http_oauth_flow(tmp_path: Path):
    from fastapi.testclient import TestClient

    from admin.api import create_app
    from admin.settings import MainSettings

    calls: list[dict] = []

    def fake_http(url: str, form: dict) -> dict:
        calls.append(dict(form))
        if form.get("grant_type") == "authorization_code":
            return {
                "access_token": "http-access",
                "refresh_token": "http-refresh",
                "expires_in": 1800,
            }
        return {
            "access_token": "http-access-2",
            "expires_in": 1800,
        }

    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    vault = FileVault(tmp_path / "vault")
    resolver = CredentialResolver(http_post_form=fake_http)
    settings = MainSettings(
        worker_runtime="subprocess",
        main_token="tok",
        vault="file",
        main_url="http://127.0.0.1:8000",
    )
    app = create_app(
        dry_run=True,
        notes_path=notes,
        settings=settings,
        start_orchestrator=False,
        vault=vault,
        connectors_path=tmp_path / "connectors.json",
        credential_resolver=resolver,
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(app) as client:
        created = client.post(
            "/v1/connectors",
            headers=headers,
            json={
                "connector_id": "oauth_http",
                "type": "oauth_demo",
                "auth_kind": "oauth",
                "action_whitelist": ["whoami"],
                "secret": "client-secret",
                "oauth": {
                    "authorize_url": "https://auth.example/authorize",
                    "token_url": "https://auth.example/token",
                    "client_id": "cid",
                    "scopes": ["a"],
                },
            },
        )
        assert created.status_code == 200, created.text
        body = created.json()["connector"]
        assert body["oauth"]["client_id"] == "cid"
        assert body["oauth"]["redirect_uri"].endswith("/v1/oauth/callback")
        assert "client-secret" not in created.text

        started = client.get(
            "/v1/connectors/oauth_http/oauth/start",
            headers=headers,
        )
        assert started.status_code == 200, started.text
        state = started.json()["state"]

        # Callback has no Bearer (browser redirect).
        cb = client.get(
            "/v1/oauth/callback",
            params={"code": "c1", "state": state},
        )
        assert cb.status_code == 200, cb.text
        assert cb.json()["has_refresh_token"] is True
        assert "client-secret" not in cb.text

        # Execute via command uses resolved access.
        cmd = client.post(
            "/v1/command",
            headers=headers,
            json={
                "action": "connector_execute",
                "connector_id": "oauth_http",
                "connector_action": "whoami",
            },
        )
        assert cmd.status_code == 200, cmd.text
        assert cmd.json()["status"] == "success"
        assert cmd.json()["result"]["authenticated"] is True
        assert "http-access" not in cmd.text
