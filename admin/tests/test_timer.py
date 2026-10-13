"""Tests for NotesTimer + stub Main routing."""

from __future__ import annotations

import json
import queue
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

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
    timer = NotesTimer(cmd, reply, notes_path=notes_path, dry_run_tools=True)
    assert timer.tick_once() == 1
    note = NotesIO(notes_path).load()[0]
    assert note["enabled"] is False
