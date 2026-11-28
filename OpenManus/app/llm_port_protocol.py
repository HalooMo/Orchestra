"""TCP JSON-line protocol between LLM.ask* and llm_port.py."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Dict

from openai.types.chat import ChatCompletionMessage

MAX_PORT_FRAME = 64 * 1024 * 1024
FRAME_NEWLINE = b"\n"


class LLMPortError(Exception):
    """Local llm_port transport or payload error (not retried as an API blip)."""


def encode_frame(obj: Any) -> bytes:
    return (
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        + FRAME_NEWLINE
    )


def decode_frame(data: bytes) -> Any:
    raw = data[:-1] if data.endswith(FRAME_NEWLINE) else data
    if len(raw) > MAX_PORT_FRAME:
        raise LLMPortError("llm_port frame too large")
    return json.loads(raw.decode("utf-8"))


def message_to_obj(message: ChatCompletionMessage) -> Dict[str, Any]:
    if hasattr(message, "model_dump"):
        return message.model_dump(mode="json")
    return dict(message)


def message_from_obj(obj: Any) -> ChatCompletionMessage:
    if not isinstance(obj, dict):
        raise LLMPortError("llm_port reply must be a JSON object")
    if obj.get("error"):
        raise LLMPortError(str(obj["error"]))
    try:
        return ChatCompletionMessage.model_validate(obj)
    except Exception as exc:
        raise LLMPortError(f"invalid ChatCompletionMessage: {exc}") from exc


def request_to_openai_params(
    req: Dict[str, Any],
    *,
    default_model: str,
    default_max_tokens: int,
    default_temperature: float,
) -> Dict[str, Any]:
    op = req.get("op")
    if op not in ("ask", "ask_with_images", "ask_tool"):
        raise ValueError(f"unknown op: {op!r}")
    messages = req.get("messages")
    if not isinstance(messages, list):
        raise ValueError("messages must be a list")
    params: Dict[str, Any] = {
        "model": req.get("model") or default_model,
        "messages": messages,
        "stream": False,
    }
    if "max_completion_tokens" in req:
        params["max_completion_tokens"] = req["max_completion_tokens"]
    else:
        params["max_tokens"] = req.get("max_tokens", default_max_tokens)
        params["temperature"] = req.get("temperature", default_temperature)
    if op == "ask_tool":
        if req.get("tools") is not None:
            params["tools"] = req["tools"]
        if req.get("tool_choice") is not None:
            params["tool_choice"] = req["tool_choice"]
    return params


async def complete_via_port(
    host: str,
    port: int,
    payload: Dict[str, Any],
    timeout: int = 300,
) -> ChatCompletionMessage:
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, limit=MAX_PORT_FRAME),
            timeout=timeout,
        )
    except Exception as exc:
        raise LLMPortError(f"llm_port {host}:{port} unavailable: {exc}") from exc
    try:
        writer.write(encode_frame(payload))
        await writer.drain()
        data = await asyncio.wait_for(
            reader.readuntil(FRAME_NEWLINE),
            timeout=timeout,
        )
        return message_from_obj(decode_frame(data))
    except LLMPortError:
        raise
    except Exception as exc:
        raise LLMPortError(f"llm_port I/O failed: {exc}") from exc
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass
