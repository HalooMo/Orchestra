"""Telegram Bot API adapter (sendMessage, setWebhook, getFile) + Update parsing."""

from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

from admin.media_store import MediaStore, mime_allowed

logger = logging.getLogger(__name__)

# (url, json_body) -> response dict
TelegramHttpPost = Callable[[str, Dict[str, Any]], Dict[str, Any]]
# url -> raw bytes
TelegramHttpGet = Callable[[str], bytes]

# Bot API getFile download limit (bots).
TELEGRAM_MAX_DOWNLOAD_BYTES = 20 * 1024 * 1024

_SAFE_WORKSPACE_NAME = re.compile(r"[^a-zA-Z0-9._-]+")


def default_telegram_http_post(url: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Telegram unreachable: {exc}") from exc

    try:
        parsed = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Telegram returned non-JSON: {body[:200]}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("Telegram returned non-object JSON")
    if not parsed.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {parsed.get('description') or parsed}"
        )
    return parsed


def default_telegram_http_get(url: str) -> bytes:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Telegram unreachable: {exc}") from exc


def _pick_photo(sizes: list) -> Optional[Dict[str, Any]]:
    best: Optional[Dict[str, Any]] = None
    best_size = -1
    for item in sizes:
        if not isinstance(item, dict) or not item.get("file_id"):
            continue
        try:
            sz = int(item.get("file_size") or 0)
        except (TypeError, ValueError):
            sz = 0
        if sz >= best_size:
            best = item
            best_size = sz
    return best


def _extract_file_payload(msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Return file descriptor dict or None if message has no supported attachment."""
    doc = msg.get("document")
    if isinstance(doc, dict) and doc.get("file_id"):
        name = doc.get("file_name")
        return {
            "kind": "document",
            "file_id": str(doc["file_id"]),
            "file_name": str(name).strip() if name else None,
            "mime_type": (
                str(doc.get("mime_type")).strip()
                if doc.get("mime_type")
                else "application/octet-stream"
            ),
            "file_size": doc.get("file_size"),
        }

    photos = msg.get("photo")
    if isinstance(photos, list) and photos:
        best = _pick_photo(photos)
        if best is not None:
            return {
                "kind": "photo",
                "file_id": str(best["file_id"]),
                "file_name": None,
                "mime_type": "image/jpeg",
                "file_size": best.get("file_size"),
            }

    for kind, key, default_mime in (
        ("audio", "audio", "audio/mpeg"),
        ("video", "video", "video/mp4"),
        ("voice", "voice", "audio/ogg"),
    ):
        blob = msg.get(key)
        if isinstance(blob, dict) and blob.get("file_id"):
            name = blob.get("file_name")
            mime = blob.get("mime_type")
            return {
                "kind": kind,
                "file_id": str(blob["file_id"]),
                "file_name": str(name).strip() if name else None,
                "mime_type": (
                    str(mime).strip() if mime else default_mime
                ),
                "file_size": blob.get("file_size"),
            }
    return None


def _synthetic_file_text(file_info: Dict[str, Any]) -> str:
    kind = str(file_info.get("kind") or "file")
    name = file_info.get("file_name")
    if isinstance(name, str) and name.strip():
        return f"[Telegram {kind}] {name.strip()}"
    return f"[Telegram {kind}]"


def parse_telegram_update(update: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any]]:
    """Extract text + chat_id (+ optional file meta) from a raw Telegram Update.

    Returns (text, chat_id, metadata).
    Raises ValueError for unsupported updates (sticker, media_group, …).
    """
    if not isinstance(update, dict):
        raise ValueError("Telegram Update must be an object")

    msg = (
        update.get("message")
        or update.get("edited_message")
        or update.get("channel_post")
        or update.get("edited_channel_post")
    )
    if not isinstance(msg, dict):
        raise ValueError("Telegram Update has no message/channel_post")

    if msg.get("media_group_id") is not None:
        raise ValueError("media_group not supported in v1")

    chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
    chat_id = chat.get("id")
    if chat_id is None:
        raise ValueError("Telegram message has no chat.id")
    chat_id_str = str(chat_id)

    file_info = _extract_file_payload(msg)

    text = msg.get("text")
    if text is None:
        text = msg.get("caption")
    if isinstance(text, str) and text.strip():
        text_out = text.strip()
    elif file_info is not None:
        text_out = _synthetic_file_text(file_info)
    else:
        raise ValueError("Telegram message has no text/caption/file")

    meta: Dict[str, Any] = {
        "chat_id": chat_id_str,
        "telegram_update_id": update.get("update_id"),
        "telegram_message_id": msg.get("message_id"),
        "telegram_chat_type": chat.get("type"),
    }
    from_user = msg.get("from")
    if isinstance(from_user, dict) and from_user.get("id") is not None:
        meta["telegram_from_id"] = str(from_user.get("id"))
        if from_user.get("username"):
            meta["telegram_from_username"] = str(from_user.get("username"))

    if file_info is not None:
        meta["telegram_file_id"] = file_info["file_id"]
        meta["telegram_file_kind"] = file_info["kind"]
        if file_info.get("file_name"):
            meta["telegram_file_name"] = file_info["file_name"]
        if file_info.get("mime_type"):
            meta["telegram_mime"] = file_info["mime_type"]
        if file_info.get("file_size") is not None:
            meta["telegram_file_size"] = file_info["file_size"]

    return text_out, chat_id_str, meta


def telegram_api_url(bot_token: str, method: str) -> str:
    token = (bot_token or "").strip()
    meth = (method or "").strip().lstrip("/")
    if not token:
        raise ValueError("bot_token is required")
    if not meth:
        raise ValueError("Telegram method is required")
    return f"https://api.telegram.org/bot{token}/{meth}"


def telegram_file_url(bot_token: str, file_path: str) -> str:
    token = (bot_token or "").strip()
    path = (file_path or "").strip().lstrip("/")
    if not token or not path:
        raise ValueError("bot_token and file_path are required")
    return f"https://api.telegram.org/file/bot{token}/{path}"


def get_telegram_file(
    bot_token: str,
    file_id: str,
    *,
    http_post: Optional[TelegramHttpPost] = None,
) -> Dict[str, Any]:
    """Call getFile; returns Telegram result (file_path, file_size, …)."""
    fid = (file_id or "").strip()
    if not fid:
        raise ValueError("file_id is required")
    post = http_post or default_telegram_http_post
    parsed = post(
        telegram_api_url(bot_token, "getFile"),
        {"file_id": fid},
    )
    result = parsed.get("result")
    if not isinstance(result, dict) or not result.get("file_path"):
        raise RuntimeError(f"getFile missing file_path: {parsed}")
    return result


def download_telegram_file(
    bot_token: str,
    file_path: str,
    *,
    http_get: Optional[TelegramHttpGet] = None,
) -> bytes:
    getter = http_get or default_telegram_http_get
    data = getter(telegram_file_url(bot_token, file_path))
    if not data:
        raise RuntimeError("Telegram file download returned empty body")
    if len(data) > TELEGRAM_MAX_DOWNLOAD_BYTES:
        raise RuntimeError(
            f"Telegram file too large ({len(data)} bytes); "
            f"max is {TELEGRAM_MAX_DOWNLOAD_BYTES}"
        )
    return data


def _safe_workspace_name(name: str, media_id: str, mime: str) -> str:
    raw = (name or "").strip() or f"{media_id}"
    cleaned = _SAFE_WORKSPACE_NAME.sub("_", raw).strip("._") or media_id
    if "." not in cleaned:
        import mimetypes

        ext = mimetypes.guess_extension((mime or "").split(";")[0].strip()) or ""
        if ext == ".jpe":
            ext = ".jpg"
        cleaned = f"{cleaned}{ext}"
    if len(cleaned) > 180:
        cleaned = cleaned[-180:]
    return f"{media_id}_{cleaned}"


def ingest_telegram_file(
    *,
    bot_token: str,
    file_id: str,
    mime_type: str,
    file_name: Optional[str],
    media_store: MediaStore,
    public_base: str,
    workspace_dir: Path,
    declared_size: Optional[int] = None,
    http_post: Optional[TelegramHttpPost] = None,
    http_get: Optional[TelegramHttpGet] = None,
) -> Dict[str, Any]:
    """Download file_id → MediaStore + workspace/telegram copy.

    Returns dict with media_id, media_urls, media_workspace_path, …
    """
    if declared_size is not None:
        try:
            sz = int(declared_size)
        except (TypeError, ValueError):
            sz = 0
        if sz > TELEGRAM_MAX_DOWNLOAD_BYTES:
            raise RuntimeError(
                f"Telegram file too large ({sz} bytes); "
                f"max is {TELEGRAM_MAX_DOWNLOAD_BYTES}"
            )

    info = get_telegram_file(bot_token, file_id, http_post=http_post)
    remote_path = str(info["file_path"])
    remote_size = info.get("file_size")
    if remote_size is not None:
        try:
            if int(remote_size) > TELEGRAM_MAX_DOWNLOAD_BYTES:
                raise RuntimeError(
                    f"Telegram file too large ({remote_size} bytes); "
                    f"max is {TELEGRAM_MAX_DOWNLOAD_BYTES}"
                )
        except (TypeError, ValueError):
            pass

    data = download_telegram_file(
        bot_token, remote_path, http_get=http_get
    )
    mime = (mime_type or "application/octet-stream").strip()
    if not mime_allowed(mime):
        mime = "application/octet-stream"

    record = media_store.put_bytes(
        data,
        mime=mime,
        original_name=file_name or "",
    )
    url = record.public_url(public_base)

    ws_root = Path(workspace_dir)
    ws_root.mkdir(parents=True, exist_ok=True)
    ws_name = _safe_workspace_name(
        file_name or record.filename, record.media_id, record.mime
    )
    ws_path = ws_root / ws_name
    shutil.copy2(record.path, ws_path)

    return {
        "media_id": record.media_id,
        "media_urls": [url],
        "media_workspace_path": str(ws_path.resolve()),
        "filename": record.filename,
        "mime": record.mime,
        "size": record.size,
    }


def enrich_metadata_with_telegram_file(
    meta: Dict[str, Any],
    *,
    bot_token: str,
    media_store: MediaStore,
    public_base: str,
    workspace_dir: Path,
    http_post: Optional[TelegramHttpPost] = None,
    http_get: Optional[TelegramHttpGet] = None,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """If meta has telegram_file_id, download and merge media fields.

    Returns (updated_meta, error_message_or_None).
    On failure meta gains telegram_file_error; caller may append to task text.
    """
    out = dict(meta)
    file_id = out.get("telegram_file_id")
    if not isinstance(file_id, str) or not file_id.strip():
        return out, None
    try:
        ingested = ingest_telegram_file(
            bot_token=bot_token,
            file_id=file_id.strip(),
            mime_type=str(out.get("telegram_mime") or "application/octet-stream"),
            file_name=(
                str(out["telegram_file_name"])
                if out.get("telegram_file_name")
                else None
            ),
            media_store=media_store,
            public_base=public_base,
            workspace_dir=workspace_dir,
            declared_size=out.get("telegram_file_size"),
            http_post=http_post,
            http_get=http_get,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Telegram file ingest failed: %s", exc)
        err = str(exc)
        out["telegram_file_error"] = err
        return out, err

    out["media_id"] = ingested["media_id"]
    out["media_urls"] = list(ingested["media_urls"])
    out["media_workspace_path"] = ingested["media_workspace_path"]
    return out, None


def send_telegram_message(
    bot_token: str,
    *,
    chat_id: str,
    text: str,
    http_post: Optional[TelegramHttpPost] = None,
) -> Dict[str, Any]:
    cid = str(chat_id).strip()
    body = (text or "").strip()
    if not cid:
        raise ValueError("chat_id is required")
    if not body:
        raise ValueError("text is required")
    post = http_post or default_telegram_http_post
    result = post(
        telegram_api_url(bot_token, "sendMessage"),
        {"chat_id": cid, "text": body},
    )
    return {
        "action": "send_message",
        "chat_id": cid,
        "delivered": True,
        "telegram": result.get("result"),
    }


def set_telegram_webhook(
    bot_token: str,
    *,
    url: str,
    secret_token: str,
    http_post: Optional[TelegramHttpPost] = None,
) -> Dict[str, Any]:
    hook = (url or "").strip()
    secret = (secret_token or "").strip()
    if not hook:
        raise ValueError("webhook url is required")
    if not secret or len(secret) < 8:
        raise ValueError("webhook secret_token must be at least 8 characters")
    if len(secret) > 256:
        raise ValueError("webhook secret_token must be at most 256 characters")
    post = http_post or default_telegram_http_post
    result = post(
        telegram_api_url(bot_token, "setWebhook"),
        {
            "url": hook,
            "secret_token": secret,
            "allowed_updates": ["message", "edited_message"],
            "drop_pending_updates": False,
        },
    )
    return {
        "action": "set_webhook",
        "url": hook,
        "telegram": result.get("result"),
        "ok": True,
    }


def new_webhook_secret() -> str:
    return secrets.token_urlsafe(32)


# --- Outbound media (step 2) ---

TELEGRAM_MAX_UPLOAD_BYTES = 50 * 1024 * 1024

# (url, form_fields, file_field, filename, data, content_type) -> API JSON
TelegramHttpMultipart = Callable[
    [str, Dict[str, str], str, str, bytes, str],
    Dict[str, Any],
]

_SEND_MEDIA_METHODS = {
    "send_document": ("sendDocument", "document"),
    "send_photo": ("sendPhoto", "photo"),
    "send_audio": ("sendAudio", "audio"),
    "send_video": ("sendVideo", "video"),
}


def encode_multipart_form(
    fields: Dict[str, str],
    *,
    file_field: str,
    filename: str,
    data: bytes,
    content_type: str = "application/octet-stream",
) -> Tuple[bytes, str]:
    boundary = f"----OrchestraBoundary{secrets.token_hex(16)}"
    chunks: list[bytes] = []
    for key, value in fields.items():
        chunks.append(f"--{boundary}\r\n".encode("utf-8"))
        chunks.append(
            f'Content-Disposition: form-data; name="{key}"\r\n\r\n'.encode("utf-8")
        )
        chunks.append(str(value).encode("utf-8"))
        chunks.append(b"\r\n")
    safe_name = (filename or "file").replace('"', "_")
    ctype = (content_type or "application/octet-stream").strip()
    chunks.append(f"--{boundary}\r\n".encode("utf-8"))
    chunks.append(
        (
            f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{safe_name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(data)
    chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def default_telegram_http_multipart(
    url: str,
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    data: bytes,
    content_type: str = "application/octet-stream",
) -> Dict[str, Any]:
    body, ctype = encode_multipart_form(
        fields,
        file_field=file_field,
        filename=filename,
        data=data,
        content_type=content_type,
    )
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={"Content-Type": ctype},
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Telegram unreachable: {exc}") from exc
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Telegram returned non-JSON: {raw[:200]}") from exc
    if not isinstance(parsed, dict):
        raise RuntimeError("Telegram returned non-object JSON")
    if not parsed.get("ok"):
        raise RuntimeError(
            f"Telegram API error: {parsed.get('description') or parsed}"
        )
    return parsed


def _is_under_roots(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            resolved.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def resolve_outbound_file_bytes(
    *,
    media_id: Optional[str] = None,
    path: Optional[str] = None,
    url: Optional[str] = None,
    media_store: Optional[MediaStore] = None,
    sandbox_roots: Optional[list[Path]] = None,
    http_get: Optional[TelegramHttpGet] = None,
) -> Tuple[bytes, str, str]:
    """Resolve media_id | path | url → (bytes, filename, mime).

    path must sit under sandbox_roots (workspace + data/static).
    url is downloaded onto Main then uploaded (2A).
    """
    mid = (media_id or "").strip()
    path_s = (path or "").strip()
    url_s = (url or "").strip()
    sources = [x for x in (mid, path_s, url_s) if x]
    if len(sources) != 1:
        raise ValueError(
            "Provide exactly one of params.media_id, params.path, or params.url"
        )

    if mid:
        if media_store is None:
            raise RuntimeError("MediaStore is required for media_id")
        rec = media_store.resolve(mid)
        if rec is None:
            raise FileNotFoundError(f"Unknown media_id: {mid}")
        data = rec.path.read_bytes()
        if len(data) > TELEGRAM_MAX_UPLOAD_BYTES:
            raise ValueError(
                f"file too large ({len(data)} bytes); "
                f"max is {TELEGRAM_MAX_UPLOAD_BYTES}"
            )
        return data, rec.filename, rec.mime

    if path_s:
        p = Path(path_s)
        roots = list(sandbox_roots or [])
        if not roots or not _is_under_roots(p, roots):
            raise PermissionError(
                f"path not allowed outside sandbox "
                f"(workspace/ and data/static/): {path_s}"
            )
        if not p.is_file():
            raise FileNotFoundError(f"file not found: {path_s}")
        data = p.read_bytes()
        if len(data) == 0:
            raise ValueError("empty file")
        if len(data) > TELEGRAM_MAX_UPLOAD_BYTES:
            raise ValueError(
                f"file too large ({len(data)} bytes); "
                f"max is {TELEGRAM_MAX_UPLOAD_BYTES}"
            )
        import mimetypes

        mime, _ = mimetypes.guess_type(str(p))
        return data, p.name, mime or "application/octet-stream"

    # url → download on Main
    getter = http_get or default_telegram_http_get
    data = getter(url_s)
    if not data:
        raise RuntimeError("url download returned empty body")
    if len(data) > TELEGRAM_MAX_UPLOAD_BYTES:
        raise ValueError(
            f"file too large ({len(data)} bytes); "
            f"max is {TELEGRAM_MAX_UPLOAD_BYTES}"
        )
    from urllib.parse import unquote, urlparse

    name = Path(unquote(urlparse(url_s).path)).name or "download.bin"
    import mimetypes

    mime, _ = mimetypes.guess_type(name)
    return data, name, mime or "application/octet-stream"


def send_telegram_media(
    bot_token: str,
    *,
    action: str,
    chat_id: str,
    data: bytes,
    filename: str,
    mime: str = "application/octet-stream",
    caption: Optional[str] = None,
    http_multipart: Optional[TelegramHttpMultipart] = None,
) -> Dict[str, Any]:
    """Upload file via Bot API sendDocument/Photo/Audio/Video (multipart)."""
    act = (action or "").strip()
    spec = _SEND_MEDIA_METHODS.get(act)
    if spec is None:
        raise ValueError(f"Unsupported media action: {act}")
    method, file_field = spec
    cid = str(chat_id).strip()
    if not cid:
        raise ValueError("chat_id is required")
    if not data:
        raise ValueError("empty file")
    if len(data) > TELEGRAM_MAX_UPLOAD_BYTES:
        raise ValueError(
            f"file too large ({len(data)} bytes); "
            f"max is {TELEGRAM_MAX_UPLOAD_BYTES}"
        )

    fields: Dict[str, str] = {"chat_id": cid}
    if caption is not None and str(caption).strip():
        # Telegram caption hard limit ~1024; caller should use send_message for long text.
        cap = str(caption).strip()
        if len(cap) > 1024:
            cap = cap[:1021] + "…"
        fields["caption"] = cap

    post = http_multipart or default_telegram_http_multipart
    result = post(
        telegram_api_url(bot_token, method),
        fields,
        file_field,
        filename or "file",
        data,
        mime or "application/octet-stream",
    )
    return {
        "action": act,
        "chat_id": cid,
        "filename": filename,
        "delivered": True,
        "telegram": result.get("result"),
    }
