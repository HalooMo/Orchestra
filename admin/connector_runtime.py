"""Execute connector actions (adapters). Credentials via CredentialResolver."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from pathlib import Path

from admin.connector_credentials import CredentialResolver, ResolvedCredentials
from admin.connector_registry import ConnectorRegistry
from admin.connector_secrets import decode_secret_blob
from admin.media_store import DEFAULT_STATIC_DIR, MediaStore
from admin.telegram_adapter import (
    TelegramHttpGet,
    TelegramHttpMultipart,
    TelegramHttpPost,
    enrich_metadata_with_telegram_file,
    new_webhook_secret,
    resolve_outbound_file_bytes,
    send_telegram_media,
    send_telegram_message,
    set_telegram_webhook,
)

_ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_WORKSPACE = _ORCHESTRA_ROOT / "OpenManus" / "workspace"

TELEGRAM_FILE_ACTIONS = (
    "send_document",
    "send_photo",
    "send_audio",
    "send_video",
)

# Same action names as Telegram — UI stores a downloadable media_urls entry.
UI_FILE_ACTIONS = TELEGRAM_FILE_ACTIONS

# Duplicated in OpenManus/app/tool/connector_tool.py — keep texts in sync.
_SEND_PARAMS_EXAMPLES = (
    "Examples: "
    'ui_desktop file → {"operation":"execute","connector_id":"ui_desktop",'
    '"action":"send_document","params":{"path":"<abs path under workspace>"}}; '
    'Telegram file → {"operation":"execute","connector_id":"<tg_id>",'
    '"action":"send_document","params":{"chat_id":"<id>","media_id":"<uuid>"}}.'
)


def _has_media_source(params: Dict[str, Any]) -> bool:
    urls = params.get("media_urls")
    if isinstance(urls, list) and any(str(u).strip() for u in urls):
        return True
    for key in ("media_id", "path", "url"):
        val = params.get(key)
        if val is not None and str(val).strip():
            return True
    return False


def _send_message_text_error() -> ValueError:
    return ValueError(
        "send_message requires non-empty params.text. " + _SEND_PARAMS_EXAMPLES
    )


def _file_send_media_error(action: str) -> ValueError:
    return ValueError(
        f"{action} requires params.media_id, path, url, or media_urls. "
        + _SEND_PARAMS_EXAMPLES
    )


_default_resolver = CredentialResolver()
_telegram_http: Optional[TelegramHttpPost] = None
_telegram_http_get: Optional[TelegramHttpGet] = None
_telegram_http_multipart: Optional[TelegramHttpMultipart] = None


def get_default_resolver() -> CredentialResolver:
    return _default_resolver


def set_telegram_http_post(fn: Optional[TelegramHttpPost]) -> None:
    """Inject Telegram HTTP POST for tests."""
    global _telegram_http
    _telegram_http = fn


def set_telegram_http_get(fn: Optional[TelegramHttpGet]) -> None:
    """Inject Telegram HTTP GET (file download) for tests."""
    global _telegram_http_get
    _telegram_http_get = fn


def set_telegram_http_multipart(fn: Optional[TelegramHttpMultipart]) -> None:
    """Inject Telegram multipart upload for tests."""
    global _telegram_http_multipart
    _telegram_http_multipart = fn


def telegram_file_sandbox_roots(
    *,
    workspace_root: Optional[Path] = None,
    static_root: Optional[Path] = None,
) -> list[Path]:
    return [
        Path(workspace_root) if workspace_root else _DEFAULT_WORKSPACE,
        Path(static_root) if static_root else DEFAULT_STATIC_DIR,
    ]


def prepare_telegram_inbound_file(
    connectors: ConnectorRegistry,
    *,
    connector_id: str,
    text: str,
    metadata: Dict[str, Any],
    media_store: MediaStore,
    public_base: str,
    workspace_dir: Path,
    resolver: Optional[CredentialResolver] = None,
) -> tuple[str, Dict[str, Any]]:
    """Download inbound Telegram file into MediaStore + workspace (step 1).

    Returns (task_text, metadata). On download failure keeps enqueueable text
    with an error suffix (6A).
    """
    if not metadata.get("telegram_file_id"):
        return text, metadata
    creds = (resolver or _default_resolver).resolve(connectors, connector_id)
    meta2, err = enrich_metadata_with_telegram_file(
        metadata,
        bot_token=creds.token,
        media_store=media_store,
        public_base=public_base,
        workspace_dir=workspace_dir,
        http_post=_telegram_http,
        http_get=_telegram_http_get,
    )
    if err:
        suffix = f"\n\n[Telegram file download failed: {err}]"
        return f"{text.rstrip()}{suffix}", meta2
    return text, meta2


def execute_connector_action(
    connectors: ConnectorRegistry,
    *,
    connector_id: str,
    action: str,
    params: Optional[Dict[str, Any]] = None,
    resolver: Optional[CredentialResolver] = None,
    chat_sessions: Any = None,
    inbound_dialogue: Any = None,
    media_store: Optional[MediaStore] = None,
    sandbox_roots: Optional[list[Path]] = None,
    public_base: Optional[str] = None,
) -> Dict[str, Any]:
    """Run a whitelisted action. Secrets stay inside Main."""
    cid = (connector_id or "").strip()
    act = (action or "").strip()
    if not cid:
        raise ValueError("connector_id is required")
    if not act:
        raise ValueError("action is required")

    rec = connectors.get(cid)
    if rec is None:
        raise KeyError(f"Unknown connector_id: {cid}")
    if rec.status != "active":
        raise PermissionError(f"Connector '{cid}' is {rec.status}")
    if not rec.capabilities.get("tools", True):
        raise PermissionError(f"Connector '{cid}' has tools capability disabled")
    if act not in rec.action_whitelist:
        raise PermissionError(
            f"Action '{act}' is not in whitelist for connector '{cid}'"
        )

    creds = (resolver or _default_resolver).resolve(connectors, cid)
    params = params if isinstance(params, dict) else {}
    return _dispatch_adapter(
        connectors,
        rec.type,
        act,
        params,
        creds,
        connector_id=cid,
        auth_kind=rec.auth_kind,
        chat_sessions=chat_sessions,
        inbound_dialogue=inbound_dialogue,
        media_store=media_store,
        sandbox_roots=sandbox_roots,
        public_base=public_base,
    )


def deliver_inbound_reply(
    connectors: ConnectorRegistry,
    *,
    connector_id: str,
    text: str,
    chat_id: Optional[str] = None,
    resolver: Optional[CredentialResolver] = None,
    inbound_dialogue: Any = None,
) -> Dict[str, Any]:
    """Auto-reply for inbound tasks. Always uses action send_message.

    Does not require capabilities.tools — this is Main delivery, not an agent tool call.
    Still requires send_message on the whitelist and an active connector.
    """
    cid = (connector_id or "").strip()
    if not cid:
        raise ValueError("connector_id is required")
    body = (text or "").strip()
    if not body:
        raise ValueError("reply text is required")

    rec = connectors.get(cid)
    if rec is None:
        raise KeyError(f"Unknown connector_id: {cid}")
    if rec.status != "active":
        raise PermissionError(f"Connector '{cid}' is {rec.status}")
    if "send_message" not in rec.action_whitelist:
        raise PermissionError(
            f"Action 'send_message' is not in whitelist for connector '{cid}'"
        )

    creds = (resolver or _default_resolver).resolve(connectors, cid)
    params: Dict[str, Any] = {"text": body}
    if chat_id is not None and str(chat_id).strip():
        params["chat_id"] = str(chat_id).strip()
    return _dispatch_adapter(
        connectors,
        rec.type,
        "send_message",
        params,
        creds,
        connector_id=cid,
        auth_kind=rec.auth_kind,
        chat_sessions=None,
        inbound_dialogue=inbound_dialogue,
    )


def _dispatch_adapter(
    connectors: ConnectorRegistry,
    connector_type: str,
    action: str,
    params: Dict[str, Any],
    credentials: ResolvedCredentials,
    *,
    connector_id: str,
    auth_kind: str,
    chat_sessions: Any = None,
    inbound_dialogue: Any = None,
    media_store: Optional[MediaStore] = None,
    sandbox_roots: Optional[list[Path]] = None,
    public_base: Optional[str] = None,
) -> Dict[str, Any]:
    ctype = (connector_type or "").strip().lower()

    # Telegram Bot API
    if ctype in {"telegram", "telegram_bot"}:
        return _telegram_action(
            connectors,
            action=action,
            params=params,
            credentials=credentials,
            connector_id=connector_id,
            auth_kind=auth_kind,
            connector_type=connector_type,
            media_store=media_store,
            sandbox_roots=sandbox_roots,
            inbound_dialogue=inbound_dialogue,
        )

    # Electron / desktop Orchestra Agent UI (local chat sessions).
    if ctype in {"desktop_ui", "orchestra_ui"}:
        return _ui_action(
            action=action,
            params=params,
            credentials=credentials,
            connector_id=connector_id,
            auth_kind=auth_kind,
            connector_type=connector_type,
            chat_sessions=chat_sessions,
            media_store=media_store,
            sandbox_roots=sandbox_roots,
            public_base=public_base,
        )
    # Generic stubs (non-telegram). Never return credential values.
    if action == "echo":
        return {
            "action": "echo",
            "connector_id": connector_id,
            "type": connector_type,
            "auth_kind": auth_kind,
            "token_kind": credentials.token_kind,
            "params": params,
            "secret_present": True,
        }
    if action == "send_message":
        text = params.get("text")
        if text is None:
            text = params.get("message")
        if not isinstance(text, str) or not text.strip():
            raise _send_message_text_error()
        return {
            "action": "send_message",
            "connector_id": connector_id,
            "type": connector_type,
            "auth_kind": auth_kind,
            "token_kind": credentials.token_kind,
            "text": text.strip(),
            "secret_present": True,
            "delivered": True,
        }
    if action == "whoami":
        return {
            "action": "whoami",
            "connector_id": connector_id,
            "type": connector_type,
            "auth_kind": auth_kind,
            "token_kind": credentials.token_kind,
            "authenticated": True,
            "secret_present": True,
        }
    raise NotImplementedError(
        f"No adapter for action '{action}' on connector type '{connector_type}'"
    )


def _resolve_ui_media_urls(
    params: Dict[str, Any],
    *,
    media_store: Optional[MediaStore],
    sandbox_roots: Optional[list[Path]],
    public_base: str,
) -> list[str]:
    """Resolve media_id|path|url (or media_urls list) → public http(s) URLs."""
    store = media_store or MediaStore()
    roots = sandbox_roots or telegram_file_sandbox_roots()
    base = (public_base or "").rstrip("/") or "http://127.0.0.1:8000"

    explicit = params.get("media_urls")
    if isinstance(explicit, list) and explicit:
        return [str(u).strip() for u in explicit if str(u).strip()]

    mid = params.get("media_id")
    path = params.get("path")
    url = params.get("url")
    if mid is None and path is None and url is None:
        return []

    # Prefer existing MediaStore URL for media_id; otherwise materialize bytes.
    if mid is not None and str(mid).strip() and path is None and url is None:
        rec = store.resolve(str(mid).strip())
        if rec is None:
            raise FileNotFoundError(f"Unknown media_id: {mid}")
        return [rec.public_url(base)]

    data, filename, mime = resolve_outbound_file_bytes(
        media_id=str(mid).strip() if mid is not None else None,
        path=str(path).strip() if path is not None else None,
        url=str(url).strip() if url is not None else None,
        media_store=store,
        sandbox_roots=roots,
        http_get=_telegram_http_get,
    )
    # Materialize into /static so Electron can download via public URL.
    rec = store.put_bytes(
        data, mime=mime or "application/octet-stream", original_name=filename
    )
    return [rec.public_url(base)]


def _ui_action(
    *,
    action: str,
    params: Dict[str, Any],
    credentials: ResolvedCredentials,
    connector_id: str,
    auth_kind: str,
    connector_type: str,
    chat_sessions: Any,
    media_store: Optional[MediaStore] = None,
    sandbox_roots: Optional[list[Path]] = None,
    public_base: Optional[str] = None,
) -> Dict[str, Any]:
    if chat_sessions is None:
        raise RuntimeError(
            "desktop_ui connector requires ChatSessionRegistry on Main"
        )
    sid_raw = params.get("session_id")
    session_id = (
        str(sid_raw).strip()
        if sid_raw is not None and str(sid_raw).strip()
        else None
    )
    meta_base = {
        "connector_id": connector_id,
        "type": connector_type,
        "auth_kind": auth_kind,
        "token_kind": credentials.token_kind,
        "secret_present": True,
        "delivered": True,
    }

    if action == "send_message":
        text = params.get("text")
        if text is None:
            text = params.get("message")
        if not isinstance(text, str) or not text.strip():
            raise _send_message_text_error()
        session = chat_sessions.append_assistant(
            text.strip(),
            session_id=session_id,
        )
        last = session.messages[-1] if session.messages else None
        return {
            "action": "send_message",
            "session_id": session.session_id,
            "message_id": getattr(last, "message_id", None),
            **meta_base,
        }

    if action in UI_FILE_ACTIONS:
        if not _has_media_source(params):
            raise _file_send_media_error(action)
        urls = _resolve_ui_media_urls(
            params,
            media_store=media_store,
            sandbox_roots=sandbox_roots,
            public_base=public_base or "http://127.0.0.1:8000",
        )
        if not urls:
            raise _file_send_media_error(action)
        caption = params.get("caption")
        if caption is None:
            caption = params.get("text") or params.get("message")
        text = str(caption).strip() if caption is not None else ""
        session = chat_sessions.append_assistant(
            text,
            session_id=session_id,
            media_urls=urls,
        )
        last = session.messages[-1] if session.messages else None
        return {
            "action": action,
            "session_id": session.session_id,
            "message_id": getattr(last, "message_id", None),
            "media_urls": urls,
            **meta_base,
        }

    raise NotImplementedError(
        f"No adapter for action '{action}' on connector type '{connector_type}' "
        f"(supported: send_message, {', '.join(UI_FILE_ACTIONS)})"
    )


def _telegram_action(
    connectors: ConnectorRegistry,
    *,
    action: str,
    params: Dict[str, Any],
    credentials: ResolvedCredentials,
    connector_id: str,
    auth_kind: str,
    connector_type: str,
    media_store: Optional[MediaStore] = None,
    sandbox_roots: Optional[list[Path]] = None,
    inbound_dialogue: Any = None,
) -> Dict[str, Any]:
    token = credentials.token
    http = _telegram_http
    meta_base = {
        "connector_id": connector_id,
        "type": connector_type,
        "auth_kind": auth_kind,
        "token_kind": credentials.token_kind,
        "secret_present": True,
    }

    if action == "send_message":
        text = params.get("text")
        if text is None:
            text = params.get("message")
        chat_id = params.get("chat_id")
        if chat_id is None:
            raise ValueError("telegram send_message requires params.chat_id")
        if not isinstance(text, str) or not text.strip():
            raise _send_message_text_error()
        body = text.strip()
        out = send_telegram_message(
            token,
            chat_id=str(chat_id),
            text=body,
            http_post=http,
        )
        out.update(meta_base)
        if inbound_dialogue is not None:
            try:
                inbound_dialogue.append(
                    connector_id,
                    str(chat_id),
                    role="assistant",
                    content=body,
                )
            except Exception:
                pass
        return out

    if action in TELEGRAM_FILE_ACTIONS:
        chat_id = params.get("chat_id")
        if chat_id is None:
            raise ValueError(f"telegram {action} requires params.chat_id")
        if not _has_media_source(params):
            raise _file_send_media_error(action)
        store = media_store or MediaStore()
        roots = sandbox_roots or telegram_file_sandbox_roots()
        data, filename, mime = resolve_outbound_file_bytes(
            media_id=(
                str(params["media_id"]).strip()
                if params.get("media_id") is not None
                else None
            ),
            path=(
                str(params["path"]).strip()
                if params.get("path") is not None
                else None
            ),
            url=(
                str(params["url"]).strip()
                if params.get("url") is not None
                else None
            ),
            media_store=store,
            sandbox_roots=roots,
            http_get=_telegram_http_get,
        )
        caption = params.get("caption")
        out = send_telegram_media(
            token,
            action=action,
            chat_id=str(chat_id),
            data=data,
            filename=filename,
            mime=mime,
            caption=str(caption) if caption is not None else None,
            http_multipart=_telegram_http_multipart,
        )
        out.update(meta_base)
        return out

    if action == "set_webhook":
        url = params.get("url")
        if not isinstance(url, str) or not url.strip():
            raise ValueError("set_webhook requires params.url")
        # Persist / reuse webhook secret in vault blob.
        raw = connectors.get_secret(connector_id)
        if not raw:
            raise RuntimeError(f"Secret missing for connector '{connector_id}'")
        blob = decode_secret_blob(raw, "bot_token")
        # decode_secret_blob for bot_token only keeps bot_token — need full JSON merge.
        try:
            full = json.loads(raw) if raw.startswith("{") else {"bot_token": raw}
        except json.JSONDecodeError:
            full = {"bot_token": raw}
        if not isinstance(full, dict):
            full = {"bot_token": token}
        secret = full.get("webhook_secret")
        if not isinstance(secret, str) or len(secret.strip()) < 8:
            secret = new_webhook_secret()
            full["webhook_secret"] = secret
            full["bot_token"] = full.get("bot_token") or token
            connectors.put_secret_blob(
                connector_id, json.dumps(full, ensure_ascii=False)
            )
        else:
            secret = secret.strip()

        out = set_telegram_webhook(
            token,
            url=url.strip(),
            secret_token=secret,
            http_post=http,
        )
        out.update(meta_base)
        out["webhook_secret_set"] = True
        return out

    if action == "echo":
        return {
            "action": "echo",
            "params": params,
            **meta_base,
        }

    raise NotImplementedError(
        f"No telegram adapter for action '{action}' "
        f"(supported: send_message, {', '.join(TELEGRAM_FILE_ACTIONS)}, "
        f"set_webhook, echo)"
    )


def get_telegram_webhook_secret(
    connectors: ConnectorRegistry, connector_id: str
) -> Optional[str]:
    raw = connectors.get_secret(connector_id)
    if not raw:
        return None
    try:
        data = json.loads(raw) if raw.startswith("{") else None
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    secret = data.get("webhook_secret")
    if isinstance(secret, str) and secret.strip():
        return secret.strip()
    return None


def register_telegram_webhook(
    connectors: ConnectorRegistry,
    *,
    connector_id: str,
    url: str,
    resolver: Optional[CredentialResolver] = None,
) -> Dict[str, Any]:
    """Ops helper: ensure webhook_secret in Vault and call Telegram setWebhook."""
    cid = (connector_id or "").strip()
    rec = connectors.get(cid)
    if rec is None:
        raise KeyError(f"Unknown connector_id: {cid}")
    if rec.status != "active":
        raise PermissionError(f"Connector '{cid}' is {rec.status}")
    creds = (resolver or _default_resolver).resolve(connectors, cid)
    raw = connectors.get_secret(cid) or ""
    try:
        full = json.loads(raw) if raw.startswith("{") else {"bot_token": raw}
    except json.JSONDecodeError:
        full = {"bot_token": creds.token}
    if not isinstance(full, dict):
        full = {"bot_token": creds.token}
    secret = full.get("webhook_secret")
    if not isinstance(secret, str) or len(secret.strip()) < 8:
        secret = new_webhook_secret()
        full["webhook_secret"] = secret
        full["bot_token"] = full.get("bot_token") or creds.token
        connectors.put_secret_blob(cid, json.dumps(full, ensure_ascii=False))
    else:
        secret = secret.strip()

    out = set_telegram_webhook(
        creds.token,
        url=url.strip(),
        secret_token=secret,
        http_post=_telegram_http,
    )
    out.update(
        {
            "connector_id": cid,
            "secret_present": True,
            "webhook_secret_set": True,
        }
    )
    return out
