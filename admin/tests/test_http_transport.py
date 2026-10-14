"""ChildManage / MainTool over HttpTransport + FastAPI TestClient."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ORCHESTRA_ROOT = Path(__file__).resolve().parents[2]
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"
for _root in (str(ORCHESTRA_ROOT), str(OPENMANUS_ROOT)):
    if _root not in sys.path:
        sys.path.insert(0, _root)

from admin.api import create_app  # noqa: E402
from app.tool.child_manage import ChildManage  # noqa: E402
from app.tool.main_tool import MainTool  # noqa: E402
from app.tool.main_transport import HttpTransport, resolve_main_transport  # noqa: E402
from app.tool.terminate import Terminate  # noqa: E402
from app.tool.tool_collection import ToolCollection  # noqa: E402


@pytest.fixture
def agents_dir(tmp_path, monkeypatch):
    root = tmp_path / "agents"
    root.mkdir()
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", root)
    monkeypatch.setattr("admin.stub_main.AGENTS_ROOT", root)
    return root


def test_resolve_prefers_http_over_queue():
    transport = resolve_main_transport(
        main_url="http://127.0.0.1:8000",
        cmd_queue=object(),
        reply_queue=object(),
    )
    assert isinstance(transport, HttpTransport)
    assert transport.base_url == "http://127.0.0.1:8000"


@pytest.mark.asyncio
async def test_child_manage_and_list_active_tools_via_http(agents_dir, tmp_path):
    notes = tmp_path / "notes.json"
    notes.write_text('{"notes": []}\n', encoding="utf-8")
    app = create_app(dry_run=True, notes_path=notes)

    with TestClient(app) as client:
        transport = HttpTransport("http://test", http_client=client, timeout=5)
        cm = ChildManage(transport=transport, timeout=5)
        created = await cm.execute(
            action="create",
            agent_id="http_cm_worker",
            environment={
                "description": "via http",
                "rules": "r",
                "tools": ["terminate"],
            },
        )
        assert created.error is None, created.error
        assert (agents_dir / "http_cm_worker" / "agent.json").is_file()

        listed = await cm.execute(action="list_workers")
        assert listed.error is None, listed.error
        data = json.loads(listed.output)
        assert data["workers"]["http_cm_worker"] == "running"

        collection = ToolCollection(Terminate())
        main = MainTool(agent_id="manus").bind(collection).bind_transport(transport)
        jobs = await main.execute(action="list_active_tools")
        assert jobs.error is None, jobs.error
        assert json.loads(jobs.output)["tools"] == {}
