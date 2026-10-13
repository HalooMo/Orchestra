"""ChildManage: orchestrator tool to control workers via Main queues."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, Optional

from pydantic import Field

from app.tool.base import BaseTool, ToolResult


_CHILD_MANAGE_DESCRIPTION = (
    "Manage worker agents via Main (create/start/stop/delete/list_workers). "
    "create needs environment: description, rules, tools; optional mcpServers and prompt. "
    "list_workers returns the full Main registry {agent_id: status}. "
    "Only the orchestrator has this tool."
)

_LIFECYCLE_ACTIONS = frozenset({"create", "start", "stop", "delete"})
_ALL_ACTIONS = _LIFECYCLE_ACTIONS | {"list_workers"}


class ChildManage(BaseTool):
    name: str = "child_manage"
    description: str = _CHILD_MANAGE_DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "start", "stop", "delete", "list_workers"],
                "description": "Lifecycle action, or list_workers for the registry map",
            },
            "agent_id": {
                "type": "string",
                "description": "Worker profile / agent id (required except list_workers)",
            },
            "environment": {
                "type": "object",
                "description": (
                    "Required for create: description, rules, tools (list of names). "
                    "Optional mcpServers object."
                ),
            },
            "prompt": {
                "type": "string",
                "description": "Optional first prompt when starting the worker",
            },
        },
        "required": ["action"],
    }

    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=30.0, exclude=True)

    async def execute(
        self,
        action: str,
        agent_id: Optional[str] = None,
        environment: Optional[dict] = None,
        prompt: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolResult:
        if self.cmd_queue is None or self.reply_queue is None:
            return self.fail_response(
                "ChildManage is not bound to Main queues (cmd_queue/reply_queue)."
            )

        action = (action or "").strip().lower()
        if action not in _ALL_ACTIONS:
            return self.fail_response(
                f"Unknown action '{action}'. Use create, start, stop, delete, or list_workers."
            )

        if action in _LIFECYCLE_ACTIONS:
            if not agent_id or not str(agent_id).strip():
                return self.fail_response("agent_id is required.")
            agent_id = str(agent_id).strip()
        else:
            agent_id = None

        if action == "create":
            err = self._validate_environment(environment)
            if err:
                return self.fail_response(err)

        request_id = str(uuid.uuid4())
        message = {
            "request_id": request_id,
            "source": "child_manage",
            "action": action,
            "agent_id": agent_id,
            "environment": environment,
            "prompt": prompt,
        }
        try:
            self.cmd_queue.put(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to send command to Main: {exc}")

        reply = self._wait_reply(request_id)
        if reply is None:
            return self.fail_response(
                f"Timeout waiting for Main reply ({self.timeout}s) request_id={request_id}"
            )

        status = reply.get("status")
        if status == "success":
            if action == "list_workers":
                workers = reply.get("workers")
                if not isinstance(workers, dict):
                    workers = {}
                return self.success_response(
                    {
                        "action": action,
                        "status": "success",
                        "request_id": request_id,
                        "workers": workers,
                    }
                )
            return self.success_response(
                {
                    "action": action,
                    "agent_id": reply.get("agent_id", agent_id),
                    "status": "success",
                    "pid": reply.get("pid"),
                    "request_id": request_id,
                }
            )
        return self.fail_response(
            reply.get("error")
            or f"Main returned failed for {action}"
            + (f" agent_id={agent_id}" if agent_id else "")
        )

    def _validate_environment(self, environment: Optional[dict]) -> Optional[str]:
        if not isinstance(environment, dict):
            return "create requires environment object"
        if not environment.get("description"):
            return "environment.description is required"
        if not environment.get("rules"):
            return "environment.rules is required"
        tools = environment.get("tools")
        if not isinstance(tools, list) or not tools:
            return "environment.tools must be a non-empty list"
        return None

    def _wait_reply(self, request_id: str) -> Optional[Dict[str, Any]]:
        deadline = time.monotonic() + float(self.timeout)
        while time.monotonic() < deadline:
            try:
                reply = self.reply_queue.get(timeout=0.2)
            except Exception:
                continue
            if not isinstance(reply, dict):
                continue
            if reply.get("request_id") == request_id:
                return reply
            # Not ours — put back if possible
            try:
                self.reply_queue.put(reply)
            except Exception:
                pass
            time.sleep(0.05)
        return None
