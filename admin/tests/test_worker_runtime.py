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


def test_build_firecracker_not_selectable():
    with pytest.raises(ValueError, match="not implemented"):
        build_worker_runtime(
            MainSettings(worker_runtime="firecracker"),
            openmanus_root=Path("."),
        )


def test_firecracker_runtime_class_still_stub():
    runtime = FirecrackerRuntime()
    with pytest.raises(NotImplementedError, match="not implemented"):
        runtime.start("agent_x")


def test_subprocess_start_stop_uses_popen(tmp_path: Path):
    runtime = SubprocessRuntime(
        openmanus_root=tmp_path,
        python_executable="python",
        main_url="http://127.0.0.1:8000",
        main_token="tok",
    )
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
        assert "--main-url" in args
        assert "http://127.0.0.1:8000" in args
        assert "--main-token" in args
        assert "tok" in args

    fake_proc.poll.return_value = 0
    assert runtime.is_alive(handle) is False

    runtime.stop(handle)
    fake_proc.terminate.assert_called_once()


def test_settings_from_toml_mapping():
    assert (
        MainSettings.from_mapping({"worker_runtime": "subprocess"}).worker_runtime
        == "subprocess"
    )
    with pytest.raises(ValueError, match="not implemented"):
        MainSettings.from_mapping({"worker_runtime": "firecracker"})
    with pytest.raises(ValueError, match="Invalid"):
        MainSettings.from_mapping({"worker_runtime": "docker"})


def test_settings_from_toml_file(tmp_path: Path):
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        '[orchestra]\nmain_url = "http://127.0.0.1:9000"\n'
        'main_token = "secret"\npublic_base = "https://pub.example"\n'
        'worker_runtime = "subprocess"\nvault = "file"\n',
        encoding="utf-8",
    )
    s = MainSettings.from_toml(cfg)
    assert s.main_url == "http://127.0.0.1:9000"
    assert s.main_token == "secret"
    assert s.public_base == "https://pub.example"
    assert s.vault == "file"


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
    no_prompt = svc.handle({"request_id": "0", "action": "start", "agent_id": "w"})
    assert no_prompt["status"] == "failed"
    assert "prompt" in (no_prompt.get("error") or "").lower()
    assert fake.started == []

    reply = svc.handle(
        {
            "request_id": "1",
            "action": "start",
            "agent_id": "w",
            "prompt": "do the thing; origin ui_desktop",
        }
    )
    assert reply["status"] == "success"
    assert reply["pid"] == 7
    assert fake.started == [("w", "do the thing; origin ui_desktop")]

    stop = svc.handle({"request_id": "2", "action": "stop", "agent_id": "w"})
    assert stop["status"] == "success"
    assert stop["pid"] == 7
    assert fake.stopped == [7]


def test_create_validates_and_rollbacks_on_start_fail(tmp_path, monkeypatch):
    from admin.main_service import MainService

    agents = tmp_path / "agents"
    agents.mkdir()
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", agents)

    class BoomRuntime:
        name = "subprocess"

        def start(self, agent_id, *, prompt=None):
            raise RuntimeError("spawn failed")

        def stop(self, handle):
            pass

        def is_alive(self, handle):
            return False

    svc = MainService(
        dry_run=False,
        agents_root=agents,
        worker_runtime=BoomRuntime(),  # type: ignore[arg-type]
        settings=MainSettings(worker_runtime="subprocess"),
    )
    reply = svc.handle(
        {
            "request_id": "c1",
            "action": "create",
            "agent_id": "boom",
            "environment": {
                "description": "d",
                "rules": "r",
                "tools": ["terminate"],
            },
        }
    )
    assert reply["status"] == "failed"
    assert "spawn failed" in reply["error"]
    assert not (agents / "boom").exists()

    bad = svc.handle(
        {
            "request_id": "c2",
            "action": "create",
            "agent_id": "bad_env",
            "environment": {"description": "d", "rules": "r", "tools": []},
        }
    )
    assert bad["status"] == "failed"
    assert "tools" in bad["error"]
    assert not (agents / "bad_env").exists()


def test_list_workers_marks_dead_process_stopped(tmp_path, monkeypatch):
    from admin.main_service import MainService
    from admin.registry import AgentRegistry

    agents = tmp_path / "agents"
    agents.mkdir()
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", agents)

    class DeadRuntime:
        name = "subprocess"

        def start(self, agent_id, *, prompt=None):
            return WorkerHandle(pid=1, process=object(), runtime=self.name)

        def stop(self, handle):
            pass

        def is_alive(self, handle):
            return False

    registry = AgentRegistry()
    registry.register("dead", process=object(), pid=99)
    svc = MainService(
        dry_run=False,
        agents_root=agents,
        registry=registry,
        worker_runtime=DeadRuntime(),  # type: ignore[arg-type]
        settings=MainSettings(worker_runtime="subprocess"),
    )
    listed = svc.handle({"request_id": "l1", "action": "list_workers"})
    assert listed["workers"]["dead"] == "stopped"
