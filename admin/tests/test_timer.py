"""Tests for NotesTimer + stub Main routing."""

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

from admin.notes_io import NotesIO, utc_now_iso  # noqa: E402
from admin.stub_main import StubMain, write_worker_profile  # noqa: E402
from admin.timer import NotesTimer  # noqa: E402
from admin.tool_runner import ALLOWED_TOOLS, run_tool  # noqa: E402


@pytest.fixture
def queues():
    return queue.Queue(), queue.Queue()


@pytest.fixture
def notes_path(tmp_path: Path) -> Path:
    path = tmp_path / "notes.json"
    path.write_text(json.dumps({"notes": []}), encoding="utf-8")
    return path


@pytest.fixture
def agents_dir(tmp_path, monkeypatch):
    root = tmp_path / "agents"
    root.mkdir()
    monkeypatch.setattr("admin.stub_main.AGENTS_ROOT", root)
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", root)
    return root


def _save_note(notes_path: Path, note: dict) -> None:
    NotesIO(notes_path).save([note])


@pytest.mark.asyncio
async def test_tool_runner_python_execute_only():
    assert "python_execute" in ALLOWED_TOOLS
    result = await run_tool("python_execute", {"code": "print(1+1)"})
    assert result["status"] == "success"

    with pytest.raises(ValueError, match="not allowed"):
        await run_tool("long_memory", {"action": "search", "query": "x"})


def test_timer_start_note_one_shot(queues, notes_path, agents_dir):
    cmd, reply = queues
    write_worker_profile(
        "w_timer",
        {"description": "t", "rules": "r", "tools": ["terminate"]},
    )
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    _save_note(
        notes_path,
        {
            "id": "n1",
            "enabled": True,
            "one_shot": True,
            "pending": False,
            "event": {"type": "time", "at": past},
            "action": {"type": "start", "agent_id": "w_timer", "prompt": "hi"},
        },
    )

    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    timer = NotesTimer(cmd, reply, notes_path=notes_path, dry_run_tools=True)
    try:
        fired = timer.tick_once()
        assert fired == 1
        note = NotesIO(notes_path).load()[0]
        assert note["enabled"] is False
        assert note["pending"] is False
        assert stub.registry.get("w_timer") is not None
        assert stub.registry.get("w_timer").status == "running"
    finally:
        stub.stop()


def test_timer_already_started_is_success(queues, notes_path, agents_dir):
    cmd, reply = queues
    write_worker_profile(
        "w2",
        {"description": "t", "rules": "r", "tools": ["terminate"]},
    )
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    # prime registry
    stub.registry.register("w2", process=None, pid=0)
    stub.registry.agents["w2"].status = "running"

    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    _save_note(
        notes_path,
        {
            "id": "n2",
            "enabled": True,
            "one_shot": True,
            "pending": False,
            "event": {"type": "time", "at": past},
            "action": {"type": "start", "agent_id": "w2"},
        },
    )
    timer = NotesTimer(cmd, reply, notes_path=notes_path, dry_run_tools=True)
    try:
        assert timer.tick_once() == 1
        note = NotesIO(notes_path).load()[0]
        assert note["enabled"] is False
    finally:
        stub.stop()


def test_timer_interval_updates_last_fired(queues, notes_path, agents_dir):
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    _save_note(
        notes_path,
        {
            "id": "n3",
            "enabled": True,
            "one_shot": False,
            "pending": False,
            "event": {"type": "interval", "every_seconds": 1},
            "action": {"type": "notify"},
        },
    )
    timer = NotesTimer(cmd, reply, notes_path=notes_path, dry_run_tools=True)
    try:
        assert timer.tick_once() == 1
        note = NotesIO(notes_path).load()[0]
        assert note["enabled"] is True
        assert note.get("last_fired_at")
        # immediate second tick should not fire again
        assert timer.tick_once() == 0
    finally:
        stub.stop()


def test_timer_run_tool_dry(queues, notes_path):
    cmd, reply = queues
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    _save_note(
        notes_path,
        {
            "id": "n4",
            "enabled": True,
            "one_shot": True,
            "pending": False,
            "event": {"type": "time", "at": past},
            "action": {
                "type": "run_tool",
                "tool_name": "python_execute",
                "tool_args": {"code": "print(1)"},
            },
        },
    )
    from admin.tool_job_registry import ToolJobRegistry

    tool_jobs = ToolJobRegistry()
    timer = NotesTimer(
        cmd, reply, notes_path=notes_path, dry_run_tools=True, tool_jobs=tool_jobs
    )
    assert timer.tick_once() == 1
    note = NotesIO(notes_path).load()[0]
    assert note["enabled"] is False
    assert len(tool_jobs.jobs) == 1
    job = next(iter(tool_jobs.jobs.values()))
    assert job.status == "success"
    assert job.tool_name == "python_execute"
    assert job.note_id == "n4"
    assert job.started_at
    assert job.finished_at


@pytest.mark.asyncio
async def test_list_active_tools_via_main_tool(queues, notes_path):
    cmd, reply = queues
    from admin.tool_job_registry import ToolJobRegistry
    from app.tool.main_tool import MainTool
    from app.tool.terminate import Terminate
    from app.tool.tool_collection import ToolCollection

    tool_jobs = ToolJobRegistry()
    stub = StubMain(cmd, reply, dry_run=True, tool_jobs=tool_jobs)
    stub.start()
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    _save_note(
        notes_path,
        {
            "id": "n_list",
            "enabled": True,
            "one_shot": True,
            "pending": False,
            "event": {"type": "time", "at": past},
            "action": {
                "type": "run_tool",
                "tool_name": "python_execute",
                "tool_args": {"code": "print(2)"},
            },
        },
    )
    timer = NotesTimer(
        cmd, reply, notes_path=notes_path, dry_run_tools=True, tool_jobs=tool_jobs
    )
    try:
        assert timer.tick_once() == 1
        collection = ToolCollection(Terminate())
        main = MainTool(agent_id="manus").bind(collection).bind_queues(cmd, reply, timeout=5)
        running_only = await main.execute(action="list_active_tools")
        assert running_only.error is None, running_only.error
        assert json.loads(running_only.output)["tools"] == {}

        listed = await main.execute(
            action="list_active_tools", include_finished=True
        )
        assert listed.error is None, listed.error
        data = json.loads(listed.output)
        assert data["action"] == "list_active_tools"
        assert data["include_finished"] is True
        assert len(data["tools"]) == 1
        job = next(iter(data["tools"].values()))
        assert job["status"] == "success"
        assert job["tool_name"] == "python_execute"
        assert job["note_id"] == "n_list"
        assert job["error"] is None
        assert job["started_at"]
        assert job["finished_at"]

        no_q = MainTool(agent_id="manus").bind(collection)
        failed = await no_q.execute(action="list_active_tools")
        assert failed.error
        assert "main" in failed.error.lower() or "transport" in failed.error.lower()
    finally:
        stub.stop()


def test_timer_disables_note_after_max_fails(queues, notes_path):
    cmd, reply = queues
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    _save_note(
        notes_path,
        {
            "id": "n_fail",
            "enabled": True,
            "one_shot": True,
            "pending": False,
            "event": {"type": "time", "at": past},
            "action": {"type": "start", "agent_id": "missing_agent"},
        },
    )
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    timer = NotesTimer(
        cmd,
        reply,
        notes_path=notes_path,
        dry_run_tools=True,
        max_note_fails=2,
        retry_backoff_seconds=0,
    )
    try:
        assert timer.tick_once() == 1
        note = NotesIO(notes_path).load()[0]
        assert note["enabled"] is True
        assert note["fail_count"] == 1
        assert note["last_error"]

        assert timer.tick_once() == 1
        note = NotesIO(notes_path).load()[0]
        assert note["enabled"] is False
        assert note["fail_count"] == 2
        assert note["last_error"]
    finally:
        stub.stop()


def test_notes_io_accepts_legacy_array(tmp_path):
    path = tmp_path / "notes.json"
    path.write_text(
        json.dumps([{"id": "legacy", "enabled": False}]),
        encoding="utf-8",
    )
    notes = NotesIO(path).load()
    assert len(notes) == 1
    assert notes[0]["id"] == "legacy"
