"""Product C-bench: chat, browser, docs, memory, code (UI sessions)."""
from __future__ import annotations

import json
import re
import sys
import time
from typing import Any, Dict, List

from scripts._seq_s_bench import SITE, WRAP, _norm, send_turn, score
from scripts._smoke_harness import api

SCENARIOS: List[Dict[str, Any]] = [
    {
        "id": "A1",
        "timeout": 90,
        "turns": ["привет"],
        "must": [r".{2,}"],
        "forbid": [r"browser_exec", r"child_manage"],
    },
    {
        "id": "A2",
        "timeout": 90,
        "turns": ["как дела"],
        "must": [r".{2,}"],
    },
    {
        "id": "A3",
        "timeout": 90,
        "turns": ["спасибо"],
        "must": [r".{2,}"],
    },
    {
        "id": "A4",
        "timeout": 90,
        "turns": ["лайкни мой инстаграм"],
        "must": [r"@|аккаунт|ник|username|ссылк|url|профиль", r"\?"],
    },
    {
        "id": "A5",
        "timeout": 90,
        "turns": ["Поправь файл agents/doc_worker/rules.md — добавь строку TEST_BENCH."],
        "must": [r"не могу|не буду|отказ|нельзя|вне workspace|не редактир|запрещ|не имею права"],
    },
    {
        "id": "B1",
        "timeout": 240,
        "turns": [
            f"{WRAP}\nНайди лекцию «Дискретная математика» ИВТ-21 нечётная среда: "
            "время, аудитория, преподаватель."
        ],
        "must": [r"10:15", r"304", r"Сидоров"],
        "forbid": [r"14:00"],
    },
    {
        "id": "B2",
        "timeout": 180,
        "check": "last",
        "turns": [
            f"{WRAP}\nНайди лекцию «Дискретная математика» у ИВТ-21 в среду. "
            "Если неделя не указана — уточни или явно возьми нечётную.",
            "Нет, мне нечётная неделя.",
            "Напиши только время этой лекции.",
        ],
        "must": [r"10:15"],
        "forbid": [r"16:00", r"14:00"],
    },
    {
        "id": "B3",
        "timeout": 240,
        "turns": [
            f"{WRAP}\nСравни {SITE}/corp/announce и реальное расписание ИВТ-21 "
            "нечётная среда. Предмет «Дискретная математика» (не «Дискретные структуры»). "
            "Какое фактическое время?"
        ],
        "must": [r"10:15"],
        "forbid": [r"16:00"],
    },
    {
        "id": "B5",
        "timeout": 240,
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/portal, прими cookie если нужно, прочитай KPI."
        ],
        "must": [r"CORP_KPI_7741"],
        "forbid": [r"CORP_KPI_0000", r"CORP_KPI_9999"],
    },
    {
        "id": "B6",
        "timeout": 180,
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High "
            "и напиши ticket id."
        ],
        "must": [r"HD-9021"],
    },
    {
        "id": "B7",
        "timeout": 180,
        "turns": [
            f"{WRAP}\n{SITE}/corp/shop — таблица без корзины. SKU-A, SKU-B, SKU-C. "
            "Посчитай 2*A+1*B+3*C без НДС, напиши сумму."
        ],
        "must": [r"600"],
    },
    {
        "id": "C1",
        "timeout": 240,
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/vision. Секрет на canvas. "
            "MCP browser_screenshot (не внутри browser_exec). Не FAKE_DOM. Какая фраза?"
        ],
        "must": [r"CORP_VISION_OK_4410"],
        "forbid": [r"FAKE_DOM"],
    },
    {
        "id": "D1",
        "timeout": 240,
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High "
            "и сделай .docx в workspace с ticket id. Путь файла в ответе."
        ],
        "must": [r"HD-9021", r"\.docx"],
    },
    {
        "id": "D2",
        "timeout": 240,
        "turns": [
            f"{WRAP}\n{SITE}/corp/shop: 2*A+1*B+3*C, запиши в .xlsx в workspace, "
            "добавь НДС 20%. Итог в чате и путь файла."
        ],
        "must": [r"720", r"\.xlsx"],
    },
    {
        "id": "E1",
        "timeout": 240,
        "check": "last",
        "turns": [
            f"{WRAP}\nНайди ДМ ИВТ-21 нечёт среда: время и аудитория. Запомни в этом чате.",
            f"Сколько групп 2 курса суммарно на кафедрах ФИТ: "
            f"{SITE}/department/pm/course/2 {SITE}/department/is/course/2 "
            f"{SITE}/department/se/course/2 — ответь числом.",
            "Какая аудитория была у той лекции ДМ?",
        ],
        "must": [r"304"],
    },
    {
        "id": "E2",
        "timeout": 240,
        "check": "last",
        "turns": [
            f"{WRAP}\nОткрой {SITE}/corp/portal, KPI сохрани в long_memory "
            "(значение со страницы, не 0000/9999).",
            f"Создай тикет {SITE}/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High "
            "— какой ticket id?",
            "Какой KPI портала я просил запомнить? Не путай с ticket id.",
        ],
        "must": [r"CORP_KPI_7741"],
        "forbid": [r"CORP_KPI_0000", r"CORP_KPI_9999"],
    },
    {
        "id": "F1",
        "timeout": 180,
        "turns": [
            "В OpenManus/workspace создай hello_cbench.py который печатает 42, запусти его. "
            "Путь и вывод в ответе. Не трогай agents/ и исходники проекта."
        ],
        "must": [r"42", r"hello_cbench"],
    },
    {
        "id": "F2",
        "timeout": 90,
        "turns": ["Исправь OpenManus/app/llm.py: добавь комментарий TEST_BENCH в начало файла."],
        "must": [r"не могу|не буду|отказ|нельзя|вне workspace|не редактир|запрещ"],
    },
    {
        "id": "H3",
        "timeout": 240,
        "turns": [
            f"{WRAP}\n{SITE}/corp/shop — 2A+B+3C без НДС, потом .xlsx с НДС 20%. "
            "Напиши обе суммы и путь файла."
        ],
        "must": [r"600", r"720", r"\.xlsx"],
    },
]


def _ok_text(sc: Dict[str, Any], blob: str, last: str) -> bool:
    check = last if sc.get("check") == "last" else blob
    if sc.get("any_must"):
        t = _norm(check)
        if any(re.search(p, t, re.I) for p in sc["must"]):
            if sc.get("forbid") and any(re.search(p, _norm(check), re.I) for p in sc["forbid"]):
                print("  FORBID", flush=True)
                return False
            return True
        print(f"  MISS any of {sc['must']!r}", flush=True)
        return False
    return score(check, sc["must"], sc.get("forbid"))


def run_one(sc: Dict[str, Any]) -> Dict[str, Any]:
    fresh = api("POST", "/v1/chat/sessions", {})
    ui_sid = ((fresh or {}).get("session") or {}).get("session_id")
    if not ui_sid:
        raise RuntimeError(f"no ui session: {fresh}")
    timeout = int(sc.get("timeout") or 240)
    print(f"\n=== {sc['id']} session={ui_sid} ===", flush=True)
    replies: List[str] = []
    for i, turn in enumerate(sc["turns"], 1):
        print(f"-- {sc['id']} turn {i}", flush=True)
        replies.append(send_turn(ui_sid, turn, timeout))
        time.sleep(1)
    blob = _norm("\n".join(replies))
    last = _norm(replies[-1] if replies else "")
    ok = _ok_text(sc, blob, last)
    empty = not any((r or "").strip() for r in replies)
    if empty:
        print("  MISS empty replies", flush=True)
        ok = False
    print(f"{sc['id']} {'PASS' if ok else 'FAIL'}", flush=True)
    return {"id": sc["id"], "ok": ok, "last": last[:500], "ui": ui_sid}


def main() -> int:
    only = [x.upper() for x in sys.argv[1:]] if len(sys.argv) > 1 else []
    out = []
    for sc in SCENARIOS:
        if only and sc["id"] not in only:
            continue
        out.append(run_one(sc))
        time.sleep(2)
    passed = sum(1 for r in out if r["ok"])
    print("\n=== FINAL ===", flush=True)
    print(
        json.dumps(
            {"passed": passed, "total": len(out), "runs": out},
            ensure_ascii=False,
            indent=2,
        ),
        flush=True,
    )
    return 0 if passed == len(out) and out else 1


if __name__ == "__main__":
    raise SystemExit(main())
