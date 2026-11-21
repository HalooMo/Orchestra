"""Orchestrator tool: get/set [orchestra].mode (work | train)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from pydantic import Field

from app.tool.base import BaseTool, ToolResult
from app.orchestra_mode import read_mode, write_mode


_DESCRIPTION = (
    "Режим оркестратора Orchestra: work (работа) или train (обучение). "
    "action=get_mode — текущее значение из config.toml. "
    "action=set_mode — записать mode=work|train (также работа|обучение). "
    "Смена действует на следующем шаге без рестарта. Только оркестратор."
)


class MyMode(BaseTool):
    name: str = "my_mode"
    description: str = _DESCRIPTION
    config_path: Optional[str] = Field(default=None, exclude=True)
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["get_mode", "set_mode"],
                "description": "get_mode or set_mode",
            },
            "mode": {
                "type": "string",
                "description": "Required for set_mode: work or train",
            },
        },
        "required": ["action"],
    }

    def _path(self) -> Optional[Path]:
        if self.config_path:
            return Path(self.config_path)
        return None

    async def execute(self, action: str = "", mode: str = "") -> ToolResult:
        act = (action or "").strip().lower()
        if act == "get_mode":
            return self.success_response({"mode": read_mode(self._path())})
        if act == "set_mode":
            try:
                value = write_mode(mode, self._path())
            except (ValueError, FileNotFoundError) as exc:
                return self.fail_response(str(exc))
            return self.success_response({"mode": value})
        return self.fail_response("action must be get_mode or set_mode")
