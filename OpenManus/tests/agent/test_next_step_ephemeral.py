"""NEXT_STEP must be ephemeral (not appended to agent.memory)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import List, Optional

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


@pytest.mark.asyncio
async def test_think_does_not_store_next_step_in_memory():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import Message
    from app.tool.terminate import Terminate
    from app.tool.tool_collection import ToolCollection

    captured: dict = {}

    async def fake_ask_tool(
        *,
        messages,
        system_msgs: Optional[List[Message]] = None,
        tools=None,
        tool_choice=None,
    ):
        captured["messages"] = list(messages)
        return SimpleNamespace(content="ok", tool_calls=[])

    agent = ToolCallAgent(
        available_tools=ToolCollection(Terminate()),
        next_step_prompt="EPHEMERAL_NEXT_STEP_MARKER",
        system_prompt="sys",
    )
    agent.llm = SimpleNamespace(ask_tool=fake_ask_tool)
    agent.memory.add_message(Message.user_message("hello task"))

    await agent.think()

    assert any(
        (m.content or "") == "EPHEMERAL_NEXT_STEP_MARKER" for m in captured["messages"]
    )
    assert not any(
        (m.content or "") == "EPHEMERAL_NEXT_STEP_MARKER" for m in agent.messages
    )


@pytest.mark.asyncio
async def test_execute_tool_blocks_identical_success_repeat():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import AgentState, Function, ToolCall
    from app.tool.base import BaseTool, ToolResult
    from app.tool.tool_collection import ToolCollection

    calls = {"n": 0}

    class EchoTool(BaseTool):
        name: str = "echo"
        description: str = "echo"
        parameters: dict = {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        }

        async def execute(self, **kwargs):
            calls["n"] += 1
            return self.success_response({"text": kwargs.get("text")})

    agent = ToolCallAgent(
        available_tools=ToolCollection(EchoTool()),
        next_step_prompt="",
        special_tool_names=[],
    )
    args = json.dumps({"text": "Привет"})
    cmd = ToolCall(
        id="1",
        type="function",
        function=Function(name="echo", arguments=args),
    )

    first = await agent.execute_tool(cmd)
    assert "Observed output" in first
    assert calls["n"] == 1
    assert agent.state != AgentState.FINISHED

    second = await agent.execute_tool(cmd)
    assert "identical successful tool call" in second.lower()
    assert calls["n"] == 1  # blocked — not executed again
    assert agent.state == AgentState.FINISHED


@pytest.mark.asyncio
async def test_filler_greeting_after_real_reply_is_blocked():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import AgentState, Function, ToolCall
    from app.tool.base import BaseTool
    from app.tool.tool_collection import ToolCollection

    calls = {"n": 0}

    class Conn(BaseTool):
        name: str = "connector_tool"
        description: str = "conn"
        parameters: dict = {
            "type": "object",
            "properties": {
                "operation": {"type": "string"},
                "action": {"type": "string"},
                "params": {"type": "object"},
            },
            "required": ["operation"],
        }

        async def execute(self, **kwargs):
            calls["n"] += 1
            return self.success_response({"delivered": True})

    agent = ToolCallAgent(
        available_tools=ToolCollection(Conn()),
        next_step_prompt="",
        special_tool_names=[],
    )
    real = ToolCall(
        id="1",
        type="function",
        function=Function(
            name="connector_tool",
            arguments=json.dumps(
                {
                    "operation": "execute",
                    "connector_id": "ui_desktop",
                    "action": "send_message",
                    "params": {"text": "ORCH-77"},
                },
                ensure_ascii=False,
            ),
        ),
    )
    filler = ToolCall(
        id="2",
        type="function",
        function=Function(
            name="connector_tool",
            arguments=json.dumps(
                {
                    "operation": "execute",
                    "connector_id": "ui_desktop",
                    "action": "send_message",
                    "params": {"text": "Как я могу помочь?"},
                },
                ensure_ascii=False,
            ),
        ),
    )
    assert "Observed output" in await agent.execute_tool(real)
    assert agent._origin_send_count == 1
    blocked = await agent.execute_tool(filler)
    assert "filler greeting" in blocked.lower()
    assert calls["n"] == 1
    assert agent.state == AgentState.FINISHED


@pytest.mark.asyncio
async def test_traceback_observation_is_failure_not_success_fingerprint():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import AgentState, Function, ToolCall
    from app.tool.base import BaseTool
    from app.tool.tool_collection import ToolCollection

    runs = {"n": 0}

    class TraceTool(BaseTool):
        name: str = "browser_exec"
        description: str = "fake browser"
        parameters: dict = {
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"],
        }

        async def execute(self, **kwargs):
            # Simulate MCP returning traceback as plain success text.
            runs["n"] += 1
            return self.success_response(
                "Traceback (most recent call last):\n"
                '  File "<string>", line 1, in <module>\n'
                "NameError: name 'browser_screenshot' is not defined"
            )

    agent = ToolCallAgent(
        available_tools=ToolCollection(TraceTool()),
        next_step_prompt="",
        special_tool_names=[],
    )
    args = json.dumps({"code": "browser_screenshot(full=True)"})
    cmd = ToolCall(
        id="1",
        type="function",
        function=Function(name="browser_exec", arguments=args),
    )

    first = await agent.execute_tool(cmd)
    assert "NameError" in first
    assert agent.last_tool_success_key is None
    assert agent.tool_fail_streak == 1
    assert agent.state != AgentState.FINISHED

    # Same failing call must NOT be blocked as "identical success".
    second = await agent.execute_tool(cmd)
    assert "NameError" in second
    assert "identical successful" not in second.lower()
    assert runs["n"] == 2
    assert agent.tool_fail_streak == 2
    assert agent.is_stuck() is True


@pytest.mark.asyncio
async def test_think_keeps_only_first_tool_call():
    _clear_stubbed_app_modules()
    from app.agent.toolcall import ToolCallAgent
    from app.schema import Function, Message, ToolCall
    from app.tool.terminate import Terminate
    from app.tool.tool_collection import ToolCollection

    async def fake_ask_tool(*, messages, system_msgs=None, tools=None, tool_choice=None):
        return SimpleNamespace(
            content="",
            tool_calls=[
                ToolCall(
                    id="a",
                    type="function",
                    function=Function(
                        name="terminate", arguments='{"status":"success"}'
                    ),
                ),
                ToolCall(
                    id="b",
                    type="function",
                    function=Function(
                        name="terminate", arguments='{"status":"failure"}'
                    ),
                ),
            ],
        )

    agent = ToolCallAgent(
        available_tools=ToolCollection(Terminate()),
        next_step_prompt="",
        system_prompt="sys",
    )
    agent.llm = SimpleNamespace(ask_tool=fake_ask_tool)
    agent.memory.add_message(Message.user_message("hi"))

    await agent.think()
    assert len(agent.tool_calls) == 1
    assert agent.tool_calls[0].id == "a"
