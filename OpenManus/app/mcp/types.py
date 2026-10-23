"""Normalized MCP server definition (catalog + profile resolve)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass(frozen=True)
class McpServerDef:
    """Canonical MCP server config after catalog/profile merge."""

    id: str
    transport: str  # stdio | sse | remote
    endpoint: str = ""
    command: Optional[str] = None
    args: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    auth: str = "none"  # none | oauth | api_key
    connector_id: Optional[str] = None
    tool_prefix: bool = True
    enabled: bool = True
    tags: List[str] = field(default_factory=list)
    description: str = ""
    allow_tools: Optional[List[str]] = None
    source: str = "catalog"  # catalog | legacy
    alias: str = ""  # key in profile mcpServers (may differ from id)

    @property
    def is_remote(self) -> bool:
        return self.transport == "remote"

    @property
    def is_local(self) -> bool:
        return self.transport in {"stdio", "sse"}
