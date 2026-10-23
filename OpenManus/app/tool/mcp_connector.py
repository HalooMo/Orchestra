"""mcp_connector: agent calls remote MCP via Main (OAuth/streamable HTTP stay on Main)."""

from __future__ import annotations

import uuid
from typing import Any, Dict, List, Optional, Union

from pydantic import Field

from app.tool.base import BaseTool, ToolResult
from app.tool.main_transport import MainTransport, QueueTransport


_DESCRIPTION = (
    "Call remote MCP servers through Main (catalog/profile transport=remote). "
    "Secrets and OAuth stay on Main — this tool never sees tokens. "
    "Use operation=list for tools on connector_id+url from catalog/mcp.json. "
    "Use operation=execute with tool + arguments. "
    "Prefer url from your resolved profile (Main may override on mismatch). "
    "Results are text/URLs only — never send base64; use media_tool for files."
)


class McpConnector(BaseTool):
    name: str = "mcp_connector"
    description: str = _DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["list", "execute"],
                "description": "list = remote tools/list; execute = tools/call",
            },
            "connector_id": {
                "type": "string",
                "description": "Main connector id (e.g. higgsfield_main).",
            },
            "url": {
                "type": "string",
                "description": "Remote MCP URL from mcp.json (preferred over connector default).",
            },
            "tool": {
                "type": "string",
                "description": "Remote tool name (execute only).",
            },
            "arguments": {
                "type": "object",
                "description": "JSON arguments for the remote tool (execute only).",
            },
        },
        "required": ["operation", "connector_id"],
    }

    transport: Any = Field(default=None, exclude=True)
    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=300.0, exclude=True)
    remote_servers: List[Dict[str, Any]] = Field(default_factory=list, exclude=True)

    def bind_transport(self, transport: MainTransport) -> "McpConnector":
        self.transport = transport
        return self

    def bind_queues(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        timeout: float = 300.0,
    ) -> "McpConnector":
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.timeout = float(timeout)
        self.transport = QueueTransport(cmd_queue, reply_queue, timeout=timeout)
        return self

    def set_remote_servers(self, servers: Dict[str, Dict[str, Any]]) -> "McpConnector":
        """Keep transport/type=remote entries for default url/connector_id."""
        out: List[Dict[str, Any]] = []
        for server_id, cfg in (servers or {}).items():
            if not isinstance(cfg, dict):
                continue
            stype = (
                str(cfg.get("transport") or cfg.get("type") or "").strip().lower()
            )
            if stype not in {"remote", "http"}:
                continue
            endpoint = str(cfg.get("url") or cfg.get("endpoint") or "").strip()
            out.append(
                {
                    "server_id": server_id,
                    "connector_id": str(cfg.get("connector_id") or "").strip(),
                    "url": endpoint,
                }
            )
        self.remote_servers = out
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
                "mcp_connector needs Main transport. "
                "Start with --main-url or set [orchestra].main_url in config.toml "
                "(remote MCP unavailable without Main)."
            )
        return transport

    def _resolve_defaults(
        self, connector_id: Optional[str], url: Optional[str]
    ) -> tuple[str, str]:
        cid = (connector_id or "").strip()
        endpoint = (url or "").strip()
        if cid and endpoint:
            return cid, endpoint
        if len(self.remote_servers) == 1:
            only = self.remote_servers[0]
            cid = cid or only.get("connector_id") or ""
            endpoint = endpoint or only.get("url") or ""
            return cid, endpoint
        if cid and not endpoint:
            for item in self.remote_servers:
                if item.get("connector_id") == cid and item.get("url"):
                    return cid, item["url"]
        return cid, endpoint

    async def execute(
        self,
        operation: str = "list",
        connector_id: Optional[str] = None,
        url: Optional[str] = None,
        tool: Optional[str] = None,
        arguments: Optional[dict] = None,
        **kwargs: Any,
    ) -> ToolResult:
        op = (operation or "").strip().lower()
        if op not in ("list", "execute"):
            return self.fail_response("operation must be 'list' or 'execute'")

        need = self._need_transport()
        if isinstance(need, ToolResult):
            return need
        transport = need

        cid, endpoint = self._resolve_defaults(connector_id, url)
        if not cid:
            return self.fail_response(
                "connector_id is required (catalog/profile transport=remote)"
            )

        request_id = str(uuid.uuid4())
        if op == "list":
            message: Dict[str, Any] = {
                "request_id": request_id,
                "source": "mcp_connector",
                "action": "mcp_list",
                "connector_id": cid,
            }
            if endpoint:
                message["url"] = endpoint
        else:
            tool_name = (tool or "").strip()
            if not tool_name:
                return self.fail_response("tool is required for execute")
            if arguments is not None and not isinstance(arguments, dict):
                return self.fail_response("arguments must be an object")
            message = {
                "request_id": request_id,
                "source": "mcp_connector",
                "action": "mcp_execute",
                "connector_id": cid,
                "tool": tool_name,
                "arguments": arguments or {},
            }
            if endpoint:
                message["url"] = endpoint

        try:
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to reach Main: {exc}")

        if not isinstance(reply, dict):
            return self.fail_response("Main returned a non-dict reply")
        if reply.get("status") != "success":
            return self.fail_response(reply.get("error") or f"Main {op} failed")

        if op == "list":
            return self.success_response(
                {
                    "action": "mcp_list",
                    "request_id": request_id,
                    "connector_id": cid,
                    "url": reply.get("url") or endpoint,
                    "tools": reply.get("tools") or [],
                }
            )
        return self.success_response(
            {
                "action": "mcp_execute",
                "request_id": request_id,
                "connector_id": cid,
                "url": reply.get("url") or endpoint,
                "tool": tool,
                "result": reply.get("result"),
            }
        )
