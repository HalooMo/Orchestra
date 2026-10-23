"""ask_human must not block on stdin in daemon / non-TTY mode."""

from __future__ import annotations

import sys
import types
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

# Avoid importing app.tool.__init__ (optional search deps).
tool_pkg = types.ModuleType("app.tool")
tool_pkg.__path__ = [str(OPENMANUS_ROOT / "app" / "tool")]
sys.modules["app.tool"] = tool_pkg

from app.tool.base import BaseTool  # noqa: E402

tool_pkg.BaseTool = BaseTool

from app.tool.ask_human import AskHuman  # noqa: E402


@pytest.mark.asyncio
async def test_ask_human_daemon_env_does_not_block(monkeypatch):
    monkeypatch.setenv("ORCHESTRA_DAEMON", "1")

    def boom(*_a, **_k):
        raise AssertionError("input() must not be called in daemon mode")

    monkeypatch.setattr("builtins.input", boom)
    tool = AskHuman()
    out = await tool.execute(inquire="What is your name?")
    assert "ask_human unavailable" in out
    assert "What is your name?" in out
