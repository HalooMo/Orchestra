"""Tests for MainTool / DynamicTool (with disk persistence)."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

# Avoid importing app.tool.__init__ (pulls optional deps).
_tool_pkg = types.ModuleType("app.tool")
_tool_pkg.__path__ = [str(OPENMANUS_ROOT / "app" / "tool")]
sys.modules["app.tool"] = _tool_pkg

from app.tool.dynamic_tools_store import DynamicToolsStore  # noqa: E402
from app.tool.main_tool import DynamicTool, MainTool  # noqa: E402
from app.tool.terminate import Terminate  # noqa: E402
from app.tool.tool_collection import ToolCollection  # noqa: E402


def _parse(result) -> dict:
    assert result.error is None, result.error
    return json.loads(result.output)


@pytest.fixture
def bound_main(tmp_path: Path):
    store = tmp_path / "dynamic_tools.json"
    collection = ToolCollection(Terminate())
    main = MainTool(agent_id="test_agent", store_path=str(store)).bind(collection)
    collection.add_tool(main)
    return main, collection, store


@pytest.mark.asyncio
async def test_create_execute_update_delete(bound_main):
    main, collection, store = bound_main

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
    assert store.is_file()
    saved = DynamicToolsStore(store).load()
    assert len(saved) == 1
    assert saved[0]["name"] == "count_words"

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
    assert "replace" in DynamicToolsStore(store).load()[0]["code"]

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
    assert DynamicToolsStore(store).load() == []


@pytest.mark.asyncio
async def test_load_persisted_reloads_tools(tmp_path: Path):
    store = tmp_path / "dynamic_tools.json"
    collection = ToolCollection(Terminate())
    main = MainTool(agent_id="reload", store_path=str(store)).bind(collection)
    collection.add_tool(main)

    await main.execute(
        action="create",
        name="count_words",
        description="Count words",
        parameters={
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
        code="result = len(text.split())",
    )

    collection2 = ToolCollection(Terminate())
    main2 = MainTool(agent_id="reload", store_path=str(store)).bind(collection2)
    collection2.add_tool(main2)
    main2.load_persisted()
    assert "count_words" in collection2.tool_map
    executed = await collection2.execute(
        name="count_words", tool_input={"text": "a b c"}
    )
    assert executed.output == "3"


@pytest.mark.asyncio
async def test_load_conflict_and_bad_json_report_errors(tmp_path: Path):
    store = tmp_path / "dynamic_tools.json"
    DynamicToolsStore(store).save(
        [
            {
                "name": "terminate",
                "description": "clash",
                "parameters": {"type": "object", "properties": {}},
                "code": "result = 1",
            }
        ]
    )
    errors: list[str] = []
    collection = ToolCollection(Terminate())
    main = MainTool(agent_id="clash", store_path=str(store)).bind(collection)
    main.load_persisted(report_error=errors.append)
    assert any("already taken" in e for e in errors)
    assert isinstance(collection.get_tool("terminate"), Terminate)

    bad = tmp_path / "bad.json"
    bad.write_text("{not-json", encoding="utf-8")
    errors2: list[str] = []
    main2 = MainTool(agent_id="bad", store_path=str(bad)).bind(
        ToolCollection(Terminate())
    )
    main2.load_persisted(report_error=errors2.append)
    assert errors2
    assert "cannot read" in errors2[0]


@pytest.mark.asyncio
async def test_cannot_touch_protected_or_builtin(bound_main):
    main, collection, _store = bound_main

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
    main, _collection, _store = bound_main

    assert (await main.execute(action="create", name="BadName")).error
    assert (await main.execute(action="create", name="ok_name")).error  # missing fields
    assert (await main.execute(action="noop")).error
    unbound = MainTool()
    assert (await unbound.execute(action="list")).error
