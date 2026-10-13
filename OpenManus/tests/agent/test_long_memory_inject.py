"""LongMemory index inject into system_msgs on think (variant A)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, List, Optional

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = Path(__file__).resolve().parents[3]
for _root in (str(OPENMANUS_ROOT), str(ORCHESTRA_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)


def _clear_stubbed_app_modules() -> None:
    """Drop incomplete app.tool stubs left by other tests (e.g. test_long_memory)."""
    tool = sys.modules.get("app.tool")
    if tool is not None and hasattr(tool, "CreateChatCompletion"):
        return
    for key in list(sys.modules):
        if key == "app" or key.startswith("app."):
            del sys.modules[key]


@pytest.mark.asyncio
async def test_think_injects_long_memory_index(monkeypatch):
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.config import LongMemorySettings, config
    from app.schema import Message
    from app.tool.base import ToolResult
    from app.tool.tool_collection import ToolCollection

    settings = LongMemorySettings(
        inject_on_think=True,
        inject_max_records=100,
        inject_max_chars=2000,
    )
    monkeypatch.setattr(config._config, "long_memory_config", settings)

    class FakeLongMemory:
        name = "long_memory"
        description = "fake"
        parameters: dict = {"type": "object", "properties": {}}

        def to_param(self) -> dict:
            return {
                "type": "function",
                "function": {
                    "name": self.name,
                    "description": self.description,
                    "parameters": self.parameters,
                },
            }

        async def execute(self, **kwargs: Any) -> ToolResult:
            assert kwargs.get("action") == "list"
            return ToolResult(
                output=json.dumps(
                    {
                        "action": "list",
                        "count": 1,
                        "entries": [
                            {
                                "id": "pref",
                                "title": "Theme",
                                "summary": "dark",
                            }
                        ],
                    }
                )
            )

    captured: dict = {}

    async def fake_ask_tool(
        *,
        messages,
        system_msgs: Optional[List[Message]] = None,
        tools=None,
        tool_choice=None,
    ):
        captured["system_msgs"] = system_msgs
        return SimpleNamespace(content="ok", tool_calls=[])

    agent = ToolCallAgent(
        available_tools=ToolCollection(FakeLongMemory()),  # type: ignore[arg-type]
        next_step_prompt="",
        system_prompt="base system",
    )
    agent.llm = SimpleNamespace(ask_tool=fake_ask_tool)

    await agent.think()

    assert captured["system_msgs"] is not None
    assert len(captured["system_msgs"]) == 2
    assert captured["system_msgs"][0].content == "base system"
    assert "[LongMemory index]" in captured["system_msgs"][1].content
    assert "pref | Theme | dark" in captured["system_msgs"][1].content
    assert not any(
        "[LongMemory index]" in (m.content or "") for m in agent.messages
    )


@pytest.mark.asyncio
async def test_think_skips_inject_without_long_memory_tool(monkeypatch):
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.config import LongMemorySettings, config
    from app.schema import Message
    from app.tool.terminate import Terminate
    from app.tool.tool_collection import ToolCollection

    settings = LongMemorySettings(inject_on_think=True)
    monkeypatch.setattr(config._config, "long_memory_config", settings)

    captured: dict = {}

    async def fake_ask_tool(
        *,
        messages,
        system_msgs: Optional[List[Message]] = None,
        tools=None,
        tool_choice=None,
    ):
        captured["system_msgs"] = system_msgs
        return SimpleNamespace(content="ok", tool_calls=[])

    agent = ToolCallAgent(
        available_tools=ToolCollection(Terminate()),
        next_step_prompt="",
        system_prompt="base system",
    )
    agent.llm = SimpleNamespace(ask_tool=fake_ask_tool)

    await agent.think()

    assert captured["system_msgs"] is not None
    assert len(captured["system_msgs"]) == 1
    assert captured["system_msgs"][0].content == "base system"
