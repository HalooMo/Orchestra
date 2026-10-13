"""ChildManage: orchestrator tool to control workers via Main queues."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, Optional

from pydantic import Field

from app.tool.base import BaseTool, ToolResult


_CHILD_MANAGE_DESCRIPTION = (
    "Manage worker agents via Main (create/start/stop/delete). "
    "create needs environment: description, rules, tools; optional mcpServers and prompt. "
    "Only the orchestrator has this tool."
)


class ChildManage(BaseTool):
    name: str = "child_manage"
    description: str = _CHILD_MANAGE_DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["create", "start", "stop", "delete"],
                "description": "Lifecycle action for a worker",
            },
            "agent_id": {
                "type": "string",
                "description": "Worker profile / agent id",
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
        "required": ["action", "agent_id"],
    }

    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=30.0, exclude=True)

    async def execute(
        self,
        action: str,
        agent_id: str,
        environment: Optional[dict] = None,
        prompt: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolResult:
        if self.cmd_queue is None or self.reply_queue is None:
            return self.fail_response(
                "ChildManage is not bound to Main queues (cmd_queue/reply_queue)."
            )

        action = (action or "").strip().lower()
        if action not in {"create", "start", "stop", "delete"}:
            return self.fail_response(
                f"Unknown action '{action}'. Use create, start, stop, or delete."
            )
        if not agent_id or not str(agent_id).strip():
            return self.fail_response("agent_id is required.")

        if action == "create":
            err = self._validate_environment(environment)
            if err:
                return self.fail_response(err)

        request_id = str(uuid.uuid4())
        message = {
            "request_id": request_id,
            "source": "child_manage",
            "action": action,
            "agent_id": str(agent_id).strip(),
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
            or f"Main returned failed for {action} agent_id={agent_id}"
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
