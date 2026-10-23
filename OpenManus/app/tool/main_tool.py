"""MainTool: create / update / delete dynamic BaseTools with disk persistence."""

from __future__ import annotations

import json
import re
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set

from pydantic import Field, PrivateAttr

from app.logger import logger
from app.tool.base import BaseTool, ToolResult
from app.tool.dynamic_tools_store import DynamicToolsStore, dynamic_tools_path
from app.tool.main_transport import MainTransport, QueueTransport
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

_MAIN_TOOL_DESCRIPTION = """Manage this agent's custom tools (persisted per agent).
Actions:
- create: add a new tool (name, description, parameters JSON schema, code)
- update: change an existing custom tool
- delete: remove a custom tool
- list: show custom tools created via main_tool
- list_active_tools: Timer run_tool jobs from Main (running by default; include_finished=true for history)

Tools are saved to agents/{agent_id}/dynamic_tools.json and reloaded on start.
Code must assign to variable `result`. Example:
  result = len(text.split())
Only a small set of builtins is available (no import/os/network).
"""

ErrorReporter = Callable[[str], None]


class DynamicTool(BaseTool):
    """Runtime tool built from name/description/parameters/code."""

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
                "enum": [
                    "create",
                    "update",
                    "delete",
                    "list",
                    "list_active_tools",
                ],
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
            "include_finished": {
                "type": "boolean",
                "description": (
                    "For list_active_tools: if true, include finished jobs; "
                    "default false (running only)."
                ),
            },
        },
        "required": ["action"],
    }

    agent_id: str = Field(default="manus", exclude=True)
    tool_collection: Optional[ToolCollection] = Field(default=None, exclude=True)
    transport: Any = Field(default=None, exclude=True)
    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    queue_timeout: float = Field(default=30.0, exclude=True)
    store_path: Optional[str] = Field(
        default=None,
        exclude=True,
        description="Override path for tests; default agents/{agent_id}/dynamic_tools.json",
    )
    protected_names: Set[str] = Field(
        default_factory=lambda: {"terminate", "main_tool"},
        exclude=True,
    )
    _managed_names: Set[str] = PrivateAttr(default_factory=set)
    _error_reporter: Optional[ErrorReporter] = PrivateAttr(default=None)

    def bind(self, collection: ToolCollection) -> "MainTool":
        """Attach the agent's ToolCollection (same object the agent uses)."""
        self.tool_collection = collection
        return self

    def bind_queues(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        timeout: float = 30.0,
    ) -> "MainTool":
        """Attach Main queues (needed for list_active_tools)."""
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.queue_timeout = float(timeout)
        self.transport = QueueTransport(cmd_queue, reply_queue, timeout=timeout)
        return self

    def bind_transport(self, transport: MainTransport) -> "MainTool":
        """Attach Main transport (Queue or HTTP) for list_active_tools."""
        self.transport = transport
        return self

    def set_error_reporter(self, reporter: Optional[ErrorReporter]) -> "MainTool":
        self._error_reporter = reporter
        return self

    def _get_transport(self) -> Optional[MainTransport]:
        if self.transport is not None:
            return self.transport
        if self.cmd_queue is not None and self.reply_queue is not None:
            return QueueTransport(
                self.cmd_queue, self.reply_queue, timeout=self.queue_timeout
            )
        return None

    def _store(self) -> DynamicToolsStore:
        path = (
            Path(self.store_path)
            if self.store_path
            else dynamic_tools_path(self.agent_id)
        )
        return DynamicToolsStore(path)

    def _report_error(self, message: str) -> None:
        logger.warning(message)
        if self._error_reporter is not None:
            try:
                self._error_reporter(message)
            except Exception as exc:  # noqa: BLE001
                logger.error("MainTool error reporter failed: %s", exc)

    def _persist(self) -> Optional[str]:
        """Save managed DynamicTools. Returns error string or None."""
        if self.tool_collection is None:
            return "MainTool is not bound; cannot persist."
        try:
            items: List[Dict[str, Any]] = []
            for name in sorted(self._managed_names):
                tool = self.tool_collection.get_tool(name)
                if isinstance(tool, DynamicTool):
                    items.append(
                        {
                            "name": tool.name,
                            "description": tool.description,
                            "parameters": tool.parameters,
                            "code": tool.code,
                        }
                    )
            self._store().save(items)
            return None
        except Exception as exc:  # noqa: BLE001
            return f"Failed to persist dynamic tools: {exc}"

    def _with_persist(self, payload: Dict[str, Any]) -> ToolResult:
        err = self._persist()
        if err:
            self._report_error(err)
            payload = {**payload, "persist_error": err}
        return self.success_response(payload)

    def load_persisted(self, report_error: Optional[ErrorReporter] = None) -> None:
        """Load dynamic tools from disk into the bound collection."""
        if report_error is not None:
            self._error_reporter = report_error
        if self.tool_collection is None:
            self._report_error("MainTool.load_persisted: not bound to a ToolCollection.")
            return

        try:
            entries = self._store().load()
        except Exception as exc:  # noqa: BLE001
            path = self.store_path or str(dynamic_tools_path(self.agent_id))
            self._report_error(f"MainTool: cannot read {path}: {exc}")
            return

        for entry in entries:
            if not isinstance(entry, dict):
                self._report_error(
                    "MainTool: skip invalid dynamic tool entry (not an object)"
                )
                continue
            name = entry.get("name")
            if not isinstance(name, str) or not name:
                self._report_error("MainTool: skip dynamic tool with missing name")
                continue
            if name in self.tool_collection.tool_map:
                self._report_error(
                    f"MainTool: skip dynamic tool '{name}' — name already taken "
                    f"(built-in or existing tool)"
                )
                continue
            name_err = self._validate_name(name)
            if name_err:
                self._report_error(f"MainTool: skip '{name}': {name_err}")
                continue
            description = entry.get("description")
            parameters = entry.get("parameters")
            code = entry.get("code")
            if not description or not isinstance(parameters, dict) or not code:
                self._report_error(
                    f"MainTool: skip '{name}' — need description, parameters object, code"
                )
                continue
            tool = DynamicTool(
                name=name,
                description=str(description),
                parameters=parameters,
                code=str(code),
            )
            self.tool_collection.add_tool(tool)
            self._managed_names.add(name)

    async def execute(
        self,
        action: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        parameters: Optional[dict] = None,
        code: Optional[str] = None,
        include_finished: bool = False,
        **kwargs: Any,
    ) -> ToolResult:
        action = (action or "").strip().lower()
        try:
            if action == "list_active_tools":
                return self._list_active_tools(include_finished=include_finished)
            if self.tool_collection is None:
                return self.fail_response(
                    "MainTool is not bound to a ToolCollection. Call bind(collection) first."
                )
            if action == "create":
                return self._create(name, description, parameters, code)
            if action == "update":
                return self._update(name, description, parameters, code)
            if action == "delete":
                return self._delete(name)
            if action == "list":
                return self._list()
            return self.fail_response(
                "Unknown action '{0}'. Use create, update, delete, list, "
                "or list_active_tools.".format(action)
            )
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"MainTool error: {exc}")

    def _list_active_tools(self, *, include_finished: bool = False) -> ToolResult:
        transport = self._get_transport()
        if transport is None:
            return self.fail_response(
                "MainTool list_active_tools needs Main transport. "
                "Start the orchestrator with --main-url or [orchestra].main_url "
                "(or bind_transport / bind_queues in tests)."
            )
        request_id = str(uuid.uuid4())
        message = {
            "request_id": request_id,
            "source": "main_tool",
            "action": "list_active_tools",
            "agent_id": None,
            "include_finished": bool(include_finished),
        }
        try:
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to send command to Main: {exc}")

        if not isinstance(reply, dict):
            return self.fail_response("Main returned a non-dict reply")
        if reply.get("status") != "success":
            return self.fail_response(
                reply.get("error") or "Main returned failed for list_active_tools"
            )
        tools = reply.get("tools")
        if not isinstance(tools, dict):
            tools = {}
        return self.success_response(
            {
                "action": "list_active_tools",
                "status": "success",
                "request_id": request_id,
                "include_finished": bool(include_finished),
                "tools": tools,
            }
        )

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
        return self._with_persist(
            {
                "action": "create",
                "name": name,
                "available": list(self.tool_collection.tool_map),
            }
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
        return self._with_persist({"action": "update", "name": name})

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
        return self._with_persist({"action": "delete", "name": name})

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
