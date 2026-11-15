"""Inbound (Telegram) dialogue history for claim context."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from admin.api import create_app
from admin.connector_registry import ConnectorRegistry
from admin.connector_runtime import execute_connector_action, set_telegram_http_post
from admin.inbound_dialogue import InboundDialogueRegistry, dialogue_key
from admin.settings import MainSettings
from admin.vault import FileVault


def test_dialogue_key():
    assert dialogue_key("tg_main", "42") == "tg_main:42"


def test_registry_prior_excludes_current_until_append():
    reg = InboundDialogueRegistry()
    assert reg.prior_for_prompt("tg_main", "1") == []
    reg.append("tg_main", "1", role="user", content="привет")
    prior = reg.prior_for_prompt("tg_main", "1")
    assert len(prior) == 1
    assert prior[0]["role"] == "user"
    assert prior[0]["content"] == "привет"
    reg.append("tg_main", "1", role="assistant", content="Здравствуйте")
    prior2 = reg.prior_for_prompt("tg_main", "1")
    assert [t["role"] for t in prior2] == ["user", "assistant"]


def test_webhook_attaches_dialogue_on_second_message(tmp_path: Path):
    def fake_post(url: str, payload: dict) -> dict:
        if url.endswith("/setWebhook"):
            return {"ok": True, "result": True}
        raise AssertionError(url)

    set_telegram_http_post(fake_post)
    try:
        vault = FileVault(tmp_path / "vault")
        app = create_app(
            dry_run=True,
            settings=MainSettings(
                worker_runtime="subprocess",
                main_token="tok",
                vault="file",
                main_url="http://127.0.0.1:8000",
                public_base="",
            ),
            start_orchestrator=False,
            vault=vault,
            connectors_path=tmp_path / "connectors.json",
            media_root=tmp_path / "media",
        )
        headers = {"Authorization": "Bearer tok"}
        with TestClient(app) as client:
            assert (
                client.post(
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
                ).status_code
                == 200
            )
            hooked = client.post(
                "/v1/connectors/tg_bot/telegram/set_webhook",
                headers=headers,
            )
            assert hooked.status_code == 200, hooked.text
            secret = json.loads(vault.get("Orchestra/connectors/tg_bot") or "{}")[
                "webhook_secret"
            ]
            wh = {"X-Telegram-Bot-Api-Secret-Token": secret}

            first = client.post(
                "/v1/connectors/tg_bot/telegram/webhook",
                headers=wh,
                json={
                    "update_id": 1,
                    "message": {
                        "message_id": 1,
                        "chat": {"id": 777, "type": "private"},
                        "text": "открой инстаграм Хэмилтона",
                    },
                },
            )
            assert first.status_code == 200, first.text
            t1 = first.json()["task"]
            assert t1["metadata"]["chat_id"] == "777"
            assert "dialogue" not in (t1.get("metadata") or {})

            # Simulate assistant reply recorded via outbound store
            dlg: InboundDialogueRegistry = app.state.inbound_dialogue
            dlg.append("tg_bot", "777", role="assistant", content="Нужен @handle")

            second = client.post(
                "/v1/connectors/tg_bot/telegram/webhook",
                headers=wh,
                json={
                    "update_id": 2,
                    "message": {
                        "message_id": 2,
                        "chat": {"id": 777, "type": "private"},
                        "text": "поищи в интернете",
                    },
                },
            )
            assert second.status_code == 200, second.text
            t2 = second.json()["task"]
            dialogue = t2["metadata"]["dialogue"]
            assert len(dialogue) >= 2
            assert dialogue[0]["content"] == "открой инстаграм Хэмилтона"
            assert any(d["content"] == "Нужен @handle" for d in dialogue)
            assert t2["text"] == "поищи в интернете"
    finally:
        set_telegram_http_post(None)


def test_manual_inbound_with_chat_id_gets_dialogue(tmp_path: Path):
    vault = FileVault(tmp_path / "vault")
    app = create_app(
        dry_run=True,
        settings=MainSettings(
            worker_runtime="subprocess",
            main_token="tok",
            vault="file",
            main_url="http://127.0.0.1:8000",
            public_base="",
        ),
        start_orchestrator=False,
        vault=vault,
        connectors_path=tmp_path / "connectors.json",
        media_root=tmp_path / "media",
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(app) as client:
        assert (
            client.post(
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
            ).status_code
            == 200
        )
        r1 = client.post(
            "/v1/inbound/tg_bot",
            headers=headers,
            json={"text": "привет", "chat_id": "9"},
        )
        assert r1.status_code == 200, r1.text
        r2 = client.post(
            "/v1/inbound/tg_bot",
            headers=headers,
            json={"text": "что я сказал?", "chat_id": "9"},
        )
        assert r2.status_code == 200, r2.text
        dialogue = r2.json()["task"]["metadata"]["dialogue"]
        assert dialogue[0]["content"] == "привет"


def test_telegram_send_message_appends_assistant(tmp_path: Path):
    vault = FileVault(tmp_path / "vault")
    regs = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    regs.create(
        connector_id="tg_bot",
        type="telegram",
        auth_kind="bot_token",
        action_whitelist=["send_message"],
        secret="123456:AA-test-token",
        capabilities={"tools": True, "inbound": True},
    )
    dlg = InboundDialogueRegistry()
    dlg.append("tg_bot", "42", role="user", content="привет")

    def fake_http(url, payload):
        return {"ok": True, "result": {"message_id": 99}}

    set_telegram_http_post(fake_http)
    try:
        out = execute_connector_action(
            regs,
            connector_id="tg_bot",
            action="send_message",
            params={"chat_id": "42", "text": "Здравствуйте!"},
            inbound_dialogue=dlg,
        )
        assert out.get("delivered") is True or out.get("ok") is True or "message_id" in str(
            out
        )
        prior = dlg.prior_for_prompt("tg_bot", "42")
        assert prior[-1]["role"] == "assistant"
        assert prior[-1]["content"] == "Здравствуйте!"
    finally:
        set_telegram_http_post(None)
