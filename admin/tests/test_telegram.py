"""Telegram Bot API connector (Update → inbox → sendMessage)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.telegram_adapter import parse_telegram_update  # noqa: E402


def test_parse_telegram_update():
    text, chat_id, meta = parse_telegram_update(
        {
            "update_id": 10,
            "message": {
                "message_id": 5,
                "text": "привет",
                "chat": {"id": 12345, "type": "private"},
                "from": {"id": 99, "username": "bob"},
            },
        }
    )
    assert text == "привет"
    assert chat_id == "12345"
    assert meta["telegram_from_username"] == "bob"

    with pytest.raises(ValueError, match="no text"):
        parse_telegram_update(
            {"update_id": 1, "message": {"chat": {"id": 1}, "sticker": {}}}
        )


@pytest.mark.asyncio
async def test_telegram_webhook_set_and_reply(tmp_path: Path):
    from fastapi.testclient import TestClient

    from admin.api import create_app
    from admin.connector_runtime import set_telegram_http_post
    from admin.settings import MainSettings
    from admin.vault import FileVault

    calls: list[tuple[str, dict]] = []

    def fake_http(url: str, payload: dict) -> dict:
        calls.append((url, dict(payload)))
        if url.endswith("/setWebhook"):
            return {"ok": True, "result": True}
        if url.endswith("/sendMessage"):
            return {
                "ok": True,
                "result": {
                    "message_id": 42,
                    "chat": {"id": int(payload["chat_id"])},
                    "text": payload["text"],
                },
            }
        raise AssertionError(f"unexpected url {url}")

    set_telegram_http_post(fake_http)
    try:
        notes = tmp_path / "notes.json"
        notes.write_text('{"notes": []}\n', encoding="utf-8")
        vault = FileVault(tmp_path / "vault")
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
        )
        headers = {"Authorization": "Bearer tok"}
        with TestClient(app) as client:
            created = client.post(
                "/v1/connectors",
                headers=headers,
                json={
                    "connector_id": "tg_bot",
                    "type": "telegram",
                    "auth_kind": "bot_token",
                    "action_whitelist": ["send_message"],
                    "secret": "123456:AA-test-token",
                    "capabilities": {"tools": True, "inbound": True},
                },
            )
            assert created.status_code == 200, created.text

            hooked = client.post(
                "/v1/connectors/tg_bot/telegram/set_webhook",
                headers=headers,
            )
            assert hooked.status_code == 200, hooked.text
            assert any(u.endswith("/setWebhook") for u, _ in calls)
            assert hooked.json()["result"]["url"].endswith(
                "/v1/connectors/tg_bot/telegram/webhook"
            )

            secret = json.loads(
                vault.get("Orchestra/connectors/tg_bot") or "{}"
            )["webhook_secret"]

            denied = client.post(
                "/v1/connectors/tg_bot/telegram/webhook",
                json={
                    "update_id": 1,
                    "message": {
                        "message_id": 1,
                        "text": "hello bot",
                        "chat": {"id": 777, "type": "private"},
                    },
                },
            )
            assert denied.status_code == 403

            inbound = client.post(
                "/v1/connectors/tg_bot/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": secret},
                json={
                    "update_id": 1,
                    "message": {
                        "message_id": 1,
                        "text": "hello bot",
                        "chat": {"id": 777, "type": "private"},
                    },
                },
            )
            assert inbound.status_code == 200, inbound.text
            task = inbound.json()["task"]
            assert task["text"] == "hello bot"
            assert task["source"] == "inbound:tg_bot"
            assert task["metadata"]["chat_id"] == "777"
            task_id = task["task_id"]

            client.post("/v1/orchestrator/tasks/claim", headers=headers)
            done = client.post(
                f"/v1/orchestrator/tasks/{task_id}/complete",
                headers=headers,
                json={"status": "success", "result": "pong from agent"},
            )
            assert done.status_code == 200, done.text
            body = done.json()["task"]
            assert body["result"] == "pong from agent"
            assert body["outbound"] is None
            assert body["outbound_error"] is None
            # Auto-deliver removed: complete must not call Telegram sendMessage.
            send_calls = [p for u, p in calls if u.endswith("/sendMessage")]
            assert send_calls == []
            assert "123456:AA-test-token" not in done.text

            # Agent-owned delivery still works via connector_execute.
            sent = client.post(
                "/v1/command",
                headers=headers,
                json={
                    "request_id": "r-send",
                    "action": "connector_execute",
                    "connector_id": "tg_bot",
                    "connector_action": "send_message",
                    "params": {"text": "pong from agent", "chat_id": "777"},
                },
            )
            assert sent.status_code == 200, sent.text
            send_calls = [p for u, p in calls if u.endswith("/sendMessage")]
            assert send_calls
            assert send_calls[-1]["chat_id"] == "777"
            assert send_calls[-1]["text"] == "pong from agent"
    finally:
        set_telegram_http_post(None)
