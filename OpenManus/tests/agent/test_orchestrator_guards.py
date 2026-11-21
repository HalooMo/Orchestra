"""Orchestrator: no thoughts-only loops; after send only terminate; no browser MCP."""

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
    tool = sys.modules.get("app.tool")
    if tool is not None and hasattr(tool, "CreateChatCompletion"):
        return
    for key in list(sys.modules):
        if key == "app" or key.startswith("app."):
            del sys.modules[key]


def test_strip_orchestrator_browser_tools():
    _clear_stubbed_app_modules()
    from app.agent.manus import _strip_orchestrator_browser_tools
    from app.tool.base import BaseTool, ToolResult
    from app.tool.terminate import Terminate
    from app.tool.tool_collection import ToolCollection

    class BrowserExec(BaseTool):
        name: str = "browser_exec"
        description: str = "browser"
        parameters: dict = {"type": "object", "properties": {}}

        async def execute(self, **kwargs: Any) -> ToolResult:
            return self.success_response({})

    orch = SimpleNamespace(
        agent_id="manus",
        available_tools=ToolCollection(BrowserExec(), Terminate()),
    )
    _strip_orchestrator_browser_tools(orch)
    assert "browser_exec" not in orch.available_tools.tool_map
    assert "terminate" in orch.available_tools.tool_map

    worker = SimpleNamespace(
        agent_id="browser_worker",
        available_tools=ToolCollection(BrowserExec(), Terminate()),
    )
    _strip_orchestrator_browser_tools(worker)
    assert "browser_exec" in worker.available_tools.tool_map


@pytest.mark.asyncio
async def test_two_no_tool_steps_flush_and_finish():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import Message
    from app.tool.base import BaseTool, ToolResult
    from app.tool.tool_collection import ToolCollection

    sent: list[dict] = []

    class Conn(BaseTool):
        name: str = "connector_tool"
        description: str = "conn"
        parameters: dict = {"type": "object", "properties": {}}

        async def execute(self, **kwargs: Any) -> ToolResult:
            sent.append(kwargs)
            return self.success_response({"delivered": True})

    async def fake_ask_tool(
        *,
        messages,
        system_msgs: Optional[List[Message]] = None,
        tools=None,
        tool_choice=None,
    ):
        return SimpleNamespace(
            content="Я могу искать информацию в интернете. Что бы вы хотели найти?",
            tool_calls=[],
        )

    agent = ToolCallAgent(
        available_tools=ToolCollection(Conn()),
        next_step_prompt="",
        system_prompt="",
        max_steps=10,
    )
    agent.agent_id = "manus"
    agent.llm = SimpleNamespace(ask_tool=fake_ask_tool)
    agent.memory.add_message(
        Message.user_message(
            "[Orchestra channel context]\n"
            "source: ui:68e61ff0-3ee6-47ff-ab04-ebd6b503a6d9\n"
            "session_id: 68e61ff0-3ee6-47ff-ab04-ebd6b503a6d9\n"
            "[CURRENT USER MESSAGE — answer THIS]\n"
            "найди в интернете"
        )
    )
    await agent.run()
    assert sent, "expected flush send_message"
    assert sent[0]["action"] == "send_message"
    assert sent[0]["params"]["session_id"] == "68e61ff0-3ee6-47ff-ab04-ebd6b503a6d9"
    assert "интернете" in sent[0]["params"]["text"]
    assert agent._origin_send_count == 1
    assistants = [
        m
        for m in agent.memory.messages
        if str(getattr(m, "role", "")) == "assistant"
    ]
    assert len(assistants) <= 3


@pytest.mark.asyncio
async def test_after_origin_send_blocks_my_mode():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import Function, ToolCall
    from app.tool.base import BaseTool, ToolResult
    from app.tool.tool_collection import ToolCollection

    class Conn(BaseTool):
        name: str = "connector_tool"
        description: str = "conn"
        parameters: dict = {"type": "object", "properties": {}}

        async def execute(self, **kwargs: Any) -> ToolResult:
            return self.success_response({"delivered": True})

    class Mode(BaseTool):
        name: str = "my_mode"
        description: str = "mode"
        parameters: dict = {"type": "object", "properties": {}}

        async def execute(self, **kwargs: Any) -> ToolResult:
            return self.success_response({"mode": "work"})

    agent = ToolCallAgent(
        available_tools=ToolCollection(Conn(), Mode()),
        next_step_prompt="",
        special_tool_names=[],
    )
    agent.agent_id = "manus"
    send = ToolCall(
        id="1",
        type="function",
        function=Function(
            name="connector_tool",
            arguments=json.dumps(
                {
                    "operation": "execute",
                    "connector_id": "ui_desktop",
                    "action": "send_message",
                    "params": {"text": "Привет!", "session_id": "s1"},
                }
            ),
        ),
    )
    mode = ToolCall(
        id="2",
        type="function",
        function=Function(name="my_mode", arguments='{"action":"get_mode"}'),
    )
    assert "Observed output" in await agent.execute_tool(send)
    blocked = await agent.execute_tool(mode)
    assert "terminate" in blocked.lower()
    assert "my_mode" in blocked.lower() or "Error:" in blocked


def test_duplicate_content_hard_stops():
    _clear_stubbed_app_modules()
    from app.agent.base import BaseAgent
    from app.schema import AgentState, Message

    class StubAgent(BaseAgent):
        name: str = "stub"

        async def step(self) -> str:
            return "ok"

    agent = StubAgent()
    agent.llm = SimpleNamespace()
    text = "Что бы вы хотели найти?"
    agent.memory.add_message(Message.assistant_message(text))
    agent.memory.add_message(Message.assistant_message(text))
    agent.memory.add_message(Message.assistant_message(text))
    assert agent.is_stuck() is True
    agent.handle_stuck_state()
    assert agent.state == AgentState.FINISHED
