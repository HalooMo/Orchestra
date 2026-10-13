"""MainTool: create / update / delete dynamic BaseTools on an agent's ToolCollection.

DynamicTool lives in this module (in-memory only for now).
"""

from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional, Set

from pydantic import Field, PrivateAttr

from app.tool.base import BaseTool, ToolResult
from app.tool.tool_collection import ToolCollection


_NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")

_SAFE_BUILTINS: Dict[str, Any] = {
    "abs": abs,
    "bool": bool,
    "dict": dict,
    "enumerate": enumerate,
    "float": float,
    "int": int,
    "len": len,
    "list": list,
    "max": max,
    "min": min,
    "range": range,
    "round": round,
    "set": set,
    "sorted": sorted,
    "str": str,
    "sum": sum,
    "tuple": tuple,
    "zip": zip,
}

_MAIN_TOOL_DESCRIPTION = """Manage this agent's custom tools (in-memory).
Actions:
- create: add a new tool (name, description, parameters JSON schema, code)
- update: change an existing custom tool
- delete: remove a custom tool
- list: show custom tools created via main_tool

Code must assign to variable `result`. Example:
  result = len(text.split())
Only a small set of builtins is available (no import/os/network).
"""


class DynamicTool(BaseTool):
    """Runtime tool built from name/description/parameters/code (not a .py file)."""

    name: str = "dynamic_tool"
    description: str = ""
    parameters: dict = Field(default_factory=dict)
    code: str = ""

    async def execute(self, **kwargs: Any) -> ToolResult:
        if not self.code or not self.code.strip():
            return ToolResult(error="Dynamic tool has empty code.")
        try:
            local_vars: Dict[str, Any] = dict(kwargs)
            exec(  # noqa: S102 — intentional restricted exec for agent-defined tools
                self.code,
                {"__builtins__": _SAFE_BUILTINS},
                local_vars,
            )
            if "result" not in local_vars:
                return ToolResult(
                    error="Dynamic tool code must assign to `result` (e.g. result = ...)."
                )
            value = local_vars["result"]
            if isinstance(value, (dict, list)):
                return ToolResult(output=json.dumps(value, ensure_ascii=False))
            return ToolResult(output=str(value))
        except Exception as exc:  # noqa: BLE001 — surface to agent
            return ToolResult(error=f"Dynamic tool execution failed: {exc}")


class MainTool(BaseTool):
    """Create, update, delete, and list DynamicTools on a ToolCollection."""

    name: str = "main_tool"
    description: str = _MAIN_TOOL_DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": "Operation to perform.",
                "enum": ["create", "update", "delete", "list"],
            },
            "name": {
                "type": "string",
                "description": "Tool name (snake_case). Required for create/update/delete.",
            },
            "description": {
                "type": "string",
                "description": "Tool description for the LLM (create/update).",
            },
            "parameters": {
                "type": "object",
                "description": "JSON Schema for tool arguments (create/update).",
            },
            "code": {
                "type": "string",
                "description": (
                    "Python body that sets `result`. Uses tool args as local variables."
                ),
            },
        },
        "required": ["action"],
    }

    tool_collection: Optional[ToolCollection] = Field(default=None, exclude=True)
    protected_names: Set[str] = Field(
        default_factory=lambda: {"terminate", "main_tool"},
        exclude=True,
    )
    _managed_names: Set[str] = PrivateAttr(default_factory=set)

    def bind(self, collection: ToolCollection) -> "MainTool":
        """Attach the agent's ToolCollection (same object the agent uses)."""
        self.tool_collection = collection
        return self

    async def execute(
        self,
        action: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        parameters: Optional[dict] = None,
        code: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolResult:
        action = (action or "").strip().lower()
        if self.tool_collection is None:
            return self.fail_response(
                "MainTool is not bound to a ToolCollection. Call bind(collection) first."
            )
        try:
            if action == "create":
                return self._create(name, description, parameters, code)
            if action == "update":
                return self._update(name, description, parameters, code)
            if action == "delete":
                return self._delete(name)
            if action == "list":
                return self._list()
            return self.fail_response(
                f"Unknown action '{action}'. Use create, update, delete, or list."
            )
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"MainTool error: {exc}")

    def _validate_name(self, name: Optional[str]) -> Optional[str]:
        if not name:
            return "Tool 'name' is required."
        if not _NAME_RE.match(name):
            return (
                "Invalid tool name. Use snake_case starting with a letter "
                "(e.g. count_words), max 64 chars."
            )
        if name in self.protected_names:
            return f"Name '{name}' is protected and cannot be managed by main_tool."
        return None

    def _create(
        self,
        name: Optional[str],
        description: Optional[str],
        parameters: Optional[dict],
        code: Optional[str],
    ) -> ToolResult:
        err = self._validate_name(name)
        if err:
            return self.fail_response(err)
        assert name is not None
        if name in self.tool_collection.tool_map:
            return self.fail_response(f"Tool '{name}' already exists.")
        if not description:
            return self.fail_response("create requires 'description'.")
        if not isinstance(parameters, dict):
            return self.fail_response("create requires 'parameters' as a JSON object/schema.")
        if not code or not str(code).strip():
            return self.fail_response("create requires non-empty 'code'.")

        tool = DynamicTool(
            name=name,
            description=description,
            parameters=parameters,
            code=code,
        )
        self.tool_collection.add_tool(tool)
        self._managed_names.add(name)
        return self.success_response(
            {"action": "create", "name": name, "available": list(self.tool_collection.tool_map)}
        )

    def _update(
        self,
        name: Optional[str],
        description: Optional[str],
        parameters: Optional[dict],
        code: Optional[str],
    ) -> ToolResult:
        err = self._validate_name(name)
        if err:
            return self.fail_response(err)
        assert name is not None
        if name not in self._managed_names:
            return self.fail_response(
                f"Tool '{name}' is not a main_tool-managed custom tool."
            )
        existing = self.tool_collection.get_tool(name)
        if existing is None or not isinstance(existing, DynamicTool):
            return self.fail_response(f"Tool '{name}' not found or is not a DynamicTool.")

        if description is None and parameters is None and code is None:
            return self.fail_response(
                "update requires at least one of: description, parameters, code."
            )

        updated = DynamicTool(
            name=name,
            description=description if description is not None else existing.description,
            parameters=parameters if parameters is not None else existing.parameters,
            code=code if code is not None else existing.code,
        )
        self.tool_collection.replace_tool(updated)
        return self.success_response({"action": "update", "name": name})

    def _delete(self, name: Optional[str]) -> ToolResult:
        err = self._validate_name(name)
        if err:
            return self.fail_response(err)
        assert name is not None
        if name not in self._managed_names:
            return self.fail_response(
                f"Tool '{name}' is not a main_tool-managed custom tool."
            )
        if not self.tool_collection.remove_tool(name):
            return self.fail_response(f"Tool '{name}' not found in collection.")
        self._managed_names.discard(name)
        return self.success_response({"action": "delete", "name": name})

    def _list(self) -> ToolResult:
        items: List[Dict[str, Any]] = []
        for tool_name in sorted(self._managed_names):
            tool = self.tool_collection.get_tool(tool_name)
            if tool is None:
                continue
            items.append(
                {
                    "name": tool.name,
                    "description": tool.description,
                }
            )
        return self.success_response(
            {"action": "list", "count": len(items), "tools": items}
        )
