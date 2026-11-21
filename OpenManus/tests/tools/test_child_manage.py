"""Tests for ChildManage + stub Main (Queue)."""

from __future__ import annotations

import json
import os
import queue
import sys
from pathlib import Path

import pytest

ORCHESTRA_ROOT = Path(__file__).resolve().parents[3]
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.stub_main import StubMain, write_worker_profile  # noqa: E402

from app.agent.manus import Manus  # noqa: E402
from app.tool.child_manage import ChildManage, ensure_browser_start_url  # noqa: E402


@pytest.fixture(autouse=True)
def _disable_browser_use(monkeypatch):
    monkeypatch.setenv("OPENMANUS_DISABLE_BROWSER_USE", "1")


@pytest.fixture
def queues():
    cmd = queue.Queue()
    reply = queue.Queue()
    return cmd, reply


@pytest.fixture
def agents_dir(tmp_path, monkeypatch):
    root = tmp_path / "agents"
    root.mkdir()
    monkeypatch.setattr("admin.stub_main.AGENTS_ROOT", root)
    monkeypatch.setattr("admin.main_service.AGENTS_ROOT", root)
    return root


@pytest.mark.asyncio
async def test_create_without_queues_has_no_child_manage():
    agent = await Manus.create()
    try:
        assert "child_manage" not in agent.available_tools.tool_map
        assert agent.agent_id == "manus"
    finally:
        await agent.cleanup()


@pytest.mark.asyncio
async def test_create_with_queues_adds_child_manage(queues):
    cmd, reply = queues
    agent = await Manus.create(cmd_queue=cmd, reply_queue=reply)
    try:
        assert "child_manage" in agent.available_tools.tool_map
        tool = agent.available_tools.get_tool("child_manage")
        assert isinstance(tool, ChildManage)
    finally:
        await agent.cleanup()


@pytest.mark.asyncio
async def test_stub_create_start_delete(queues, agents_dir):
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    try:
        agent = await Manus.create(cmd_queue=cmd, reply_queue=reply)
        try:
            cm = agent.available_tools.get_tool("child_manage")
            created = await cm.execute(
                action="create",
                agent_id="worker_test",
                environment={
                    "description": "Test worker",
                    "rules": "You are a test worker.",
                    "tools": ["terminate", "python_execute"],
                },
            )
            assert created.error is None, created.error
            assert (agents_dir / "worker_test" / "agent.json").is_file()
            assert (agents_dir / "worker_test" / "tools.json").is_file()
            assert (agents_dir / "worker_test" / "rules.md").is_file()

            data = json.loads(created.output)
            assert data["status"] == "success"

            deleted = await cm.execute(action="delete", agent_id="worker_test")
            assert deleted.error is None, deleted.error
            assert not (agents_dir / "worker_test").exists()
        finally:
            await agent.cleanup()
    finally:
        stub.stop()


@pytest.mark.asyncio
async def test_create_existing_profile_fails(queues, agents_dir):
    write_worker_profile(
        "exists",
        {
            "description": "x",
            "rules": "y",
            "tools": ["terminate"],
        },
    )
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    try:
        cm = ChildManage(cmd_queue=cmd, reply_queue=reply, timeout=5)
        result = await cm.execute(
            action="create",
            agent_id="exists",
            environment={
                "description": "x",
                "rules": "y",
                "tools": ["terminate"],
            },
        )
        assert result.error
        assert "already exists" in result.error.lower() or "exists" in result.error.lower()
    finally:
        stub.stop()


@pytest.mark.asyncio
async def test_list_workers_empty_and_after_create(queues, agents_dir):
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    try:
        cm = ChildManage(cmd_queue=cmd, reply_queue=reply, timeout=5)

        empty = await cm.execute(action="list_workers")
        assert empty.error is None, empty.error
        empty_data = json.loads(empty.output)
        assert empty_data["action"] == "list_workers"
        assert empty_data["status"] == "success"
        assert empty_data["workers"] == {}

        created = await cm.execute(
            action="create",
            agent_id="worker_list",
            environment={
                "description": "List test",
                "rules": "Be a worker.",
                "tools": ["terminate"],
            },
        )
        assert created.error is None, created.error

        listed = await cm.execute(action="list_workers")
        assert listed.error is None, listed.error
        data = json.loads(listed.output)
        assert data["workers"] == {"worker_list": "running"}

        await cm.execute(action="stop", agent_id="worker_list")
        after_stop = await cm.execute(action="list_workers")
        assert after_stop.error is None, after_stop.error
        assert json.loads(after_stop.output)["workers"] == {"worker_list": "stopped"}
    finally:
        stub.stop()


@pytest.mark.asyncio
async def test_list_workers_without_queues_fails():
    cm = ChildManage(timeout=1)
    result = await cm.execute(action="list_workers")
    assert result.error
    assert "main" in result.error.lower()


@pytest.mark.asyncio
async def test_start_requires_prompt(queues, agents_dir):
    write_worker_profile(
        "browser_like",
        {
            "description": "Browser",
            "rules": "Use browser MCP.",
            "tools": ["terminate"],
        },
    )
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    try:
        cm = ChildManage(cmd_queue=cmd, reply_queue=reply, timeout=5)
        missing = await cm.execute(action="start", agent_id="browser_like")
        assert missing.error
        assert "prompt" in missing.error.lower()

        blank = await cm.execute(
            action="start", agent_id="browser_like", prompt="   "
        )
        assert blank.error
        assert "prompt" in blank.error.lower()

        ok = await cm.execute(
            action="start",
            agent_id="browser_like",
            prompt="Open example.com. Origin: ui_desktop.",
        )
        assert ok.error is None, ok.error
        data = json.loads(ok.output)
        assert data["status"] == "success"
        assert data["agent_id"] == "browser_like"

        again = await cm.execute(
            action="start",
            agent_id="browser_like",
            prompt="Open example.com again. Origin: ui_desktop.",
        )
        assert again.error
        assert "already running" in again.error.lower()
    finally:
        stub.stop()


def test_ensure_browser_start_url_injects_google():
    out = ensure_browser_start_url(
        "Open Lewis Hamilton on Instagram. Origin: ui_desktop."
    )
    assert "https://www.google.com/search?q=" in out
    assert "Instagram" in out
    kept = ensure_browser_start_url(
        "Open https://www.instagram.com/lewishamilton Origin: ui_desktop."
    )
    assert "Start URL:" not in kept
    assert "instagram.com/lewishamilton" in kept


@pytest.mark.asyncio
async def test_browser_worker_start_injects_http_url(queues, agents_dir):
    write_worker_profile(
        "browser_worker",
        {
            "description": "Browser",
            "rules": "Use browser MCP.",
            "tools": ["terminate"],
        },
    )
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    try:
        cm = ChildManage(cmd_queue=cmd, reply_queue=reply, timeout=5)
        ok = await cm.execute(
            action="start",
            agent_id="browser_worker",
            prompt="Open Lewis Hamilton on Instagram. Origin: ui_desktop.",
        )
        assert ok.error is None, ok.error
        again = await cm.execute(
            action="start",
            agent_id="browser_worker",
            prompt="Open https://www.instagram.com/x Origin: ui_desktop.",
        )
        assert again.error
        assert "already running" in again.error.lower()
    finally:
        stub.stop()


@pytest.mark.asyncio
async def test_create_existing_hints_start(queues, agents_dir):
    write_worker_profile(
        "exists2",
        {
            "description": "x",
            "rules": "y",
            "tools": ["terminate"],
        },
    )
    cmd, reply = queues
    stub = StubMain(cmd, reply, dry_run=True)
    stub.start()
    try:
        cm = ChildManage(cmd_queue=cmd, reply_queue=reply, timeout=5)
        result = await cm.execute(
            action="create",
            agent_id="exists2",
            environment={
                "description": "x",
                "rules": "y",
                "tools": ["terminate"],
            },
        )
        assert result.error
        assert "start" in result.error.lower()
    finally:
        stub.stop()
