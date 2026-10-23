"""GitHub MCP OAuth CLI (manual App — ensure without live GitHub)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.mcp_github_cli import (  # noqa: E402
    GITHUB_CONNECTOR_ID,
    GITHUB_MCP_URL,
    cmd_ensure,
    cmd_print_app_help,
)
from admin.vault import FileVault  # noqa: E402
from admin.connector_registry import ConnectorRegistry  # noqa: E402


@pytest.fixture
def isolated_registry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    vault = FileVault(tmp_path / "vault")
    regs = ConnectorRegistry(vault, path=tmp_path / "connectors.json")

    class FakeSettings:
        vault = "file"
        main_url = "http://127.0.0.1:8000"
        main_token = "test-token"

    monkeypatch.setattr(
        "admin.mcp_github_cli.load_main_settings", lambda: FakeSettings()
    )
    monkeypatch.setattr(
        "admin.mcp_github_cli.build_vault", lambda kind="file": vault
    )
    monkeypatch.setattr(
        "admin.mcp_github_cli.ConnectorRegistry",
        lambda v: regs,
    )
    return regs


def test_app_help_prints_callback(capsys):
    with patch(
        "admin.mcp_github_cli.load_main_settings"
    ) as load:
        load.return_value.main_url = "http://127.0.0.1:8000"
        load.return_value.main_token = ""
        cmd_print_app_help()
    out = capsys.readouterr().out
    assert "http://127.0.0.1:8000/v1/oauth/callback" in out
    assert "OAuth Apps" in out


def test_ensure_requires_credentials(isolated_registry, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GITHUB_OAUTH_CLIENT_SECRET", raising=False)
    with pytest.raises(SystemExit, match="Missing client_id"):
        cmd_ensure(client_id=None, client_secret=None)
    assert isolated_registry.get(GITHUB_CONNECTOR_ID) is None


def test_ensure_creates_connector(isolated_registry, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.delenv("GITHUB_OAUTH_CLIENT_SECRET", raising=False)
    cmd_ensure(client_id="gh_cid", client_secret="gh_secret")
    rec = isolated_registry.get(GITHUB_CONNECTOR_ID)
    assert rec is not None
    assert rec.auth_kind == "oauth"
    assert rec.type == "mcp_remote"
    assert "mcp_list" in rec.action_whitelist
    oauth = rec.oauth or {}
    assert oauth["client_id"] == "gh_cid"
    assert oauth["mcp_url"] == GITHUB_MCP_URL
    assert oauth["redirect_uri"].endswith("/v1/oauth/callback")
    assert oauth["authorize_url"].startswith("https://github.com/login/oauth/")
    blob = json.loads(isolated_registry.get_secret(GITHUB_CONNECTOR_ID))
    assert blob["client_secret"] == "gh_secret"
    out = capsys.readouterr().out
    assert GITHUB_CONNECTOR_ID in out


def test_ensure_idempotent(isolated_registry, monkeypatch, capsys):
    cmd_ensure(client_id="a", client_secret="b")
    cmd_ensure(client_id="other", client_secret="other")
    rec = isolated_registry.get(GITHUB_CONNECTOR_ID)
    assert rec is not None
    assert rec.oauth["client_id"] == "a"
    assert "already exists" in capsys.readouterr().out
