"""Core Main control-plane logic (shared by StubMain Queue and FastAPI)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from admin.registry import AgentRegistry
from admin.settings import MainSettings, load_main_settings
from admin.tool_job_registry import ToolJobRegistry
from admin.worker_runtime import (
    WorkerHandle,
    WorkerRuntime,
    build_worker_runtime,
)

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
AGENTS_ROOT = ORCHESTRA_ROOT / "agents"
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"


def write_worker_profile(agent_id: str, environment: Dict[str, Any]) -> Path:
    """Create Orchestra/agents/{agent_id}/ from ChildManage environment."""
    root = AGENTS_ROOT / agent_id
    if root.exists():
        raise FileExistsError(f"Profile already exists: {root}")

    root.mkdir(parents=True)
    agent_doc = {
        "agent_id": agent_id,
        "description": environment["description"],
    }
    (root / "agent.json").write_text(
        json.dumps(agent_doc, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (root / "tools.json").write_text(
        json.dumps({"tools": environment["tools"]}, indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    (root / "rules.md").write_text(str(environment["rules"]).strip() + "\n", encoding="utf-8")

    mcp = environment.get("mcpServers") or environment.get("mcp_servers")
    if isinstance(mcp, dict) and mcp:
        (root / "mcp.json").write_text(
            json.dumps({"mcpServers": mcp}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return root


def delete_worker_profile(agent_id: str) -> None:
    root = AGENTS_ROOT / agent_id
    if root.is_dir():
        shutil.rmtree(root)


class MainService:
    """Agent lifecycle + registries used by stub Queue and FastAPI."""

    def __init__(
        self,
        *,
        dry_run: bool = False,
        registry: Optional[AgentRegistry] = None,
        tool_jobs: Optional[ToolJobRegistry] = None,
        agents_root: Optional[Path] = None,
        settings: Optional[MainSettings] = None,
        worker_runtime: Optional[WorkerRuntime] = None,
        openmanus_root: Optional[Path] = None,
    ):
        self.dry_run = dry_run
        self.registry = registry or AgentRegistry()
        self.tool_jobs = tool_jobs or ToolJobRegistry()
        self.agents_root = Path(agents_root) if agents_root else AGENTS_ROOT
        self.settings = settings or load_main_settings()
        self.openmanus_root = Path(openmanus_root) if openmanus_root else OPENMANUS_ROOT
        self.worker_runtime = worker_runtime or build_worker_runtime(
            self.settings,
            openmanus_root=self.openmanus_root,
        )

    def handle(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        request_id = msg.get("request_id")
        action = (msg.get("action") or "").lower()
        agent_id = msg.get("agent_id")
        base = {"request_id": request_id, "agent_id": agent_id}

        try:
            if action == "list_workers":
                return {**base, **self._list_workers()}
            if action == "list_active_tools":
                return {**base, **self._list_active_tools()}
            if not agent_id:
                raise ValueError("agent_id is required")
            if action == "create":
                return {**base, **self._create(agent_id, msg)}
            if action == "start":
                return {**base, **self._start(agent_id, msg)}
            if action == "stop":
                return {**base, **self._stop_agent(agent_id)}
            if action == "delete":
                return {**base, **self._delete(agent_id)}
            raise ValueError(f"Unknown action: {action}")
        except Exception as exc:  # noqa: BLE001
            return {
                **base,
                "status": "failed",
                "error": str(exc),
                "pid": None,
            }

    def _list_workers(self) -> Dict[str, Any]:
        workers = {
            agent_id: record.status for agent_id, record in self.registry.agents.items()
        }
        return {"status": "success", "workers": workers}

    def _list_active_tools(self) -> Dict[str, Any]:
        return {"status": "success", "tools": self.tool_jobs.as_dict()}

    def _create(self, agent_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        environment = msg.get("environment")
        if not isinstance(environment, dict):
            raise ValueError("create requires environment")
        root = self.agents_root / agent_id
        if root.exists():
            raise FileExistsError(f"Profile already exists: {root}")
        root.mkdir(parents=True)
        agent_doc = {
            "agent_id": agent_id,
            "description": environment["description"],
        }
        (root / "agent.json").write_text(
            json.dumps(agent_doc, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (root / "tools.json").write_text(
            json.dumps({"tools": environment["tools"]}, indent=2, ensure_ascii=False)
            + "\n",
            encoding="utf-8",
        )
        (root / "rules.md").write_text(
            str(environment["rules"]).strip() + "\n", encoding="utf-8"
        )
        mcp = environment.get("mcpServers") or environment.get("mcp_servers")
        if isinstance(mcp, dict) and mcp:
            (root / "mcp.json").write_text(
                json.dumps({"mcpServers": mcp}, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8",
            )
        return self._start(agent_id, msg)

    def _record_handle(self, record: Any) -> WorkerHandle:
        return WorkerHandle(
            pid=getattr(record, "pid", None),
            process=getattr(record, "process", None),
            runtime=getattr(self.worker_runtime, "name", "subprocess"),
        )

    def _start(self, agent_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        profile = self.agents_root / agent_id
        if not profile.is_dir():
            raise FileNotFoundError(f"Profile not found: {profile}")

        existing = self.registry.get(agent_id)
        if existing and existing.status == "running":
            handle = self._record_handle(existing)
            if self.worker_runtime.is_alive(handle):
                return {
                    "status": "success",
                    "pid": existing.pid,
                    "already_started": True,
                }

        if self.dry_run:
            self.registry.register(agent_id, process=None, pid=0)
            self.registry.agents[agent_id].status = "running"
            return {"status": "success", "pid": 0}

        prompt = msg.get("prompt")
        handle = self.worker_runtime.start(
            agent_id, prompt=str(prompt) if prompt else None
        )
        self.registry.register(agent_id, process=handle.process, pid=handle.pid)
        return {"status": "success", "pid": handle.pid}

    def _stop_agent(self, agent_id: str) -> Dict[str, Any]:
        record = self.registry.get(agent_id)
        if not record:
            return {"status": "success", "pid": None}

        handle = self._record_handle(record)
        if record.process is not None or (
            handle.pid is not None and self.worker_runtime.name != "subprocess"
        ):
            try:
                self.worker_runtime.stop(handle)
            except NotImplementedError:
                # dry_run / placeholder backends: just mark stopped
                pass
            except Exception:
                # Best-effort stop; still mark registry stopped
                pass

        pid = record.pid
        self.registry.mark_stopped(agent_id)
        return {"status": "success", "pid": pid}

    def _delete(self, agent_id: str) -> Dict[str, Any]:
        self._stop_agent(agent_id)
        root = self.agents_root / agent_id
        if root.is_dir():
            shutil.rmtree(root)
        self.registry.remove(agent_id)
        return {"status": "success", "pid": None}
