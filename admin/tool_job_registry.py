"""In-memory registry of Timer run_tool jobs for stub Main."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from admin.notes_io import utc_now_iso


@dataclass
class ToolJobRecord:
    job_id: str
    status: str
    tool_name: str
    note_id: Optional[str] = None
    error: Optional[str] = None
    started_at: Optional[str] = None
    finished_at: Optional[str] = None

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "tool_name": self.tool_name,
            "note_id": self.note_id,
            "error": self.error,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


@dataclass
class ToolJobRegistry:
    jobs: Dict[str, ToolJobRecord] = field(default_factory=dict)

    def start(
        self,
        job_id: str,
        *,
        tool_name: str,
        note_id: Optional[str] = None,
    ) -> ToolJobRecord:
        record = ToolJobRecord(
            job_id=job_id,
            status="running",
            tool_name=str(tool_name),
            note_id=str(note_id) if note_id else None,
            error=None,
            started_at=utc_now_iso(),
            finished_at=None,
        )
        self.jobs[job_id] = record
        return record

    def finish(
        self,
        job_id: str,
        *,
        status: str,
        error: Optional[str] = None,
    ) -> Optional[ToolJobRecord]:
        record = self.jobs.get(job_id)
        if record is None:
            return None
        record.status = status
        record.error = error
        record.finished_at = utc_now_iso()
        return record

    def as_dict(
        self, *, include_finished: bool = False
    ) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for job_id, record in self.jobs.items():
            if include_finished or record.status == "running":
                out[job_id] = record.to_public_dict()
        return out
