"""Minimal Main stub: handles ChildManage commands over Queue."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from admin.registry import AgentRegistry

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


class StubMain:
    """Listens on cmd_queue, replies on reply_queue (same process or tests)."""

    def __init__(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        dry_run: bool = False,
        registry: Optional[AgentRegistry] = None,
    ):
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.dry_run = dry_run
        self.registry = registry or AgentRegistry()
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

    def handle(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        request_id = msg.get("request_id")
        action = (msg.get("action") or "").lower()
        agent_id = msg.get("agent_id")
        base = {"request_id": request_id, "agent_id": agent_id}

        try:
            if action == "list_workers":
                return {**base, **self._list_workers()}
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

    def _create(self, agent_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        environment = msg.get("environment")
        if not isinstance(environment, dict):
            raise ValueError("create requires environment")
        write_worker_profile(agent_id, environment)
        return self._start(agent_id, msg)

    def _start(self, agent_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        profile = AGENTS_ROOT / agent_id
        if not profile.is_dir():
            raise FileNotFoundError(f"Profile not found: {profile}")

        existing = self.registry.get(agent_id)
        if existing and existing.status == "running":
            proc = existing.process
            if proc is None:
                # dry_run or registered without handle
                return {"status": "success", "pid": existing.pid, "already_started": True}
            if getattr(proc, "poll", lambda: None)() is None:
                return {
                    "status": "success",
                    "pid": existing.pid,
                    "already_started": True,
                }

        if self.dry_run:
            self.registry.register(agent_id, process=None, pid=0)
            self.registry.agents[agent_id].status = "running"
            return {"status": "success", "pid": 0}

        cmd = [
            sys.executable,
            str(OPENMANUS_ROOT / "main.py"),
            "--agent-id",
            agent_id,
        ]
        prompt = msg.get("prompt")
        if prompt:
            cmd.extend(["--prompt", str(prompt)])

        proc = subprocess.Popen(
            cmd,
            cwd=str(OPENMANUS_ROOT),
        )
        self.registry.register(agent_id, process=proc, pid=proc.pid)
        return {"status": "success", "pid": proc.pid}

    def _stop_agent(self, agent_id: str) -> Dict[str, Any]:
        record = self.registry.get(agent_id)
        if not record or not record.process:
            self.registry.mark_stopped(agent_id)
            return {"status": "success", "pid": None}

        proc = record.process
        if hasattr(proc, "terminate"):
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except Exception:
                if hasattr(proc, "kill"):
                    proc.kill()
        self.registry.mark_stopped(agent_id)
        return {"status": "success", "pid": record.pid}

    def _delete(self, agent_id: str) -> Dict[str, Any]:
        self._stop_agent(agent_id)
        delete_worker_profile(agent_id)
        self.registry.remove(agent_id)
        return {"status": "success", "pid": None}
