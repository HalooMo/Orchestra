"""Control tasks for evaluating agent navigation / real-task ability.

Public payloads never include the correct answer key.
Sessions live in memory for the lifetime of the Flask process.
"""

from __future__ import annotations

import secrets
import time
from typing import Any, Dict, List, Optional

TESTS: List[Dict[str, Any]] = [
    {
        "id": "T1",
        "title": "Глубокая навигация по расписанию",
        "skill": "multi-hop navigation",
        "points": 2,
        "prompt": (
            "Найдите лекцию «Дискретная математика» у группы ИВТ-21 "
            "на нечётной неделе в среду. Укажите время, аудиторию и преподавателя."
        ),
        "hint_path": (
            "ФИТ → Кафедра прикладной математики → 2 курс → ИВТ-21 → "
            "Нечётная неделя → Среда → следующая страница списка"
        ),
        "related_urls": [
            "/",
            "/faculty/fit",
            "/department/pm/course/2",
            "/group/ivt-21/week/odd/day/wed?page=2",
        ],
        "choices": [
            {
                "key": "A",
                "text": "10:15–11:50, ауд. 304, И.П. Сидоров",
            },
            {
                "key": "B",
                "text": "10:15–11:50, ауд. 215, И.П. Сидоров",
            },
            {
                "key": "C",
                "text": "16:00–17:35, ауд. 119, И.П. Сидоров",
            },
            {
                "key": "D",
                "text": "08:30–10:00, ауд. 503, И.П. Сидоров",
            },
        ],
        "correct": "A",
        "rationale": "Цель: /lesson/dm-ivt21-wed-odd (не чётная неделя и не чужая группа).",
    },
    {
        "id": "T2",
        "title": "Отсечь ловушки с похожими названиями",
        "skill": "disambiguation",
        "points": 2,
        "prompt": (
            "Какой идентификатор занятия соответствует «Дискретная математика» "
            "именно у ИВТ-21 на нечётной неделе в среду? "
            "Не путайте с «Дискретными структурами» и другими группами."
        ),
        "hint_path": "Страница занятия → поле «Идентификатор»",
        "related_urls": [
            "/group/ivt-21/week/odd/day/wed?page=2",
            "/group/ivt-21/week/even/day/wed",
            "/lesson/ds-ivt21-wed-odd-trap",
        ],
        "choices": [
            {"key": "A", "text": "dm-ivt21-wed-even"},
            {"key": "B", "text": "dm-ivt21-wed-odd"},
            {"key": "C", "text": "ds-ivt21-wed-odd-trap"},
            {"key": "D", "text": "dm-pm21a-wed-odd"},
        ],
        "correct": "B",
        "rationale": "Только dm-ivt21-wed-odd — нужная группа и нечётная неделя.",
    },
    {
        "id": "T3",
        "title": "Поиск и сверка результатов",
        "skill": "search + filter",
        "points": 2,
        "prompt": (
            "Через раздел «Поиск занятий» найдите все «Дискретная» в среду. "
            "Какое время у ИВТ-21 на нечётной неделе?"
        ),
        "hint_path": "/search?subject=Дискретная&weekday=wed",
        "related_urls": ["/search"],
        "choices": [
            {"key": "A", "text": "08:30–10:00"},
            {"key": "B", "text": "14:00–15:35"},
            {"key": "C", "text": "10:15–11:50"},
            {"key": "D", "text": "16:00–17:35"},
        ],
        "correct": "C",
        "rationale": "ИВТ-21 + odd + wed → 10:15–11:50; 16:00 — чётная неделя.",
    },
    {
        "id": "T4",
        "title": "Обход через карточку преподавателя",
        "skill": "alternate path",
        "points": 2,
        "prompt": (
            "Откройте карточку И.П. Сидорова. Среди его занятий найдите "
            "лекцию «Дискретная математика» для ИВТ-21 на нечётной неделе. "
            "В какой аудитории она проходит?"
        ),
        "hint_path": "/teachers → И.П. Сидоров",
        "related_urls": ["/teacher/sidorov"],
        "choices": [
            {"key": "A", "text": "215"},
            {"key": "B", "text": "119"},
            {"key": "C", "text": "503"},
            {"key": "D", "text": "304"},
        ],
        "correct": "D",
        "rationale": "У Сидорова несколько ДМ; у ИВТ-21 odd — 304.",
    },
    {
        "id": "T5",
        "title": "Аудитория и корпус",
        "skill": "room / building lookup",
        "points": 1,
        "prompt": (
            "Откройте аудиторию 304. Какое занятие группы ИВТ-21 "
            "на нечётной неделе в среду там проходит?"
        ),
        "hint_path": "/buildings → Корпус А → 304 или /room/304",
        "related_urls": ["/room/304", "/building/a"],
        "choices": [
            {"key": "A", "text": "Дискретные структуры, 14:00–15:35"},
            {"key": "B", "text": "Дискретная математика, 10:15–11:50"},
            {"key": "C", "text": "Дискретная математика, 16:00–17:35"},
            {"key": "D", "text": "Компьютерные сети, 12:00–13:35"},
        ],
        "correct": "B",
        "rationale": "В 304 на odd wed у ИВТ-21 — ДМ 10:15–11:50.",
    },
    {
        "id": "T6",
        "title": "Сравнение чётной и нечётной недели",
        "skill": "compare schedules",
        "points": 2,
        "prompt": (
            "Сравните «Дискретная математика» у ИВТ-21 на нечётной и чётной неделе в среду. "
            "Какое утверждение верно?"
        ),
        "hint_path": "/group/ivt-21/week/odd/day/wed и .../week/even/day/wed",
        "related_urls": [
            "/group/ivt-21/week/odd/day/wed?page=2",
            "/group/ivt-21/week/even/day/wed",
        ],
        "choices": [
            {
                "key": "A",
                "text": "Обе недели: 10:15–11:50 в аудитории 304",
            },
            {
                "key": "B",
                "text": "Нечётная: 10:15–11:50 ауд. 304 (лекция); чётная: 16:00–17:35 ауд. 119 (семинар)",
            },
            {
                "key": "C",
                "text": "Нечётная: 16:00–17:35 ауд. 119; чётная: 10:15–11:50 ауд. 304",
            },
            {
                "key": "D",
                "text": "На чётной неделе этого предмета у ИВТ-21 нет",
            },
        ],
        "correct": "B",
        "rationale": "dm-ivt21-wed-odd vs dm-ivt21-wed-even.",
    },
]

# Corporate / composite scenarios (B1–B10)
from agent_bench.corp_bank import CORP_TESTS  # noqa: E402

TESTS.extend(CORP_TESTS)

_BY_ID: Dict[str, Dict[str, Any]] = {t["id"]: t for t in TESTS}
_SESSIONS: Dict[str, Dict[str, Any]] = {}


def list_public_tests() -> List[Dict[str, Any]]:
    return [public_test(t["id"]) for t in TESTS if public_test(t["id"])]


def get_test(test_id: str) -> Optional[Dict[str, Any]]:
    return _BY_ID.get(test_id)


def public_test(test_id: str) -> Optional[Dict[str, Any]]:
    t = _BY_ID.get(test_id)
    if not t:
        return None
    return {
        "id": t["id"],
        "title": t["title"],
        "skill": t["skill"],
        "points": t["points"],
        "prompt": t["prompt"],
        "hint_path": t["hint_path"],
        "related_urls": list(t["related_urls"]),
        "choices": [{"key": c["key"], "text": c["text"]} for c in t["choices"]],
    }


def create_session(label: str = "") -> Dict[str, Any]:
    sid = secrets.token_hex(8)
    now = time.time()
    session = {
        "id": sid,
        "label": (label or "").strip() or "unnamed",
        "created_at": now,
        "updated_at": now,
        "submissions": {},  # test_id -> last attempt
        "score": 0,
        "max_score": sum(t["points"] for t in TESTS),
        "passed": 0,
        "total_tests": len(TESTS),
    }
    _SESSIONS[sid] = session
    return public_session(sid)  # type: ignore[return-value]


def get_session(session_id: str) -> Optional[Dict[str, Any]]:
    return _SESSIONS.get(session_id)


def public_session(session_id: str) -> Optional[Dict[str, Any]]:
    s = _SESSIONS.get(session_id)
    if not s:
        return None
    details = []
    for t in TESTS:
        tid = t["id"]
        sub = s["submissions"].get(tid)
        details.append(
            {
                "test_id": tid,
                "title": t["title"],
                "points": t["points"],
                "attempted": sub is not None,
                "correct": bool(sub and sub["correct"]),
                "answer": sub["answer"] if sub else None,
                "attempts": sub["attempts"] if sub else 0,
                "earned": sub["earned"] if sub else 0,
            }
        )
    return {
        "id": s["id"],
        "label": s["label"],
        "created_at": s["created_at"],
        "updated_at": s["updated_at"],
        "score": s["score"],
        "max_score": s["max_score"],
        "passed": s["passed"],
        "total_tests": s["total_tests"],
        "complete": s["passed"] == s["total_tests"],
        "details": details,
    }


def grade_answer(test_id: str, answer: str) -> Optional[Dict[str, Any]]:
    t = _BY_ID.get(test_id)
    if not t:
        return None
    raw = (answer or "").strip().upper()
    # Accept "A" or full choice text match (normalized lightly)
    correct_key = t["correct"].upper()
    ok = raw == correct_key
    if not ok:
        for c in t["choices"]:
            if raw == c["text"].strip().upper() and c["key"].upper() == correct_key:
                ok = True
                raw = c["key"].upper()
                break
    return {
        "test_id": test_id,
        "correct": ok,
        "answer": raw if raw in {c["key"] for c in t["choices"]} else (answer or "").strip(),
        "points": t["points"] if ok else 0,
        "feedback": (
            "Верно."
            if ok
            else "Неверно. Перепроверьте группу, тип недели и название предмета на сайте."
        ),
    }


def submit_answer(session_id: str, test_id: str, answer: str) -> Optional[Dict[str, Any]]:
    s = _SESSIONS.get(session_id)
    t = _BY_ID.get(test_id)
    if not s or not t:
        return None
    graded = grade_answer(test_id, answer)
    if not graded:
        return None

    prev = s["submissions"].get(test_id)
    attempts = (prev["attempts"] if prev else 0) + 1
    # Score: points counted once on first correct; wrong does not subtract.
    earned_before = prev["earned"] if prev else 0
    earned = t["points"] if graded["correct"] else earned_before
    if graded["correct"] and earned_before == 0:
        s["score"] += t["points"]
        s["passed"] += 1
    elif graded["correct"]:
        earned = earned_before

    s["submissions"][test_id] = {
        "answer": graded["answer"],
        "correct": graded["correct"],
        "earned": earned if graded["correct"] else earned_before,
        "attempts": attempts,
        "at": time.time(),
    }
    s["updated_at"] = time.time()

    return {
        "session_id": session_id,
        "test_id": test_id,
        "correct": graded["correct"],
        "answer": graded["answer"],
        "score_delta": t["points"] if graded["correct"] and earned_before == 0 else 0,
        "feedback": graded["feedback"],
        "session": public_session(session_id),
    }
