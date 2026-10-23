"""Persistent connector registry (metadata only; secrets live in Vault)."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from admin.connector_credentials import validate_oauth_metadata
from admin.connector_secrets import encode_secret_blob
from admin.notes_io import utc_now_iso
from admin.vault import Vault, connector_secret_ref

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONNECTORS_PATH = ORCHESTRA_ROOT / "data" / "connectors.json"

_ID_RE = re.compile(r"^[a-z0-9_]+$")
_AUTH_KINDS = frozenset({"oauth", "bot_token", "api_key"})
_STATUSES = frozenset({"active", "disabled", "error"})


@dataclass
class ConnectorRecord:
    connector_id: str
    type: str
    auth_kind: str
    action_whitelist: List[str]
    secret_ref: str
    capabilities: Dict[str, bool] = field(
        default_factory=lambda: {"tools": True, "inbound": False}
    )
    status: str = "active"
    display_name: Optional[str] = None
    oauth: Optional[Dict[str, Any]] = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "connector_id": self.connector_id,
            "type": self.type,
            "auth_kind": self.auth_kind,
            "action_whitelist": list(self.action_whitelist),
            "capabilities": dict(self.capabilities),
            "status": self.status,
            "display_name": self.display_name,
            "oauth": dict(self.oauth) if self.oauth else None,
            "secret_ref": self.secret_ref,
            "has_secret": True,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def validate_connector_id(connector_id: str) -> str:
    cid = (connector_id or "").strip()
    if not _ID_RE.match(cid):
        raise ValueError(
            "connector_id must match [a-z0-9_]+ (snake_case / digits / underscore)"
        )
    return cid


def validate_whitelist(actions: Any) -> List[str]:
    if not isinstance(actions, list) or not actions:
        raise ValueError("action_whitelist must be a non-empty list")
    out: List[str] = []
    for item in actions:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("action_whitelist entries must be non-empty strings")
        name = item.strip()
        if name in out:
            continue
        out.append(name)
    if not out:
        raise ValueError("action_whitelist must be a non-empty list")
    return out


class ConnectorRegistry:
    def __init__(
        self,
        vault: Vault,
        *,
        path: Optional[Path] = None,
    ):
        self.vault = vault
        self.path = Path(path) if path else DEFAULT_CONNECTORS_PATH
        self._lock = threading.Lock()
        self._items: Dict[str, ConnectorRecord] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        connectors = raw.get("connectors", [])
        if not isinstance(connectors, list):
            raise ValueError("connectors.json must contain a 'connectors' array")
        for item in connectors:
            if not isinstance(item, dict):
                continue
            oauth_raw = item.get("oauth")
            rec = ConnectorRecord(
                connector_id=item["connector_id"],
                type=item["type"],
                auth_kind=item["auth_kind"],
                action_whitelist=list(item.get("action_whitelist") or []),
                secret_ref=item["secret_ref"],
                capabilities=dict(
                    item.get("capabilities") or {"tools": True, "inbound": False}
                ),
                status=item.get("status") or "active",
                display_name=item.get("display_name"),
                oauth=dict(oauth_raw) if isinstance(oauth_raw, dict) else None,
                created_at=item.get("created_at") or utc_now_iso(),
                updated_at=item.get("updated_at") or utc_now_iso(),
            )
            self._items[rec.connector_id] = rec

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "connectors": [asdict(rec) for rec in self._items.values()],
        }
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def create(
        self,
        *,
        connector_id: str,
        type: str,
        auth_kind: str,
        action_whitelist: List[str],
        secret: str,
        capabilities: Optional[Dict[str, bool]] = None,
        display_name: Optional[str] = None,
        oauth: Optional[Dict[str, Any]] = None,
    ) -> ConnectorRecord:
        cid = validate_connector_id(connector_id)
        whitelist = validate_whitelist(action_whitelist)
        kind = (auth_kind or "").strip().lower()
        if kind not in _AUTH_KINDS:
            raise ValueError(
                f"auth_kind must be one of: {sorted(_AUTH_KINDS)}"
            )
        ctype = (type or "").strip()
        if not ctype:
            raise ValueError("type is required")

        oauth_meta: Optional[Dict[str, Any]] = None
        if kind == "oauth":
            oauth_meta = validate_oauth_metadata(oauth)
        elif oauth is not None:
            raise ValueError("oauth metadata is only allowed when auth_kind=oauth")

        vault_value = encode_secret_blob(kind, secret)

        caps = {
            "tools": True,
            "inbound": False,
            **(capabilities or {}),
        }
        caps = {
            "tools": bool(caps.get("tools", True)),
            "inbound": bool(caps.get("inbound", False)),
        }

        ref = connector_secret_ref(cid)
        with self._lock:
            if cid in self._items:
                raise ValueError(f"connector_id already exists: {cid}")
            self.vault.put(ref, vault_value)
            rec = ConnectorRecord(
                connector_id=cid,
                type=ctype,
                auth_kind=kind,
                action_whitelist=whitelist,
                secret_ref=ref,
                capabilities=caps,
                display_name=display_name,
                oauth=oauth_meta,
            )
            self._items[cid] = rec
            self._save()
            return rec

    def get(self, connector_id: str) -> Optional[ConnectorRecord]:
        with self._lock:
            return self._items.get(connector_id)

    def list(self) -> List[ConnectorRecord]:
        with self._lock:
            return list(self._items.values())

    def update(
        self,
        connector_id: str,
        *,
        action_whitelist: Optional[List[str]] = None,
        capabilities: Optional[Dict[str, bool]] = None,
        status: Optional[str] = None,
        display_name: Optional[str] = None,
        type: Optional[str] = None,
        oauth: Optional[Dict[str, Any]] = None,
    ) -> ConnectorRecord:
        with self._lock:
            rec = self._items.get(connector_id)
            if rec is None:
                raise KeyError(f"Unknown connector_id: {connector_id}")
            if action_whitelist is not None:
                rec.action_whitelist = validate_whitelist(action_whitelist)
            if capabilities is not None:
                rec.capabilities = {
                    "tools": bool(
                        capabilities.get("tools", rec.capabilities.get("tools", True))
                    ),
                    "inbound": bool(
                        capabilities.get(
                            "inbound", rec.capabilities.get("inbound", False)
                        )
                    ),
                }
            if status is not None:
                st = status.strip().lower()
                if st not in _STATUSES:
                    raise ValueError(f"status must be one of: {sorted(_STATUSES)}")
                rec.status = st
            if display_name is not None:
                rec.display_name = display_name
            if type is not None:
                t = type.strip()
                if not t:
                    raise ValueError("type cannot be empty")
                rec.type = t
            if oauth is not None:
                if rec.auth_kind != "oauth":
                    raise ValueError(
                        "oauth metadata is only allowed when auth_kind=oauth"
                    )
                rec.oauth = validate_oauth_metadata(oauth)
            rec.updated_at = utc_now_iso()
            self._save()
            return rec

    def set_secret(self, connector_id: str, secret: str) -> ConnectorRecord:
        with self._lock:
            rec = self._items.get(connector_id)
            if rec is None:
                raise KeyError(f"Unknown connector_id: {connector_id}")
            vault_value = encode_secret_blob(rec.auth_kind, secret)
            self.vault.put(rec.secret_ref, vault_value)
            rec.updated_at = utc_now_iso()
            self._save()
            return rec

    def put_secret_blob(self, connector_id: str, blob_json: str) -> ConnectorRecord:
        """Write an already-encoded JSON blob (OAuth refresh/callback)."""
        if not isinstance(blob_json, str) or not blob_json.strip():
            raise ValueError("blob_json is required")
        with self._lock:
            rec = self._items.get(connector_id)
            if rec is None:
                raise KeyError(f"Unknown connector_id: {connector_id}")
            self.vault.put(rec.secret_ref, blob_json.strip())
            rec.updated_at = utc_now_iso()
            self._save()
            return rec

    def delete(self, connector_id: str) -> None:
        with self._lock:
            rec = self._items.pop(connector_id, None)
            if rec is None:
                raise KeyError(f"Unknown connector_id: {connector_id}")
            try:
                self.vault.delete(rec.secret_ref)
            finally:
                self._save()

    def get_secret(self, connector_id: str) -> Optional[str]:
        """Internal use. Never expose via HTTP."""
        with self._lock:
            rec = self._items.get(connector_id)
            if rec is None:
                return None
            ref = rec.secret_ref
        return self.vault.get(ref)
