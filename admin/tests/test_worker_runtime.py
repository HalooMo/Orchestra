"""WorkerRuntime abstraction (phase A)."""

from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.settings import MainSettings  # noqa: E402
from admin.worker_runtime import (  # noqa: E402
    FirecrackerRuntime,
    SubprocessRuntime,
    WorkerHandle,
    build_worker_runtime,
)


def test_build_defaults_to_subprocess(tmp_path: Path):
    runtime = build_worker_runtime(
        MainSettings(worker_runtime="subprocess"),
        openmanus_root=tmp_path,
    )
    assert isinstance(runtime, SubprocessRuntime)
    assert runtime.name == "subprocess"


def test_build_firecracker_placeholder():
    runtime = build_worker_runtime(
        MainSettings(worker_runtime="firecracker"),
        openmanus_root=Path("."),
    )
    assert isinstance(runtime, FirecrackerRuntime)
    with pytest.raises(NotImplementedError, match="not implemented"):
        runtime.start("agent_x")


def test_subprocess_start_stop_uses_popen(tmp_path: Path):
    runtime = SubprocessRuntime(openmanus_root=tmp_path, python_executable="python")
    fake_proc = MagicMock()
    fake_proc.pid = 4242
    fake_proc.poll.return_value = None

    with patch("admin.worker_runtime.subprocess.Popen", return_value=fake_proc) as popen:
        handle = runtime.start("w1", prompt="hi")
        assert handle.pid == 4242
        assert handle.process is fake_proc
        assert runtime.is_alive(handle) is True
        args = popen.call_args[0][0]
        assert "--agent-id" in args
        assert "w1" in args
        assert "--prompt" in args
        assert "hi" in args

    fake_proc.poll.return_value = 0
    assert runtime.is_alive(handle) is False

    runtime.stop(handle)
    fake_proc.terminate.assert_called_once()


def test_settings_from_env(monkeypatch):
    monkeypatch.setenv("ORCHESTRA_WORKER_RUNTIME", "subprocess")
    assert MainSettings.from_env().worker_runtime == "subprocess"
    monkeypatch.setenv("ORCHESTRA_WORKER_RUNTIME", "firecracker")
    assert MainSettings.from_env().worker_runtime == "firecracker"
    monkeypatch.setenv("ORCHESTRA_WORKER_RUNTIME", "docker")
    with pytest.raises(ValueError, match="Invalid worker_runtime"):
        MainSettings.from_env()


def test_main_service_uses_injected_runtime(tmp_path, monkeypatch):
    from admin.main_service import MainService

    agents = tmp_path / "agents"
    agents.mkdir()
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", agents)

    class FakeRuntime:
        name = "subprocess"

        def __init__(self):
            self.started = []
            self.stopped = []

        def start(self, agent_id, *, prompt=None):
            self.started.append((agent_id, prompt))
            return WorkerHandle(pid=7, process=object(), runtime=self.name)

        def stop(self, handle):
            self.stopped.append(handle.pid)

        def is_alive(self, handle):
            return handle is not None and handle.pid is not None

    fake = FakeRuntime()
    (agents / "w").mkdir()
    (agents / "w" / "agent.json").write_text("{}", encoding="utf-8")
    svc = MainService(
        dry_run=False,
        agents_root=agents,
        worker_runtime=fake,  # type: ignore[arg-type]
        settings=MainSettings(worker_runtime="subprocess"),
    )
    reply = svc.handle({"request_id": "1", "action": "start", "agent_id": "w"})
    assert reply["status"] == "success"
    assert reply["pid"] == 7
    assert fake.started == [("w", None)]

    stop = svc.handle({"request_id": "2", "action": "stop", "agent_id": "w"})
    assert stop["status"] == "success"
    assert fake.stopped == [7]
