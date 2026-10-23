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
from typing import Any, Dict, Optional, Tuple

from admin.notes_io import NotesIO, parse_utc, utc_now_iso
from admin.orchestrator_tasks import OrchestratorTaskRegistry
from admin.tool_job_registry import ToolJobRegistry

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
POLL_SECONDS = 0.1
REPLY_TIMEOUT = 30.0
MIN_INTERVAL_SECONDS = 1
# After this many consecutive dispatch failures, disable the note.
MAX_NOTE_FAILS = 3
# Minimum wait between retries for a still-enabled failed note.
RETRY_BACKOFF_SECONDS = 5.0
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
        orchestrator_tasks: Optional[OrchestratorTaskRegistry] = None,
        max_note_fails: int = MAX_NOTE_FAILS,
        retry_backoff_seconds: float = RETRY_BACKOFF_SECONDS,
    ):
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.notes = NotesIO(notes_path)
        self.poll_seconds = poll_seconds
        self.reply_timeout = reply_timeout
        self.dry_run_tools = dry_run_tools
        self.tool_jobs = tool_jobs or ToolJobRegistry()
        self.orchestrator_tasks = orchestrator_tasks
        self.max_note_fails = max(1, int(max_note_fails))
        self.retry_backoff_seconds = float(retry_backoff_seconds)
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
            ok, err = self._dispatch(note)
            fields: Dict[str, Any] = {"pending": False}
            if ok:
                fields["fail_count"] = 0
                fields["last_error"] = None
                if note.get("one_shot", True):
                    fields["enabled"] = False
                if (note.get("event") or {}).get("type") == "interval":
                    fields["last_fired_at"] = utc_now_iso()
            else:
                fail_count = int(note.get("fail_count") or 0) + 1
                fields["fail_count"] = fail_count
                fields["last_error"] = err or "dispatch failed"
                fields["last_attempt_at"] = utc_now_iso()
                # time one-shot (and any note): disable after N consecutive fails
                if fail_count >= self.max_note_fails:
                    fields["enabled"] = False
            self.notes.update_note(note_id, **fields)
            fired += 1
        return fired

    def _is_due(self, note: Dict[str, Any], now) -> bool:
        if int(note.get("fail_count") or 0) > 0:
            last_attempt = note.get("last_attempt_at")
            if last_attempt:
                try:
                    elapsed = (now - parse_utc(last_attempt)).total_seconds()
                    if elapsed < self.retry_backoff_seconds:
                        return False
                except ValueError:
                    pass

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

    def _dispatch(self, note: Dict[str, Any]) -> Tuple[bool, Optional[str]]:
        action = note.get("action") or {}
        atype = (action.get("type") or "").lower()
        request_id = str(uuid.uuid4())

        if atype == "notify":
            return True, None

        if atype == "orchestrator_task":
            prompt = (action.get("prompt") or action.get("message") or "").strip()
            if not prompt:
                return False, "orchestrator_task requires action.prompt"
            if self.orchestrator_tasks is None:
                return False, "orchestrator task registry is not configured"
            try:
                task = self.orchestrator_tasks.enqueue(
                    prompt,
                    source="timer",
                    note_id=note.get("id"),
                )
            except Exception as exc:  # noqa: BLE001
                return False, str(exc)
            note_id = note.get("id")
            if note_id:
                self.notes.update_note(str(note_id), last_task_id=task.task_id)
            return True, None

        if atype in AGENT_ACTIONS:
            agent_id = action.get("agent_id")
            if not agent_id:
                return False, f"{atype} requires action.agent_id"
            msg = {
                "request_id": request_id,
                "source": "timer",
                "action": atype,
                "agent_id": agent_id,
                "prompt": action.get("prompt") or action.get("message"),
            }
            self.cmd_queue.put(msg)
            reply = self._wait_reply(request_id)
            if reply is None:
                return False, f"Timeout waiting for Main reply ({self.reply_timeout}s)"
            if reply.get("status") == "success":
                return True, None
            return False, str(reply.get("error") or f"Main {atype} failed")

        if atype == "run_tool":
            return self._run_tool_subprocess(
                request_id, action, note_id=note.get("id")
            )

        return False, f"Unknown action type '{atype or ''}'"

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
    ) -> Tuple[bool, Optional[str]]:
        tool_name = action.get("tool_name")
        tool_args = action.get("tool_args") or {}
        if not tool_name:
            return False, "run_tool requires action.tool_name"

        self.tool_jobs.start(
            request_id,
            tool_name=str(tool_name),
            note_id=str(note_id) if note_id else None,
        )

        if self.dry_run_tools:
            ok = tool_name == "python_execute"
            err = None if ok else f"Tool '{tool_name}' not allowed in dry_run"
            self.tool_jobs.finish(
                request_id,
                status="success" if ok else "failed",
                error=err,
            )
            return ok, err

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
                err = "TimeoutExpired"
                self.tool_jobs.finish(request_id, status="failed", error=err)
                return False, err
            if not result_file.is_file():
                err = "Missing result file"
                self.tool_jobs.finish(request_id, status="failed", error=err)
                return False, err
            payload = json.loads(result_file.read_text(encoding="utf-8"))
            ok = payload.get("status") == "success"
            err = None if ok else (payload.get("error") or "Tool failed")
            self.tool_jobs.finish(
                request_id,
                status="success" if ok else "failed",
                error=err,
            )
            return ok, err
