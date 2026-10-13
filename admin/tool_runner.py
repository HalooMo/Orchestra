"""Subprocess runner for TimeSpace run_tool notes (whitelist: python_execute)."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path
from typing import Any, Dict

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"

ALLOWED_TOOLS = frozenset({"python_execute"})


def _ensure_openmanus_path() -> None:
    path = str(OPENMANUS_ROOT)
    if path not in sys.path:
        sys.path.insert(0, path)


def build_tool(tool_name: str):
    _ensure_openmanus_path()
    if tool_name not in ALLOWED_TOOLS:
        raise ValueError(
            f"Tool '{tool_name}' is not allowed in runner. Allowed: {sorted(ALLOWED_TOOLS)}"
        )
    if tool_name == "python_execute":
        from app.tool.python_execute import PythonExecute

        return PythonExecute()
    raise ValueError(f"Unsupported tool: {tool_name}")


async def run_tool(tool_name: str, tool_args: Dict[str, Any]) -> Dict[str, Any]:
    tool = build_tool(tool_name)
    result = await tool.execute(**(tool_args or {}))
    if hasattr(result, "error") and result.error:
        return {"status": "failed", "error": str(result.error), "output": None}
    # PythonExecute returns dict, other tools may return ToolResult
    if isinstance(result, dict):
        ok = bool(result.get("success", True))
        return {
            "status": "success" if ok else "failed",
            "error": None if ok else str(result.get("observation")),
            "output": result,
        }
    return {"status": "success", "error": None, "output": str(result)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run a single whitelisted BaseTool")
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--tool-name", required=True)
    parser.add_argument("--args-json", default="{}")
    parser.add_argument("--result-file", required=True)
    args = parser.parse_args(argv)

    result_path = Path(args.result_file)
    payload: Dict[str, Any] = {
        "request_id": args.request_id,
        "status": "failed",
        "error": None,
        "output": None,
    }
    try:
        tool_args = json.loads(args.args_json or "{}")
        if not isinstance(tool_args, dict):
            raise ValueError("args-json must be a JSON object")
        outcome = asyncio.run(run_tool(args.tool_name, tool_args))
        payload.update(outcome)
        payload["request_id"] = args.request_id
    except Exception as exc:  # noqa: BLE001
        payload["status"] = "failed"
        payload["error"] = str(exc)

    result_path.parent.mkdir(parents=True, exist_ok=True)
    result_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return 0 if payload.get("status") == "success" else 1


if __name__ == "__main__":
    raise SystemExit(main())
