"""ConnectorTool: agent calls Main connector_list / connector_execute."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Dict, Optional, Union

from pydantic import Field

from app.tool.base import BaseTool, ToolResult
from app.tool.main_transport import MainTransport, QueueTransport

logger = logging.getLogger(__name__)

_FILE_SEND_ACTIONS = frozenset(
    {"send_document", "send_photo", "send_audio", "send_video"}
)

# Duplicated in admin/connector_runtime.py — keep texts in sync.
_SEND_PARAMS_EXAMPLES = (
    "Examples: "
    'ui_desktop file → {"operation":"execute","connector_id":"ui_desktop",'
    '"action":"send_document","params":{"path":"<abs path under workspace>"}}; '
    'Telegram file → {"operation":"execute","connector_id":"<tg_id>",'
    '"action":"send_document","params":{"chat_id":"<id>","media_id":"<uuid>"}}.'
)

_DESCRIPTION = (
    "Talk to external connectors registered in Main. "
    "Use the origin connector_id from [Orchestra channel context] for progress and final "
    "replies; do not touch other connectors unless the user asked. "
    "If origin id is missing, operation=list once (never guess ids like 'telegram'). "
    "Then operation=execute with connector_id + whitelist action + params object. "
    "send_message REQUIRES params.text (Telegram also needs params.chat_id on Main). "
    "send_document|send_photo|send_audio|send_video REQUIRE one of "
    "params.media_id|path|url|media_urls (Telegram also needs chat_id on Main); never base64. "
    f"{_SEND_PARAMS_EXAMPLES} "
    "Call this tool at most once per step; after a params error, fix params — do not repeat. "
    "Main does not auto-deliver — silent if you skip send_*. "
    "Secrets stay on Main; this tool never receives raw tokens."
)


def _has_media_source(params: Dict[str, Any]) -> bool:
    urls = params.get("media_urls")
    if isinstance(urls, list) and any(str(u).strip() for u in urls):
        return True
    for key in ("media_id", "path", "url"):
        val = params.get(key)
        if val is not None and str(val).strip():
            return True
    return False


def _missing_send_params_warn(
    action: str, params: Optional[Dict[str, Any]]
) -> Optional[str]:
    """Soft hint when send_* lacks text/media; caller still forwards to Main."""
    act = (action or "").strip()
    p = params if isinstance(params, dict) else {}
    if act == "send_message":
        text = p.get("text")
        if text is None:
            text = p.get("message")
        if not isinstance(text, str) or not text.strip():
            return (
                "WARN: send_message needs non-empty params.text. "
                + _SEND_PARAMS_EXAMPLES
            )
    if act in _FILE_SEND_ACTIONS and not _has_media_source(p):
        return (
            f"WARN: {act} needs params.media_id, path, url, or media_urls. "
            + _SEND_PARAMS_EXAMPLES
        )
    return None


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
                    "For send_*: always pass params (text or media). Ignored for list."
                ),
            },
            "params": {
                "type": "object",
                "description": (
                    "Action parameters for execute. "
                    "send_message: text (required). "
                    "File send: media_id|path|url|media_urls (one required). "
                    "Telegram: also chat_id (validated on Main)."
                ),
                "properties": {
                    "text": {
                        "type": "string",
                        "description": "Message body for send_message (or caption fallback).",
                    },
                    "path": {
                        "type": "string",
                        "description": "Absolute file path under workspace/ or data/static/.",
                    },
                    "media_id": {
                        "type": "string",
                        "description": "MediaStore id from media_tool / prior upload.",
                    },
                    "url": {
                        "type": "string",
                        "description": "Public http(s) URL of the file.",
                    },
                    "media_urls": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "List of public URLs (ui_desktop file send).",
                    },
                    "caption": {
                        "type": "string",
                        "description": "Optional caption for file sends.",
                    },
                    "chat_id": {
                        "type": "string",
                        "description": "Telegram chat id (required on Main for Telegram).",
                    },
                    "session_id": {
                        "type": "string",
                        "description": (
                            "ui_desktop chat session id from channel context "
                            "(prefer always for UI replies)."
                        ),
                    },
                },
            },
        },
        "required": ["operation"],
    }

    transport: Any = Field(default=None, exclude=True)
    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=30.0, exclude=True)
    # Filled from UI channel context / worker brief so send_* hit the right chat.
    default_ui_session_id: Optional[str] = Field(default=None, exclude=True)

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

        warn = _missing_send_params_warn(act, params)
        if warn:
            logger.warning("connector_tool soft warn (%s/%s): %s", cid, act, warn)

        params_out: Dict[str, Any] = dict(params or {})
        if cid == "ui_desktop" and self.default_ui_session_id:
            sid = params_out.get("session_id")
            if not (isinstance(sid, str) and sid.strip()):
                params_out["session_id"] = self.default_ui_session_id

        request_id = str(uuid.uuid4())
        message: Dict[str, Any] = {
            "request_id": request_id,
            "source": "connector_tool",
            "action": "connector_execute",
            "connector_id": cid,
            "connector_action": act,
            "params": params_out,
        }
        try:
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            err = f"Failed to reach Main: {exc}"
            if warn:
                err = f"{warn}\n{err}"
            return self.fail_response(err)

        if not isinstance(reply, dict):
            err = "Main returned a non-dict reply"
            if warn:
                err = f"{warn}\n{err}"
            return self.fail_response(err)
        if reply.get("status") != "success":
            err = reply.get("error") or "Main connector_execute failed"
            if warn:
                err = f"{warn}\nMain: {err}"
            return self.fail_response(err)
        payload: Dict[str, Any] = {
            "action": "connector_execute",
            "connector_id": cid,
            "connector_action": act,
            "request_id": request_id,
            "result": reply.get("result"),
        }
        if warn:
            payload["warn"] = warn
        return self.success_response(payload)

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
