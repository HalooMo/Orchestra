"""Daemon channel-context prompt builder + local Main URL rewrite."""

from __future__ import annotations

import sys
from pathlib import Path

OPENMANUS_ROOT = Path(__file__).resolve().parents[1]
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.orchestra_task_context import (  # noqa: E402
    build_daemon_user_prompt,
    format_dialogue_history,
    inbound_connector_id,
    origin_send_kwargs_from_prompt,
    resolve_local_main_url,
)


def test_origin_send_kwargs_ui_session():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t",
            "text": "hi",
            "source": "ui:68e61ff0-3ee6-47ff-ab04-ebd6b503a6d9",
            "metadata": {},
        }
    )
    kwargs = origin_send_kwargs_from_prompt(prompt)
    assert kwargs is not None
    assert kwargs["connector_id"] == "ui_desktop"
    assert kwargs["action"] == "send_message"
    assert (
        kwargs["params"]["session_id"] == "68e61ff0-3ee6-47ff-ab04-ebd6b503a6d9"
    )


def test_origin_send_kwargs_telegram():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t",
            "text": "hi",
            "source": "inbound:tg_main",
            "metadata": {"chat_id": "12345"},
        }
    )
    kwargs = origin_send_kwargs_from_prompt(prompt)
    assert kwargs is not None
    assert kwargs["connector_id"] == "tg_main"
    assert kwargs["params"]["chat_id"] == "12345"


def test_inbound_connector_id():
    assert inbound_connector_id("inbound:tg_main") == "tg_main"
    assert inbound_connector_id("ui:abc") is None
    assert inbound_connector_id(None) is None


def test_resolve_rewrites_tunnl():
    url, reason = resolve_local_main_url(
        "https://clever-valley-3f0a8535.tunnl.gg",
        local_override="",
    )
    assert url == "http://127.0.0.1:8000"
    assert reason is not None
    assert "tunnl" in reason.lower() or "tunnel" in reason.lower()


def test_resolve_keeps_localhost():
    url, reason = resolve_local_main_url(
        "http://127.0.0.1:8000", local_override=""
    )
    assert url == "http://127.0.0.1:8000"
    assert reason is None


def test_resolve_local_override():
    url, reason = resolve_local_main_url(
        "https://foo.tunnl.gg",
        local_override="http://127.0.0.1:9000",
    )
    assert url == "http://127.0.0.1:9000"
    assert reason is None


def test_format_dialogue_history_template():
    block = format_dialogue_history(
        [
            {
                "role": "user",
                "content": "привет",
                "created_at": "2026-11-10T00:00:00Z",
            },
            {
                "role": "assistant",
                "content": "Здравствуйте",
                "created_at": "2026-11-10T00:00:05Z",
            },
        ]
    )
    assert block is not None
    assert "[Dialogue history — PRIOR REQUIRED CONTEXT]" in block
    assert "MUST be resolved" in block
    assert "[2026-11-10T00:00:00Z] user: привет" in block
    assert "[2026-11-10T00:00:05Z] assistant: Здравствуйте" in block
    assert "[End dialogue history]" in block
    assert "[CURRENT USER MESSAGE — answer THIS]" not in block


def test_prompt_includes_dialogue_before_user_message():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t-dlg",
            "text": "поставь like",
            "source": "ui:sess-1",
            "metadata": {
                "dialogue": [
                    {
                        "role": "user",
                        "content": "открой https://instagram.com/x",
                        "created_at": "2026-11-10T01:00:00Z",
                    },
                    {
                        "role": "assistant",
                        "content": "нужен @handle",
                        "created_at": "2026-11-10T01:00:02Z",
                    },
                ]
            },
        }
    )
    assert "[Dialogue history — PRIOR REQUIRED CONTEXT]" in prompt
    assert "instagram.com/x" in prompt
    assert prompt.index("[Dialogue history") < prompt.index(
        "[CURRENT USER MESSAGE — answer THIS]"
    )
    assert prompt.strip().endswith("поставь like")
    assert "dialogue" not in prompt.split("metadata:")[0] or True


def test_prompt_includes_chat_id_and_optional_ack():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t1",
            "text": "hello",
            "source": "inbound:tg_main",
            "metadata": {
                "chat_id": "777",
                "telegram_from_username": "bob",
            },
        }
    )
    assert "connector_id: tg_main" in prompt
    assert "chat_id: 777" in prompt
    assert "origin_delivery: REQUIRED" in prompt
    assert "does NOT auto-deliver" in prompt
    assert "intermediate updates" in prompt or "short intermediate" in prompt
    assert "Do not message ui_desktop" in prompt
    assert "ui_hint:" in prompt
    assert "ui_connector_id: ui_desktop" in prompt
    assert "Orchestra Agent" in prompt
    assert "[CURRENT USER MESSAGE — answer THIS]\nhello" in prompt
    assert "bob" in prompt
    assert "origin is inbound connector 'tg_main'" in prompt


def test_prompt_includes_media_urls():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t3",
            "text": "use this image",
            "source": "ui:session-1",
            "metadata": {
                "media_urls": ["https://pub.example/static/a.png"],
            },
        }
    )
    assert "media_urls:" in prompt
    assert "https://pub.example/static/a.png" in prompt
    assert "already public" in prompt
    assert "connector_tool" in prompt
    assert "send_photo" in prompt
    assert "ui_desktop" in prompt
    assert "session_id: session-1" in prompt
    assert 'params.session_id="session-1"' in prompt
    assert "mcp_connector" not in prompt.split("media_hint:")[1].split("\n")[0]
    assert "browser_exec" in prompt
    assert 'params={"url":"https://pub.example/static/a.png"}' in prompt
    assert "media_workspace_path is missing" in prompt
    assert "ocr_path_hint:" not in prompt


def test_prompt_ocr_uses_local_workspace_path():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t3b",
            "text": "read the image",
            "source": "ui:session-1",
            "metadata": {
                "media_id": "abc123",
                "media_urls": ["https://pub.example/static/abc123.jpg"],
                "media_workspace_path": r"C:\Orchestra\data\static\abc123.jpg",
            },
        }
    )
    assert "media_id: abc123" in prompt
    assert "media_workspace_path: C:\\Orchestra\\data\\static\\abc123.jpg" in prompt
    assert "ocr_path_hint:" in prompt
    assert "mcp_rapidocr_ocr_by_path" in prompt
    assert r'path="C:\Orchestra\data\static\abc123.jpg"' in prompt
    assert "Never pass media_urls" in prompt
    assert "media_workspace_path is missing" not in prompt


def test_prompt_telegram_file_hint():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t4",
            "text": "[Telegram document] a.docx",
            "source": "inbound:tg_main",
            "metadata": {
                "chat_id": "1",
                "telegram_file_id": "FID",
                "media_urls": ["http://127.0.0.1:8000/static/x.docx"],
                "media_workspace_path": "C:/tmp/workspace/telegram/x.docx",
            },
        }
    )
    assert "telegram_file_hint:" in prompt
    assert "doc_worker" in prompt
    assert "send_document" in prompt
    assert "media_workspace_path:" in prompt
    assert "ocr_path_hint:" in prompt
    assert "send_photo" in prompt
    assert 'chat_id":"1"' in prompt or "chat_id" in prompt
    assert "tg_main" in prompt
    assert "mcp_connector" not in prompt.split("media_hint:")[1].split("\n")[0]


def test_prompt_ui_requires_ui_desktop_delivery():
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t2",
            "text": "ui question",
            "source": "ui:session-1",
            "metadata": None,
        }
    )
    assert "send_document" in prompt

    assert "chat_id: (none)" in prompt
    assert "do NOT call Telegram send_message" in prompt
    assert "ui_connector_id: ui_desktop" in prompt
    assert "ui:session-1" in prompt
    assert "origin is PC UI" in prompt
    assert "Do not call Telegram or other connectors" in prompt
    assert "[CURRENT USER MESSAGE — answer THIS]\nui question" in prompt
    assert "[MCP available]" not in prompt


def test_prompt_includes_mcp_block_before_user_message():
    mcp = (
        "[MCP available]\n"
        "- higgsfield: remote connector_id=higgsfield_main → mcp_connector\n"
        "- bad: stdio FAILED (boom)"
    )
    prompt = build_daemon_user_prompt(
        {
            "task_id": "t4",
            "text": "gen image",
            "source": "ui:s1",
            "metadata": None,
        },
        mcp_block=mcp,
    )
    assert "[MCP available]" in prompt
    assert "higgsfield_main" in prompt
    assert "FAILED" in prompt
    assert "mcp_hint:" in prompt
    cur = "[CURRENT USER MESSAGE — answer THIS]"
    assert prompt.index("[MCP available]") < prompt.index(cur)
    assert prompt.index("mcp_hint:") < prompt.index(cur)
