"""MediaStore + /v1/media + /static."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.media_store import (  # noqa: E402
    MAX_MEDIA_BYTES,
    MediaStore,
    effective_public_base,
    filename_from_static_url,
)
from admin.main_service import MainService  # noqa: E402
from admin.settings import MainSettings  # noqa: E402


def test_filename_from_static_url():
    assert (
        filename_from_static_url(
            "https://pub.example/static/b0e4110e8e09427885219cf5c96f03b5.jpg"
        )
        == "b0e4110e8e09427885219cf5c96f03b5.jpg"
    )
    assert filename_from_static_url("a.png") == "a.png"
    assert filename_from_static_url("../x") is None
    assert filename_from_static_url("") is None


def test_effective_public_base_prefers_public(caplog):
    assert (
        effective_public_base("https://pub.example", "http://127.0.0.1:8000")
        == "https://pub.example"
    )


def test_effective_public_base_fallback(caplog):
    import logging

    with caplog.at_level(logging.WARNING):
        out = effective_public_base("", "http://127.0.0.1:8000")
    assert out == "http://127.0.0.1:8000"
    assert "public_base" in caplog.text


def test_put_and_resolve(tmp_path: Path):
    store = MediaStore(tmp_path)
    rec = store.put_bytes(b"hello-png", mime="image/png", suffix=".png")
    assert rec.path.is_file()
    assert rec.size == 9
    url = rec.public_url("https://tunnel.example")
    assert url.endswith(rec.filename)
    assert "/static/" in url

    found = store.resolve(rec.media_id)
    assert found is not None
    assert found.filename == rec.filename


def test_reject_too_large(tmp_path: Path):
    store = MediaStore(tmp_path)
    with pytest.raises(ValueError, match="too large"):
        store.put_bytes(b"x" * (MAX_MEDIA_BYTES + 1), mime="image/png", suffix=".png")


def test_media_put_path_command(tmp_path: Path):
    src = tmp_path / "in.jpg"
    src.write_bytes(b"jpeg-bytes")
    store = MediaStore(tmp_path / "static")
    settings = MainSettings(
        worker_runtime="subprocess",
        main_url="http://127.0.0.1:8000",
        public_base="https://pub.example",
        vault="file",
    )
    svc = MainService(
        dry_run=True,
        settings=settings,
        media_store=store,
        agents_root=tmp_path / "agents",
    )
    reply = svc.handle(
        {
            "request_id": "r1",
            "action": "media_put_path",
            "path": str(src),
        }
    )
    assert reply["status"] == "success"
    assert reply["url"].startswith("https://pub.example/static/")
    mid = reply["media_id"]
    got = svc.handle(
        {"request_id": "r2", "action": "media_url", "media_id": mid}
    )
    assert got["status"] == "success"
    assert got["url"] == reply["url"]


def test_http_upload_and_static(tmp_path: Path):
    from fastapi.testclient import TestClient

    from admin.api import create_app
    from admin.vault import FileVault

    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    settings = MainSettings(
        worker_runtime="subprocess",
        main_token="tok",
        main_url="http://127.0.0.1:8000",
        public_base="https://pub.example",
        vault="file",
    )
    app = create_app(
        dry_run=True,
        notes_path=notes,
        settings=settings,
        start_orchestrator=False,
        vault=FileVault(tmp_path / "vault"),
        connectors_path=tmp_path / "connectors.json",
        media_root=tmp_path / "static",
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(app) as client:
        denied = client.post(
            "/v1/media",
            files={"file": ("a.png", b"abc", "image/png")},
        )
        assert denied.status_code == 401

        up = client.post(
            "/v1/media",
            headers=headers,
            files={"file": ("a.png", b"abc", "image/png")},
        )
        assert up.status_code == 200, up.text
        body = up.json()
        assert body["url"].startswith("https://pub.example/static/")
        filename = body["filename"]

        static = client.get(f"/static/{filename}")
        assert static.status_code == 200
        assert static.content == b"abc"

        meta = client.get(f"/v1/media/{body['media_id']}", headers=headers)
        assert meta.status_code == 200
        assert meta.json()["url"] == body["url"]

        sid = client.get("/v1/chat/session", headers=headers).json()["session"][
            "session_id"
        ]
        sent = client.post(
            f"/v1/chat/sessions/{sid}/messages",
            headers=headers,
            json={"text": "read this", "media_urls": [body["url"]]},
        )
        assert sent.status_code == 200, sent.text
        task_id = sent.json()["task"]["task_id"]
        claimed = client.post("/v1/orchestrator/tasks/claim", headers=headers)
        task = claimed.json()["task"]
        assert task["task_id"] == task_id
        tmeta = task["metadata"]
        assert tmeta["media_urls"] == [body["url"]]
        assert tmeta["media_id"] == body["media_id"]
        assert tmeta["media_workspace_path"] == str(
            (tmp_path / "static" / filename).resolve()
        )
