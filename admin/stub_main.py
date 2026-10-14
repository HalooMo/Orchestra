"""Minimal Main stub: Queue bridge over MainService."""

from __future__ import annotations

import threading
from typing import Any, Optional

from admin.main_service import (
    AGENTS_ROOT,
    OPENMANUS_ROOT,
    ORCHESTRA_ROOT,
    MainService,
    delete_worker_profile,
    write_worker_profile,
)
from admin.registry import AgentRegistry
from admin.tool_job_registry import ToolJobRegistry

__all__ = [
    "AGENTS_ROOT",
    "OPENMANUS_ROOT",
    "ORCHESTRA_ROOT",
    "StubMain",
    "delete_worker_profile",
    "write_worker_profile",
]


class StubMain:
    """Listens on cmd_queue, replies on reply_queue (same process or tests)."""

    def __init__(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        dry_run: bool = False,
        registry: Optional[AgentRegistry] = None,
        tool_jobs: Optional[ToolJobRegistry] = None,
        service: Optional[MainService] = None,
    ):
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.registry = registry or (service.registry if service else AgentRegistry())
        self.tool_jobs = tool_jobs or (
            service.tool_jobs if service else ToolJobRegistry()
        )
        self.dry_run = dry_run
        self.service = service or MainService(
            dry_run=dry_run,
            registry=self.registry,
            tool_jobs=self.tool_jobs,
            agents_root=AGENTS_ROOT,
        )
        # Keep aliases in sync when service was injected
        self.registry = self.service.registry
        self.tool_jobs = self.service.tool_jobs
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="stub-main", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=timeout)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                msg = self.cmd_queue.get(timeout=0.2)
            except Exception:
                continue
            if not isinstance(msg, dict):
                continue
            reply = self.handle(msg)
            try:
                self.reply_queue.put(reply)
            except Exception:
                pass

    def handle(self, msg: dict) -> dict:
        return self.service.handle(msg)
