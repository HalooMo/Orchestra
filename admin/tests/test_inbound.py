"""Main inbound webhook → orchestrator inbox (step 3)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))


@pytest.fixture
def inbound_client(tmp_path: Path):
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
        yield client, headers


def _create_inbound_connector(client, headers, *, connector_id="tg_in", **overrides):
    payload = {
        "connector_id": connector_id,
        "type": "messenger",
        "auth_kind": "bot_token",
        "action_whitelist": ["send_message"],
        "secret": "bot-secret",
        "capabilities": {"tools": True, "inbound": True},
    }
    payload.update(overrides)
    r = client.post("/v1/connectors", headers=headers, json=payload)
    assert r.status_code == 200, r.text
    return r.json()["connector"]


def test_inbound_requires_bearer(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(client, headers)
    denied = client.post("/v1/inbound/tg_in", json={"text": "hi"})
    assert denied.status_code == 401


def test_inbound_unknown_connector(inbound_client):
    client, headers = inbound_client
    r = client.post(
        "/v1/inbound/missing",
        headers=headers,
        json={"text": "hi"},
    )
    assert r.status_code == 404


def test_inbound_without_inbound_capability(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(
        client,
        headers,
        connector_id="tools_only",
        capabilities={"tools": True, "inbound": False},
    )
    r = client.post(
        "/v1/inbound/tools_only",
        headers=headers,
        json={"text": "hi"},
    )
    assert r.status_code == 403
    assert "inbound" in r.json()["detail"].lower()


def test_inbound_disabled_connector(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(client, headers, connector_id="paused")
    patched = client.patch(
        "/v1/connectors/paused",
        headers=headers,
        json={"status": "disabled"},
    )
    assert patched.status_code == 200
    r = client.post(
        "/v1/inbound/paused",
        headers=headers,
        json={"text": "hi"},
    )
    assert r.status_code == 403
    assert "active" in r.json()["detail"].lower()


def test_inbound_empty_text(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(client, headers)
    r = client.post(
        "/v1/inbound/tg_in",
        headers=headers,
        json={"text": "   "},
    )
    assert r.status_code == 400


def test_inbound_enqueues_raw_text_and_queues(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(client, headers, connector_id="telegram_main")

    first = client.post(
        "/v1/inbound/telegram_main",
        headers=headers,
        json={"text": "привет"},
    )
    assert first.status_code == 200, first.text
    t1 = first.json()["task"]
    assert t1["text"] == "привет"
    assert t1["source"] == "inbound:telegram_main"
    assert t1["status"] == "queued"
    assert t1["result"] is None

    second = client.post(
        "/v1/inbound/telegram_main",
        headers=headers,
        json={"text": "второе"},
    )
    assert second.status_code == 200
    t2 = second.json()["task"]
    assert t2["task_id"] != t1["task_id"]
    assert t2["text"] == "второе"
    assert t2["source"] == "inbound:telegram_main"

    status = client.get("/v1/orchestrator/status", headers=headers)
    assert status.status_code == 200
    assert status.json()["queued_tasks"] == 2

    claimed = client.post("/v1/orchestrator/tasks/claim", headers=headers)
    assert claimed.status_code == 200
    assert claimed.json()["task"]["task_id"] == t1["task_id"]
    assert claimed.json()["task"]["text"] == "привет"

    claimed2 = client.post("/v1/orchestrator/tasks/claim", headers=headers)
    assert claimed2.json()["task"]["task_id"] == t2["task_id"]

    done = client.post(
        f"/v1/orchestrator/tasks/{t1['task_id']}/complete",
        headers=headers,
        json={"status": "success", "result": "agent reply"},
    )
    assert done.status_code == 200
    got = done.json()["task"]
    assert got["result"] == "agent reply"
    assert got["status"] == "success"
    # Main no longer auto-delivers; agent must use connector_tool.
    assert got["outbound"] is None
    assert got["outbound_error"] is None
    assert "bot-secret" not in done.text


def test_inbound_complete_does_not_auto_send(inbound_client):
    """Complete stores result only — no outbound even if send_message is whitelisted."""
    client, headers = inbound_client
    _create_inbound_connector(client, headers, connector_id="no_auto")
    created = client.post(
        "/v1/inbound/no_auto",
        headers=headers,
        json={"text": "hi"},
    )
    task_id = created.json()["task"]["task_id"]
    client.post("/v1/orchestrator/tasks/claim", headers=headers)

    done = client.post(
        f"/v1/orchestrator/tasks/{task_id}/complete",
        headers=headers,
        json={"status": "success", "result": "reply"},
    )
    assert done.status_code == 200
    got = done.json()["task"]
    assert got["status"] == "success"
    assert got["result"] == "reply"
    assert got["outbound"] is None
    assert got["outbound_error"] is None


def test_api_task_complete_no_outbound(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(client, headers, connector_id="unused_tg")
    created = client.post(
        "/v1/orchestrator/tasks",
        headers=headers,
        json={"text": "manual", "source": "api"},
    )
    task_id = created.json()["task"]["task_id"]
    client.post("/v1/orchestrator/tasks/claim", headers=headers)
    done = client.post(
        f"/v1/orchestrator/tasks/{task_id}/complete",
        headers=headers,
        json={"status": "success", "result": "ok"},
    )
    assert done.status_code == 200
    got = done.json()["task"]
    assert got["outbound"] is None
    assert got["outbound_error"] is None


def test_failed_inbound_complete_no_outbound(inbound_client):
    client, headers = inbound_client
    _create_inbound_connector(client, headers, connector_id="fail_tg")
    created = client.post(
        "/v1/inbound/fail_tg",
        headers=headers,
        json={"text": "hi"},
    )
    task_id = created.json()["task"]["task_id"]
    client.post("/v1/orchestrator/tasks/claim", headers=headers)
    done = client.post(
        f"/v1/orchestrator/tasks/{task_id}/complete",
        headers=headers,
        json={"status": "failed", "error": "boom"},
    )
    assert done.status_code == 200
    got = done.json()["task"]
    assert got["status"] == "failed"
    assert got["outbound"] is None
    assert got["outbound_error"] is None
