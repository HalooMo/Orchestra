"""Minimal notes.json load/save for Timer (same format as TimeSpace)."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_NOTES_PATH = ORCHESTRA_ROOT / "OpenManus" / "config" / "notes.json"


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def parse_utc(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class NotesIO:
    def __init__(self, path: Optional[Path] = None):
        self.path = Path(path) if path else DEFAULT_NOTES_PATH

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        # Canonical: {"notes": [...]}; legacy bare array also accepted.
        if isinstance(raw, list):
            notes = raw
        elif isinstance(raw, dict):
            notes = raw.get("notes", [])
        else:
            notes = []
        if not isinstance(notes, list):
            raise ValueError("notes.json must contain a 'notes' array")
        return notes

    def save(self, notes: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps({"notes": notes}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def update_note(self, note_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
        notes = self.load()
        for i, note in enumerate(notes):
            if note.get("id") == note_id:
                note = dict(note)
                note.update(fields)
                note["updated_at"] = utc_now_iso()
                notes[i] = note
                self.save(notes)
                return note
        return None
