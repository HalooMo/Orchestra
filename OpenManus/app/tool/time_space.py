"""TimeSpace tool: CRUD for scheduled notes in config/notes.json.

Execution is done by NotesTimer inside Orchestra Main (admin.api lifespan),
not by this tool. TimeSpace only create/update/delete/list/get notes.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import Field

from app.config import PROJECT_ROOT
from app.tool.base import BaseTool, ToolResult


DEFAULT_NOTES_PATH = PROJECT_ROOT / "config" / "notes.json"
_ID_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9_-]{0,63}$")
_EVENT_TYPES = frozenset({"time", "interval"})
_ACTION_TYPES = frozenset(
    {"start", "stop", "delete", "run_tool", "notify", "orchestrator_task"}
)
_MIN_INTERVAL_SECONDS = 1

_TIME_SPACE_DESCRIPTION = (
    "CRUD for TimeSpace notes in config/notes.json (event → action). "
    "Events: time (UTC at) or interval (every_seconds >= 1). "
    "action_spec types: start|stop|delete (need agent_id), run_tool, notify, "
    "orchestrator_task (prompt → Main orchestrator inbox). "
    "Does not execute notes — Main's NotesTimer fires due events."
)



def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _parse_utc(value: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class NotesStore:
    """Load/save a single notes.json file: {"notes": [...]}."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        notes = raw.get("notes", raw if isinstance(raw, list) else [])
        if not isinstance(notes, list):
            raise ValueError("notes.json must contain a 'notes' array")
        return notes

    def save(self, notes: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"notes": notes}
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def get(self, note_id: str) -> Optional[Dict[str, Any]]:
        for note in self.load():
            if note.get("id") == note_id:
                return note
        return None

    def upsert(self, note: Dict[str, Any], *, replace: bool) -> None:
        notes = self.load()
        idx = next((i for i, n in enumerate(notes) if n.get("id") == note["id"]), None)
        if replace:
            if idx is None:
                raise KeyError(note["id"])
            notes[idx] = note
        else:
            if idx is not None:
                raise ValueError(f"Note id '{note['id']}' already exists")
            notes.append(note)
        self.save(notes)

    def delete(self, note_id: str) -> bool:
        notes = self.load()
        new_notes = [n for n in notes if n.get("id") != note_id]
        if len(new_notes) == len(notes):
            return False
        self.save(new_notes)
        return True


class TimeSpace(BaseTool):
    """CRUD tool for TimeSpace notes (no event execution)."""

    name: str = "time_space"
    description: str = _TIME_SPACE_DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "update", "delete", "list", "get"],
                "description": "CRUD operation on notes.json",
            },
            "id": {
                "type": "string",
                "description": "Note id (required for update/delete/get; optional for create)",
            },
            "enabled": {
                "type": "boolean",
                "description": "Whether the note is active (default true on create)",
            },
            "one_shot": {
                "type": "boolean",
                "description": "If true, future runner should disable after fire (default true)",
            },
            "event": {
                "type": "object",
                "description": "Event: type=time|interval; time needs at (UTC); interval needs every_seconds",
            },
            "action_spec": {
                "type": "object",
                "description": (
                    "Note action (action_spec). Types: start|stop|delete (agent_id required; "
                    "start may include prompt/message), run_tool (tool_name + tool_args), "
                    "notify, orchestrator_task (requires prompt or message)."
                ),
            },
        },
        "required": ["action"],
    }

    notes_path: Optional[str] = Field(
        default=None,
        exclude=True,
        description="Override path to notes.json (tests); default config/notes.json",
    )

    def _store(self) -> NotesStore:
        path = Path(self.notes_path) if self.notes_path else DEFAULT_NOTES_PATH
        return NotesStore(path)

    async def execute(
        self,
        action: str,
        id: Optional[str] = None,
        enabled: Optional[bool] = None,
        one_shot: Optional[bool] = None,
        event: Optional[dict] = None,
        action_spec: Optional[dict] = None,
        **kwargs: Any,
    ) -> ToolResult:
        # Allow LLM to pass action payload as "action_body" / nested "note_action"
        if action_spec is None:
            action_spec = kwargs.get("note_action") or kwargs.get("action_body")

        op = (action or "").strip().lower()
        try:
            if op == "create":
                return self._create(id, enabled, one_shot, event, action_spec)
            if op == "update":
                return self._update(id, enabled, one_shot, event, action_spec)
            if op == "delete":
                return self._delete(id)
            if op == "list":
                return self._list()
            if op == "get":
                return self._get(id)
            return self.fail_response(
                f"Unknown action '{action}'. Use create, update, delete, list, or get."
            )
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"TimeSpace error: {exc}")

    def _validate_event(self, event: Optional[dict]) -> Optional[str]:
        if not isinstance(event, dict):
            return "event must be an object"
        etype = event.get("type")
        if etype not in _EVENT_TYPES:
            return f"event.type must be one of: {sorted(_EVENT_TYPES)}"
        if etype == "time":
            at = event.get("at")
            if not at or not isinstance(at, str):
                return "event.type=time requires event.at (ISO-8601 UTC string)"
            try:
                _parse_utc(at)
            except ValueError:
                return f"Invalid UTC timestamp in event.at: {at}"
        if etype == "interval":
            every = event.get("every_seconds")
            if not isinstance(every, int) or every < _MIN_INTERVAL_SECONDS:
                return (
                    "event.type=interval requires integer event.every_seconds "
                    f">= {_MIN_INTERVAL_SECONDS}"
                )
        return None

    def _validate_action_spec(self, action_spec: Optional[dict]) -> Optional[str]:
        if not isinstance(action_spec, dict):
            return "action_spec must be an object (the note's action)"
        atype = action_spec.get("type")
        if atype not in _ACTION_TYPES:
            return f"action_spec.type must be one of: {sorted(_ACTION_TYPES)}"
        if atype in {"start", "stop", "delete"}:
            agent_id = action_spec.get("agent_id")
            if not agent_id or not isinstance(agent_id, str):
                return f"action_spec.type={atype} requires action_spec.agent_id"
        if atype == "run_tool":
            tool_name = action_spec.get("tool_name")
            if not tool_name or not isinstance(tool_name, str):
                return "action_spec.type=run_tool requires action_spec.tool_name"
        if atype == "orchestrator_task":
            prompt = action_spec.get("prompt") or action_spec.get("message")
            if not prompt or not isinstance(prompt, str) or not prompt.strip():
                return (
                    "action_spec.type=orchestrator_task requires "
                    "action_spec.prompt (or message)"
                )
        return None

    def _normalize_event(self, event: dict) -> dict:
        etype = event["type"]
        if etype == "time":
            dt = _parse_utc(event["at"])
            at = dt.replace(microsecond=0).isoformat().replace("+00:00", "Z")
            return {"type": "time", "at": at}
        return {
            "type": "interval",
            "every_seconds": max(_MIN_INTERVAL_SECONDS, int(event["every_seconds"])),
        }

    def _normalize_action(self, action_spec: dict) -> dict:
        out: Dict[str, Any] = {"type": action_spec["type"]}
        for key in ("agent_id", "message", "prompt", "tool_name", "tool_args"):
            if key in action_spec and action_spec[key] is not None:
                out[key] = action_spec[key]
        return out

    def _create(
        self,
        note_id: Optional[str],
        enabled: Optional[bool],
        one_shot: Optional[bool],
        event: Optional[dict],
        action_spec: Optional[dict],
    ) -> ToolResult:
        err = self._validate_event(event)
        if err:
            return self.fail_response(err)
        err = self._validate_action_spec(action_spec)
        if err:
            return self.fail_response(err)
        assert event is not None and action_spec is not None

        if note_id is None:
            note_id = f"note_{uuid.uuid4().hex[:8]}"
        if not _ID_RE.match(note_id):
            return self.fail_response(
                "Invalid id. Use letters/digits/_/- starting with a letter, max 64 chars."
            )

        now = _utc_now_iso()
        note = {
            "id": note_id,
            "enabled": True if enabled is None else bool(enabled),
            "one_shot": True if one_shot is None else bool(one_shot),
            "pending": False,
            "created_at": now,
            "updated_at": now,
            "event": self._normalize_event(event),
            "action": self._normalize_action(action_spec),
        }
        try:
            self._store().upsert(note, replace=False)
        except ValueError as exc:
            return self.fail_response(str(exc))
        return self.success_response({"action": "create", "note": note})

    def _update(
        self,
        note_id: Optional[str],
        enabled: Optional[bool],
        one_shot: Optional[bool],
        event: Optional[dict],
        action_spec: Optional[dict],
    ) -> ToolResult:
        if not note_id:
            return self.fail_response("update requires 'id'.")
        store = self._store()
        existing = store.get(note_id)
        if existing is None:
            return self.fail_response(f"Note '{note_id}' not found.")

        if event is not None:
            err = self._validate_event(event)
            if err:
                return self.fail_response(err)
        if action_spec is not None:
            err = self._validate_action_spec(action_spec)
            if err:
                return self.fail_response(err)
        if (
            enabled is None
            and one_shot is None
            and event is None
            and action_spec is None
        ):
            return self.fail_response(
                "update requires at least one of: enabled, one_shot, event, action_spec."
            )

        note = dict(existing)
        if enabled is not None:
            note["enabled"] = bool(enabled)
        if one_shot is not None:
            note["one_shot"] = bool(one_shot)
        if event is not None:
            note["event"] = self._normalize_event(event)
        if action_spec is not None:
            note["action"] = self._normalize_action(action_spec)
        note["updated_at"] = _utc_now_iso()

        store.upsert(note, replace=True)
        return self.success_response({"action": "update", "note": note})

    def _delete(self, note_id: Optional[str]) -> ToolResult:
        if not note_id:
            return self.fail_response("delete requires 'id'.")
        if not self._store().delete(note_id):
            return self.fail_response(f"Note '{note_id}' not found.")
        return self.success_response({"action": "delete", "id": note_id})

    def _list(self) -> ToolResult:
        items = []
        for note in self._store().load():
            items.append(
                {
                    "id": note.get("id"),
                    "enabled": note.get("enabled"),
                    "one_shot": note.get("one_shot"),
                    "event_type": (note.get("event") or {}).get("type"),
                    "action_type": (note.get("action") or {}).get("type"),
                }
            )
        return self.success_response(
            {"action": "list", "count": len(items), "notes": items}
        )

    def _get(self, note_id: Optional[str]) -> ToolResult:
        if not note_id:
            return self.fail_response("get requires 'id'.")
        note = self._store().get(note_id)
        if note is None:
            return self.fail_response(f"Note '{note_id}' not found.")
        return self.success_response({"action": "get", "note": note})
