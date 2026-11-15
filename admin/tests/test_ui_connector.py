"""desktop_ui connector → Electron chat sessions."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ORCHESTRA = Path(__file__).resolve().parents[2]
if str(ORCHESTRA) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA))

from admin.chat_sessions import ChatSessionRegistry  # noqa: E402
from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.connector_runtime import execute_connector_action  # noqa: E402
from admin.main_service import MainService  # noqa: E402
from admin.media_store import MediaStore  # noqa: E402
from admin.vault import FileVault  # noqa: E402


@pytest.fixture
def registry(tmp_path: Path) -> ConnectorRegistry:
    vault = FileVault(tmp_path / "vault")
    return ConnectorRegistry(vault, path=tmp_path / "connectors.json")


def test_append_assistant_creates_default_session():
    chats = ChatSessionRegistry()
    session = chats.append_assistant("Привет")
    assert session.session_id
    assert len(session.messages) == 1
    assert session.messages[0].role == "assistant"
    assert session.messages[0].content == "Привет"
    assert chats.get_or_create_default().session_id == session.session_id


def test_append_assistant_clears_thinking():
    chats = ChatSessionRegistry()
    s = chats.get_or_create_default()
    chats.add_user_message(s.session_id, "hi", task_id="t1")
    assert chats.get(s.session_id).status == "thinking"
    out = chats.append_assistant("ok", session_id=s.session_id)
    assert out.status == "idle"


def test_append_assistant_without_id_uses_unique_thinking():
    chats = ChatSessionRegistry()
    a = chats.create()
    b = chats.create()
    chats.add_user_message(b.session_id, "hi", task_id="t1")
    assert chats.get(b.session_id).status == "thinking"
    out = chats.append_assistant("ok")  # omit session_id
    assert out.session_id == b.session_id
    assert chats.get(a.session_id).messages == []
    assert chats.get(b.session_id).messages[-1].content == "ok"


def test_append_assistant_without_id_uses_last_user_after_idle():
    chats = ChatSessionRegistry()
    a = chats.create()
    b = chats.create()
    chats.add_user_message(b.session_id, "hi", task_id="t1")
    chats.append_assistant("ack", session_id=b.session_id)
    assert chats.get(b.session_id).status == "idle"
    # Model B worker reply after orchestrator terminate
    out = chats.append_assistant("title is Example Domain")
    assert out.session_id == b.session_id
    assert chats.get(a.session_id).messages == []


def test_ui_connector_send_message(registry: ConnectorRegistry):
    chats = ChatSessionRegistry()
    registry.create(
        connector_id="ui_desktop",
        type="desktop_ui",
        auth_kind="api_key",
        action_whitelist=["send_message"],
        secret="ui-local-secret",
        capabilities={"tools": True, "inbound": False},
        display_name="Orchestra Desktop UI",
    )
    result = execute_connector_action(
        registry,
        connector_id="ui_desktop",
        action="send_message",
        params={"text": "Hello from TG path"},
        chat_sessions=chats,
    )
    assert result["delivered"] is True
    assert result["session_id"]
    session = chats.get(result["session_id"])
    assert session is not None
    assert session.messages[-1].content == "Hello from TG path"
    assert session.status == "idle"

    with pytest.raises(PermissionError, match="whitelist"):
        execute_connector_action(
            registry,
            connector_id="ui_desktop",
            action="echo",
            params={},
            chat_sessions=chats,
        )


def test_ui_connector_via_main_service(registry: ConnectorRegistry):
    chats = ChatSessionRegistry()
    registry.create(
        connector_id="ui_desktop",
        type="desktop_ui",
        auth_kind="api_key",
        action_whitelist=["send_message"],
        secret="ui-local-secret",
    )
    svc = MainService(
        dry_run=True, connectors=registry, chat_sessions=chats
    )
    ok = svc.handle(
        {
            "request_id": "r1",
            "action": "connector_execute",
            "connector_id": "ui_desktop",
            "connector_action": "send_message",
            "params": {"text": "via Main"},
        }
    )
    assert ok["status"] == "success"
    assert ok["result"]["delivered"] is True
    sid = ok["result"]["session_id"]
    assert chats.get(sid).messages[-1].content == "via Main"


def test_ui_connector_requires_chat_sessions(registry: ConnectorRegistry):
    registry.create(
        connector_id="ui_desktop",
        type="desktop_ui",
        auth_kind="api_key",
        action_whitelist=["send_message"],
        secret="ui-local-secret",
    )
    with pytest.raises(RuntimeError, match="ChatSessionRegistry"):
        execute_connector_action(
            registry,
            connector_id="ui_desktop",
            action="send_message",
            params={"text": "x"},
            chat_sessions=None,
        )


def test_ui_connector_send_document(registry: ConnectorRegistry, tmp_path: Path):
    chats = ChatSessionRegistry()
    store = MediaStore(tmp_path / "static")
    rec = store.put_bytes(
        b"docx-bytes",
        mime="application/octet-stream",
        original_name="out.docx",
    )
    registry.create(
        connector_id="ui_desktop",
        type="desktop_ui",
        auth_kind="api_key",
        action_whitelist=["send_message", "send_document"],
        secret="ui-local-secret",
    )
    out = execute_connector_action(
        registry,
        connector_id="ui_desktop",
        action="send_document",
        params={"media_id": rec.media_id, "caption": "готово"},
        chat_sessions=chats,
        media_store=store,
        public_base="http://127.0.0.1:8000",
    )
    assert out["delivered"] is True
    assert out["media_urls"]
    assert out["media_urls"][0].startswith("http://127.0.0.1:8000/static/")
    session = chats.get(out["session_id"])
    assert session is not None
    assert session.messages[-1].content == "готово"
    assert session.messages[-1].media_urls == out["media_urls"]
    assert session.status == "idle"


def test_add_user_message_keeps_media_urls():
    chats = ChatSessionRegistry()
    s = chats.get_or_create_default()
    chats.add_user_message(
        s.session_id,
        "смотри",
        task_id="t1",
        media_urls=["http://127.0.0.1:8000/static/a.pdf"],
    )
    msg = chats.get(s.session_id).messages[-1]
    assert msg.content == "смотри"
    assert msg.media_urls == ["http://127.0.0.1:8000/static/a.pdf"]
    assert "media_urls" in msg.to_public_dict()
