"""In-memory worker process registry for stub Main."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Optional


@dataclass
class AgentRecord:
    agent_id: str
    pid: Optional[int] = None
    process: Any = None
    status: str = "stopped"


@dataclass
class AgentRegistry:
    agents: Dict[str, AgentRecord] = field(default_factory=dict)

    def register(self, agent_id: str, process: Any = None, pid: Optional[int] = None) -> AgentRecord:
        record = AgentRecord(
            agent_id=agent_id,
            process=process,
            pid=pid if pid is not None else (getattr(process, "pid", None) if process else None),
            status="running" if process or pid else "registered",
        )
        self.agents[agent_id] = record
        return record

    def get(self, agent_id: str) -> Optional[AgentRecord]:
        return self.agents.get(agent_id)

    def remove(self, agent_id: str) -> None:
        self.agents.pop(agent_id, None)

    def mark_stopped(self, agent_id: str) -> None:
        record = self.agents.get(agent_id)
        if record:
            record.status = "stopped"
            record.process = None
            record.pid = None
