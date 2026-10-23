"""ConnectorTool: agent calls Main connector_list / connector_execute."""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional, Union

from pydantic import Field

from app.tool.base import BaseTool, ToolResult
from app.tool.main_transport import MainTransport, QueueTransport


_DESCRIPTION = (
    "Talk to external connectors registered in Main. "
    "Use the origin connector_id from [Orchestra channel context] for progress and final "
    "replies; do not touch other connectors unless the user asked. "
    "If origin id is missing, operation=list once (never guess ids like 'telegram'). "
    "Then operation=execute with connector_id + whitelist action + optional params. "
    "Text: send_message (Telegram needs chat_id; ui_desktop needs text). "
    "Files (Telegram or ui_desktop): send_document|send_photo|send_audio|send_video "
    "with media_id|path|url (+ chat_id on Telegram, caption?); never base64. "
    "Call this tool at most once per step. "
    "Main does not auto-deliver — silent if you skip send_*. "
    "Secrets stay on Main; this tool never receives raw tokens."
)


class ConnectorTool(BaseTool):
    name: str = "connector_tool"
    description: str = _DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["list", "execute"],
                "description": (
                    "list = show all connectors (id, type, whitelist, status). "
                    "execute = run a whitelisted action on one connector."
                ),
            },
            "connector_id": {
                "type": "string",
                "description": "Registered connector id from list (required for execute).",
            },
            "action": {
                "type": "string",
                "description": (
                    "Whitelist action for execute (e.g. send_message, "
                    "send_document, send_photo, send_audio, send_video, echo). "
                    "Ignored for list."
                ),
            },
            "params": {
                "type": "object",
                "description": "Optional JSON object of action parameters (execute only).",
            },
        },
        "required": ["operation"],
    }

    transport: Any = Field(default=None, exclude=True)
    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=30.0, exclude=True)

    def bind_transport(self, transport: MainTransport) -> "ConnectorTool":
        self.transport = transport
        return self

    def bind_queues(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        timeout: float = 30.0,
    ) -> "ConnectorTool":
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.timeout = float(timeout)
        self.transport = QueueTransport(cmd_queue, reply_queue, timeout=timeout)
        return self

    def _get_transport(self) -> Optional[MainTransport]:
        if self.transport is not None:
            return self.transport
        if self.cmd_queue is not None and self.reply_queue is not None:
            return QueueTransport(
                self.cmd_queue, self.reply_queue, timeout=self.timeout
            )
        return None

    def _need_transport(self) -> Union[ToolResult, MainTransport]:
        transport = self._get_transport()
        if transport is None:
            return self.fail_response(
                "connector_tool needs Main transport. "
                "Start with --main-url or set [orchestra].main_url in config.toml "
                "(or bind_transport / bind_queues in tests)."
            )
        return transport

    async def _list(self, transport: MainTransport) -> ToolResult:
        request_id = str(uuid.uuid4())
        message: Dict[str, Any] = {
            "request_id": request_id,
            "source": "connector_tool",
            "action": "connector_list",
        }
        try:
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to reach Main: {exc}")

        if not isinstance(reply, dict):
            return self.fail_response("Main returned a non-dict reply")
        if reply.get("status") != "success":
            return self.fail_response(
                reply.get("error") or "Main connector_list failed"
            )
        return self.success_response(
            {
                "action": "connector_list",
                "request_id": request_id,
                "connectors": reply.get("connectors") or [],
            }
        )

    async def _execute(
        self,
        transport: MainTransport,
        connector_id: str,
        action: str,
        params: Optional[dict],
    ) -> ToolResult:
        cid = (connector_id or "").strip()
        act = (action or "").strip()
        if not cid:
            return self.fail_response(
                "connector_id is required for execute; call operation=list first"
            )
        if not act:
            return self.fail_response("action is required for execute")
        if params is not None and not isinstance(params, dict):
            return self.fail_response("params must be an object")

        request_id = str(uuid.uuid4())
        message: Dict[str, Any] = {
            "request_id": request_id,
            "source": "connector_tool",
            "action": "connector_execute",
            "connector_id": cid,
            "connector_action": act,
            "params": params or {},
        }
        try:
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to reach Main: {exc}")

        if not isinstance(reply, dict):
            return self.fail_response("Main returned a non-dict reply")
        if reply.get("status") != "success":
            return self.fail_response(
                reply.get("error") or "Main connector_execute failed"
            )
        return self.success_response(
            {
                "action": "connector_execute",
                "connector_id": cid,
                "connector_action": act,
                "request_id": request_id,
                "result": reply.get("result"),
            }
        )

    async def execute(
        self,
        operation: str = "execute",
        connector_id: Optional[str] = None,
        action: Optional[str] = None,
        params: Optional[dict] = None,
        **kwargs: Any,
    ) -> ToolResult:
        # Backward compat: older callers passed connector_id+action without operation.
        op = (operation or "execute").strip().lower()
        if op not in ("list", "execute"):
            # If LLM omits operation but passes action as connector action name.
            if connector_id and action:
                op = "execute"
            elif (action or "").strip().lower() == "list" and not connector_id:
                op = "list"
            else:
                return self.fail_response(
                    "operation must be 'list' or 'execute'"
                )

        need = self._need_transport()
        if isinstance(need, ToolResult):
            return need
        transport = need

        if op == "list":
            return await self._list(transport)
        return await self._execute(
            transport,
            connector_id or "",
            action or "",
            params,
        )
