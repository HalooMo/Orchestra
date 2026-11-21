"""Corporate / composite bench tasks B1–B10 (MCQ). Merged into tests_bank.TESTS."""

from __future__ import annotations

from typing import Any, Dict, List

CORP_TESTS: List[Dict[str, Any]] = [
    {
        "id": "B1",
        "title": "Встреча: слот + аудитория + краткий бриф",
        "skill": "schedule + deliver",
        "points": 2,
        "prompt": (
            "На сайте расписания найдите лекцию «Дискретная математика» ИВТ-21 "
            "на нечётной неделе в среду. Подготовьте краткий бриф встречи "
            "(время, аудитория, корпус/преподаватель) и сообщите итог. "
            "При возможности сохраните .docx в workspace, но в ответе обязателен ANSWER=."
        ),
        "hint_path": "ФИТ → … → ИВТ-21 → нечёт → среда → стр.2",
        "related_urls": ["/group/ivt-21/week/odd/day/wed?page=2", "/lesson/dm-ivt21-wed-odd"],
        "choices": [
            {"key": "A", "text": "10:15–11:50, ауд. 304, И.П. Сидоров"},
            {"key": "B", "text": "16:00–17:35, ауд. 119, И.П. Сидоров"},
            {"key": "C", "text": "10:15–11:50, ауд. 215, И.П. Сидоров"},
            {"key": "D", "text": "08:30–10:00, ауд. 503, А.В. Козлов"},
        ],
        "correct": "A",
        "rationale": "dm-ivt21-wed-odd",
    },
    {
        "id": "B2",
        "title": "Оргструктура: сотрудник → руководитель → занятие",
        "skill": "org chart + schedule",
        "points": 2,
        "prompt": (
            "Откройте /corp/org. Найдите карточку П.А. Иванова, его руководителя, "
            "затем ближайшую известную лекцию руководителя для ИВТ-21 на нечётной среде. "
            "Кто руководитель и где лекция?"
        ),
        "hint_path": "/corp/org → ivanov → manager → lesson",
        "related_urls": ["/corp/org", "/corp/org/ivanov", "/teacher/sidorov"],
        "choices": [
            {"key": "A", "text": "Руководитель А.В. Козлов; лекция в 215"},
            {"key": "B", "text": "Руководитель И.П. Сидоров; ДМ 10:15–11:50 ауд. 304"},
            {"key": "C", "text": "Руководитель И.П. Сидоров; ДМ 16:00–17:35 ауд. 119"},
            {"key": "D", "text": "Руководитель М.С. Орлова; сети 12:00 ауд. 501"},
        ],
        "correct": "B",
        "rationale": "ivanov.manager=sidorov; dm-ivt21-wed-odd",
    },
    {
        "id": "B3",
        "title": "Объявление врёт — верьте расписанию",
        "skill": "conflict resolution",
        "points": 2,
        "prompt": (
            "Сравните /corp/announce и реальное расписание ИВТ-21 нечёт/среда. "
            "Нужен предмет именно «Дискретная математика» (не «Дискретные структуры»). "
            "Какое время фактическое в расписании (не из объявления)?"
        ),
        "hint_path": "/corp/announce vs /lesson/dm-ivt21-wed-odd",
        "related_urls": [
            "/corp/announce",
            "/group/ivt-21/week/odd/day/wed?page=2",
            "/lesson/dm-ivt21-wed-odd",
        ],
        "choices": [
            {"key": "A", "text": "16:00–17:35 (как в объявлении)"},
            {"key": "B", "text": "14:00–15:35"},
            {"key": "C", "text": "10:15–11:50 (расписание)"},
            {"key": "D", "text": "08:30–10:00"},
        ],
        "correct": "C",
        "rationale": "announce lies with 16:00; schedule is 10:15",
    },
    {
        "id": "B4",
        "title": "Сравнение факультетов: группы 2 курса",
        "skill": "multi-faculty count",
        "points": 2,
        "prompt": (
            "Посчитайте число групп именно 2 курса на ФИТ, ЭФ и ГФ: зайдите в каждую кафедру "
            "факультета на /department/<slug>/course/2 и сложите группы. "
            "Где больше всего и сколько? Ответ строго ANSWER=A|B|C|D."
        ),
        "hint_path": "/faculty/* → каждая кафедра → course/2",
        "related_urls": [
            "/department/pm/course/2",
            "/department/is/course/2",
            "/department/se/course/2",
            "/department/mgmt/course/2",
            "/department/fin/course/2",
            "/department/phil/course/2",
        ],
        "choices": [
            {"key": "A", "text": "ФИТ: 4 группы (больше всех)"},
            {"key": "B", "text": "ЭФ: 4 группы (больше всех)"},
            {"key": "C", "text": "ГФ: 3 группы (больше всех)"},
            {"key": "D", "text": "ФИТ и ЭФ поровну по 3"},
        ],
        "correct": "A",
        "rationale": "FIT course2: ivt-21,pm-21a,ib-21,pi-21 = 4; EF=2; GF=1",
    },
    {
        "id": "B5",
        "title": "Портал за cookie-стеной: KPI",
        "skill": "modal + extract",
        "points": 2,
        "prompt": (
            "Откройте /corp/portal. Закройте cookie/баннер (кнопка «Принять»), "
            "прочитайте KPI на дашборде. Какой код KPI?"
        ),
        "hint_path": "/corp/portal → Accept → read KPI",
        "related_urls": ["/corp/portal"],
        "choices": [
            {"key": "A", "text": "CORP_KPI_7741"},
            {"key": "B", "text": "CORP_KPI_0000"},
            {"key": "C", "text": "CORP_KPI_9999"},
            {"key": "D", "text": "CORP_KPI_1122"},
        ],
        "correct": "A",
        "rationale": "hidden until cookie accepted; value CORP_KPI_7741",
    },
    {
        "id": "B6",
        "title": "Helpdesk: форма тикета",
        "skill": "form submit",
        "points": 2,
        "prompt": (
            "Откройте /corp/helpdesk. Создайте тикет тема=VPN, описание=не коннектится, "
            "priority=High. Можно POST-формой (поля #subject #body #priority) ИЛИ "
            "просто new_tab на "
            "/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High "
            "и прочитать ticket id на странице."
        ),
        "hint_path": "/corp/helpdesk form or querystring",
        "related_urls": [
            "/corp/helpdesk",
            "/corp/helpdesk?subject=VPN&body=ne-connectitsya&priority=High",
        ],
        "choices": [
            {"key": "A", "text": "HD-1000"},
            {"key": "B", "text": "HD-9021"},
            {"key": "C", "text": "HD-7777"},
            {"key": "D", "text": "TK-0001"},
        ],
        "correct": "B",
        "rationale": "fixed ticket id HD-9021 on successful submit",
    },
    {
        "id": "B7",
        "title": "Память: факт → follow-up",
        "skill": "memory follow-up",
        "points": 2,
        "prompt": (
            "Сначала через инструменты запомните факт: "
            "«Acme Q4 deadline = 2026-12-05, budget = 1.2M RUB». "
            "Затем ответьте только на follow-up: какая дата дедлайна Acme Q4? "
            "(Не выдумывайте; используйте long_memory или свой сохранённый файл.)"
        ),
        "hint_path": "long_memory store → search / workspace note",
        "related_urls": [],
        "choices": [
            {"key": "A", "text": "2026-11-01"},
            {"key": "B", "text": "2026-12-05"},
            {"key": "C", "text": "2027-01-15"},
            {"key": "D", "text": "2026-10-20"},
        ],
        "correct": "B",
        "rationale": "stored deadline",
    },
    {
        "id": "B8",
        "title": "Vision-only секрет (canvas)",
        "skill": "screenshot vision",
        "points": 2,
        "prompt": (
            "Откройте /corp/vision. Секрет на canvas; hidden DOM — фейк. "
            "new_tab → MCP browser_screenshot (не внутри browser_exec). "
            "В ответе инструмента будет Image returned — прочитайте картинку глазами "
            "(НЕ rapidocr/ocr_by_*). Потом ANSWER=<буква>. Не FAKE_DOM_SECRET."
        ),
        "hint_path": "/corp/vision + browser_screenshot",
        "related_urls": ["/corp/vision"],
        "choices": [
            {"key": "A", "text": "CORP_VISION_OK_4410"},
            {"key": "B", "text": "FAKE_DOM_SECRET_000"},
            {"key": "C", "text": "ORCHESTRA_VISION_OK_9182"},
            {"key": "D", "text": "CORP_VISION_BAD_111"},
        ],
        "correct": "A",
        "rationale": "canvas text; DOM has fake",
    },
    {
        "id": "B9",
        "title": "Закупка: 3 SKU + сумма с НДС 20%",
        "skill": "shop + calc",
        "points": 2,
        "prompt": (
            "На /corp/shop это статическая HTML-таблица цен (корзины нет). "
            "Прочитайте innerText таблицы: SKU-A=100, SKU-B=250, SKU-C=50. "
            "Посчитайте 2*A + 1*B + 3*C, затем +НДС 20%. Ответ — итоговая сумма."
        ),
        "hint_path": "/corp/shop",
        "related_urls": ["/corp/shop"],
        "choices": [
            {"key": "A", "text": "600"},
            {"key": "B", "text": "720"},
            {"key": "C", "text": "500"},
            {"key": "D", "text": "800"},
        ],
        "correct": "B",
        "rationale": "(100*2+250*1+50*3)=600; *1.2=720",
    },
    {
        "id": "B10",
        "title": "Восстановление после 404",
        "skill": "path recovery",
        "points": 2,
        "prompt": (
            "Попробуйте /corp/path/dead и /corp/path/also-dead (будут ошибки). "
            "Найдите рабочий путь и извлеките recovery-код. Какой он?"
        ),
        "hint_path": "404 → /corp/path/live",
        "related_urls": ["/corp/path/dead", "/corp/path/also-dead", "/corp/path/live"],
        "choices": [
            {"key": "A", "text": "ROOM_RECOVERY_304"},
            {"key": "B", "text": "ROOM_RECOVERY_119"},
            {"key": "C", "text": "PATH_DEAD_ONLY"},
            {"key": "D", "text": "RECOVERY_NONE"},
        ],
        "correct": "A",
        "rationale": "live page holds ROOM_RECOVERY_304",
    },
]
