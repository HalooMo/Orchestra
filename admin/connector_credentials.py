"""Resolve connector credentials (api_key / bot_token / oauth refresh)."""

from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlencode

from admin.connector_secrets import decode_secret_blob, merge_oauth_blob
from admin.notes_io import utc_now_iso

# (connector_id, access_token, expires_at_epoch)
AccessCache = Dict[str, tuple[str, float]]

# Optional injectable for tests: (url, form_dict) -> response dict
TokenHttpPost = Callable[[str, Dict[str, str]], Dict[str, Any]]

DEFAULT_OAUTH_REDIRECT = "http://127.0.0.1:8000/v1/oauth/callback"
_SKEW_SECONDS = 60.0
_STATE_TTL_SECONDS = 600.0


@dataclass
class ResolvedCredentials:
    auth_kind: str
    token: str
    token_kind: str  # api_key | bot_token | access_token
    connector_id: str


@dataclass
class OAuthPendingState:
    connector_id: str
    created_at: float
    redirect_uri: str


class CredentialResolver:
    """In-process access-token cache + OAuth state for callbacks."""

    def __init__(
        self,
        *,
        http_post_form: Optional[TokenHttpPost] = None,
        default_redirect_uri: str = DEFAULT_OAUTH_REDIRECT,
    ) -> None:
        self._lock = threading.Lock()
        self._access_cache: AccessCache = {}
        self._oauth_states: Dict[str, OAuthPendingState] = {}
        self._http_post_form = http_post_form or default_http_post_form
        self.default_redirect_uri = default_redirect_uri.rstrip("/")

    def resolve(self, connectors: Any, connector_id: str) -> ResolvedCredentials:
        """Return a usable token; refresh OAuth when needed.

        On OAuth refresh failure sets connector status=error.
        """
        from admin.connector_registry import ConnectorRegistry

        regs: ConnectorRegistry = connectors
        cid = (connector_id or "").strip()
        rec = regs.get(cid)
        if rec is None:
            raise KeyError(f"Unknown connector_id: {cid}")

        raw = regs.get_secret(cid)
        if not raw:
            raise RuntimeError(f"Secret missing in vault for connector '{cid}'")
        blob = decode_secret_blob(raw, rec.auth_kind)

        if rec.auth_kind == "api_key":
            token = blob.get("api_key") or ""
            if not token:
                raise RuntimeError(f"api_key missing for connector '{cid}'")
            return ResolvedCredentials(
                auth_kind="api_key",
                token=token,
                token_kind="api_key",
                connector_id=cid,
            )

        if rec.auth_kind == "bot_token":
            token = blob.get("bot_token") or ""
            if not token:
                raise RuntimeError(f"bot_token missing for connector '{cid}'")
            return ResolvedCredentials(
                auth_kind="bot_token",
                token=token,
                token_kind="bot_token",
                connector_id=cid,
            )

        if rec.auth_kind == "oauth":
            return self._resolve_oauth(regs, cid, rec, blob)

        raise ValueError(f"Unsupported auth_kind: {rec.auth_kind}")

    def _resolve_oauth(
        self,
        regs: Any,
        cid: str,
        rec: Any,
        blob: Dict[str, Any],
    ) -> ResolvedCredentials:
        now = time.time()
        with self._lock:
            cached = self._access_cache.get(cid)
            if cached and cached[1] > now + 5:
                return ResolvedCredentials(
                    auth_kind="oauth",
                    token=cached[0],
                    token_kind="access_token",
                    connector_id=cid,
                )

        refresh = blob.get("refresh_token")
        client_secret = blob.get("client_secret")
        stored_access = blob.get("access_token")
        stored_expires = blob.get("expires_at")

        # Providers like Higgsfield MCP may omit refresh_token — use stored access.
        if not refresh:
            if isinstance(stored_access, str) and stored_access.strip():
                if self._access_not_expired(stored_expires, now):
                    access = stored_access.strip()
                    with self._lock:
                        self._access_cache[cid] = (access, now + 3600.0)
                    return ResolvedCredentials(
                        auth_kind="oauth",
                        token=access,
                        token_kind="access_token",
                        connector_id=cid,
                    )
            raise RuntimeError(
                f"OAuth connector '{cid}' needs re-auth "
                "(no refresh_token; complete /v1/oauth/callback again)"
            )
        if not client_secret:
            raise RuntimeError(f"OAuth connector '{cid}' missing client_secret")

        oauth_meta = getattr(rec, "oauth", None) or {}
        token_url = (oauth_meta.get("token_url") or "").strip()
        client_id = (oauth_meta.get("client_id") or "").strip()
        if not token_url or not client_id:
            raise RuntimeError(
                f"OAuth connector '{cid}' missing token_url/client_id in registry"
            )

        try:
            token_payload = self._http_post_form(
                token_url,
                {
                    "grant_type": "refresh_token",
                    "refresh_token": refresh,
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
            )
        except Exception as exc:
            try:
                regs.update(cid, status="error")
            except Exception:
                pass
            raise RuntimeError(f"OAuth refresh failed for '{cid}': {exc}") from exc

        access = token_payload.get("access_token")
        if not isinstance(access, str) or not access.strip():
            try:
                regs.update(cid, status="error")
            except Exception:
                pass
            raise RuntimeError(f"OAuth refresh for '{cid}' returned no access_token")

        access = access.strip()
        expires_in = token_payload.get("expires_in")
        try:
            ttl = float(expires_in) if expires_in is not None else 3600.0
        except (TypeError, ValueError):
            ttl = 3600.0
        expires_epoch = now + max(ttl - _SKEW_SECONDS, 30.0)
        expires_at = datetime.fromtimestamp(expires_epoch, tz=timezone.utc).replace(
            microsecond=0
        ).isoformat().replace("+00:00", "Z")

        new_refresh = token_payload.get("refresh_token")
        updated = merge_oauth_blob(
            blob,
            refresh_token=new_refresh if isinstance(new_refresh, str) else refresh,
            access_token=access,
            expires_at=expires_at,
        )
        regs.put_secret_blob(cid, json.dumps(updated, ensure_ascii=False))

        # Recover from error status after successful refresh.
        if rec.status == "error":
            try:
                regs.update(cid, status="active")
            except Exception:
                pass

        with self._lock:
            self._access_cache[cid] = (access, expires_epoch)

        return ResolvedCredentials(
            auth_kind="oauth",
            token=access,
            token_kind="access_token",
            connector_id=cid,
        )

    @staticmethod
    def _access_not_expired(expires_at: Any, now: float) -> bool:
        if not isinstance(expires_at, str) or not expires_at.strip():
            return True
        text = expires_at.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return True
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp() > now + 5.0

    def cache_access(
        self,
        connector_id: str,
        access_token: str,
        *,
        expires_in: Optional[float] = None,
    ) -> None:
        ttl = float(expires_in) if expires_in is not None else 3600.0
        expires_epoch = time.time() + max(ttl - _SKEW_SECONDS, 30.0)
        with self._lock:
            self._access_cache[connector_id] = (access_token.strip(), expires_epoch)

    def clear_access(self, connector_id: str) -> None:
        with self._lock:
            self._access_cache.pop(connector_id, None)

    def begin_oauth(
        self,
        connectors: Any,
        connector_id: str,
    ) -> Dict[str, str]:
        """Create CSRF state and return authorize URL fields."""
        cid = (connector_id or "").strip()
        rec = connectors.get(cid)
        if rec is None:
            raise KeyError(f"Unknown connector_id: {cid}")
        if rec.auth_kind != "oauth":
            raise ValueError(f"Connector '{cid}' is not auth_kind=oauth")
        oauth = rec.oauth or {}
        authorize_url = (oauth.get("authorize_url") or "").strip()
        client_id = (oauth.get("client_id") or "").strip()
        if not authorize_url or not client_id:
            raise ValueError("oauth.authorize_url and oauth.client_id are required")
        redirect_uri = (
            (oauth.get("redirect_uri") or "").strip() or self.default_redirect_uri
        )
        scopes = oauth.get("scopes") or []
        if isinstance(scopes, str):
            scope_str = scopes
        else:
            scope_str = " ".join(str(s) for s in scopes if str(s).strip())

        state = secrets.token_urlsafe(24)
        with self._lock:
            self._oauth_states[state] = OAuthPendingState(
                connector_id=cid,
                created_at=time.time(),
                redirect_uri=redirect_uri,
            )
            self._prune_states_unlocked()

        params = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
        }
        if scope_str:
            params["scope"] = scope_str
        sep = "&" if "?" in authorize_url else "?"
        url = f"{authorize_url}{sep}{urlencode(params)}"
        return {
            "connector_id": cid,
            "state": state,
            "redirect_uri": redirect_uri,
            "authorize_url": url,
        }

    def complete_oauth_callback(
        self,
        connectors: Any,
        *,
        code: str,
        state: str,
    ) -> Dict[str, Any]:
        """Exchange authorization code; store refresh_token in Vault."""
        code = (code or "").strip()
        state = (state or "").strip()
        if not code or not state:
            raise ValueError("code and state are required")

        with self._lock:
            self._prune_states_unlocked()
            pending = self._oauth_states.pop(state, None)
        if pending is None:
            raise ValueError("Invalid or expired OAuth state")

        cid = pending.connector_id
        rec = connectors.get(cid)
        if rec is None:
            raise KeyError(f"Unknown connector_id: {cid}")
        if rec.auth_kind != "oauth":
            raise ValueError(f"Connector '{cid}' is not auth_kind=oauth")

        oauth = rec.oauth or {}
        token_url = (oauth.get("token_url") or "").strip()
        client_id = (oauth.get("client_id") or "").strip()
        if not token_url or not client_id:
            raise ValueError("oauth.token_url and oauth.client_id are required")

        raw = connectors.get_secret(cid)
        if not raw:
            raise RuntimeError(f"Secret missing in vault for connector '{cid}'")
        blob = decode_secret_blob(raw, "oauth")
        client_secret = blob.get("client_secret")
        if not client_secret:
            raise RuntimeError(f"OAuth connector '{cid}' missing client_secret")

        try:
            token_payload = self._http_post_form(
                token_url,
                {
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": pending.redirect_uri,
                    "client_id": client_id,
                    "client_secret": client_secret,
                },
            )
        except Exception as exc:
            try:
                connectors.update(cid, status="error")
            except Exception:
                pass
            raise RuntimeError(f"OAuth token exchange failed for '{cid}': {exc}") from exc

        access = token_payload.get("access_token")
        refresh = token_payload.get("refresh_token")
        if not isinstance(access, str) or not access.strip():
            try:
                connectors.update(cid, status="error")
            except Exception:
                pass
            raise RuntimeError(f"OAuth callback for '{cid}' returned no access_token")
        refresh_val: Optional[str] = None
        if isinstance(refresh, str) and refresh.strip():
            refresh_val = refresh.strip()

        # Classic GitHub OAuth tokens omit expires_in and refresh_token —
        # leave expires_at unset so resolve keeps using stored access.
        expires_in = token_payload.get("expires_in")
        ttl: Optional[float] = None
        expires_at: Optional[str] = None
        if expires_in is not None:
            try:
                ttl = float(expires_in)
            except (TypeError, ValueError):
                ttl = 3600.0
            expires_at = (
                datetime.now(timezone.utc)
                + timedelta(seconds=max(ttl - _SKEW_SECONDS, 30.0))
            ).replace(microsecond=0).isoformat().replace("+00:00", "Z")

        updated = merge_oauth_blob(
            blob,
            refresh_token=refresh_val,
            access_token=access.strip(),
            expires_at=expires_at,
        )
        connectors.put_secret_blob(cid, json.dumps(updated, ensure_ascii=False))
        self.cache_access(cid, access.strip(), expires_in=ttl)
        if rec.status == "error":
            try:
                connectors.update(cid, status="active")
            except Exception:
                pass

        return {
            "connector_id": cid,
            "status": "success",
            "has_refresh_token": bool(refresh_val),
            "expires_at": expires_at,
            "completed_at": utc_now_iso(),
        }

    def _prune_states_unlocked(self) -> None:
        now = time.time()
        dead = [
            k
            for k, v in self._oauth_states.items()
            if now - v.created_at > _STATE_TTL_SECONDS
        ]
        for k in dead:
            self._oauth_states.pop(k, None)


def default_http_post_form(url: str, form: Dict[str, str]) -> Dict[str, Any]:
    data = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            # GitHub (and others) return form-urlencoded unless Accept is JSON.
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code} from token endpoint: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Token endpoint unreachable: {exc}") from exc

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Token endpoint returned non-JSON: {body[:200]}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("Token endpoint returned non-object JSON")
    if parsed.get("error"):
        raise RuntimeError(
            f"Token error: {parsed.get('error')} {parsed.get('error_description') or ''}"
        )
    return parsed


def validate_oauth_metadata(oauth: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not isinstance(oauth, dict):
        raise ValueError("oauth metadata object is required for auth_kind=oauth")
    authorize_url = str(oauth.get("authorize_url") or "").strip()
    token_url = str(oauth.get("token_url") or "").strip()
    client_id = str(oauth.get("client_id") or "").strip()
    if not authorize_url or not token_url or not client_id:
        raise ValueError(
            "oauth requires authorize_url, token_url, and client_id"
        )
    scopes = oauth.get("scopes") or []
    if isinstance(scopes, str):
        scope_list = [scopes] if scopes.strip() else []
    elif isinstance(scopes, list):
        scope_list = [str(s).strip() for s in scopes if str(s).strip()]
    else:
        raise ValueError("oauth.scopes must be a list or string")
    redirect_uri = str(oauth.get("redirect_uri") or "").strip() or DEFAULT_OAUTH_REDIRECT
    out: Dict[str, Any] = {
        "authorize_url": authorize_url,
        "token_url": token_url,
        "client_id": client_id,
        "scopes": scope_list,
        "redirect_uri": redirect_uri,
    }
    mcp_url = str(oauth.get("mcp_url") or "").strip()
    if mcp_url:
        out["mcp_url"] = mcp_url
    return out


__all__ = [
    "CredentialResolver",
    "ResolvedCredentials",
    "DEFAULT_OAUTH_REDIRECT",
    "validate_oauth_metadata",
    "default_http_post_form",
]
