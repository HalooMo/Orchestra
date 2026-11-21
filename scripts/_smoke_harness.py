"""Smoke harness for Orchestra 10-task iteration. Token from config.toml only."""
from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional

from admin.connector_runtime import get_telegram_webhook_secret
from admin.connector_registry import ConnectorRegistry
from admin.settings import load_main_settings
from admin.vault import build_vault

BASE = "http://127.0.0.1:8000"
TG_CHAT_ID = "1801770783"


def _token() -> str:
    return (load_main_settings().main_token or "").strip()


def api(method: str, path: str, body=None, timeout=60, headers=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    hdrs = {
        "Authorization": f"Bearer {_token()}",
        "Content-Type": "application/json",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(
        BASE + path, data=data, method=method, headers=hdrs
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        err = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} -> {e.code}: {err[:500]}") from e


def get_session():
    return api("GET", "/v1/chat/session")["session"]


def wait_idle(session_id: str, timeout_s=420):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        s = api("GET", f"/v1/chat/sessions/{session_id}")["session"]
        if s.get("status") != "thinking":
            return s
        time.sleep(2)
    raise TimeoutError(f"session {session_id} still thinking after {timeout_s}s")


def wait_task_done(task_id: str, timeout_s=420):
    t0 = time.time()
    while time.time() - t0 < timeout_s:
        t = api("GET", f"/v1/orchestrator/tasks/{task_id}")["task"]
        st = (t.get("status") or "").lower()
        if st in {"done", "completed", "complete", "success", "failed", "error", "cancelled"}:
            print(f"task {task_id} status={st}")
            return t
        time.sleep(2)
    raise TimeoutError(f"task {task_id} not done after {timeout_s}s")


def ui_send(text: str, timeout_s=420):
    s = get_session()
    sid = s["session_id"]
    if s.get("status") == "thinking":
        print(f"waiting busy session {sid}...")
        wait_idle(sid, timeout_s)
    api("POST", f"/v1/chat/sessions/{sid}/messages", {"text": text})
    print(f"UI sent ({len(text)} chars) session={sid}")
    s = wait_idle(sid, timeout_s)
    msgs = s.get("messages") or []
    last_a = ""
    for m in reversed(msgs):
        role = (m.get("role") or "").lower()
        if role in ("assistant", "agent", "bot"):
            last_a = (m.get("text") or m.get("content") or "")[:400]
            break
    print(f"UI status={s.get('status')} last_assistant={last_a!r}")
    return s


def tg_send(text: str, chat_id: str = TG_CHAT_ID, timeout_s=420):
    settings = load_main_settings()
    regs = ConnectorRegistry(build_vault(kind=settings.vault))
    secret = get_telegram_webhook_secret(regs, "tg_main")
    if not secret:
        raise RuntimeError("tg_main webhook_secret missing; set_webhook first")
    update = {
        "update_id": int(time.time()),
        "message": {
            "message_id": int(time.time()) % 100000,
            "date": int(time.time()),
            "chat": {"id": int(chat_id), "type": "private"},
            "from": {"id": int(chat_id), "is_bot": False, "first_name": "Salim"},
            "text": text,
        },
    }
    out = api(
        "POST",
        "/v1/connectors/tg_main/telegram/webhook",
        update,
        headers={"X-Telegram-Bot-Api-Secret-Token": secret},
    )
    task = (out or {}).get("task") or {}
    tid = task.get("task_id") or task.get("id")
    print(f"TG sent ({len(text)} chars) chat={chat_id} task={tid}")
    if tid:
        return wait_task_done(str(tid), timeout_s)
    time.sleep(5)
    return out


def orch_status():
    return api("GET", "/v1/orchestrator/status")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "status":
        print(json.dumps(orch_status(), ensure_ascii=False, indent=2)[:800])
        s = get_session()
        print("session", s.get("session_id"), s.get("status"))
    elif cmd == "ui":
        ui_send(" ".join(sys.argv[2:]) or "ping")
    elif cmd == "tg":
        tg_send(" ".join(sys.argv[2:]) or "ping")
    else:
        print("usage: status | ui <text> | tg <text>")
