"""In-memory inbox/outbox for the long-lived orchestrator."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from admin.notes_io import utc_now_iso


def parse_inbound_connector_id(source: Optional[str]) -> Optional[str]:
    """Extract connector_id from source like 'inbound:telegram_main'."""
    if not source or not isinstance(source, str):
        return None
    prefix = "inbound:"
    if not source.startswith(prefix):
        return None
    cid = source[len(prefix) :].strip()
    return cid or None


def claim_priority(source: Optional[str]) -> int:
    """Lower number = claimed sooner. Connectors first, then UI, then timer/api."""
    if not source or not isinstance(source, str):
        return 2
    if source.startswith("inbound:"):
        return 0
    if source.startswith("ui:"):
        return 1
    return 2


@dataclass
class OrchestratorTask:
    task_id: str
    text: str
    status: str = "queued"  # queued | running | success | failed
    source: Optional[str] = None
    note_id: Optional[str] = None
    metadata: Optional[Dict[str, Any]] = None
    result: Optional[str] = None
    error: Optional[str] = None
    outbound: Optional[Dict[str, Any]] = None
    outbound_error: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    started_at: Optional[str] = None
    finished_at: Optional[str] = None

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "text": self.text,
            "status": self.status,
            "source": self.source,
            "note_id": self.note_id,
            "metadata": dict(self.metadata) if self.metadata else None,
            "result": self.result,
            "error": self.error,
            "outbound": self.outbound,
            "outbound_error": self.outbound_error,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class OrchestratorTaskRegistry:
    """Priority inbox (inbound > ui > other); FIFO within the same tier."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.tasks: Dict[str, OrchestratorTask] = {}
        self._queued: List[str] = []

    def enqueue(
        self,
        text: str,
        *,
        source: Optional[str] = None,
        note_id: Optional[str] = None,
        task_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
    ) -> OrchestratorTask:
        text = (text or "").strip()
        if not text:
            raise ValueError("task text is required")
        tid = task_id or str(uuid.uuid4())
        task = OrchestratorTask(
            task_id=tid,
            text=text,
            source=source,
            note_id=str(note_id) if note_id else None,
            metadata=dict(metadata) if metadata else None,
        )
        with self._lock:
            if tid in self.tasks:
                raise ValueError(f"task_id already exists: {tid}")
            self.tasks[tid] = task
            self._queued.append(tid)
        return task

    def claim_next(self) -> Optional[OrchestratorTask]:
        with self._lock:
            # Drop stale ids, then pick highest priority (lowest rank), FIFO in tier.
            alive: List[str] = []
            for tid in self._queued:
                task = self.tasks.get(tid)
                if task is not None and task.status == "queued":
                    alive.append(tid)
            self._queued = alive
            if not self._queued:
                return None

            best_i = 0
            best_prio = claim_priority(self.tasks[self._queued[0]].source)
            for i in range(1, len(self._queued)):
                prio = claim_priority(self.tasks[self._queued[i]].source)
                if prio < best_prio:
                    best_i = i
                    best_prio = prio

            tid = self._queued.pop(best_i)
            task = self.tasks[tid]
            task.status = "running"
            task.started_at = utc_now_iso()
            return task

    def complete(
        self,
        task_id: str,
        *,
        status: str,
        result: Optional[str] = None,
        error: Optional[str] = None,
    ) -> OrchestratorTask:
        if status not in {"success", "failed"}:
            raise ValueError("status must be success or failed")
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise KeyError(f"Unknown task_id: {task_id}")
            task.status = status
            task.result = result
            task.error = error
            task.finished_at = utc_now_iso()
            return task

    def set_outbound(
        self,
        task_id: str,
        *,
        outbound: Optional[Dict[str, Any]] = None,
        outbound_error: Optional[str] = None,
    ) -> OrchestratorTask:
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                raise KeyError(f"Unknown task_id: {task_id}")
            task.outbound = outbound
            task.outbound_error = outbound_error
            return task

    def get(self, task_id: str) -> Optional[OrchestratorTask]:
        with self._lock:
            return self.tasks.get(task_id)

    def queued_count(self) -> int:
        with self._lock:
            return len(self._queued)
