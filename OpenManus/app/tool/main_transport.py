"""Transports for talking to Main (Queue stub or FastAPI HTTP)."""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, Optional, Protocol


class MainTransport(Protocol):
    def request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """Send a command message and return Main's reply dict."""


class QueueTransport:
    """In-process Queue bridge used by StubMain tests."""

    def __init__(
        self,
        cmd_queue: Any,
        reply_queue: Any,
        *,
        timeout: float = 30.0,
    ):
        self.cmd_queue = cmd_queue
        self.reply_queue = reply_queue
        self.timeout = float(timeout)

    def request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        request_id = message.get("request_id") or str(uuid.uuid4())
        message = {**message, "request_id": request_id}
        self.cmd_queue.put(message)
        reply = self._wait_reply(request_id)
        if reply is None:
            return {
                "request_id": request_id,
                "status": "failed",
                "error": (
                    f"Timeout waiting for Main reply ({self.timeout}s) "
                    f"request_id={request_id}"
                ),
            }
        return reply

    def _wait_reply(self, request_id: str) -> Optional[Dict[str, Any]]:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                reply = self.reply_queue.get(timeout=0.2)
            except Exception:
                continue
            if not isinstance(reply, dict):
                continue
            if reply.get("request_id") == request_id:
                return reply
            try:
                self.reply_queue.put(reply)
            except Exception:
                pass
            time.sleep(0.05)
        return None


class HttpTransport:
    """HTTP client for POST {base_url}/v1/command."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 30.0,
        http_client: Any = None,
        auth_token: Optional[str] = None,
    ):
        self.base_url = str(base_url).rstrip("/")
        self.timeout = float(timeout)
        self._client = http_client
        if auth_token is None:
            try:
                from app.orchestra_settings import load_orchestra_settings

                auth_token = load_orchestra_settings().main_token
            except Exception:  # noqa: BLE001
                auth_token = None
        self.auth_token = auth_token

    def _headers(self) -> Dict[str, str]:
        if not self.auth_token:
            return {}
        return {"Authorization": f"Bearer {self.auth_token}"}

    def request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        request_id = message.get("request_id") or str(uuid.uuid4())
        message = {**message, "request_id": request_id}
        path = "/v1/command"
        headers = self._headers()
        try:
            if self._client is not None:
                resp = self._client.post(path, json=message, headers=headers)
            else:
                import httpx

                # trust_env=False: do not send localhost Main traffic through
                # system/HTTP_PROXY (that yields empty 503 on Windows).
                with httpx.Client(
                    base_url=self.base_url,
                    timeout=self.timeout,
                    trust_env=False,
                ) as client:
                    resp = client.post(path, json=message, headers=headers)
        except Exception as exc:  # noqa: BLE001
            return {
                "request_id": request_id,
                "status": "failed",
                "error": f"HTTP request to Main failed: {exc}",
            }

        if getattr(resp, "status_code", 500) >= 400:
            detail = None
            try:
                detail = resp.json()
            except Exception:
                detail = getattr(resp, "text", None)
            return {
                "request_id": request_id,
                "status": "failed",
                "error": f"Main HTTP {resp.status_code}: {detail}",
            }
        try:
            data = resp.json()
        except Exception as exc:  # noqa: BLE001
            return {
                "request_id": request_id,
                "status": "failed",
                "error": f"Invalid JSON from Main: {exc}",
            }
        if not isinstance(data, dict):
            return {
                "request_id": request_id,
                "status": "failed",
                "error": "Main reply is not a JSON object",
            }
        return data


def resolve_main_transport(
    *,
    main_url: Optional[str] = None,
    cmd_queue: Any = None,
    reply_queue: Any = None,
    timeout: float = 30.0,
    http_client: Any = None,
    auth_token: Optional[str] = None,
) -> Optional[MainTransport]:
    """Prefer HTTP when main_url is set; else Queue when both queues are present."""
    if main_url:
        return HttpTransport(
            main_url,
            timeout=timeout,
            http_client=http_client,
            auth_token=auth_token,
        )
    if cmd_queue is not None and reply_queue is not None:
        return QueueTransport(cmd_queue, reply_queue, timeout=timeout)
    return None
