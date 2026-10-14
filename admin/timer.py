"""TimeSpace notes timer: due events → Main Queue or tool_runner subprocess."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from admin.notes_io import NotesIO, parse_utc, utc_now_iso
from admin.tool_job_registry import ToolJobRegistry

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
POLL_SECONDS = 0.1
REPLY_TIMEOUT = 30.0
MIN_INTERVAL_SECONDS = 1
AGENT_ACTIONS = frozenset({"start", "stop", "delete"})


class NotesTimer:
    """Background loop over notes.json."""

    def __init__(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        notes_path: Optional[Path] = None,
        poll_seconds: float = POLL_SECONDS,
        reply_timeout: float = REPLY_TIMEOUT,
        dry_run_tools: bool = False,
        tool_jobs: Optional[ToolJobRegistry] = None,
    ):
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.notes = NotesIO(notes_path)
        self.poll_seconds = poll_seconds
        self.reply_timeout = reply_timeout
        self.dry_run_tools = dry_run_tools
        self.tool_jobs = tool_jobs or ToolJobRegistry()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="notes-timer", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def tick_once(self) -> int:
        """Process due notes once (for tests). Returns number fired."""
        return self._process_due()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._process_due()
            except Exception:
                pass
            self._stop.wait(self.poll_seconds)

    def _process_due(self) -> int:
        notes = self.notes.load()
        now = parse_utc(utc_now_iso())
        fired = 0
        for note in notes:
            if not note.get("enabled", True):
                continue
            if note.get("pending"):
                continue
            if not self._is_due(note, now):
                continue
            note_id = note.get("id")
            if not note_id:
                continue
            self.notes.update_note(note_id, pending=True)
            ok = self._dispatch(note)
            fields: Dict[str, Any] = {"pending": False}
            if ok:
                if note.get("one_shot", True):
                    fields["enabled"] = False
                if (note.get("event") or {}).get("type") == "interval":
                    fields["last_fired_at"] = utc_now_iso()
            self.notes.update_note(note_id, **fields)
            fired += 1
        return fired

    def _is_due(self, note: Dict[str, Any], now) -> bool:
        event = note.get("event") or {}
        etype = event.get("type")
        if etype == "time":
            at = event.get("at")
            if not at:
                return False
            try:
                return parse_utc(at) <= now
            except ValueError:
                return False
        if etype == "interval":
            every = event.get("every_seconds")
            if not isinstance(every, int) or every < MIN_INTERVAL_SECONDS:
                return False
            last = note.get("last_fired_at")
            if not last:
                return True
            try:
                elapsed = (now - parse_utc(last)).total_seconds()
                return elapsed >= every
            except ValueError:
                return True
        return False

    def _dispatch(self, note: Dict[str, Any]) -> bool:
        action = note.get("action") or {}
        atype = (action.get("type") or "").lower()
        request_id = str(uuid.uuid4())

        if atype == "notify":
            return True

        if atype in AGENT_ACTIONS:
            msg = {
                "request_id": request_id,
                "source": "timer",
                "action": atype,
                "agent_id": action.get("agent_id"),
                "prompt": action.get("prompt") or action.get("message"),
            }
            self.cmd_queue.put(msg)
            reply = self._wait_reply(request_id)
            return bool(reply and reply.get("status") == "success")

        if atype == "run_tool":
            return self._run_tool_subprocess(
                request_id, action, note_id=note.get("id")
            )

        return False

    def _wait_reply(self, request_id: str) -> Optional[Dict[str, Any]]:
        deadline = time.monotonic() + self.reply_timeout
        while time.monotonic() < deadline:
            try:
                reply = self.reply_queue.get(timeout=0.2)
            except Exception:
                continue
            if not isinstance(reply, dict):
                continue
            if reply.get("request_id") == request_id:
                return reply
            try:
                self.reply_queue.put(reply)
            except Exception:
                pass
            time.sleep(0.05)
        return None

    def _run_tool_subprocess(
        self,
        request_id: str,
        action: Dict[str, Any],
        *,
        note_id: Any = None,
    ) -> bool:
        tool_name = action.get("tool_name")
        tool_args = action.get("tool_args") or {}
        if not tool_name:
            return False

        self.tool_jobs.start(
            request_id,
            tool_name=str(tool_name),
            note_id=str(note_id) if note_id else None,
        )

        if self.dry_run_tools:
            ok = tool_name == "python_execute"
            self.tool_jobs.finish(
                request_id,
                status="success" if ok else "failed",
                error=None if ok else f"Tool '{tool_name}' not allowed in dry_run",
            )
            return ok

        with tempfile.TemporaryDirectory(prefix="orchestra_tool_") as tmp:
            result_file = Path(tmp) / "result.json"
            cmd = [
                sys.executable,
                "-m",
                "admin.tool_runner",
                "--request-id",
                request_id,
                "--tool-name",
                str(tool_name),
                "--args-json",
                json.dumps(tool_args, ensure_ascii=False),
                "--result-file",
                str(result_file),
            ]
            try:
                subprocess.run(
                    cmd,
                    cwd=str(ORCHESTRA_ROOT),
                    timeout=self.reply_timeout,
                    check=False,
                )
            except subprocess.TimeoutExpired:
                self.tool_jobs.finish(
                    request_id, status="failed", error="TimeoutExpired"
                )
                return False
            if not result_file.is_file():
                self.tool_jobs.finish(
                    request_id, status="failed", error="Missing result file"
                )
                return False
            payload = json.loads(result_file.read_text(encoding="utf-8"))
            ok = payload.get("status") == "success"
            self.tool_jobs.finish(
                request_id,
                status="success" if ok else "failed",
                error=None if ok else (payload.get("error") or "Tool failed"),
            )
            return ok
