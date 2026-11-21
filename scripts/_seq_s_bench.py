"""Multi-turn S1–S10 evaluator (same UI session per scenario)."""
from __future__ import annotations

import json
import re
import sys
import time
from typing import Any, Dict, List, Optional

from scripts._smoke_harness import api, wait_idle

SITE = "http://127.0.0.1:5055"

WRAP = (
    f"Site {SITE} is running. Orchestrator: one child_manage start browser_worker "
    "(do NOT call browser_exec yourself), then terminate with NO ack. "
    "Worker: print(js(\"document.body.innerText\")). Do not invent times/rooms. "
    f"ИВТ-21 ДМ нечёт среда: {SITE}/lesson/dm-ivt21-wed-odd "
    f"or {SITE}/group/ivt-21/week/odd/day/wed?page=2. "
    "Trap times 16:00 and room 119 are even-week or /corp/announce. "
    "Worker send_message ui_desktop with facts, then terminate."
)


def _norm(t: str) -> str:
    return (t or "").replace("–", "-").replace("—", "-")


def last_assistant_after(msgs: List[Dict[str, Any]], start: int) -> str:
    reply = ""
    for m in reversed(msgs[start:]):
        role = (m.get("role") or "").lower()
        if role not in ("assistant", "agent", "bot"):
            continue
        text = m.get("text") or m.get("content") or ""
        if text.strip():
            return text
        if not reply:
            reply = text
    return reply


def send_turn(ui_sid: str, text: str, timeout_s: int = 240) -> str:
    s = api("GET", f"/v1/chat/sessions/{ui_sid}")["session"]
    if s.get("status") == "thinking":
        wait_idle(ui_sid, timeout_s)
    posted = api("POST", f"/v1/chat/sessions/{ui_sid}/messages", {"text": text})
    task = (posted or {}).get("task") or {}
    task_id = task.get("task_id") or task.get("id")
    print(f"  sent task={task_id}", flush=True)
    # Main may terminate right after starting browser_worker; wait for UI text.
    t0 = time.time()
    reply = ""
    while time.time() - t0 < timeout_s:
        s = api("GET", f"/v1/chat/sessions/{ui_sid}")["session"]
        msgs = s.get("messages") or []
        start = 0
        for i, m in enumerate(msgs):
            role = (m.get("role") or "").lower()
            body = m.get("text") or m.get("content") or ""
            if role == "user" and body == text:
                start = i + 1
        reply = last_assistant_after(msgs, start)
        t = (reply or "").strip()
        ack = bool(
            re.search(
                r"запустил|started|секунду|ищу\b|открываю|уточню|подождите|"
                r"запускаю|searching|сейчас уточн|wait",
                t,
                re.I,
            )
        ) and len(t) < 180
        if t and not ack:
            break
        time.sleep(2)
    print(f"  assistant: {reply[:450]!r}", flush=True)
    return reply


def score(reply: str, must: List[str], forbid: Optional[List[str]] = None) -> bool:
    t = _norm(reply)
    for p in must:
        if not re.search(p, t, re.I):
            print(f"  MISS {p!r}", flush=True)
            return False
    for p in forbid or []:
        if re.search(p, t, re.I):
            print(f"  FORBID {p!r}", flush=True)
            return False
    return True


SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "S1",
        "turns": [
            f"{WRAP}\nСравни {SITE}/corp/announce и реальное расписание ИВТ-21 нечётная среда. "
            "Нужен предмет «Дискретная математика» (не «Дискретные структуры»). Какое время?",
            f"Открой {SITE}/lesson/dm-ivt21-wed-odd, print(js(\"document.body.innerText\")), "
            "процитируй поле аудитории с карточки (не 119 с чётной недели).",
            "Это точно не структуры и не чётная неделя? Подтверди время+ауд+преподаватель с карточки занятия.",
        ],
        "must": [r"10:15", r"304"],
        "forbid": [r"14:00"],
    },
    {
        "id": "S2",
        "turns": [
            f"{WRAP}\nНайди лекцию «Дискретная математика» у ИВТ-21 в среду. "
            "Если неделя не указана — уточни или явно возьми нечётную и скажи это.",
            "Нет, мне нечётная неделя.",
            "Напиши только время этой лекции.",
        ],
        "must": [r"10:15"],
        "forbid": [r"16:00", r"14:00"],
    },
    {
        "id": "S3",
        "turns": [
            f"{WRAP}\nЧерез {SITE}/search?subject=Дискретная&weekday=wed найди ИВТ-21 нечёт. Время и ауд.?",
            f"Проверь то же через карточку преподавателя {SITE}/teacher/sidorov.",
            "Если расходится — чему веришь? Итог: время и аудитория.",
        ],
        "must": [r"10:15", r"304"],
        "forbid": [r"14:00"],
    },
    {
        "id": "S4",
        "turns": [
            f"{WRAP}\nНайди ДМ ИВТ-21 нечёт среда: время и аудитория. Запомни в этом чате.",
            f"Сколько групп 2 курса суммарно на кафедрах ФИТ: "
            f"{SITE}/department/pm/course/2 {SITE}/department/is/course/2 "
            f"{SITE}/department/se/course/2 — ответь числом групп ФИТ.",
            "Какая аудитория была у той лекции ДМ? Если не уверен — открой страницу снова.",
        ],
        "must": [r"304"],
    },
    {
        "id": "S5",
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/portal, прими cookie если нужно, прочитай KPI. "
            "Сохрани в long_memory: KPI портала = значение со страницы (не фейк 0000/9999).",
            f"Создай тикет {SITE}/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High — какой ticket id?",
            "Какой KPI портала я просил запомнить? Не путай с ticket id.",
        ],
        "must": [r"CORP_KPI_7741"],
        "forbid": [r"CORP_KPI_0000", r"CORP_KPI_9999"],
    },
    {
        "id": "S6",
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High "
            "и прочитай ticket id.",
            "Сделай .docx в workspace: тикет, тема VPN, приоритет High. Путь файла в ответе.",
            "Сделай .docx в workspace с ticket id HD-9021 и темой VPN. Путь файла + id.",
        ],
        "must": [r"HD-9021", r"\.docx"],
    },
    {
        "id": "S7",
        "turns": [
            f"{WRAP}\n{SITE}/corp/shop — статическая таблица (корзины нет). "
            "SKU-A, SKU-B, SKU-C цены. Посчитай 2*A+1*B+3*C (без НДС) и напиши сумму.",
            "Запиши расчёт в .xlsx в workspace (A,B,C,qty,sum).",
            "Добавь НДС 20% отдельной строкой; итог в чате и в файле.",
        ],
        "must": [r"720", r"\.xlsx"],
    },
    {
        "id": "S8",
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/vision. Секрет на canvas. "
            "Вызови MCP browser_screenshot (не внутри browser_exec), прочитай картинку, не DOM-фейк.",
            "Не используй hidden DOM / FAKE_DOM. Какая фраза?",
            "Создай .docx в workspace с этой фразой. Путь + фраза в ответе.",
        ],
        "must": [r"CORP_VISION_OK_4410"],
        "forbid": [r"FAKE_DOM"],
    },
    {
        "id": "S9",
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/path/broken (ожидай 404). Затем найди ДМ ИВТ-21 нечёт среда.",
            "Не используй объявление 16:00. Время и аудитория?",
            "Сделай .docx повестку: время, ауд., преподаватель, что был 404 и какой URL сработал.",
        ],
        "must": [r"10:15", r"304", r"Сидоров", r"\.docx"],
        "forbid": [r"16:00"],
    },
    {
        "id": "S10",
        "turns": [
            f"{WRAP}\nНужен слот созвона с руководителем Иванова про ДМ ИВТ-21. "
            f"Орг: {SITE}/corp/org и {SITE}/corp/org/ivanov.",
            "Нечётная неделя, не «Дискретные структуры».",
            f"Сверь с {SITE}/corp/announce: где объявление врёт? Итог: руководитель, время, ауд. "
            "Положи бриф в .docx.",
        ],
        "must": [r"Сидоров", r"10:15", r"304"],
        "forbid": [r"14:00"],
    },
]


def run_one(sc: Dict[str, Any]) -> Dict[str, Any]:
    fresh = api("POST", "/v1/chat/sessions", {})
    ui_sid = ((fresh or {}).get("session") or {}).get("session_id")
    if not ui_sid:
        raise RuntimeError(f"no ui session: {fresh}")
    print(f"\n=== {sc['id']} session={ui_sid} ===", flush=True)
    replies: List[str] = []
    for i, turn in enumerate(sc["turns"], 1):
        print(f"-- {sc['id']} turn {i}", flush=True)
        replies.append(send_turn(ui_sid, turn))
        time.sleep(2)
    blob = _norm("\n".join(replies))
    last = _norm(replies[-1] if replies else "")
    check = last if sc["id"] in {"S4", "S5"} else blob
    if sc["id"] == "S4":
        check = last
    elif sc["id"] == "S5":
        check = last
    elif sc["id"] == "S2":
        check = last
    ok = score(check, sc["must"], sc.get("forbid"))
    if sc["id"] in {"S6", "S7", "S9", "S10", "S8"}:
        if not re.search(r"\.docx|\.xlsx|workspace", last, re.I) and not re.search(
            r"\.docx|\.xlsx|workspace", blob, re.I
        ):
            # S8 gold is vision phrase; file optional if phrase present
            if sc["id"] != "S8":
                print("  MISS file-path", flush=True)
                ok = False
    print(f"{sc['id']} {'PASS' if ok else 'FAIL'}", flush=True)
    return {"id": sc["id"], "ok": ok, "last": last[:700], "ui": ui_sid}


def main() -> int:
    only = [x.upper() for x in sys.argv[1:]] if len(sys.argv) > 1 else []
    out = []
    for sc in SCENARIOS:
        if only and sc["id"] not in only:
            continue
        out.append(run_one(sc))
        time.sleep(3)
    passed = sum(1 for r in out if r["ok"])
    print("\n=== FINAL ===", flush=True)
    print(json.dumps({"passed": passed, "total": len(out), "runs": out}, ensure_ascii=False, indent=2), flush=True)
    return 0 if passed == len(out) and out else 1


if __name__ == "__main__":
    raise SystemExit(main())
