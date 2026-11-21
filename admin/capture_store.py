"""Local screen/mic capture index: SQLite text reports (Electron only in v1)."""

from __future__ import annotations

import hashlib
import queue
import sqlite3
import threading
import time
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from admin.main_service import ORCHESTRA_ROOT

DEFAULT_CAPTURE_ROOT = ORCHESTRA_ROOT / "data" / "capture"
MAX_INGEST_BYTES = 8 * 1024 * 1024
OCR_WAIT_S = 20.0


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class CaptureStore:
    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else DEFAULT_CAPTURE_ROOT
        self.root.mkdir(parents=True, exist_ok=True)
        self.media = self.root / "media"
        self.media.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "capture.sqlite"
        self._ocr_engine: Any = None
        self._ocr_engine_failed = False
        self._pending: Dict[str, int] = defaultdict(int)
        self._cv = threading.Condition()
        self._ocr_q: queue.Queue = queue.Queue()
        self._init_db()
        self._worker = threading.Thread(
            target=self._ocr_loop, name="capture-ocr", daemon=True
        )
        self._worker.start()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30)
        con.row_factory = sqlite3.Row
        return con

    def _init_db(self) -> None:
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    id TEXT PRIMARY KEY,
                    started_at TEXT NOT NULL,
                    ended_at TEXT,
                    status TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frames (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    path TEXT NOT NULL,
                    ocr_text TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    duplicate INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS audio_chunks (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    ts TEXT NOT NULL,
                    path TEXT NOT NULL,
                    transcript TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    summary TEXT NOT NULL
                );
                """
            )
            cols = {
                r[1]
                for r in con.execute("PRAGMA table_info(frames)").fetchall()
            }
            if "content_hash" not in cols:
                con.execute(
                    "ALTER TABLE frames ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''"
                )
            if "duplicate" not in cols:
                con.execute(
                    "ALTER TABLE frames ADD COLUMN duplicate INTEGER NOT NULL DEFAULT 0"
                )

    def _try_ocr(self, path: Path) -> str:
        if self._ocr_engine_failed:
            return ""
        try:
            if self._ocr_engine is None:
                from rapidocr_onnxruntime import RapidOCR  # type: ignore

                self._ocr_engine = RapidOCR()
        except ImportError:
            self._ocr_engine_failed = True
            return ""
        except Exception:
            self._ocr_engine_failed = True
            return ""
        try:
            result, _ = self._ocr_engine(str(path))
            if not result:
                return ""
            lines = [str(item[1]).strip() for item in result if len(item) > 1]
            return "\n".join(t for t in lines if t)
        except Exception:
            return ""

    def _ocr_loop(self) -> None:
        while True:
            fid, path, session_id = self._ocr_q.get()
            try:
                text = self._try_ocr(path)
                with self._connect() as con:
                    con.execute(
                        "UPDATE frames SET ocr_text = ? WHERE id = ?",
                        (text, fid),
                    )
            finally:
                with self._cv:
                    self._pending[session_id] = max(
                        0, self._pending[session_id] - 1
                    )
                    self._cv.notify_all()

    def _enqueue_ocr(self, fid: str, path: Path, session_id: str) -> None:
        with self._cv:
            self._pending[session_id] += 1
        self._ocr_q.put((fid, path, session_id))

    def _wait_ocr(self, session_id: str, timeout: float = OCR_WAIT_S) -> None:
        deadline = time.monotonic() + timeout
        with self._cv:
            while self._pending[session_id] > 0:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self._cv.wait(remaining)
        with self._connect() as con:
            rows = con.execute(
                "SELECT id, path FROM frames WHERE session_id = ? AND duplicate = 0 "
                "AND ocr_text = ''",
                (session_id,),
            ).fetchall()
        for row in rows:
            text = self._try_ocr(Path(row["path"]))
            with self._connect() as con:
                con.execute(
                    "UPDATE frames SET ocr_text = ? WHERE id = ?",
                    (text, row["id"]),
                )

    def start_session(self) -> Dict[str, Any]:
        sid = str(uuid.uuid4())
        now = _utc_now()
        with self._connect() as con:
            con.execute(
                "INSERT INTO sessions (id, started_at, ended_at, status) VALUES (?,?,?,?)",
                (sid, now, None, "recording"),
            )
        return {"id": sid, "started_at": now, "ended_at": None, "status": "recording"}

    def _session(self, session_id: str) -> Optional[sqlite3.Row]:
        with self._connect() as con:
            return con.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()

    def add_frame(self, session_id: str, data: bytes, *, suffix: str = ".jpg") -> Dict[str, Any]:
        row = self._session(session_id)
        if row is None:
            raise KeyError("unknown capture session")
        if row["status"] != "recording":
            raise ValueError("session is not recording")
        if len(data) > MAX_INGEST_BYTES:
            raise ValueError("frame too large")
        digest = _content_hash(data)
        fid = str(uuid.uuid4())
        ts = _utc_now()
        with self._connect() as con:
            prev = con.execute(
                "SELECT id, path, ocr_text FROM frames "
                "WHERE session_id = ? AND content_hash = ? AND duplicate = 0 "
                "ORDER BY ts LIMIT 1",
                (session_id, digest),
            ).fetchone()
        duplicate = prev is not None
        if duplicate:
            path = Path(prev["path"])
            ocr = prev["ocr_text"] or ""
        else:
            path = self.media / f"{fid}{suffix}"
            path.write_bytes(data)
            ocr = ""
        with self._connect() as con:
            con.execute(
                "INSERT INTO frames (id, session_id, ts, path, ocr_text, content_hash, duplicate) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    fid,
                    session_id,
                    ts,
                    str(path),
                    ocr,
                    digest,
                    1 if duplicate else 0,
                ),
            )
        if not duplicate:
            self._enqueue_ocr(fid, path, session_id)
        return {
            "id": fid,
            "session_id": session_id,
            "ts": ts,
            "ocr_text": ocr,
            "duplicate": duplicate,
            "content_hash": digest,
        }

    def add_audio(self, session_id: str, data: bytes, *, suffix: str = ".webm") -> Dict[str, Any]:
        row = self._session(session_id)
        if row is None:
            raise KeyError("unknown capture session")
        if row["status"] != "recording":
            raise ValueError("session is not recording")
        if len(data) > MAX_INGEST_BYTES:
            raise ValueError("audio too large")
        aid = str(uuid.uuid4())
        path = self.media / f"{aid}{suffix}"
        path.write_bytes(data)
        ts = _utc_now()
        with self._connect() as con:
            con.execute(
                "INSERT INTO audio_chunks (id, session_id, ts, path, transcript) "
                "VALUES (?,?,?,?,?)",
                (aid, session_id, ts, str(path), ""),
            )
        return {"id": aid, "session_id": session_id, "ts": ts, "transcript": ""}

    def stop_and_report(self, session_id: str) -> Dict[str, Any]:
        row = self._session(session_id)
        if row is None:
            raise KeyError("unknown capture session")
        if row["status"] != "recording":
            raise ValueError("session is not recording")
        self._wait_ocr(session_id)
        ended = _utc_now()
        with self._connect() as con:
            frames = con.execute(
                "SELECT ts, ocr_text, content_hash, duplicate FROM frames "
                "WHERE session_id = ? ORDER BY ts",
                (session_id,),
            ).fetchall()
            audios = con.execute(
                "SELECT transcript FROM audio_chunks WHERE session_id = ? ORDER BY ts",
                (session_id,),
            ).fetchall()
            n_frames = len(frames)
            n_unique = sum(1 for f in frames if not f["duplicate"])
            n_audio = len(audios)
            segments = _collapse_segments(frames)
            tr_bits = [
                r["transcript"].strip() for r in audios if (r["transcript"] or "").strip()
            ]
            parts: List[str] = [
                f"Сессия {session_id}.",
                f"Кадров: {n_frames}. Уникальных: {n_unique}. Аудиофрагментов: {n_audio}.",
            ]
            ocr_any = False
            if segments:
                lines = ["Текст с экрана (сегменты):"]
                for start, end, text in segments:
                    if start == end:
                        stamp = start
                    else:
                        stamp = f"{start} — {end}"
                    if text:
                        ocr_any = True
                        lines.append(f"[{stamp}]\n{text}")
                    else:
                        lines.append(f"[{stamp}] (нет OCR)")
                parts.append("\n".join(lines))
            if tr_bits:
                parts.append("Речь с микрофона:\n" + "\n".join(tr_bits))
            if not ocr_any and not tr_bits:
                parts.append("Текст OCR и транскрипт пусты.")
            summary = "\n".join(parts)
            rid = str(uuid.uuid4())
            created = ended
            con.execute(
                "UPDATE sessions SET ended_at = ?, status = ? WHERE id = ?",
                (ended, "ready", session_id),
            )
            con.execute(
                "INSERT INTO reports (id, session_id, created_at, summary) VALUES (?,?,?,?)",
                (rid, session_id, created, summary),
            )
        return {
            "session": {
                "id": session_id,
                "started_at": row["started_at"],
                "ended_at": ended,
                "status": "ready",
            },
            "report": {
                "id": rid,
                "session_id": session_id,
                "created_at": created,
                "summary": summary,
            },
        }


def _collapse_segments(
    frames: List[sqlite3.Row],
) -> List[Tuple[str, str, str]]:
    """Consecutive frames with the same content_hash → one segment."""
    out: List[Tuple[str, str, str]] = []
    cur_hash = None
    start = end = text = ""
    for f in frames:
        h = f["content_hash"] or f["ts"]
        if cur_hash is None:
            cur_hash = h
            start = end = f["ts"]
            text = (f["ocr_text"] or "").strip()
            continue
        if h == cur_hash:
            end = f["ts"]
            if not text:
                text = (f["ocr_text"] or "").strip()
            continue
        out.append((start, end, text))
        cur_hash = h
        start = end = f["ts"]
        text = (f["ocr_text"] or "").strip()
    if cur_hash is not None:
        out.append((start, end, text))
    return out
