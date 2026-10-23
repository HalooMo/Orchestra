"""Load mcp_catalog.json and resolve agents/{id}/mcp.json (ref + legacy)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Union

from app.mcp.types import McpServerDef

_OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = _OPENMANUS_ROOT.parent
DEFAULT_CATALOG_PATH = ORCHESTRA_ROOT / "data" / "mcp_catalog.json"

_SECRET_KEYS = frozenset(
    {
        "token",
        "api_key",
        "apikey",
        "client_secret",
        "access_token",
        "refresh_token",
        "password",
        "secret",
        "authorization",
    }
)

_LEGACY_SHAPE_KEYS = frozenset(
    {
        "type",
        "transport",
        "command",
        "url",
        "endpoint",
        "connector_id",
        "args",
        "auth",
    }
)


class McpCatalogError(ValueError):
    """Invalid catalog or profile MCP entry."""


def _agents_root() -> Path:
    return ORCHESTRA_ROOT / "agents"


def load_catalog(path: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Return catalog servers map (id → raw dict). Empty if file missing."""
    cfg_path = Path(path) if path else DEFAULT_CATALOG_PATH
    if not cfg_path.is_file():
        return {}
    with cfg_path.open(encoding="utf-8") as fh:
        doc = json.load(fh)
    if not isinstance(doc, dict):
        raise McpCatalogError(f"catalog root must be object: {cfg_path}")
    servers = doc.get("servers")
    if servers is None:
        raise McpCatalogError(f"catalog missing 'servers' object: {cfg_path}")
    if not isinstance(servers, dict):
        raise McpCatalogError(f"catalog 'servers' must be object: {cfg_path}")
    out: Dict[str, Dict[str, Any]] = {}
    for sid, raw in servers.items():
        if not isinstance(raw, dict):
            raise McpCatalogError(f"servers.{sid} must be object")
        validate_catalog_entry(str(sid), raw)
        out[str(sid)] = dict(raw)
    return out


def validate_catalog_entry(server_id: str, raw: Mapping[str, Any]) -> None:
    """Raise McpCatalogError if entry is invalid or contains secrets."""
    for key in raw:
        kl = str(key).lower()
        if kl in _SECRET_KEYS or kl.endswith("_secret") or kl.endswith("_token"):
            if kl in {"connector_id"}:
                continue
            raise McpCatalogError(
                f"servers.{server_id}: secret field {key!r} is not allowed in catalog"
            )

    transport = _canon_transport(
        raw.get("transport") or raw.get("type") or "",
        auth=str(raw.get("auth") or "none"),
    )
    if transport not in {"stdio", "sse", "remote"}:
        raise McpCatalogError(
            f"servers.{server_id}: invalid transport {transport!r} "
            "(use stdio|sse|remote)"
        )

    if transport == "stdio":
        if not str(raw.get("command") or "").strip():
            raise McpCatalogError(f"servers.{server_id}: stdio requires command")
    elif transport == "sse":
        if not _endpoint_of(raw):
            raise McpCatalogError(f"servers.{server_id}: sse requires endpoint/url")
    elif transport == "remote":
        if not _endpoint_of(raw):
            raise McpCatalogError(f"servers.{server_id}: remote requires endpoint/url")
        auth = str(raw.get("auth") or "none").strip().lower() or "none"
        if auth != "none" and not str(raw.get("connector_id") or "").strip():
            raise McpCatalogError(
                f"servers.{server_id}: remote with auth={auth!r} requires connector_id"
            )


def _endpoint_of(raw: Mapping[str, Any]) -> str:
    return str(raw.get("endpoint") or raw.get("url") or "").strip().rstrip("/")


def _canon_transport(raw_transport: str, *, auth: str) -> str:
    t = (raw_transport or "").strip().lower()
    if t == "http":
        # http + connector auth ⇒ remote (via Main); bare http kept as remote alias
        return "remote"
    if t in {"stdio", "sse", "remote"}:
        return t
    return t


def _has_legacy_shape(raw: Mapping[str, Any]) -> bool:
    return any(k in raw for k in _LEGACY_SHAPE_KEYS)


def normalize_entry(
    raw: Mapping[str, Any],
    *,
    id: str,
    alias: str = "",
    source: str = "catalog",
) -> McpServerDef:
    """Build McpServerDef from catalog or legacy profile entry."""
    validate_catalog_entry(id, raw)
    transport = _canon_transport(
        str(raw.get("transport") or raw.get("type") or ""),
        auth=str(raw.get("auth") or "none"),
    )
    endpoint = _endpoint_of(raw)
    auth = str(raw.get("auth") or "none").strip().lower() or "none"
    args_raw = raw.get("args") or []
    if not isinstance(args_raw, list):
        raise McpCatalogError(f"{id}: args must be a list")
    env_raw = raw.get("env") or {}
    if not isinstance(env_raw, dict):
        raise McpCatalogError(f"{id}: env must be an object")
    env: Dict[str, str] = {}
    env_from = raw.get("env_from") or []
    if env_from is not None and not isinstance(env_from, list):
        raise McpCatalogError(f"{id}: env_from must be a list")
    for name in env_from:
        key = str(name).strip()
        if not key:
            continue
        val = (os.getenv(key) or "").strip()
        if val:
            env[key] = val
    # Explicit env wins over env_from.
    env.update({str(k): str(v) for k, v in env_raw.items()})
    tags_raw = raw.get("tags") or []
    if not isinstance(tags_raw, list):
        raise McpCatalogError(f"{id}: tags must be a list")
    allow = raw.get("allow_tools")
    if allow is not None and not isinstance(allow, list):
        raise McpCatalogError(f"{id}: allow_tools must be a list")
    tool_prefix = raw.get("tool_prefix")
    if tool_prefix is None:
        tool_prefix = True
    enabled = raw.get("enabled")
    if enabled is None:
        enabled = True
    command = raw.get("command")
    return McpServerDef(
        id=str(raw.get("id") or id),
        transport=transport,
        endpoint=endpoint,
        command=str(command).strip() if command else None,
        args=[str(a) for a in args_raw],
        env=env,
        auth=auth,
        connector_id=(
            str(raw.get("connector_id")).strip()
            if raw.get("connector_id")
            else None
        ),
        tool_prefix=bool(tool_prefix),
        enabled=bool(enabled),
        tags=[str(t) for t in tags_raw],
        description=str(raw.get("description") or ""),
        allow_tools=[str(x) for x in allow] if isinstance(allow, list) else None,
        source=source,
        alias=alias or id,
    )


def server_def_to_legacy_dict(defn: McpServerDef) -> Dict[str, Any]:
    """Dict shape expected by manus / mcp_connector today (type + url + …)."""
    out: Dict[str, Any] = {
        "type": defn.transport,
        "transport": defn.transport,
        "auth": defn.auth,
        "tool_prefix": defn.tool_prefix,
        "enabled": defn.enabled,
        "id": defn.id,
        "source": defn.source,
    }
    if defn.endpoint:
        out["url"] = defn.endpoint
        out["endpoint"] = defn.endpoint
    if defn.command:
        out["command"] = defn.command
    if defn.args:
        out["args"] = list(defn.args)
    if defn.env:
        out["env"] = dict(defn.env)
    if defn.connector_id:
        out["connector_id"] = defn.connector_id
    if defn.tags:
        out["tags"] = list(defn.tags)
    if defn.description:
        out["description"] = defn.description
    if defn.allow_tools is not None:
        out["allow_tools"] = list(defn.allow_tools)
    return out


def resolve_mcp_servers(
    mcp_servers: Mapping[str, Any],
    *,
    catalog: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> Dict[str, McpServerDef]:
    """Resolve profile mcpServers (ref and/or legacy) → alias → McpServerDef.

    enabled:false entries are omitted (policy A).
    ref + legacy shape in one entry → error (policy A).
    """
    cat = dict(catalog) if catalog is not None else load_catalog()
    if not isinstance(mcp_servers, Mapping):
        raise McpCatalogError("mcpServers must be an object")

    resolved: Dict[str, McpServerDef] = {}
    for alias, raw in mcp_servers.items():
        alias_s = str(alias)
        if not isinstance(raw, dict):
            raise McpCatalogError(f"mcpServers.{alias_s} must be an object")

        has_ref = "ref" in raw and str(raw.get("ref") or "").strip()
        legacy = _has_legacy_shape(raw)
        if has_ref and legacy:
            raise McpCatalogError(
                f"mcpServers.{alias_s}: use either 'ref' or legacy fields, not both"
            )

        if has_ref:
            ref_id = str(raw["ref"]).strip()
            if ref_id not in cat:
                raise McpCatalogError(
                    f"mcpServers.{alias_s}: unknown MCP ref {ref_id!r}"
                )
            base = dict(cat[ref_id])
            # profile overrides
            for key in ("enabled", "tool_prefix", "allow_tools", "description"):
                if key in raw:
                    base[key] = raw[key]
            defn = normalize_entry(
                base, id=ref_id, alias=alias_s, source="catalog"
            )
        else:
            defn = normalize_entry(
                raw, id=alias_s, alias=alias_s, source="legacy"
            )

        if not defn.enabled:
            continue
        resolved[alias_s] = defn
    return resolved


def resolve_agent_mcp(
    agent_id: str,
    *,
    catalog_path: Optional[Path] = None,
    agents_root: Optional[Path] = None,
) -> Dict[str, McpServerDef]:
    """Load agents/{id}/mcp.json and resolve against catalog."""
    root = Path(agents_root) if agents_root else _agents_root()
    mcp_path = root / agent_id / "mcp.json"
    if not mcp_path.is_file():
        return {}
    data = json.loads(mcp_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise McpCatalogError(f"{mcp_path}: root must be object")
    raw = data.get("mcpServers") or {}
    if not isinstance(raw, dict):
        raise McpCatalogError(f"{mcp_path}: mcpServers must be an object")
    catalog = load_catalog(catalog_path)
    return resolve_mcp_servers(raw, catalog=catalog)


def resolved_as_legacy_map(
    resolved: Mapping[str, McpServerDef],
) -> Dict[str, Dict[str, Any]]:
    """alias → legacy dict for Manus.profile_mcp_servers / mcp_connector."""
    return {alias: server_def_to_legacy_dict(defn) for alias, defn in resolved.items()}


def remote_only_legacy_map(
    resolved: Mapping[str, McpServerDef],
) -> Dict[str, Dict[str, Any]]:
    return {
        alias: server_def_to_legacy_dict(defn)
        for alias, defn in resolved.items()
        if defn.is_remote
    }
