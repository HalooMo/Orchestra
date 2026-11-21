"""Local capture SQLite + HTTP ingest (no orchestrator)."""

from __future__ import annotations

import sys
from pathlib import Path

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.capture_store import CaptureStore  # noqa: E402
from admin.api import create_app  # noqa: E402
from admin.settings import MainSettings  # noqa: E402
from admin.vault import FileVault  # noqa: E402


def test_session_frame_report(tmp_path: Path):
    store = CaptureStore(tmp_path)
    ses = store.start_session()
    assert ses["status"] == "recording"
    fr = store.add_frame(ses["id"], b"not-a-real-jpeg", suffix=".jpg")
    assert fr["session_id"] == ses["id"]
    store.add_audio(ses["id"], b"webm-bytes", suffix=".webm")
    out = store.stop_and_report(ses["id"])
    assert out["session"]["status"] == "ready"
    assert "Кадров: 1" in out["report"]["summary"]
    assert "Уникальных: 1" in out["report"]["summary"]
    assert "Аудиофрагментов: 1" in out["report"]["summary"]


def test_duplicate_frames_skip_second_file(tmp_path: Path):
    store = CaptureStore(tmp_path)
    ses = store.start_session()
    a = store.add_frame(ses["id"], b"same-jpeg-bytes", suffix=".jpg")
    b = store.add_frame(ses["id"], b"same-jpeg-bytes", suffix=".jpg")
    c = store.add_frame(ses["id"], b"other-jpeg-bytes", suffix=".jpg")
    assert a["duplicate"] is False
    assert b["duplicate"] is True
    assert c["duplicate"] is False
    media = list((tmp_path / "media").glob("*.jpg"))
    assert len(media) == 2
    out = store.stop_and_report(ses["id"])
    summary = out["report"]["summary"]
    assert "Кадров: 3" in summary
    assert "Уникальных: 2" in summary
    assert "сегменты" in summary


def test_http_capture_flow(tmp_path: Path):
    from fastapi.testclient import TestClient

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
        capture_root=tmp_path / "cap",
    )
    headers = {"Authorization": "Bearer tok"}
    with TestClient(app) as client:
        started = client.post("/v1/capture/sessions", headers=headers)
        assert started.status_code == 200
        sid = started.json()["session"]["id"]
        fr = client.post(
            f"/v1/capture/sessions/{sid}/frames",
            headers=headers,
            files={"file": ("f.jpg", b"jpeg", "image/jpeg")},
        )
        assert fr.status_code == 200
        au = client.post(
            f"/v1/capture/sessions/{sid}/audio",
            headers=headers,
            files={"file": ("a.webm", b"audio", "audio/webm")},
        )
        assert au.status_code == 200
        stopped = client.post(f"/v1/capture/sessions/{sid}/stop", headers=headers)
        assert stopped.status_code == 200
        body = stopped.json()
        assert body["session"]["status"] == "ready"
        assert "Кадров: 1" in body["report"]["summary"]
        assert "Уникальных: 1" in body["report"]["summary"]
        again = client.post(f"/v1/capture/sessions/{sid}/stop", headers=headers)
        assert again.status_code == 400
