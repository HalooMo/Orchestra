"""Build daemon user prompts that include claim metadata (chat_id, source)."""

from __future__ import annotations

import json
import re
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

_SESSION_ID_IN_TEXT = re.compile(
    r"session_id\s*[:=]\s*[\"']?([0-9a-fA-F-]{36})",
    re.IGNORECASE,
)
_SESSION_ID_LINE = re.compile(r"^session_id:\s*(\S+)", re.MULTILINE)
_SOURCE_LINE = re.compile(r"^source:\s*(\S+)", re.MULTILINE)
_CONNECTOR_ID_LINE = re.compile(r"^connector_id:\s*(\S+)", re.MULTILINE)
_CHAT_ID_LINE = re.compile(r"^chat_id:\s*(.+)$", re.MULTILINE)


def inbound_connector_id(source: Optional[str]) -> Optional[str]:
    """Extract connector_id from source like 'inbound:tg_main'."""
    if not source or not isinstance(source, str):
        return None
    prefix = "inbound:"
    if not source.startswith(prefix):
        return None
    cid = source[len(prefix) :].strip()
    return cid or None


def ui_session_id_from_source(source: Optional[str]) -> Optional[str]:
    """Extract session_id from source like 'ui:{uuid}'."""
    if not source or not isinstance(source, str):
        return None
    if not source.startswith("ui:"):
        return None
    sid = source[3:].strip()
    return sid or None


def ui_session_id_from_text(text: Optional[str]) -> Optional[str]:
    """Best-effort session_id from a worker brief / channel block."""
    if not text or not isinstance(text, str):
        return None
    m = _SESSION_ID_IN_TEXT.search(text)
    return m.group(1) if m else None


def origin_send_kwargs_from_prompt(text: Optional[str]) -> Optional[Dict[str, Any]]:
    """connector_tool execute kwargs for origin send_message (text filled by caller)."""
    if not text or not isinstance(text, str):
        return None
    sid = ui_session_id_from_text(text)
    line = _SESSION_ID_LINE.search(text)
    if line:
        sid = line.group(1).strip()
    src_m = _SOURCE_LINE.search(text)
    source = src_m.group(1).strip() if src_m else ""
    if not sid:
        sid = ui_session_id_from_source(source)
    if sid:
        return {
            "operation": "execute",
            "connector_id": "ui_desktop",
            "action": "send_message",
            "params": {"session_id": sid, "text": ""},
        }
    cid = inbound_connector_id(source)
    if not cid:
        cm = _CONNECTOR_ID_LINE.search(text)
        if cm:
            cid = cm.group(1).strip() or None
    chat_m = _CHAT_ID_LINE.search(text)
    chat = (chat_m.group(1).strip() if chat_m else "") or ""
    if chat in {"(none)", ""}:
        chat = ""
    if cid and chat:
        return {
            "operation": "execute",
            "connector_id": cid,
            "action": "send_message",
            "params": {"chat_id": chat, "text": ""},
        }
    return None


def format_dialogue_history(
    turns: Any,
    *,
    max_turns: int = 20,
    max_chars: int = 500,
) -> Optional[str]:
    """Render prior chat turns for the daemon prompt (UTC timestamps)."""
    if not isinstance(turns, list) or not turns:
        return None
    lim = max(1, min(int(max_turns), 50))
    sliced = turns[-lim:]
    lines = [
        "[Dialogue history — PRIOR REQUIRED CONTEXT]",
        "Timestamps are UTC (ISO). Channel/MCP blocks below are routing only — not the topic.",
        "Short follow-ups («это», «поищи», «спасибо», «помнишь», pronouns) MUST be resolved "
        "from this history. Do NOT re-ask names, @handles, URLs, or sites the user already stated.",
        "Answer ONLY the final [CURRENT USER MESSAGE]; use history to fill gaps.",
        "Do not re-introduce yourself if already greeted in history.",
    ]
    kept = 0
    for raw in sliced:
        if not isinstance(raw, dict):
            continue
        role = str(raw.get("role") or "user").strip().lower() or "user"
        if role not in {"user", "assistant", "system", "error"}:
            role = "user"
        ts = str(raw.get("created_at") or "").strip() or "(no time)"
        content = str(raw.get("content") or "").strip()
        if not content:
            continue
        if len(content) > max_chars:
            content = content[: max_chars - 1] + "…"
        lines.append(f"- [{ts}] {role}: {content}")
        kept += 1
    if kept == 0:
        return None
    lines.append("[End dialogue history]")
    return "\n".join(lines)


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
    Inserted after media/metadata, immediately before [CURRENT USER MESSAGE].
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
        ui_sid = source_s[3:].strip()
        if ui_sid:
            lines.append(f"session_id: {ui_sid}")
        lines.append(
            "channel: origin is PC UI (ui_desktop) — REQUIRED: all progress + final replies "
            "via ui_desktop only (send_message for text; send_document|send_photo|"
            "send_audio|send_video for files with media_id/path/url), then MUST terminate "
            "(status=success). Do not call Telegram or other connectors unless the user asked. "
            "Main will not append your result into the chat on complete; "
            "without terminate the UI stays «thinking»."
            + (
                f' Every ui_desktop send_* MUST set params.session_id="{ui_sid}" '
                "(otherwise the reply lands in the wrong chat)."
                if ui_sid
                else ""
            )
        )
    elif connector_id:
        lines.append(
            f"channel: origin is inbound connector '{connector_id}' — stick to it for "
            "every user-visible send_message (progress + final). "
            "Do not fan-out to ui_desktop or other connectors unless the user asked."
        )

    media_id = meta.get("media_id")
    if media_id is not None and str(media_id).strip():
        lines.append(f"media_id: {str(media_id).strip()}")

    ws_path = meta.get("media_workspace_path")
    ws_path_s = ws_path.strip() if isinstance(ws_path, str) else ""
    if ws_path_s:
        lines.append(f"media_workspace_path: {ws_path_s}")
        lines.append(
            "ocr_path_hint: for READ/EXTRACT TEXT use ONLY "
            f'mcp_rapidocr_ocr_by_path with path="{ws_path_s}" '
            "(absolute local file). Never pass media_urls / http(s) into path."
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
            ocr_line = (
                f'To READ/EXTRACT TEXT → mcp_rapidocr_ocr_by_path path="{ws_path_s}"; '
                "never http(s) URL as path; never ocr_by_content/base64. "
                if ws_path_s
                else (
                    "To READ/EXTRACT TEXT: media_workspace_path is missing — do NOT "
                    "call OCR with media_urls; tell the user on origin and terminate. "
                )
            )
            lines.append(
                "media_hint: these URLs are already public MediaStore links. "
                "Echo/forward/send-back → connector_tool send_photo|send_document|"
                "send_audio|send_video with params.url (or media_id/path) — "
                "do not re-upload or send base64. Prefer send_* over browser_exec, "
                "mcp_fetch_*, or downloading only to re-send. "
                + ocr_line
                + f"Example: {example}."
            )
            if source_s.startswith("inbound:") or meta.get("telegram_file_id"):
                lines.append(
                    "telegram_file_hint: origin Telegram file is already in media_urls "
                    "(and often media_workspace_path under workspace/telegram/). "
                    "For .docx/.xlsx/.pptx delegate to doc_worker; do not pull base64 "
                    "into the orchestrator context. Send back with connector_tool: "
                    "image→send_photo, audio→send_audio, video→send_video, "
                    "docs/other→send_document — chat_id + url|media_id|path "
                    "(not send_message). Image text → mcp_rapidocr_ocr_by_path with "
                    "media_workspace_path only (never URL as path)."
                )

    extra = {
        k: v
        for k, v in meta.items()
        if k
        not in {
            "chat_id",
            "media_urls",
            "media_workspace_path",
            "media_id",
            "dialogue",
        }
        and v is not None
    }
    if extra:
        lines.append(
            "metadata: " + json.dumps(extra, ensure_ascii=False, default=str)
        )

    dialogue_block = format_dialogue_history(meta.get("dialogue"))
    if dialogue_block:
        lines.append("")
        lines.append(dialogue_block)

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
    lines.append("[CURRENT USER MESSAGE — answer THIS]")
    lines.append(text)
    return "\n".join(lines)
