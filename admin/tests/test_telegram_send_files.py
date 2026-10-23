"""Telegram outbound files (step 2): send_document/photo/audio/video."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.connector_runtime import (  # noqa: E402
    execute_connector_action,
    set_telegram_http_multipart,
    telegram_file_sandbox_roots,
)
from admin.media_store import MediaStore  # noqa: E402
from admin.telegram_adapter import (  # noqa: E402
    resolve_outbound_file_bytes,
    send_telegram_media,
)
from admin.telegram_whitelist_cli import cmd_ensure  # noqa: E402
from admin.vault import FileVault  # noqa: E402


@pytest.fixture
def registry(tmp_path: Path) -> ConnectorRegistry:
    vault = FileVault(tmp_path / "vault")
    return ConnectorRegistry(vault, path=tmp_path / "connectors.json")


def test_resolve_media_id(tmp_path: Path):
    store = MediaStore(tmp_path / "static")
    rec = store.put_bytes(b"hello-pdf", mime="application/pdf", original_name="a.pdf")
    data, name, mime = resolve_outbound_file_bytes(
        media_id=rec.media_id, media_store=store
    )
    assert data == b"hello-pdf"
    assert name.endswith(".pdf")
    assert "pdf" in mime


def test_resolve_path_sandbox(tmp_path: Path):
    ws = tmp_path / "workspace"
    ws.mkdir()
    f = ws / "out.bin"
    f.write_bytes(b"abc")
    static = tmp_path / "static"
    static.mkdir()
    roots = [ws, static]
    data, name, _mime = resolve_outbound_file_bytes(
        path=str(f), sandbox_roots=roots
    )
    assert data == b"abc"
    assert name == "out.bin"

    outside = tmp_path / "secret.bin"
    outside.write_bytes(b"nope")
    with pytest.raises(PermissionError, match="sandbox"):
        resolve_outbound_file_bytes(path=str(outside), sandbox_roots=roots)


def test_resolve_exactly_one_source():
    with pytest.raises(ValueError, match="exactly one"):
        resolve_outbound_file_bytes(media_id="a", path="/x")
    with pytest.raises(ValueError, match="exactly one"):
        resolve_outbound_file_bytes()


def test_send_telegram_media_multipart_mock():
    calls = []

    def fake_mp(url, fields, file_field, filename, data, content_type):
        calls.append(
            {
                "url": url,
                "fields": dict(fields),
                "file_field": file_field,
                "filename": filename,
                "data": data,
                "content_type": content_type,
            }
        )
        return {"ok": True, "result": {"message_id": 1}}

    out = send_telegram_media(
        "123:TOK",
        action="send_document",
        chat_id="777",
        data=b"doc-bytes",
        filename="r.docx",
        mime="application/octet-stream",
        caption="here",
        http_multipart=fake_mp,
    )
    assert out["delivered"] is True
    assert calls[0]["url"].endswith("/sendDocument")
    assert calls[0]["file_field"] == "document"
    assert calls[0]["fields"]["chat_id"] == "777"
    assert calls[0]["fields"]["caption"] == "here"
    assert calls[0]["data"] == b"doc-bytes"


@pytest.mark.parametrize(
    "action,method,field",
    [
        ("send_photo", "sendPhoto", "photo"),
        ("send_audio", "sendAudio", "audio"),
        ("send_video", "sendVideo", "video"),
    ],
)
def test_send_telegram_media_kinds(action, method, field):
    calls = []

    def fake_mp(url, fields, file_field, filename, data, content_type):
        calls.append((url, file_field, data))
        return {"ok": True, "result": {"message_id": 2}}

    out = send_telegram_media(
        "123:TOK",
        action=action,
        chat_id="1",
        data=b"media",
        filename="m.bin",
        http_multipart=fake_mp,
    )
    assert out["action"] == action
    assert calls[0][0].endswith(f"/{method}")
    assert calls[0][1] == field


def test_connector_send_document_via_media_id(registry: ConnectorRegistry, tmp_path: Path):
    store = MediaStore(tmp_path / "static")
    rec = store.put_bytes(b"xlsx-data", mime="application/octet-stream", original_name="t.xlsx")
    registry.create(
        connector_id="tg_bot",
        type="telegram",
        auth_kind="bot_token",
        action_whitelist=["send_message", "send_document"],
        secret="123:TOK",
        capabilities={"tools": True, "inbound": True},
    )
    calls = []

    def fake_mp(url, fields, file_field, filename, data, content_type):
        calls.append((url, fields, file_field, filename, data))
        return {"ok": True, "result": {"message_id": 9}}

    set_telegram_http_multipart(fake_mp)
    try:
        out = execute_connector_action(
            registry,
            connector_id="tg_bot",
            action="send_document",
            params={"chat_id": "42", "media_id": rec.media_id, "caption": "file"},
            media_store=store,
            sandbox_roots=telegram_file_sandbox_roots(
                workspace_root=tmp_path / "ws",
                static_root=tmp_path / "static",
            ),
        )
        assert out["delivered"] is True
        assert calls
        assert calls[0][0].endswith("/sendDocument")
        assert calls[0][4] == b"xlsx-data"
    finally:
        set_telegram_http_multipart(None)


def test_connector_send_document_whitelist_deny(registry: ConnectorRegistry, tmp_path: Path):
    store = MediaStore(tmp_path / "static")
    rec = store.put_bytes(b"x", mime="application/octet-stream", original_name="a.bin")
    registry.create(
        connector_id="tg_bot",
        type="telegram",
        auth_kind="bot_token",
        action_whitelist=["send_message"],
        secret="123:TOK",
    )
    with pytest.raises(PermissionError, match="whitelist"):
        execute_connector_action(
            registry,
            connector_id="tg_bot",
            action="send_document",
            params={"chat_id": "1", "media_id": rec.media_id},
            media_store=store,
        )


def test_whitelist_cli_merges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    vault = FileVault(tmp_path / "vault")
    regs = ConnectorRegistry(vault, path=tmp_path / "connectors.json")
    regs.create(
        connector_id="tg_main",
        type="telegram",
        auth_kind="bot_token",
        action_whitelist=["send_message"],
        secret="tok",
        capabilities={"tools": True, "inbound": True},
    )

    class FakeSettings:
        vault = "file"

    monkeypatch.setattr(
        "admin.telegram_whitelist_cli.load_main_settings", lambda: FakeSettings()
    )
    monkeypatch.setattr(
        "admin.telegram_whitelist_cli.build_vault", lambda kind="file": vault
    )
    monkeypatch.setattr(
        "admin.telegram_whitelist_cli.ConnectorRegistry",
        lambda v: regs,
    )
    cmd_ensure("tg_main")
    rec = regs.get("tg_main")
    assert rec is not None
    for act in (
        "send_message",
        "send_document",
        "send_photo",
        "send_audio",
        "send_video",
    ):
        assert act in rec.action_whitelist
