"""Tests for MainTool / DynamicTool (in-memory)."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

# Avoid importing app.tool.__init__ (pulls optional deps).
_tool_pkg = types.ModuleType("app.tool")
_tool_pkg.__path__ = [str(Path(__file__).resolve().parents[2] / "app" / "tool")]
sys.modules["app.tool"] = _tool_pkg

from app.tool.main_tool import DynamicTool, MainTool  # noqa: E402
from app.tool.terminate import Terminate  # noqa: E402
from app.tool.tool_collection import ToolCollection  # noqa: E402


def _parse(result) -> dict:
    assert result.error is None, result.error
    return json.loads(result.output)


@pytest.fixture
def bound_main():
    collection = ToolCollection(Terminate())
    main = MainTool().bind(collection)
    collection.add_tool(main)
    return main, collection


@pytest.mark.asyncio
async def test_create_execute_update_delete(bound_main):
    main, collection = bound_main

    created = _parse(
        await main.execute(
            action="create",
            name="count_words",
            description="Count words in text",
            parameters={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            code="result = len(text.split())",
        )
    )
    assert created["action"] == "create"
    assert "count_words" in collection.tool_map
    assert any(p["function"]["name"] == "count_words" for p in collection.to_params())

    executed = await collection.execute(
        name="count_words", tool_input={"text": "one two three"}
    )
    assert executed.error is None
    assert executed.output == "3"

    updated = _parse(
        await main.execute(
            action="update",
            name="count_words",
            code="result = len(text.replace(',', ' ').split())",
        )
    )
    assert updated["action"] == "update"

    executed2 = await collection.execute(
        name="count_words", tool_input={"text": "one,two,three"}
    )
    assert executed2.output == "3"

    listed = _parse(await main.execute(action="list"))
    assert listed["count"] == 1
    assert listed["tools"][0]["name"] == "count_words"

    deleted = _parse(await main.execute(action="delete", name="count_words"))
    assert deleted["action"] == "delete"
    assert "count_words" not in collection.tool_map


@pytest.mark.asyncio
async def test_cannot_touch_protected_or_builtin(bound_main):
    main, collection = bound_main

    bad_name = await main.execute(
        action="create",
        name="terminate",
        description="x",
        parameters={"type": "object", "properties": {}},
        code="result = 1",
    )
    assert bad_name.error

    # terminate exists but is not managed — delete must fail
    del_term = await main.execute(action="delete", name="terminate")
    assert del_term.error
    assert "terminate" in collection.tool_map

    # create then try delete unmanaged name that was never managed
    collection.add_tool(
        DynamicTool(
            name="orphan",
            description="not via main",
            parameters={"type": "object", "properties": {}},
            code="result = 0",
        )
    )
    # force into map without managed registry
    del_orphan = await main.execute(action="delete", name="orphan")
    assert del_orphan.error


@pytest.mark.asyncio
async def test_validation_errors(bound_main):
    main, _ = bound_main

    assert (await main.execute(action="create", name="BadName")).error
    assert (await main.execute(action="create", name="ok_name")).error  # missing fields
    assert (await main.execute(action="noop")).error
    unbound = MainTool()
    assert (await unbound.execute(action="list")).error
