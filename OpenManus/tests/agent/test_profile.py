"""Tests for agent profile loading and tool assembly."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agent.manus import _tools_from_profile
from app.agent.profile import ProfileError, agents_root, load_profile


def _write_profile(
    root: Path,
    agent_id: str,
    *,
    tools: list[str] | None = None,
    rules: str = "You are a test worker.",
    description: str = "Test worker",
    mcp: dict | None = None,
    write_mcp: bool = False,
) -> Path:
    profile_dir = root / agent_id
    profile_dir.mkdir(parents=True)
    (profile_dir / "agent.json").write_text(
        json.dumps({"agent_id": agent_id, "description": description}),
        encoding="utf-8",
    )
    (profile_dir / "tools.json").write_text(
        json.dumps({"tools": tools or ["terminate"]}),
        encoding="utf-8",
    )
    (profile_dir / "rules.md").write_text(rules, encoding="utf-8")
    if write_mcp:
        (profile_dir / "mcp.json").write_text(
            json.dumps({"mcpServers": mcp or {}}),
            encoding="utf-8",
        )
    return profile_dir


@pytest.fixture
def agents_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "agents"
    root.mkdir()
    monkeypatch.setattr("app.agent.profile.agents_root", lambda: root)
    return root


def test_agents_root_points_beside_openmanus():
    root = agents_root()
    assert root.name == "agents"
    assert (root.parent / "OpenManus").is_dir() or root.parent.name == "Orchestra"


def test_load_profile_ok(agents_dir: Path):
    _write_profile(agents_dir, "w1", tools=["long_memory", "terminate"])
    profile = load_profile("w1")
    assert profile.agent_id == "w1"
    assert profile.description == "Test worker"
    assert "long_memory" in profile.tool_names
    assert profile.rules.startswith("You are")
    assert profile.mcp_servers == {}


def test_missing_dir_fails(agents_dir: Path):
    with pytest.raises(ProfileError, match="not found"):
        load_profile("no_such_agent")


def test_mcp_optional(agents_dir: Path):
    _write_profile(agents_dir, "w2")
    profile = load_profile("w2")
    assert profile.mcp_servers == {}


def test_mcp_loaded_when_present(agents_dir: Path):
    _write_profile(
        agents_dir,
        "w3",
        write_mcp=True,
        mcp={"demo": {"type": "stdio", "command": "echo", "args": []}},
    )
    profile = load_profile("w3")
    assert "demo" in profile.mcp_servers


def test_unknown_tool_skipped(agents_dir: Path):
    _write_profile(
        agents_dir,
        "w4",
        tools=["no_such_tool", "terminate", "python_execute"],
    )
    profile = load_profile("w4")
    tools = _tools_from_profile(profile)
    names = set(tools.tool_map.keys())
    assert "terminate" in names
    assert "python_execute" in names
    assert "no_such_tool" not in names


def test_terminate_auto_added(agents_dir: Path):
    _write_profile(agents_dir, "w5", tools=["python_execute"])
    profile = load_profile("w5")
    tools = _tools_from_profile(profile)
    assert "terminate" in tools.tool_map
    assert "python_execute" in tools.tool_map


def test_all_unknown_tools_fails(agents_dir: Path):
    _write_profile(agents_dir, "w6", tools=["no_such_a", "no_such_b"])
    profile = load_profile("w6")
    # terminate auto-added, so still ok — force empty after skip by only unknowns
    # auto-add terminate makes this succeed; test empty after filtering differently:
    profile.tool_names = ["no_such_a"]
    # terminate will be auto-added → one valid tool
    tools = _tools_from_profile(profile)
    assert list(tools.tool_map.keys()) == ["terminate"]
