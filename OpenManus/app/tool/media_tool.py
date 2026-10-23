"""media_tool: put local files into Main static store and resolve public URLs."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, Dict, Optional, Union

from pydantic import Field

from app.tool.base import BaseTool, ToolResult
from app.tool.main_transport import HttpTransport, MainTransport, QueueTransport


_DESCRIPTION = (
    "Store a local file in Main static media and get a public URL for MCP/connectors. "
    "operation=put_path copies a local file via Main; operation=url resolves media_id "
    "or filename to {url}. Pass that url in mcp_connector arguments — never base64. "
    "Needs Main (--main-url or [orchestra].main_url in config.toml)."
)


class MediaTool(BaseTool):
    name: str = "media_tool"
    description: str = _DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "operation": {
                "type": "string",
                "enum": ["put_path", "url"],
                "description": "put_path = upload local file; url = resolve id/filename",
            },
            "path": {
                "type": "string",
                "description": "Local filesystem path (put_path).",
            },
            "media_id": {
                "type": "string",
                "description": "media_id or static filename (url).",
            },
            "mime": {
                "type": "string",
                "description": "Optional mime override for put_path.",
            },
        },
        "required": ["operation"],
    }

    transport: Any = Field(default=None, exclude=True)
    cmd_queue: Any = Field(default=None, exclude=True)
    reply_queue: Any = Field(default=None, exclude=True)
    timeout: float = Field(default=120.0, exclude=True)
    main_url: Optional[str] = Field(default=None, exclude=True)
    auth_token: Optional[str] = Field(default=None, exclude=True)

    def bind_transport(self, transport: MainTransport) -> "MediaTool":
        self.transport = transport
        if isinstance(transport, HttpTransport):
            self.main_url = transport.base_url
            self.auth_token = transport.auth_token
            self.timeout = float(transport.timeout)
        return self

    def bind_queues(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        timeout: float = 120.0,
    ) -> "MediaTool":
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
                "media_tool needs Main transport. "
                "Start with --main-url or set [orchestra].main_url in config.toml."
            )
        return transport

    def _upload_multipart(self, path: Path, mime: Optional[str]) -> Dict[str, Any]:
        import httpx

        base = (self.main_url or "").rstrip("/")
        if not base:
            raise RuntimeError("main_url missing for multipart upload")
        headers = {}
        if self.auth_token:
            headers["Authorization"] = f"Bearer {self.auth_token}"
        content_type = mime or "application/octet-stream"
        with path.open("rb") as fh:
            files = {"file": (path.name, fh, content_type)}
            with httpx.Client(timeout=self.timeout, trust_env=False) as client:
                resp = client.post(
                    f"{base}/v1/media", headers=headers, files=files
                )
        if resp.status_code >= 400:
            raise RuntimeError(f"Main HTTP {resp.status_code}: {resp.text}")
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError("Main media upload returned non-object JSON")
        return data

    async def execute(
        self,
        operation: str = "put_path",
        path: Optional[str] = None,
        media_id: Optional[str] = None,
        mime: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolResult:
        op = (operation or "").strip().lower()
        if op not in ("put_path", "url"):
            return self.fail_response("operation must be 'put_path' or 'url'")

        need = self._need_transport()
        if isinstance(need, ToolResult):
            return need
        transport = need

        if op == "put_path":
            local = Path(str(path or "").strip())
            if not local.is_file():
                return self.fail_response(f"file not found: {local}")
            # Prefer HTTP multipart when talking to real Main.
            if isinstance(transport, HttpTransport) or self.main_url:
                try:
                    if not self.main_url and isinstance(transport, HttpTransport):
                        self.main_url = transport.base_url
                        self.auth_token = transport.auth_token
                    data = self._upload_multipart(local, mime)
                except Exception as exc:  # noqa: BLE001
                    return self.fail_response(f"upload failed: {exc}")
                if data.get("status") != "success":
                    return self.fail_response(
                        data.get("error") or data.get("detail") or "upload failed"
                    )
                return self.success_response(
                    {
                        "action": "media_put_path",
                        "media_id": data.get("media_id"),
                        "filename": data.get("filename"),
                        "url": data.get("url"),
                        "mime": data.get("mime"),
                        "size": data.get("size"),
                    }
                )

            request_id = str(uuid.uuid4())
            message: Dict[str, Any] = {
                "request_id": request_id,
                "source": "media_tool",
                "action": "media_put_path",
                "path": str(local.resolve()),
            }
            if mime:
                message["mime"] = mime
            try:
                reply = transport.request(message)
            except Exception as exc:  # noqa: BLE001
                return self.fail_response(f"Failed to reach Main: {exc}")
            if not isinstance(reply, dict) or reply.get("status") != "success":
                return self.fail_response(
                    (reply or {}).get("error") or "media_put_path failed"
                )
            return self.success_response(
                {
                    "action": "media_put_path",
                    "media_id": reply.get("media_id"),
                    "filename": reply.get("filename"),
                    "url": reply.get("url"),
                    "mime": reply.get("mime"),
                    "size": reply.get("size"),
                }
            )

        key = (media_id or "").strip()
        if not key:
            return self.fail_response("media_id is required for url")
        request_id = str(uuid.uuid4())
        message = {
            "request_id": request_id,
            "source": "media_tool",
            "action": "media_url",
            "media_id": key,
        }
        try:
            reply = transport.request(message)
        except Exception as exc:  # noqa: BLE001
            return self.fail_response(f"Failed to reach Main: {exc}")
        if not isinstance(reply, dict) or reply.get("status") != "success":
            return self.fail_response(
                (reply or {}).get("error") or "media_url failed"
            )
        return self.success_response(
            {
                "action": "media_url",
                "media_id": reply.get("media_id"),
                "filename": reply.get("filename"),
                "url": reply.get("url"),
                "mime": reply.get("mime"),
                "size": reply.get("size"),
            }
        )
