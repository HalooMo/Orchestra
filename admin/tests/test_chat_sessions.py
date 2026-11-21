"""Agent UI chat sessions API (step 5)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.chat_sessions import (  # noqa: E402
    ChatSessionRegistry,
    parse_ui_session_id,
)


def test_parse_ui_session_id():
    assert parse_ui_session_id("ui:abc") == "abc"
    assert parse_ui_session_id("inbound:tg") is None
    assert parse_ui_session_id(None) is None


def test_dialogue_for_prompt_returns_prior_turns():
    reg = ChatSessionRegistry()
    s = reg.create()
    reg.add_user_message(s.session_id, "hi", task_id="t1")
    reg.append_assistant("hello", session_id=s.session_id)
    turns = reg.dialogue_for_prompt(s.session_id, limit=20)
    assert len(turns) == 2
    assert turns[0]["role"] == "user"
    assert turns[0]["content"] == "hi"
    assert turns[0]["created_at"]
    assert turns[1]["role"] == "assistant"
    assert turns[1]["content"] == "hello"


def test_registry_user_and_result():
    reg = ChatSessionRegistry()
    s = reg.get_or_create_default()
    assert s.status == "idle"
    s2 = reg.get_or_create_default()
    assert s2.session_id == s.session_id

    updated = reg.add_user_message(s.session_id, "hello", task_id="t1")
    assert updated.status == "thinking"
    assert updated.active_task_id == "t1"
    assert updated.messages[-1].role == "user"

    # ui_desktop reply unblocks; complete without a reply must stay thinking.
    mid = reg.append_assistant("hi back", session_id=s.session_id, task_id="t1")
    assert mid.status == "idle"
    assert mid.messages[-1].role == "assistant"
    assert mid.messages[-1].content == "hi back"
    assert mid.active_task_id is None

    done = reg.release_after_task(s.session_id, task_id="t1", status="success")
    assert done is not None
    assert done.status == "idle"
    assert done.active_task_id is None


def test_release_without_assistant_stays_thinking():
    reg = ChatSessionRegistry()
    s = reg.create()
    reg.add_user_message(s.session_id, "browse this", task_id="t1")
    done = reg.release_after_task(s.session_id, task_id="t1", status="success")
    assert done is not None
    assert done.status == "thinking"
    assert done.active_task_id == "t1"
    mid = reg.append_assistant("done", session_id=s.session_id, task_id="t1")
    assert mid.status == "idle"
    assert mid.active_task_id is None


@pytest.mark.asyncio
async def test_http_chat_flow(tmp_path: Path):
    from fastapi.testclient import TestClient

    from admin.api import create_app
    from admin.settings import MainSettings
    from admin.vault import FileVault

    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    app = create_app(
        dry_run=True,
        notes_path=notes,
        settings=MainSettings(
            worker_runtime="subprocess",
            main_token="tok",
            vault="file",
        ),
        start_orchestrator=False,
        vault=FileVault(tmp_path / "vault"),
        connectors_path=tmp_path / "connectors.json",
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(app) as client:
        denied = client.get("/v1/chat/session")
        assert denied.status_code == 401

        got = client.get("/v1/chat/session", headers=headers)
        assert got.status_code == 200, got.text
        session = got.json()["session"]
        sid = session["session_id"]
        assert session["status"] == "idle"
        assert session["messages"] == []

        again = client.get("/v1/chat/session", headers=headers)
        assert again.json()["session"]["session_id"] == sid

        sent = client.post(
            f"/v1/chat/sessions/{sid}/messages",
            headers=headers,
            json={"text": "ping agent"},
        )
        assert sent.status_code == 200, sent.text
        body = sent.json()
        assert body["session"]["status"] == "thinking"
        assert body["session"]["messages"][-1]["content"] == "ping agent"
        task_id = body["task"]["task_id"]
        assert body["task"]["source"] == f"ui:{sid}"

        again_msg = client.post(
            f"/v1/chat/sessions/{sid}/messages",
            headers=headers,
            json={"text": "again"},
        )
        assert again_msg.status_code == 200, again_msg.text
        assert again_msg.json()["session"]["messages"][-1]["content"] == "again"
        second_task_id = again_msg.json()["task"]["task_id"]

        claimed = client.post("/v1/orchestrator/tasks/claim", headers=headers)
        assert claimed.json()["task"]["task_id"] == task_id

        done = client.post(
            f"/v1/orchestrator/tasks/{task_id}/complete",
            headers=headers,
            json={"status": "success", "result": "pong"},
        )
        assert done.status_code == 200

        polled = client.get(f"/v1/chat/sessions/{sid}", headers=headers)
        sess = polled.json()["session"]
        # No ui_desktop yet — stay thinking so a worker can still reply.
        # Completing the first task must not clear the newer queued turn.
        assert sess["status"] == "thinking"
        assert sess["active_task_id"] == second_task_id
        assert sess["messages"][-1]["role"] == "user"
        assert sess["messages"][-1]["content"] == "again"
