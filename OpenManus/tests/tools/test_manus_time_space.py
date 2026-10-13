"""TimeSpace is on default Manus; workers only if listed in profile tools.json."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = Path(__file__).resolve().parents[3]
for _root in (str(OPENMANUS_ROOT), str(ORCHESTRA_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)


@pytest.fixture(autouse=True)
def _disable_browser_use(monkeypatch):
    monkeypatch.setenv("OPENMANUS_DISABLE_BROWSER_USE", "1")


@pytest.mark.asyncio
async def test_default_manus_has_time_space():
    from app.agent.manus import Manus

    agent = await Manus.create()
    try:
        assert "time_space" in agent.available_tools.tool_map
    finally:
        await agent.cleanup()
