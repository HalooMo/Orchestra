"""Load agent profiles from Orchestra/agents/{agent_id}/."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

from app.config import PROJECT_ROOT


class ProfileError(Exception):
    """Invalid or missing agent profile."""


def agents_root() -> Path:
    """Orchestra/agents (sibling of OpenManus)."""
    return PROJECT_ROOT.parent / "agents"


def dynamic_tools_path(agent_id: str) -> Path:
    """Path to per-agent MainTool persistence file."""
    from app.tool.dynamic_tools_store import dynamic_tools_path as _path

    return _path(agent_id)


@dataclass
class AgentProfile:
    agent_id: str
    description: str
    rules: str
    tool_names: List[str]
    mcp_servers: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    path: Path = field(default_factory=Path)


def load_profile(agent_id: str) -> AgentProfile:
    root = agents_root() / agent_id
    if not root.is_dir():
        raise ProfileError(f"Profile directory not found: {root}")

    agent_path = root / "agent.json"
    tools_path = root / "tools.json"
    rules_path = root / "rules.md"
    mcp_path = root / "mcp.json"

    for required in (agent_path, tools_path, rules_path):
        if not required.is_file():
            raise ProfileError(f"Missing required profile file: {required}")

    agent_data = json.loads(agent_path.read_text(encoding="utf-8"))
    tools_data = json.loads(tools_path.read_text(encoding="utf-8"))
    rules = rules_path.read_text(encoding="utf-8").strip()
    if not rules:
        raise ProfileError(f"rules.md is empty: {rules_path}")

    profile_id = agent_data.get("agent_id")
    description = agent_data.get("description")
    if not profile_id or not description:
        raise ProfileError("agent.json must contain agent_id and description")
    if profile_id != agent_id:
        raise ProfileError(
            f"agent.json agent_id '{profile_id}' != directory/cli id '{agent_id}'"
        )

    tool_names = tools_data.get("tools")
    if not isinstance(tool_names, list) or not tool_names:
        raise ProfileError("tools.json must contain non-empty 'tools' list")

    mcp_servers: Dict[str, Dict[str, Any]] = {}
    if mcp_path.is_file():
        mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
        raw = mcp_data.get("mcpServers") or {}
        if not isinstance(raw, dict):
            raise ProfileError("mcp.json: mcpServers must be an object")
        mcp_servers = raw

    return AgentProfile(
        agent_id=profile_id,
        description=description,
        rules=rules,
        tool_names=[str(n) for n in tool_names],
        mcp_servers=mcp_servers,
        path=root,
    )
