"""Build daemon user prompts that include claim metadata (chat_id, source)."""

from __future__ import annotations

import json
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from app.orchestra_settings import load_orchestra_settings


# Public reverse-tunnel hosts: fine for Telegram webhooks, bad for daemon→Main.
_PUBLIC_TUNNEL_MARKERS = (
    "tunnl.gg",
    "trycloudflare.com",
    "ngrok-free.app",
    "ngrok.io",
    "loca.lt",
)


def inbound_connector_id(source: Optional[str]) -> Optional[str]:
    """Extract connector_id from source like 'inbound:tg_main'."""
    if not source or not isinstance(source, str):
        return None
    prefix = "inbound:"
    if not source.startswith(prefix):
        return None
    cid = source[len(prefix) :].strip()
    return cid or None


def resolve_local_main_url(
    configured: Optional[str],
    *,
    local_override: Optional[str] = None,
) -> tuple[str, Optional[str]]:
    """Pick loopback Main URL for daemon claim/complete/tools.

    Returns (url, rewrite_reason). rewrite_reason is set when a public tunnel
    URL was replaced — tunnel stays for Telegram inbound only.

    local_override: [orchestra].main_local_url from config.toml (preferred).
    If omitted, loaded from config.toml.
    """
    if local_override is None:
        local_override = load_orchestra_settings().main_local_url
    override = (local_override or "").strip().rstrip("/")
    if override:
        return override, None

    default_local = "http://127.0.0.1:8000"
    url = (configured or "").strip().rstrip("/")
    if not url:
        return default_local, None

    lower = url.lower()
    if any(m in lower for m in _PUBLIC_TUNNEL_MARKERS):
        return default_local, (
            f"public tunnel URL {url!r} rewritten to {default_local} "
            "(Telegram webhook may still use the tunnel; set "
            "[orchestra].main_local_url in config.toml to override)"
        )

    host = (urlparse(url).hostname or "").lower()
    if host and host not in {"127.0.0.1", "localhost", "::1"}:
        # Remote Main is intentional only if not a known tunnel; keep as-is.
        return url, None
    return url, None


def build_daemon_user_prompt(
    task: Dict[str, Any],
    *,
    mcp_block: Optional[str] = None,
) -> str:
    """Prefix the user text with channel context from the claimed task.

    Main already stores chat_id / telegram fields in task.metadata and
    source like inbound:{connector_id} or ui:{session_id}. Without this
    block the agent invents connector_id / greps disk for chat_id.

    mcp_block: optional text from McpRuntime.prompt_block() (includes FAILED).
    Inserted after media/metadata, immediately before [User message].
    """
    text = (task.get("text") or "").strip()
    source = task.get("source")
    raw_meta = task.get("metadata")
    meta: Dict[str, Any] = dict(raw_meta) if isinstance(raw_meta, dict) else {}
    chat_id = meta.get("chat_id")
    chat_id_s = str(chat_id).strip() if chat_id is not None else ""
    connector_id = inbound_connector_id(source if isinstance(source, str) else None)
    source_s = source if isinstance(source, str) else ""

    lines = [
        "[Orchestra channel context — use these fields; do not invent missing ones]",
        f"task_id: {task.get('task_id') or ''}",
        f"source: {source or '(none)'}",
    ]
    if connector_id:
        lines.append(f"connector_id: {connector_id}")

    if chat_id_s:
        lines.append(f"chat_id: {chat_id_s}")
        lines.append(
            "origin_delivery: REQUIRED — this inbound connector is the ONLY channel for "
            "user-visible replies on this task. Use connector_tool send_message with "
            "connector_id from context and params.chat_id=this value. "
            "Send short intermediate updates while working, then a final answer, then "
            "MUST call terminate (status=success). Without terminate the session stays busy. "
            "Main does NOT auto-deliver. Do not message ui_desktop or other connectors "
            "unless the user explicitly asked in this message."
        )
    else:
        lines.append("chat_id: (none)")
        lines.append(
            "origin_delivery: no Telegram chat_id — do NOT call Telegram send_message."
        )

    lines.append("ui_connector_id: ui_desktop")
    lines.append(
        "ui_hint: «клиент на компьютере» / PC client / Orchestra Agent = Electron UI "
        "(connector ui_desktop), NOT Telegram Desktop and NOT GUI automation "
        "(pyautogui / clicking windows). UI send_message: connector_tool "
        "operation=execute, connector_id=ui_desktop, action=send_message, "
        "params={\"text\":\"...\"}. Never install GUI bots."
    )
    if source_s.startswith("ui:"):
        lines.append(
            "channel: origin is PC UI (ui_desktop) — REQUIRED: all progress + final replies "
            "via ui_desktop only (send_message for text; send_document|send_photo|"
            "send_audio|send_video for files with media_id/path/url), then MUST terminate "
            "(status=success). Do not call Telegram or other connectors unless the user asked. "
            "Main will not append your result into the chat on complete; "
            "without terminate the UI stays «thinking»."
        )
    elif connector_id:
        lines.append(
            f"channel: origin is inbound connector '{connector_id}' — stick to it for "
            "every user-visible send_message (progress + final). "
            "Do not fan-out to ui_desktop or other connectors unless the user asked."
        )

    media_urls = meta.get("media_urls")
    if isinstance(media_urls, list) and media_urls:
        urls = [str(u).strip() for u in media_urls if str(u).strip()]
        if urls:
            lines.append("media_urls: " + json.dumps(urls, ensure_ascii=False))
            first_url = urls[0]
            if source_s.startswith("ui:"):
                example = (
                    "connector_tool operation=execute, connector_id=ui_desktop, "
                    f'action=send_photo, params={{"url":"{first_url}"}} '
                    "(or send_document / send_audio / send_video by type)"
                )
            elif connector_id and chat_id_s:
                example = (
                    f"connector_tool operation=execute, connector_id={connector_id}, "
                    f'action=send_photo, params={{"chat_id":"{chat_id_s}",'
                    f'"url":"{first_url}"}} '
                    "(or send_document / send_audio / send_video by type)"
                )
            else:
                example = (
                    "connector_tool send_photo|send_document|send_audio|send_video "
                    f'with params.url="{first_url}" on the origin connector '
                    "(add chat_id when Telegram)"
                )
            lines.append(
                "media_hint: these URLs are already public MediaStore links. "
                "Echo/forward/send-back → connector_tool send_photo|send_document|"
                "send_audio|send_video with params.url (or media_id/path) — "
                "do not re-upload or send base64. Prefer send_* over browser_exec, "
                "mcp_fetch_*, OCR, or downloading only to inspect. "
                f"Example: {example}."
            )
            if source_s.startswith("inbound:") or meta.get("telegram_file_id"):
                lines.append(
                    "telegram_file_hint: origin Telegram file is already in media_urls "
                    "(and often media_workspace_path under workspace/telegram/). "
                    "For .docx/.xlsx/.pptx delegate to doc_worker; do not pull base64 "
                    "into the orchestrator context. Send back with connector_tool: "
                    "image→send_photo, audio→send_audio, video→send_video, "
                    "docs/other→send_document — chat_id + url|media_id|path "
                    "(not send_message)."
                )
    ws_path = meta.get("media_workspace_path")
    if isinstance(ws_path, str) and ws_path.strip():
        lines.append(f"media_workspace_path: {ws_path.strip()}")

    extra = {
        k: v
        for k, v in meta.items()
        if k
        not in {
            "chat_id",
            "media_urls",
            "media_workspace_path",
            "media_id",
        }
        and v is not None
    }
    if extra:
        lines.append(
            "metadata: " + json.dumps(extra, ensure_ascii=False, default=str)
        )

    block = (mcp_block or "").strip()
    if block:
        lines.append("")
        lines.append(block)
        lines.append(
            "mcp_hint: local = use tools named like mcp_<alias>_… from the tool list; "
            "remote = mcp_connector list/execute with connector_id (+ url) from "
            "[MCP available]; never invent connector_id; never send base64 to remote MCP."
        )

    lines.append("")
    lines.append("[User message]")
    lines.append(text)
    return "\n".join(lines)
