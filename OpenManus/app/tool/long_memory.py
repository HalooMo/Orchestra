"""LongMemory tool: per-agent persistent memory in Qdrant."""

from __future__ import annotations

import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Union
from urllib.parse import urlparse

from openai import AsyncOpenAI
from pydantic import Field
from qdrant_client import AsyncQdrantClient
from qdrant_client.http.exceptions import UnexpectedResponse
from qdrant_client.models import Distance, PointIdsList, PointStruct, VectorParams

from app.config import config
from app.tool.base import BaseTool, ToolResult


_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _is_loopback_qdrant_url(url: Optional[str]) -> bool:
    """True when Qdrant URL points at this machine (must not use HTTP_PROXY)."""
    if not url or not str(url).strip():
        return True
    try:
        host = (urlparse(str(url).strip()).hostname or "").lower()
    except Exception:
        return False
    return host in _LOOPBACK_HOSTS


def _qdrant_client_kwargs(url: Optional[str]) -> Dict[str, Any]:
    """Extra AsyncQdrantClient kwargs so local Qdrant bypasses system proxy.

    qdrant-client forwards unknown kwargs to httpx; trust_env=False stops
    HTTP_PROXY from hijacking localhost (empty 503). check_compatibility is
    off for loopback because the sync version probe uses bare httpx.get and
    still honors the proxy env.
    """
    if not _is_loopback_qdrant_url(url):
        return {}
    return {
        "trust_env": False,
        "check_compatibility": False,
    }


_LONG_MEMORY_DESCRIPTION = """Long-term memory backed by a per-agent Qdrant collection.
Use to remember facts, preferences, and learned knowledge across sessions.
Prefer metadata.title and metadata.summary on write/update so the auto-injected
index is readable; full text stays in content (fetch via get).
Actions:
- write: store content (optional id, metadata)
- search: semantic search by query
- list: index of entries (id + title/summary from metadata, no full content)
- get: fetch full content by id or ids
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


def build_index_text(entries: List[Dict[str, Any]], max_chars: int) -> str:
    """Format list entries into a system prompt index block."""
    lines = ["[LongMemory index]"]
    for entry in entries:
        display_id = str(entry.get("id") or "")
        if not display_id:
            continue
        parts = [display_id]
        title = entry.get("title")
        summary = entry.get("summary")
        if title:
            parts.append(str(title))
        if summary:
            parts.append(str(summary))
        lines.append(" | ".join(parts))
    text = "\n".join(lines)
    if max_chars > 0 and len(text) > max_chars:
        return text[: max(0, max_chars - 3)] + "..."
    return text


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
                "enum": ["write", "search", "list", "get", "update", "delete"],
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
                "description": "Point id for write/update/delete/get.",
            },
            "ids": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Multiple point ids for delete or get.",
            },
            "metadata": {
                "type": "object",
                "description": (
                    "Optional metadata. Prefer title and summary for the index."
                ),
            },
            "limit": {
                "type": "integer",
                "description": "Max results for search/list (search default 5).",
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
                **_qdrant_client_kwargs(settings.qdrant_url),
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
        limit: Optional[int] = None,
        **kwargs: Any,
    ) -> ToolResult:
        action = (action or "").strip().lower()
        try:
            if action == "write":
                return await self._write(content=content, id=id, metadata=metadata)
            if action == "search":
                return await self._search(query=query, limit=limit if limit is not None else 5)
            if action == "list":
                return await self._list(limit=limit)
            if action == "get":
                return await self._get(id=id, ids=ids)
            if action == "update":
                return await self._update(id=id, content=content, metadata=metadata)
            if action == "delete":
                return await self._delete(id=id, ids=ids)
            return self.fail_response(
                "Unknown action '{0}'. Use write, search, list, get, update, or delete.".format(
                    action
                )
            )
        except Exception as exc:  # noqa: BLE001 — surface tool errors to the agent
            return self.fail_response(f"LongMemory error: {exc}")

    def _display_id(self, point_id: Any, payload: Optional[Dict[str, Any]]) -> str:
        payload = payload or {}
        external = payload.get("external_id")
        if external:
            return str(external)
        return str(point_id)

    def _index_entry(self, point_id: Any, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        payload = payload or {}
        meta = payload.get("metadata") or {}
        if not isinstance(meta, dict):
            meta = {}
        entry: Dict[str, Any] = {"id": self._display_id(point_id, payload)}
        title = meta.get("title")
        summary = meta.get("summary")
        if title is not None and str(title).strip():
            entry["title"] = title
        if summary is not None and str(summary).strip():
            entry["summary"] = summary
        return entry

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
        return self.success_response(
            {
                "action": "write",
                "id": id or point_id,
            }
        )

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
                "id": self._display_id(hit.id, hit.payload),
                "score": hit.score,
                "content": (hit.payload or {}).get("content"),
                "metadata": (hit.payload or {}).get("metadata", {}),
            }
            for hit in response.points
        ]
        return self.success_response(
            {"action": "search", "count": len(results), "results": results}
        )

    async def _list(self, limit: Optional[int] = None) -> ToolResult:
        await self._ensure_collection()
        max_records = (
            int(limit)
            if limit is not None
            else int(config.long_memory.inject_max_records)
        )
        max_records = max(0, max_records)
        client = await self._get_client()
        name = self.collection_name()
        entries: List[Dict[str, Any]] = []
        offset = None
        while len(entries) < max_records:
            batch_size = min(100, max_records - len(entries))
            if batch_size <= 0:
                break
            records, offset = await client.scroll(
                collection_name=name,
                limit=batch_size,
                offset=offset,
                with_payload=True,
                with_vectors=False,
            )
            if not records:
                break
            for point in records:
                entries.append(self._index_entry(point.id, point.payload))
            if offset is None:
                break
        return self.success_response(
            {"action": "list", "count": len(entries), "entries": entries}
        )

    async def _get(
        self, id: Optional[str] = None, ids: Optional[List[str]] = None
    ) -> ToolResult:
        raw_ids: List[str] = list(ids or [])
        if id:
            raw_ids.append(id)
        if not raw_ids:
            return self.fail_response("get requires 'id' or 'ids'.")

        await self._ensure_collection()
        client = await self._get_client()
        name = self.collection_name()
        point_ids = [_normalize_point_id(i) for i in raw_ids]
        try:
            points = await client.retrieve(collection_name=name, ids=point_ids)
        except UnexpectedResponse as exc:
            return self.fail_response(f"Failed to retrieve points: {exc}")

        by_norm = {str(p.id): p for p in points}
        results = []
        missing = []
        for raw, norm in zip(raw_ids, point_ids):
            point = by_norm.get(norm)
            if point is None:
                missing.append(raw)
                continue
            payload = point.payload or {}
            results.append(
                {
                    "id": self._display_id(point.id, payload),
                    "content": payload.get("content"),
                    "metadata": payload.get("metadata") or {},
                }
            )
        payload_out: Dict[str, Any] = {
            "action": "get",
            "count": len(results),
            "results": results,
        }
        if missing:
            payload_out["missing"] = missing
        if not results:
            return self.fail_response(
                f"No points found for id(s): {', '.join(missing or raw_ids)}"
            )
        return self.success_response(payload_out)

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
        return self.success_response({"action": "update", "id": id})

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
            {"action": "delete", "ids": list(raw_ids)}
        )
