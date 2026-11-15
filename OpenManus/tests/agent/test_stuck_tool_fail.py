"""Tool-fail streak extends BaseAgent is_stuck / handle_stuck_state."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = Path(__file__).resolve().parents[3]
for _root in (str(OPENMANUS_ROOT), str(ORCHESTRA_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)


def _stub_agent():
    from app.agent.base import BaseAgent

    class StubAgent(BaseAgent):
        name: str = "stub"

        async def step(self) -> str:
            return "ok"

    agent = StubAgent()
    agent.llm = SimpleNamespace()
    return agent


def test_one_fail_not_stuck():
    agent = _stub_agent()
    agent.note_tool_fail("send_document requires params.path")
    assert agent.tool_fail_streak == 1
    assert agent.is_stuck() is False


def test_two_identical_fails_stuck_and_inject_prompt():
    agent = _stub_agent()
    agent.next_step_prompt = "next"
    err = "send_document requires params.media_id, path, url, or media_urls"
    agent.note_tool_fail(err)
    agent.note_tool_fail(err)
    assert agent.tool_fail_streak == 2
    assert agent.is_stuck() is True

    agent.handle_stuck_state()
    assert "same tool error repeating" in (agent.next_step_prompt or "")
    assert (agent.next_step_prompt or "").endswith("next")
    # Streak cleared after inject so we do not spam every step.
    assert agent.tool_fail_streak == 0
    assert agent.is_stuck() is False


def test_different_error_resets_streak():
    agent = _stub_agent()
    agent.note_tool_fail("error A")
    agent.note_tool_fail("error B")
    assert agent.tool_fail_streak == 1
    assert agent.last_tool_fail_obs == "error B"
    assert agent.is_stuck() is False


def test_success_resets_streak():
    agent = _stub_agent()
    agent.note_tool_fail("error A")
    agent.note_tool_fail("error A")
    assert agent.is_stuck() is True
    agent.note_tool_success()
    assert agent.tool_fail_streak == 0
    assert agent.is_stuck() is False


def test_reset_for_task_clears_streak():
    agent = _stub_agent()
    agent.note_tool_fail("x")
    agent.note_tool_fail("x")
    agent.reset_for_task()
    assert agent.tool_fail_streak == 0
    assert agent.is_stuck() is False


def test_identical_success_fingerprint_and_would_repeat():
    agent = _stub_agent()
    args = '{"operation":"execute","connector_id":"ui_desktop","action":"send_message","params":{"text":"hi"}}'
    assert agent.would_repeat_successful_tool("connector_tool", args) is False
    agent.note_tool_success(name="connector_tool", arguments=args)
    assert agent.tool_success_streak == 1
    assert agent.would_repeat_successful_tool("connector_tool", args) is True
    # Different args — not a repeat.
    assert (
        agent.would_repeat_successful_tool(
            "connector_tool",
            '{"operation":"execute","action":"send_message","params":{"text":"other"}}',
        )
        is False
    )


def test_reset_for_task_restores_baseline_next_step():
    agent = _stub_agent()
    agent.baseline_next_step_prompt = "baseline next"
    agent.next_step_prompt = "stuck\nbaseline next"
    agent.note_tool_success(name="connector_tool", arguments='{"a":1}')
    agent.reset_for_task()
    assert agent.next_step_prompt == "baseline next"
    assert agent.tool_success_streak == 0
    assert agent.last_tool_success_key is None


@pytest.mark.asyncio
async def test_execute_tool_tracks_fail_and_success():
    from app.agent.toolcall import ToolCallAgent
    from app.schema import Function, ToolCall
    from app.tool.base import BaseTool, ToolResult
    from app.tool.tool_collection import ToolCollection

    class FlakyTool(BaseTool):
        name: str = "flaky"
        description: str = "flaky"
        parameters: dict = {"type": "object", "properties": {}}
        fail_next: bool = True

        async def execute(self, **kwargs: Any) -> ToolResult:
            if self.fail_next:
                return self.fail_response("boom identical")
            return self.success_response({"ok": True})

    tool = FlakyTool()
    agent = ToolCallAgent(
        available_tools=ToolCollection(tool),
        next_step_prompt="",
        system_prompt="",
    )
    agent.llm = SimpleNamespace()

    call = ToolCall(
        id="1",
        type="function",
        function=Function(name="flaky", arguments="{}"),
    )
    await agent.execute_tool(call)
    await agent.execute_tool(call)
    assert agent.is_stuck() is True

    tool.fail_next = False
    await agent.execute_tool(call)
    assert agent.tool_fail_streak == 0
    assert agent.is_stuck() is False
