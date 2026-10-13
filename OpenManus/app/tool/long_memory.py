"""LongMemory tool: per-agent persistent memory in Qdrant."""

from __future__ import annotations

import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union

from openai import AsyncOpenAI
from pydantic import Field
from qdrant_client import AsyncQdrantClient
from qdrant_client.http.exceptions import UnexpectedResponse
from qdrant_client.models import Distance, PointIdsList, PointStruct, VectorParams

from app.config import config
from app.tool.base import BaseTool, ToolResult


_LONG_MEMORY_DESCRIPTION = """Long-term memory backed by a per-agent Qdrant collection.
Use to remember facts, preferences, and learned knowledge across sessions.
Actions:
- write: store content (optional id, metadata)
- search: semantic search by query
- update: replace content/metadata for an existing id
- delete: remove one or more points by id
"""

EmbedFn = Callable[[str], Awaitable[List[float]]]
_NAMESPACE = uuid.UUID("a1b2c3d4-e5f6-7890-abcd-ef1234567890")


def _normalize_point_id(point_id: str) -> str:
    """Qdrant accepts UUID or int ids; map arbitrary strings to UUIDv5."""
    try:
        return str(uuid.UUID(point_id))
    except (ValueError, AttributeError, TypeError):
        return str(uuid.uuid5(_NAMESPACE, str(point_id)))


class LongMemory(BaseTool):
    """Read/write/update/delete long-term memory in Qdrant for one agent."""

    name: str = "long_memory"
    description: str = _LONG_MEMORY_DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": "Memory operation to perform.",
                "enum": ["write", "search", "update", "delete"],
            },
            "content": {
                "type": "string",
                "description": "Text to store (write) or replace (update).",
            },
            "query": {
                "type": "string",
                "description": "Search query for semantic retrieval.",
            },
            "id": {
                "type": "string",
                "description": "Point id for write/update/delete.",
            },
            "ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Multiple point ids for delete.",
            },
            "metadata": {
                "type": "object",
                "description": "Optional metadata dict stored with the point.",
            },
            "limit": {
                "type": "integer",
                "description": "Max results for search (default 5).",
            },
        },
        "required": ["action"],
    }

    agent_id: str = Field(
        default="default",
        description="Agent identity; maps to an isolated Qdrant collection.",
    )
    client: Optional[Any] = Field(default=None, exclude=True)
    embed_fn: Optional[Any] = Field(default=None, exclude=True)
    collection_ready: bool = Field(default=False, exclude=True)

    def collection_name(self) -> str:
        prefix = config.long_memory.collection_prefix
        safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in self.agent_id)
        return f"{prefix}{safe_id}"

    async def _get_client(self) -> AsyncQdrantClient:
        if self.client is None:
            settings = config.long_memory
            self.client = AsyncQdrantClient(
                url=settings.qdrant_url,
                api_key=settings.qdrant_api_key or None,
            )
        return self.client

    async def _embed(self, text: str) -> List[float]:
        if self.embed_fn is not None:
            return await self.embed_fn(text)

        llm = config.llm["default"]
        model = config.long_memory.embedding_model or llm.model
        openai_client = AsyncOpenAI(api_key=llm.api_key, base_url=llm.base_url)
        response = await openai_client.embeddings.create(model=model, input=text)
        return list(response.data[0].embedding)

    async def _ensure_collection(self) -> None:
        if self.collection_ready:
            return
        client = await self._get_client()
        name = self.collection_name()
        collections = await client.get_collections()
        exists = any(c.name == name for c in collections.collections)
        if not exists:
            await client.create_collection(
                collection_name=name,
                vectors_config=VectorParams(
                    size=config.long_memory.vector_size,
                    distance=Distance.COSINE,
                ),
            )
        self.collection_ready = True

    async def execute(
        self,
        action: str,
        content: Optional[str] = None,
        query: Optional[str] = None,
        id: Optional[str] = None,
        ids: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        limit: int = 5,
        **kwargs: Any,
    ) -> ToolResult:
        action = (action or "").strip().lower()
        try:
            if action == "write":
                return await self._write(content=content, id=id, metadata=metadata)
            if action == "search":
                return await self._search(query=query, limit=limit)
            if action == "update":
                return await self._update(id=id, content=content, metadata=metadata)
            if action == "delete":
                return await self._delete(id=id, ids=ids)
            return self.fail_response(
                f"Unknown action '{action}'. Use write, search, update, or delete."
            )
        except Exception as exc:  # noqa: BLE001 — surface tool errors to the agent
            return self.fail_response(f"LongMemory error: {exc}")

    async def _write(
        self,
        content: Optional[str],
        id: Optional[str],
        metadata: Optional[Dict[str, Any]],
    ) -> ToolResult:
        if not content:
            return self.fail_response("write requires 'content'.")
        await self._ensure_collection()
        point_id = _normalize_point_id(id) if id else str(uuid.uuid4())
        vector = await self._embed(content)
        payload: Dict[str, Any] = {
            "content": content,
            "metadata": metadata or {},
            "external_id": id,
        }
        client = await self._get_client()
        await client.upsert(
            collection_name=self.collection_name(),
            points=[PointStruct(id=point_id, vector=vector, payload=payload)],
        )
        return self.success_response({"action": "write", "id": point_id})

    async def _search(self, query: Optional[str], limit: int) -> ToolResult:
        if not query:
            return self.fail_response("search requires 'query'.")
        await self._ensure_collection()
        vector = await self._embed(query)
        client = await self._get_client()
        response = await client.query_points(
            collection_name=self.collection_name(),
            query=vector,
            limit=max(1, int(limit or 5)),
        )
        results = [
            {
                "id": str(hit.id),
                "score": hit.score,
                "content": (hit.payload or {}).get("content"),
                "metadata": (hit.payload or {}).get("metadata", {}),
            }
            for hit in response.points
        ]
        return self.success_response(
            {"action": "search", "count": len(results), "results": results}
        )

    async def _update(
        self,
        id: Optional[str],
        content: Optional[str],
        metadata: Optional[Dict[str, Any]],
    ) -> ToolResult:
        if not id:
            return self.fail_response("update requires 'id'.")
        if content is None and metadata is None:
            return self.fail_response("update requires 'content' and/or 'metadata'.")

        await self._ensure_collection()
        client = await self._get_client()
        name = self.collection_name()
        point_id = _normalize_point_id(id)

        existing_payload: Dict[str, Any] = {
            "content": "",
            "metadata": {},
            "external_id": id,
        }
        try:
            points = await client.retrieve(collection_name=name, ids=[point_id])
            if points and points[0].payload:
                existing_payload = {
                    "content": points[0].payload.get("content", ""),
                    "metadata": points[0].payload.get("metadata", {}) or {},
                    "external_id": points[0].payload.get("external_id", id),
                }
            elif not points:
                return self.fail_response(f"Point id '{id}' not found.")
        except UnexpectedResponse as exc:
            return self.fail_response(f"Failed to retrieve point '{id}': {exc}")

        new_content = content if content is not None else existing_payload["content"]
        new_metadata = (
            metadata if metadata is not None else existing_payload["metadata"]
        )
        if not new_content:
            return self.fail_response("update resulted in empty content.")

        vector = await self._embed(new_content)
        await client.upsert(
            collection_name=name,
            points=[
                PointStruct(
                    id=point_id,
                    vector=vector,
                    payload={
                        "content": new_content,
                        "metadata": new_metadata,
                        "external_id": existing_payload.get("external_id", id),
                    },
                )
            ],
        )
        return self.success_response({"action": "update", "id": point_id})

    async def _delete(
        self, id: Optional[str], ids: Optional[List[str]]
    ) -> ToolResult:
        raw_ids: List[str] = list(ids or [])
        if id:
            raw_ids.append(id)
        if not raw_ids:
            return self.fail_response("delete requires 'id' or 'ids'.")

        point_ids: List[Union[str, int]] = [_normalize_point_id(i) for i in raw_ids]
        await self._ensure_collection()
        client = await self._get_client()
        await client.delete(
            collection_name=self.collection_name(),
            points_selector=PointIdsList(points=point_ids),
        )
        return self.success_response(
            {"action": "delete", "ids": [str(i) for i in point_ids]}
        )
