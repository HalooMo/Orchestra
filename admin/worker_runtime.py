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

    def __init__(
        self,
        *,
        openmanus_root: Path,
        python_executable: Optional[str] = None,
        main_url: Optional[str] = None,
        main_token: Optional[str] = None,
    ):
        self.openmanus_root = Path(openmanus_root)
        self.python_executable = python_executable or sys.executable
        self.main_url = main_url
        self.main_token = main_token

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
        # Workers need Main for connector_tool (and optional main_tool).
        if self.main_url:
            cmd.extend(["--main-url", str(self.main_url)])
        if self.main_token:
            cmd.extend(["--main-token", str(self.main_token)])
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
            "Set [orchestra].worker_runtime = \"subprocess\" in config.toml."
        )

    def stop(self, handle: WorkerHandle) -> None:
        raise NotImplementedError(
            "FirecrackerRuntime is not implemented yet. "
            "Set [orchestra].worker_runtime = \"subprocess\" in config.toml."
        )

    def is_alive(self, handle: Optional[WorkerHandle]) -> bool:
        raise NotImplementedError(
            "FirecrackerRuntime is not implemented yet. "
            "Set [orchestra].worker_runtime = \"subprocess\" in config.toml."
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
            main_url=cfg.main_url,
            main_token=cfg.main_token,
        )
    if cfg.worker_runtime == "firecracker":
        raise ValueError(
            "worker_runtime 'firecracker' is not implemented yet. "
            "Set [orchestra].worker_runtime = \"subprocess\" in config.toml."
        )
    raise ValueError(f"Unknown worker_runtime: {cfg.worker_runtime}")
