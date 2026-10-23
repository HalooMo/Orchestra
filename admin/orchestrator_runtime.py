"""Long-lived orchestrator subprocess (+ simple watchdog)."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional


class OrchestratorRuntime:
    """Start `OpenManus/main.py --daemon` and restart if it dies."""

    def __init__(
        self,
        *,
        openmanus_root: Path,
        main_url: str,
        main_token: Optional[str] = None,
        python_executable: Optional[str] = None,
        watchdog_seconds: float = 2.0,
    ):
        self.openmanus_root = Path(openmanus_root)
        self.main_url = str(main_url).rstrip("/")
        self.main_token = main_token
        self.python_executable = python_executable or sys.executable
        self.watchdog_seconds = float(watchdog_seconds)
        self._proc: Any = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    @property
    def pid(self) -> Optional[int]:
        proc = self._proc
        if proc is None:
            return None
        return getattr(proc, "pid", None)

    def is_alive(self) -> bool:
        proc = self._proc
        if proc is None:
            return False
        poll = getattr(proc, "poll", None)
        if poll is None:
            return False
        return poll() is None

    def status(self) -> dict:
        return {
            "status": "running" if self.is_alive() else "stopped",
            "pid": self.pid if self.is_alive() else None,
            "main_url": self.main_url,
        }

    def start(self) -> None:
        self._stop.clear()
        self._spawn()
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._watch_loop, name="orchestrator-watchdog", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=timeout)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        if self._thread:
            self._thread.join(timeout=2.0)
            self._thread = None

    def _spawn(self) -> None:
        if self.is_alive():
            return
        cmd = [
            self.python_executable,
            str(self.openmanus_root / "main.py"),
            "--daemon",
            "--main-url",
            self.main_url,
        ]
        if self.main_token:
            cmd.extend(["--main-token", self.main_token])
        env = {**os.environ, "ORCHESTRA_DAEMON": "1"}
        self._proc = subprocess.Popen(
            cmd, cwd=str(self.openmanus_root), env=env
        )

    def _watch_loop(self) -> None:
        while not self._stop.is_set():
            if not self.is_alive() and not self._stop.is_set():
                try:
                    self._spawn()
                except Exception:
                    pass
            self._stop.wait(self.watchdog_seconds)
