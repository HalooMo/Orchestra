"""Telegram inbound files (step 1): parse + download → MediaStore/workspace."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.media_store import MediaStore  # noqa: E402
from admin.telegram_adapter import (  # noqa: E402
    enrich_metadata_with_telegram_file,
    ingest_telegram_file,
    parse_telegram_update,
)


def test_parse_document_with_caption():
    text, chat_id, meta = parse_telegram_update(
        {
            "update_id": 1,
            "message": {
                "message_id": 2,
                "caption": "проверь отчёт",
                "chat": {"id": 42, "type": "private"},
                "document": {
                    "file_id": "FILEDOC",
                    "file_name": "report.docx",
                    "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    "file_size": 100,
                },
            },
        }
    )
    assert text == "проверь отчёт"
    assert chat_id == "42"
    assert meta["telegram_file_id"] == "FILEDOC"
    assert meta["telegram_file_kind"] == "document"
    assert meta["telegram_file_name"] == "report.docx"


def test_parse_document_without_caption_synthetic():
    text, _chat, meta = parse_telegram_update(
        {
            "update_id": 2,
            "message": {
                "message_id": 3,
                "chat": {"id": 1, "type": "private"},
                "document": {
                    "file_id": "F2",
                    "file_name": "a.pdf",
                    "mime_type": "application/pdf",
                },
            },
        }
    )
    assert text == "[Telegram document] a.pdf"
    assert meta["telegram_file_kind"] == "document"


def test_parse_photo_audio_video_voice():
    text, _, meta = parse_telegram_update(
        {
            "update_id": 3,
            "message": {
                "message_id": 4,
                "chat": {"id": 9, "type": "private"},
                "photo": [
                    {"file_id": "small", "file_size": 10},
                    {"file_id": "big", "file_size": 999},
                ],
            },
        }
    )
    assert text == "[Telegram photo]"
    assert meta["telegram_file_id"] == "big"
    assert meta["telegram_file_kind"] == "photo"

    for kind, key, mime in (
        ("audio", "audio", "audio/mpeg"),
        ("video", "video", "video/mp4"),
        ("voice", "voice", "audio/ogg"),
    ):
        t, _, m = parse_telegram_update(
            {
                "update_id": 4,
                "message": {
                    "message_id": 5,
                    "chat": {"id": 1, "type": "private"},
                    key: {"file_id": f"id-{kind}", "mime_type": mime},
                },
            }
        )
        assert t == f"[Telegram {kind}]"
        assert m["telegram_file_kind"] == kind


def test_parse_media_group_ignored():
    with pytest.raises(ValueError, match="media_group"):
        parse_telegram_update(
            {
                "update_id": 5,
                "message": {
                    "message_id": 6,
                    "media_group_id": "mg1",
                    "chat": {"id": 1},
                    "photo": [{"file_id": "x", "file_size": 1}],
                },
            }
        )


def test_parse_sticker_still_ignored():
    with pytest.raises(ValueError, match="no text/caption/file"):
        parse_telegram_update(
            {"update_id": 6, "message": {"chat": {"id": 1}, "sticker": {}}}
        )


def test_ingest_telegram_file_store_and_workspace(tmp_path: Path):
    store = MediaStore(tmp_path / "static")
    ws = tmp_path / "workspace" / "telegram"
    payload = b"%PDF-1.4 fake pdf content for test"

    def fake_post(url: str, body: dict) -> dict:
        assert url.endswith("/getFile")
        assert body["file_id"] == "FID"
        return {
            "ok": True,
            "result": {"file_id": "FID", "file_path": "docs/a.pdf", "file_size": len(payload)},
        }

    def fake_get(url: str) -> bytes:
        assert "file/bot" in url
        assert url.endswith("docs/a.pdf")
        return payload

    out = ingest_telegram_file(
        bot_token="123:ABC",
        file_id="FID",
        mime_type="application/pdf",
        file_name="a.pdf",
        media_store=store,
        public_base="http://127.0.0.1:8000",
        workspace_dir=ws,
        http_post=fake_post,
        http_get=fake_get,
    )
    assert out["media_urls"][0].startswith("http://127.0.0.1:8000/static/")
    assert Path(out["media_workspace_path"]).is_file()
    assert Path(out["media_workspace_path"]).read_bytes() == payload
    rec = store.resolve(out["media_id"])
    assert rec is not None
    assert rec.path.read_bytes() == payload


def test_enrich_on_failure_sets_error(tmp_path: Path):
    store = MediaStore(tmp_path / "static")

    def boom_post(url: str, body: dict) -> dict:
        raise RuntimeError("getFile down")

    meta, err = enrich_metadata_with_telegram_file(
        {"telegram_file_id": "X", "telegram_mime": "application/pdf"},
        bot_token="t",
        media_store=store,
        public_base="http://127.0.0.1:8000",
        workspace_dir=tmp_path / "ws",
        http_post=boom_post,
    )
    assert err is not None
    assert "getFile down" in err
    assert "getFile down" in meta["telegram_file_error"]
    assert "media_urls" not in meta


@pytest.mark.asyncio
async def test_webhook_document_downloads(tmp_path: Path):
    from fastapi.testclient import TestClient

    from admin.api import create_app
    from admin.connector_runtime import (
        set_telegram_http_get,
        set_telegram_http_post,
    )
    from admin.settings import MainSettings
    from admin.vault import FileVault

    blob = b"hello-docx-bytes"

    def fake_post(url: str, payload: dict) -> dict:
        if url.endswith("/setWebhook"):
            return {"ok": True, "result": True}
        if url.endswith("/getFile"):
            return {
                "ok": True,
                "result": {
                    "file_path": "documents/f.docx",
                    "file_size": len(blob),
                },
            }
        raise AssertionError(url)

    def fake_get(url: str) -> bytes:
        assert url.endswith("documents/f.docx")
        return blob

    set_telegram_http_post(fake_post)
    set_telegram_http_get(fake_get)
    try:
        notes = tmp_path / "notes.json"
        notes.write_text('{"notes": []}\n', encoding="utf-8")
        vault = FileVault(tmp_path / "vault")
        media_root = tmp_path / "static"
        # Keep workspace copy under tmp (api uses OPENMANUS_ROOT/workspace/telegram).
        import admin.api as api_mod

        api_mod.OPENMANUS_ROOT = tmp_path / "OpenManus"
        (api_mod.OPENMANUS_ROOT / "workspace" / "telegram").mkdir(parents=True)

        app = create_app(
            dry_run=True,
            notes_path=notes,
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
            media_root=media_root,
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
            secret = json.loads(
                vault.get("Orchestra/connectors/tg_bot") or "{}"
            )["webhook_secret"]

            inbound = client.post(
                "/v1/connectors/tg_bot/telegram/webhook",
                headers={"X-Telegram-Bot-Api-Secret-Token": secret},
                json={
                    "update_id": 9,
                    "message": {
                        "message_id": 1,
                        "chat": {"id": 777, "type": "private"},
                        "document": {
                            "file_id": "DOC1",
                            "file_name": "note.docx",
                            "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                            "file_size": len(blob),
                        },
                    },
                },
            )
            assert inbound.status_code == 200, inbound.text
            task = inbound.json()["task"]
            assert task["text"] == "[Telegram document] note.docx"
            assert task["metadata"]["chat_id"] == "777"
            assert task["metadata"]["media_urls"]
            assert task["metadata"]["media_urls"][0].endswith(
                task["metadata"]["media_urls"][0].split("/")[-1]
            )
            assert "media_id" in task["metadata"]
            assert "media_workspace_path" in task["metadata"]
            # Stored under test media_root
            mid = task["metadata"]["media_id"]
            matches = list(media_root.glob(f"{mid}.*"))
            assert len(matches) == 1
            assert matches[0].read_bytes() == blob
    finally:
        set_telegram_http_post(None)
        set_telegram_http_get(None)
