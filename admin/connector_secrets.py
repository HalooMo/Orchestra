"""Vault secret blobs for connectors (JSON + legacy plain-string migration)."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional


def encode_secret_blob(auth_kind: str, secret: str) -> str:
    """Normalize create/rotate input into a JSON vault payload.

    Accepts:
    - plain string → wrapped by auth_kind
    - JSON object string → validated / merged for that auth_kind
    """
    kind = (auth_kind or "").strip().lower()
    raw = (secret or "").strip()
    if not raw:
        raise ValueError("secret is required (non-empty string)")

    parsed: Any = None
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError("secret looks like JSON but is invalid") from exc

    if isinstance(parsed, dict):
        return json.dumps(_normalize_blob(kind, parsed), ensure_ascii=False)

    if kind == "api_key":
        return json.dumps({"api_key": raw}, ensure_ascii=False)
    if kind == "bot_token":
        return json.dumps({"bot_token": raw}, ensure_ascii=False)
    if kind == "oauth":
        # Plain string = client_secret (tokens arrive via OAuth callback).
        return json.dumps({"client_secret": raw}, ensure_ascii=False)
    raise ValueError(f"Unsupported auth_kind for secret blob: {kind!r}")


def decode_secret_blob(raw: str, auth_kind: str) -> Dict[str, Any]:
    """Load vault value; migrate legacy plain strings."""
    kind = (auth_kind or "").strip().lower()
    text = raw if isinstance(raw, str) else ""
    if not text:
        raise ValueError("secret blob is empty")

    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict):
            return _normalize_blob(kind, data, require_complete=False)

    # Legacy plain string stored before step 4.
    if kind == "api_key":
        return {"api_key": text}
    if kind == "bot_token":
        return {"bot_token": text}
    if kind == "oauth":
        return {"client_secret": text}
    return {"value": text}


def _normalize_blob(
    auth_kind: str,
    data: Dict[str, Any],
    *,
    require_complete: bool = True,
) -> Dict[str, Any]:
    if auth_kind == "api_key":
        key = data.get("api_key") or data.get("value")
        if require_complete and (not isinstance(key, str) or not key.strip()):
            raise ValueError("api_key blob requires non-empty 'api_key'")
        out: Dict[str, Any] = {}
        if isinstance(key, str) and key.strip():
            out["api_key"] = key.strip()
        return out

    if auth_kind == "bot_token":
        tok = data.get("bot_token") or data.get("token") or data.get("value")
        if require_complete and (not isinstance(tok, str) or not tok.strip()):
            raise ValueError("bot_token blob requires non-empty 'bot_token'")
        out = {}
        if isinstance(tok, str) and tok.strip():
            out["bot_token"] = tok.strip()
        return out

    if auth_kind == "oauth":
        out = {}
        for field in ("client_secret", "refresh_token", "access_token", "expires_at"):
            val = data.get(field)
            if isinstance(val, str) and val.strip():
                out[field] = val.strip()
        if require_complete and "client_secret" not in out:
            raise ValueError("oauth blob requires non-empty 'client_secret'")
        return out

    raise ValueError(f"Unsupported auth_kind for secret blob: {auth_kind!r}")


def merge_oauth_blob(
    existing: Dict[str, Any],
    *,
    refresh_token: Optional[str] = None,
    access_token: Optional[str] = None,
    expires_at: Optional[str] = None,
    client_secret: Optional[str] = None,
) -> Dict[str, Any]:
    out = dict(existing)
    if client_secret:
        out["client_secret"] = client_secret.strip()
    if refresh_token:
        out["refresh_token"] = refresh_token.strip()
    if access_token:
        out["access_token"] = access_token.strip()
    if expires_at:
        out["expires_at"] = expires_at.strip()
    return out
