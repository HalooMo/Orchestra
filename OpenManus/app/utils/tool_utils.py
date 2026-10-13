"""Helpers for normalizing tool names and arguments for LLM tool calling."""

import json
import re
from typing import Any, List, Union

from app.schema import Function, ToolCall

TOOL_NAME_PATTERN = re.compile(r"^[a-zA-Z0-9_-]+$")


def sanitize_tool_name(name: str) -> str:
    """Ensure tool name matches API pattern ^[a-zA-Z0-9_-]+$."""
    if not name:
        return name
    if "." in name:
        name = name.split(".", 1)[0]
    sanitized = re.sub(r"[^a-zA-Z0-9_-]", "_", name)
    sanitized = re.sub(r"_+", "_", sanitized).strip("_")
    return sanitized or "unknown_tool"


def normalize_tool_call(name: str, arguments: Union[str, dict, None]) -> tuple[str, str]:
    """
    Normalize tool name and arguments.

    Some models (e.g. o4-mini) return compound names like ``str_replace_editor.create``
    instead of tool ``str_replace_editor`` with ``command: create`` in arguments.
    """
    if isinstance(arguments, dict):
        args = arguments
    else:
        try:
            args = json.loads(arguments or "{}")
        except json.JSONDecodeError:
            args = {}

    if "." in name:
        base_name, subcommand = name.split(".", 1)
        if base_name == "str_replace_editor" and "command" not in args:
            args["command"] = subcommand
        name = base_name

    return sanitize_tool_name(name), json.dumps(args, ensure_ascii=False)


def normalize_raw_tool_calls(raw_calls: List[Any]) -> List[ToolCall]:
    """Convert LLM tool calls to normalized ToolCall models."""
    normalized: List[ToolCall] = []
    for call in raw_calls:
        fn = call.function
        name, args = normalize_tool_call(fn.name, fn.arguments)
        normalized.append(
            ToolCall(
                id=call.id,
                type=getattr(call, "type", None) or "function",
                function=Function(name=name, arguments=args),
            )
        )
    return normalized


def sanitize_message_tool_names(message: dict) -> dict:
    """Sanitize tool names inside a formatted message dict for API requests."""
    if message.get("role") == "tool" and message.get("name"):
        message["name"] = sanitize_tool_name(message["name"])

    if message.get("tool_calls"):
        for tool_call in message["tool_calls"]:
            fn = tool_call.get("function")
            if not fn or "name" not in fn:
                continue
            name, args = normalize_tool_call(fn["name"], fn.get("arguments", "{}"))
            fn["name"] = name
            fn["arguments"] = args

    return message
