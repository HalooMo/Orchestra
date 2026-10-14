"""Load/save MainTool DynamicTool definitions to JSON on disk."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

from app.config import PROJECT_ROOT


def agents_root() -> Path:
    """Orchestra/agents (sibling of OpenManus)."""
    return PROJECT_ROOT.parent / "agents"


def dynamic_tools_path(agent_id: str) -> Path:
    """Path to per-agent MainTool persistence file."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in agent_id)
    return agents_root() / safe / "dynamic_tools.json"


class DynamicToolsStore:
    """Atomic read/write for agents/{id}/dynamic_tools.json."""

    def __init__(self, path: Path):
        self.path = Path(path)

    def load(self) -> List[Dict[str, Any]]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError("dynamic_tools.json must be a JSON object")
        tools = raw.get("tools", [])
        if not isinstance(tools, list):
            raise ValueError("dynamic_tools.json: 'tools' must be a list")
        return tools

    def save(self, tools: List[Dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"tools": tools}
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)
