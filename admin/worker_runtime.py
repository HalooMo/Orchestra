"""Worker process/VM backends for MainService (phase A: subprocess)."""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Protocol

from admin.settings import MainSettings, load_main_settings


@dataclass
class WorkerHandle:
    """Opaque handle stored in AgentRegistry (process/pid today; vm_id later)."""

    pid: Optional[int] = None
    process: Any = None
    runtime: str = "subprocess"
    vm_id: Optional[str] = None


class WorkerRuntime(Protocol):
    name: str

    def start(
        self,
        agent_id: str,
        *,
        prompt: Optional[str] = None,
    ) -> WorkerHandle:
        ...

    def stop(self, handle: WorkerHandle) -> None:
        ...

    def is_alive(self, handle: Optional[WorkerHandle]) -> bool:
        ...


class SubprocessRuntime:
    """Start worker as `python OpenManus/main.py --agent-id …` on the host."""

    name = "subprocess"

    def __init__(self, *, openmanus_root: Path, python_executable: Optional[str] = None):
        self.openmanus_root = Path(openmanus_root)
        self.python_executable = python_executable or sys.executable

    def start(
        self,
        agent_id: str,
        *,
        prompt: Optional[str] = None,
    ) -> WorkerHandle:
        cmd = [
            self.python_executable,
            str(self.openmanus_root / "main.py"),
            "--agent-id",
            agent_id,
        ]
        if prompt:
            cmd.extend(["--prompt", str(prompt)])
        proc = subprocess.Popen(cmd, cwd=str(self.openmanus_root))
        return WorkerHandle(
            pid=proc.pid,
            process=proc,
            runtime=self.name,
        )

    def stop(self, handle: WorkerHandle) -> None:
        proc = handle.process
        if proc is None:
            return
        if hasattr(proc, "terminate"):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                if hasattr(proc, "kill"):
                    proc.kill()

    def is_alive(self, handle: Optional[WorkerHandle]) -> bool:
        if handle is None:
            return False
        proc = handle.process
        if proc is None:
            # dry_run / pid-only registration
            return handle.pid is not None
        poll = getattr(proc, "poll", None)
        if poll is None:
            return False
        return poll() is None


class FirecrackerRuntime:
    """Placeholder for microVM workers (not implemented yet)."""

    name = "firecracker"

    def start(
        self,
        agent_id: str,
        *,
        prompt: Optional[str] = None,
    ) -> WorkerHandle:
        raise NotImplementedError(
            "FirecrackerRuntime is not implemented yet. "
            "Set ORCHESTRA_WORKER_RUNTIME=subprocess."
        )

    def stop(self, handle: WorkerHandle) -> None:
        raise NotImplementedError(
            "FirecrackerRuntime is not implemented yet. "
            "Set ORCHESTRA_WORKER_RUNTIME=subprocess."
        )

    def is_alive(self, handle: Optional[WorkerHandle]) -> bool:
        raise NotImplementedError(
            "FirecrackerRuntime is not implemented yet. "
            "Set ORCHESTRA_WORKER_RUNTIME=subprocess."
        )


def build_worker_runtime(
    settings: Optional[MainSettings] = None,
    *,
    openmanus_root: Path,
    python_executable: Optional[str] = None,
) -> WorkerRuntime:
    cfg = settings or load_main_settings()
    if cfg.worker_runtime == "subprocess":
        return SubprocessRuntime(
            openmanus_root=openmanus_root,
            python_executable=python_executable,
        )
    if cfg.worker_runtime == "firecracker":
        return FirecrackerRuntime()
    raise ValueError(f"Unknown worker_runtime: {cfg.worker_runtime}")
