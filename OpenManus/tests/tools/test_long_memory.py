"""Tests for LongMemory tool (in-memory Qdrant + fake embeddings)."""

from __future__ import annotations

import hashlib
import json
import sys
import types
from pathlib import Path
from typing import List

import pytest
import pytest_asyncio
from qdrant_client import AsyncQdrantClient

from app.config import LongMemorySettings, config

# Avoid importing app.tool.__init__ (pulls optional deps like docker/bs4).
_tool_pkg = types.ModuleType("app.tool")
_tool_pkg.__path__ = [str(Path(__file__).resolve().parents[2] / "app" / "tool")]
sys.modules["app.tool"] = _tool_pkg

from app.tool.long_memory import LongMemory  # noqa: E402


VECTOR_SIZE = 32


async def _fake_embed(text: str) -> List[float]:
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    # Expand digest into a fixed-size pseudo-embedding.
    values = []
    seed = digest
    while len(values) < VECTOR_SIZE:
        seed = hashlib.sha256(seed).digest()
        values.extend(b / 255.0 for b in seed)
    return values[:VECTOR_SIZE]


@pytest.fixture
def long_memory_settings(monkeypatch):
    settings = LongMemorySettings(
        qdrant_url="http://localhost:6333",
        collection_prefix="agent_",
        vector_size=VECTOR_SIZE,
        embedding_model="fake-embed",
    )
    monkeypatch.setattr(config._config, "long_memory_config", settings)
    return settings


@pytest_asyncio.fixture
async def memory_tool(long_memory_settings):
    client = AsyncQdrantClient(location=":memory:")
    tool = LongMemory(
        agent_id="test_worker",
        client=client,
        embed_fn=_fake_embed,
    )
    return tool


def _parse(result) -> dict:
    assert result.error is None, result.error
    return json.loads(result.output)


@pytest.mark.asyncio
async def test_write_search_update_delete(memory_tool: LongMemory):
    written = _parse(
        await memory_tool.execute(
            action="write",
            content="User prefers dark mode in the IDE",
            metadata={"topic": "prefs"},
        )
    )
    assert written["action"] == "write"
    point_id = written["id"]

    searched = _parse(
        await memory_tool.execute(
            action="search",
            query="IDE theme preference",
            limit=3,
        )
    )
    assert searched["count"] >= 1
    assert searched["results"][0]["content"] == "User prefers dark mode in the IDE"
    assert searched["results"][0]["metadata"]["topic"] == "prefs"

    updated = _parse(
        await memory_tool.execute(
            action="update",
            id=point_id,
            content="User prefers light mode in the IDE",
            metadata={"topic": "prefs", "updated": True},
        )
    )
    assert updated["id"] == point_id

    searched_again = _parse(
        await memory_tool.execute(action="search", query="light mode IDE")
    )
    assert searched_again["results"][0]["content"] == "User prefers light mode in the IDE"
    assert searched_again["results"][0]["metadata"]["updated"] is True

    deleted = _parse(await memory_tool.execute(action="delete", id=point_id))
    assert point_id in deleted["ids"]

    empty = _parse(
        await memory_tool.execute(action="search", query="light mode IDE", limit=3)
    )
    assert empty["count"] == 0


@pytest.mark.asyncio
async def test_collection_isolated_per_agent(long_memory_settings):
    client = AsyncQdrantClient(location=":memory:")
    orch = LongMemory(agent_id="orchestrator", client=client, embed_fn=_fake_embed)
    worker = LongMemory(agent_id="medic", client=client, embed_fn=_fake_embed)

    await orch.execute(action="write", content="Orchestrator secret plan")
    await worker.execute(action="write", content="Patient allergy: penicillin")

    orch_hits = _parse(await orch.execute(action="search", query="secret plan"))
    worker_hits = _parse(await worker.execute(action="search", query="allergy"))

    assert any("Orchestrator" in (r["content"] or "") for r in orch_hits["results"])
    assert not any("Orchestrator" in (r["content"] or "") for r in worker_hits["results"])
    assert any("penicillin" in (r["content"] or "") for r in worker_hits["results"])


@pytest.mark.asyncio
async def test_validation_errors(memory_tool: LongMemory):
    missing_content = await memory_tool.execute(action="write")
    assert missing_content.error

    missing_query = await memory_tool.execute(action="search")
    assert missing_query.error

    bad_action = await memory_tool.execute(action="noop")
    assert bad_action.error
