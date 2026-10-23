"""Orchestrator inbox/outbox + timer orchestrator_task."""

from __future__ import annotations

import json
import queue
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"
for _root in (str(ORCHESTRA_ROOT), str(OPENMANUS_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)

from admin.notes_io import NotesIO  # noqa: E402
from admin.orchestrator_tasks import (  # noqa: E402
    OrchestratorTaskRegistry,
    claim_priority,
)
from admin.timer import NotesTimer  # noqa: E402


def test_claim_priority_ranks():
    assert claim_priority("inbound:tg_main") == 0
    assert claim_priority("ui:session-1") == 1
    assert claim_priority("timer") == 2
    assert claim_priority("api") == 2
    assert claim_priority(None) == 2


def test_task_registry_queue_and_claim():
    reg = OrchestratorTaskRegistry()
    t1 = reg.enqueue("first", source="api")
    t2 = reg.enqueue("second", source="api")
    assert reg.queued_count() == 2

    claimed = reg.claim_next()
    assert claimed is not None
    assert claimed.task_id == t1.task_id
    assert claimed.status == "running"
    assert reg.queued_count() == 1

    reg.complete(t1.task_id, status="success", result="done-1")
    assert reg.get(t1.task_id).status == "success"
    assert reg.get(t1.task_id).result == "done-1"

    claimed2 = reg.claim_next()
    assert claimed2.task_id == t2.task_id
    assert reg.claim_next() is None


def test_claim_prefers_inbound_over_timer_and_ui():
    reg = OrchestratorTaskRegistry()
    timer = reg.enqueue("consolidate", source="timer")
    ui = reg.enqueue("hello from ui", source="ui:abc")
    inbound = reg.enqueue("hello from tg", source="inbound:tg_main")

    first = reg.claim_next()
    assert first is not None
    assert first.task_id == inbound.task_id

    second = reg.claim_next()
    assert second is not None
    assert second.task_id == ui.task_id

    third = reg.claim_next()
    assert third is not None
    assert third.task_id == timer.task_id
    assert reg.claim_next() is None


def test_claim_fifo_within_same_priority():
    reg = OrchestratorTaskRegistry()
    a = reg.enqueue("tg-1", source="inbound:tg_main")
    b = reg.enqueue("tg-2", source="inbound:tg_main")
    first = reg.claim_next()
    second = reg.claim_next()
    assert first.task_id == a.task_id
    assert second.task_id == b.task_id


def test_timer_orchestrator_task_enqueues_and_sets_last_task_id(tmp_path):
    notes_path = tmp_path / "notes.json"
    NotesIO(notes_path).save([])
    orch = OrchestratorTaskRegistry()
    cmd, reply = queue.Queue(), queue.Queue()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    NotesIO(notes_path).save(
        [
            {
                "id": "n_orch",
                "enabled": True,
                "one_shot": True,
                "pending": False,
                "event": {"type": "time", "at": past},
                "action": {
                    "type": "orchestrator_task",
                    "prompt": "Check workers please",
                },
            }
        ]
    )
    timer = NotesTimer(
        cmd,
        reply,
        notes_path=notes_path,
        dry_run_tools=True,
        orchestrator_tasks=orch,
    )
    assert timer.tick_once() == 1
    note = NotesIO(notes_path).load()[0]
    assert note["enabled"] is False
    assert note.get("last_task_id")
    task = orch.get(note["last_task_id"])
    assert task is not None
    assert task.text == "Check workers please"
    assert task.source == "timer"
    assert task.note_id == "n_orch"
    assert task.status == "queued"


@pytest.mark.asyncio
async def test_http_orchestrator_task_api(tmp_path):
    from fastapi.testclient import TestClient

    from admin.api import create_app

    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    app = create_app(dry_run=True, notes_path=notes, start_orchestrator=False)
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["orchestrator"]["status"] == "disabled"

        created = client.post(
            "/v1/orchestrator/tasks",
            json={"text": "hello orch"},
        )
        assert created.status_code == 200, created.text
        body = created.json()
        assert body["status"] == "success"
        task_id = body["task"]["task_id"]
        assert body["task"]["text"] == "hello orch"

        claimed = client.post("/v1/orchestrator/tasks/claim")
        assert claimed.status_code == 200
        cbody = claimed.json()
        assert cbody["status"] == "success"
        assert cbody["task"]["task_id"] == task_id
        assert cbody["task"]["status"] == "running"

        empty = client.post("/v1/orchestrator/tasks/claim")
        assert empty.json()["status"] == "empty"

        done = client.post(
            f"/v1/orchestrator/tasks/{task_id}/complete",
            json={"status": "success", "result": "ok"},
        )
        assert done.status_code == 200
        got = client.get(f"/v1/orchestrator/tasks/{task_id}").json()["task"]
        assert got["status"] == "success"
        assert got["result"] == "ok"
        assert got["finished_at"]
