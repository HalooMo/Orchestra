"""Tests for MainService + FastAPI POST /v1/command."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"
for _root in (str(ORCHESTRA_ROOT), str(OPENMANUS_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)

from admin.api import create_app  # noqa: E402
from admin.main_service import MainService  # noqa: E402
from admin.settings import MainSettings  # noqa: E402
from app.tool.main_transport import HttpTransport  # noqa: E402


@pytest.fixture
def agents_dir(tmp_path, monkeypatch):
    root = tmp_path / "agents"
    root.mkdir()
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", root)
    return root


def test_main_service_list_workers_empty():
    svc = MainService(dry_run=True)
    reply = svc.handle({"request_id": "r1", "action": "list_workers"})
    assert reply["status"] == "success"
    assert reply["workers"] == {}


def test_main_service_create_dry(agents_dir):
    svc = MainService(dry_run=True, agents_root=agents_dir)
    reply = svc.handle(
        {
            "request_id": "r2",
            "action": "create",
            "agent_id": "api_worker",
            "environment": {
                "description": "d",
                "rules": "r",
                "tools": ["terminate"],
            },
        }
    )
    assert reply["status"] == "success", reply
    assert (agents_dir / "api_worker" / "agent.json").is_file()
    listed = svc.handle({"request_id": "r3", "action": "list_workers"})
    assert listed["workers"] == {"api_worker": "running"}


def test_fastapi_command_list_and_create(agents_dir, tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    app = create_app(dry_run=True, notes_path=notes)
    # Point service agents_root via monkeypatch already on AGENTS_ROOT;
    # recreate service root by patching before client enters lifespan — create_app
    # builds MainService in lifespan using AGENTS_ROOT from main_service module.
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        empty = client.post(
            "/v1/command",
            json={"request_id": "h1", "action": "list_workers"},
        )
        assert empty.status_code == 200
        assert empty.json()["status"] == "success"
        assert empty.json()["workers"] == {}

        created = client.post(
            "/v1/command",
            json={
                "request_id": "h2",
                "action": "create",
                "agent_id": "http_worker",
                "environment": {
                    "description": "from api",
                    "rules": "be good",
                    "tools": ["terminate"],
                },
            },
        )
        assert created.status_code == 200
        body = created.json()
        assert body["status"] == "success", body
        assert (agents_dir / "http_worker" / "agent.json").is_file()

        tools = client.post(
            "/v1/command",
            json={"request_id": "h3", "action": "list_active_tools"},
        )
        assert tools.status_code == 200
        assert tools.json()["status"] == "success"
        assert tools.json()["tools"] == {}


def test_fastapi_auth_bearer(agents_dir, tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    settings = MainSettings(worker_runtime="subprocess", main_token="secret-token")
    app = create_app(dry_run=True, notes_path=notes, settings=settings)

    with TestClient(app) as client:
        assert client.get("/health").status_code == 200

        denied = client.post(
            "/v1/command",
            json={"request_id": "a1", "action": "list_workers"},
        )
        assert denied.status_code == 401

        wrong = client.post(
            "/v1/command",
            json={"request_id": "a2", "action": "list_workers"},
            headers={"Authorization": "Bearer wrong"},
        )
        assert wrong.status_code == 401

        ok = client.post(
            "/v1/command",
            json={"request_id": "a3", "action": "list_workers"},
            headers={"Authorization": "Bearer secret-token"},
        )
        assert ok.status_code == 200
        assert ok.json()["workers"] == {}

        transport = HttpTransport(
            "http://test",
            http_client=client,
            auth_token="secret-token",
        )
        reply = transport.request({"action": "list_workers"})
        assert reply["status"] == "success"

        bad_transport = HttpTransport(
            "http://test",
            http_client=client,
            auth_token="nope",
        )
        bad = bad_transport.request({"action": "list_workers"})
        assert bad["status"] == "failed"
        assert "401" in bad["error"]
