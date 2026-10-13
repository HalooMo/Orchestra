"""Tests for TimeSpace notes CRUD (temp notes.json, no runner)."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

_tool_pkg = types.ModuleType("app.tool")
_tool_pkg.__path__ = [str(Path(__file__).resolve().parents[2] / "app" / "tool")]
sys.modules["app.tool"] = _tool_pkg

from app.tool.time_space import TimeSpace  # noqa: E402


def _parse(result) -> dict:
    assert result.error is None, result.error
    return json.loads(result.output)


@pytest.fixture
def time_space(tmp_path: Path) -> TimeSpace:
    path = tmp_path / "notes.json"
    path.write_text(json.dumps({"notes": []}), encoding="utf-8")
    return TimeSpace(notes_path=str(path))


@pytest.mark.asyncio
async def test_create_list_get_update_delete(time_space: TimeSpace, tmp_path: Path):
    created = _parse(
        await time_space.execute(
            action="create",
            id="standup",
            one_shot=True,
            event={"type": "time", "at": "2026-10-12T07:00:00Z"},
            action_spec={
                "type": "start",
                "agent_id": "example_worker",
                "prompt": "Standup reminder",
            },
        )
    )
    assert created["note"]["id"] == "standup"
    assert created["note"]["one_shot"] is True
    assert created["note"]["event"]["at"] == "2026-10-12T07:00:00Z"
    assert created["note"]["action"]["agent_id"] == "example_worker"
    assert created["note"]["pending"] is False

    listed = _parse(await time_space.execute(action="list"))
    assert listed["count"] == 1
    assert listed["notes"][0]["id"] == "standup"

    got = _parse(await time_space.execute(action="get", id="standup"))
    assert got["note"]["action"]["prompt"] == "Standup reminder"

    updated = _parse(
        await time_space.execute(
            action="update",
            id="standup",
            event={"type": "interval", "every_seconds": 3600},
            one_shot=False,
        )
    )
    assert updated["note"]["event"]["type"] == "interval"
    assert updated["note"]["one_shot"] is False

    # Persist: new tool instance, same file
    again = TimeSpace(notes_path=str(tmp_path / "notes.json"))
    persisted = _parse(await again.execute(action="get", id="standup"))
    assert persisted["note"]["event"]["every_seconds"] == 3600

    deleted = _parse(await time_space.execute(action="delete", id="standup"))
    assert deleted["id"] == "standup"
    empty = _parse(await time_space.execute(action="list"))
    assert empty["count"] == 0


@pytest.mark.asyncio
async def test_validation_errors(time_space: TimeSpace):
    assert (
        await time_space.execute(
            action="create",
            event={"type": "time"},
            action_spec={"type": "notify"},
        )
    ).error

    assert (
        await time_space.execute(
            action="create",
            event={"type": "interval", "every_seconds": 0},
            action_spec={"type": "notify"},
        )
    ).error

    assert (
        await time_space.execute(
            action="create",
            event={"type": "time", "at": "2026-10-12T07:00:00Z"},
            action_spec={"type": "start"},
        )
    ).error

    assert (await time_space.execute(action="get")).error
    assert (await time_space.execute(action="noop")).error
