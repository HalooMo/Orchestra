"""ChildManage: orchestrator tool to control workers via Main transport."""

from __future__ import annotations

import re
import uuid
from typing import Any, Dict, Optional
from urllib.parse import quote_plus

from pydantic import Field

from app.tool.base import BaseTool, ToolResult
from app.tool.main_transport import MainTransport, QueueTransport


_CHILD_MANAGE_DESCRIPTION = (
    "Manage worker agents via Main (create/start/stop/delete/list_workers). "
    "create needs environment: description, rules, tools; optional mcpServers. "
    "start REQUIRES non-empty prompt (worker brief); returns pid only (async — "
    "worker reports to the user via connector_tool). "
    "Example start: action=start, agent_id=browser_worker, "
    "prompt='…task… Origin: ui_desktop (or connector_id+chat_id)'. "
    "If profile already exists, use start — do not create. "
    "For Higgsfield remote MCP set mcpServers.higgsfield "
    "{type:remote, url:https://mcp.higgsfield.ai/mcp, auth:oauth, "
    "connector_id:higgsfield_main} or include_higgsfield_mcp:true. "
    "list_workers returns the full Main registry {agent_id: status}. "
    "Only the orchestrator has this tool."
)

_LIFECYCLE_ACTIONS = frozenset({"create", "start", "stop", "delete"})
_ALL_ACTIONS = _LIFECYCLE_ACTIONS | {"list_workers"}
_ORIGIN_INLINE = re.compile(
    r"(?is)\b(?:origin|ui_desktop|session_id|connector_id|chat_id)\s*[:=].*$"
)


def _brief_has_http_url(brief: str) -> bool:
    low = (brief or "").lower()
    return "http://" in low or "https://" in low


def ensure_browser_start_url(brief: str) -> str:
    """If the worker brief has no http(s) URL, append a Google search URL.

    Models often start browser_worker with a name/site and no link; the worker
    still needs a concrete URL. Do not ask the user for one.
    """
    text = (brief or "").strip()
    if not text or _brief_has_http_url(text):
        return text
    query_src = _ORIGIN_INLINE.sub("", text).strip() or text
    query_src = re.sub(r"\s+", " ", query_src)[:180]
    url = "https://www.google.com/search?q=" + quote_plus(query_src)
    return f"{text}\nStart URL: {url}"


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
                    "Optional mcpServers object and/or include_higgsfield_mcp (bool) "
                    "to write agents/{id}/mcp.json with higgsfield_main remote."
                ),
            },
            "prompt": {
                "type": "string",
                "description": (
                    "Required for start: full worker brief including origin "
                    "delivery (ui_desktop or connector_id+chat_id). "
                    "Optional for create (passed through on first start)."
                ),
            },
        },
        "required": ["action"],
    }

    transport: Any = Field(default=None, exclude=True)
    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=30.0, exclude=True)

    def bind_transport(self, transport: MainTransport) -> "ChildManage":
        self.transport = transport
        return self

    def _get_transport(self) -> Optional[MainTransport]:
        if self.transport is not None:
            return self.transport
        if self.cmd_queue is not None and self.reply_queue is not None:
            return QueueTransport(
                self.cmd_queue, self.reply_queue, timeout=self.timeout
            )
        return None

    async def execute(
        self,
        action: str,
        agent_id: Optional[str] = None,
        environment: Optional[dict] = None,
        prompt: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolResult:
        transport = self._get_transport()
        if transport is None:
            return self.fail_response(
                "ChildManage is not bound to Main. "
                "Start the orchestrator with --main-url or [orchestra].main_url "
                "(or pass cmd_queue+reply_queue / transport in tests)."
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

        if action == "start":
            if not prompt or not str(prompt).strip():
                return self.fail_response(
                    "start requires a non-empty prompt (worker brief with origin "
                    "connector/chat_id or ui_desktop)."
                )
            brief = str(prompt).strip()
            if agent_id == "browser_worker":
                brief = ensure_browser_start_url(brief)
                prompt = brief
                if not _brief_has_http_url(brief):
                    return self.fail_response(
                        "browser_worker start requires a concrete URL (http/https) "
                        "in prompt plus origin (ui_desktop+session_id or "
                        "connector_id+chat_id). Put https://... in the prompt "
                        "yourself (e.g. https://www.google.com/search?q=... or a "
                        "profile URL). Do not ask the user for the link. "
                        "For greetings/chitchat do not start a browser — reply via "
                        "connector_tool then terminate."
                    )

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
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to send command to Main: {exc}")

        if not isinstance(reply, dict):
            return self.fail_response("Main returned a non-dict reply")

        status = reply.get("status")
        if status == "success" and action == "start" and reply.get("already_started"):
            return self.fail_response(
                f"{agent_id} already running pid={reply.get('pid')}. "
                "Do not start again. terminate(success) now — the worker "
                "will send_message on origin."
            )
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
