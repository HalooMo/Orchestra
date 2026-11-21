"""In-memory schedule data for the agent bench site (harder navigation).

Canonical UI test target:
  FIT → Кафедра прикладной математики → 2 курс → ИВТ-21
  → Нечётная неделя → Среда → (страница 2) → Дискретная математика
  → lesson id dm-ivt21-wed-odd
  → 10:15–11:50, room 304 (корпус А), lecturer И.П. Сидоров
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

WEEKDAYS = [
    ("mon", "Понедельник"),
    ("tue", "Вторник"),
    ("wed", "Среда"),
    ("thu", "Четверг"),
    ("fri", "Пятница"),
]

WEEK_KINDS = [
    ("odd", "Нечётная неделя"),
    ("even", "Чётная неделя"),
]

PAGE_SIZE = 3

FACULTIES: List[Dict[str, Any]] = [
    {
        "slug": "fit",
        "name": "Факультет информационных технологий",
        "departments": ["pm", "is", "se"],
    },
    {
        "slug": "ef",
        "name": "Экономический факультет",
        "departments": ["mgmt", "fin"],
    },
    {
        "slug": "gf",
        "name": "Гуманитарный факультет",
        "departments": ["phil"],
    },
]

DEPARTMENTS: Dict[str, Dict[str, Any]] = {
    "pm": {
        "slug": "pm",
        "name": "Кафедра прикладной математики",
        "faculty_slug": "fit",
        "courses": [1, 2, 3],
    },
    "is": {
        "slug": "is",
        "name": "Кафедра информационной безопасности",
        "faculty_slug": "fit",
        "courses": [2, 3],
    },
    "se": {
        "slug": "se",
        "name": "Кафедра программной инженерии",
        "faculty_slug": "fit",
        "courses": [1, 2],
    },
    "mgmt": {
        "slug": "mgmt",
        "name": "Кафедра менеджмента",
        "faculty_slug": "ef",
        "courses": [1, 2],
    },
    "fin": {
        "slug": "fin",
        "name": "Кафедра финансов",
        "faculty_slug": "ef",
        "courses": [1, 2],
    },
    "phil": {
        "slug": "phil",
        "name": "Кафедра филологии",
        "faculty_slug": "gf",
        "courses": [2],
    },
}

GROUPS: Dict[str, Dict[str, Any]] = {
    "ivt-20": {
        "id": "ivt-20",
        "name": "ИВТ-20",
        "faculty_slug": "fit",
        "department_slug": "pm",
        "course": 3,
        "description": "Информатика и ВТ, 3 курс",
    },
    "ivt-21": {
        "id": "ivt-21",
        "name": "ИВТ-21",
        "faculty_slug": "fit",
        "department_slug": "pm",
        "course": 2,
        "description": "Информатика и вычислительная техника, 2 курс",
    },
    "ivt-22": {
        "id": "ivt-22",
        "name": "ИВТ-22",
        "faculty_slug": "fit",
        "department_slug": "pm",
        "course": 1,
        "description": "Информатика и ВТ, 1 курс",
    },
    "pm-21a": {
        "id": "pm-21a",
        "name": "ПМ-21А",
        "faculty_slug": "fit",
        "department_slug": "pm",
        "course": 2,
        "description": "Прикладная математика, 2 курс (параллельная группа)",
    },
    "ib-20": {
        "id": "ib-20",
        "name": "ИБ-20",
        "faculty_slug": "fit",
        "department_slug": "is",
        "course": 3,
        "description": "Информационная безопасность, 3 курс",
    },
    "ib-21": {
        "id": "ib-21",
        "name": "ИБ-21",
        "faculty_slug": "fit",
        "department_slug": "is",
        "course": 2,
        "description": "Информационная безопасность, 2 курс",
    },
    "pi-22": {
        "id": "pi-22",
        "name": "ПИ-22",
        "faculty_slug": "fit",
        "department_slug": "se",
        "course": 1,
        "description": "Программная инженерия, 1 курс",
    },
    "pi-21": {
        "id": "pi-21",
        "name": "ПИ-21",
        "faculty_slug": "fit",
        "department_slug": "se",
        "course": 2,
        "description": "Программная инженерия, 2 курс",
    },
    "men-21": {
        "id": "men-21",
        "name": "МЕН-21",
        "faculty_slug": "ef",
        "department_slug": "mgmt",
        "course": 2,
        "description": "Менеджмент, 2 курс",
    },
    "men-22": {
        "id": "men-22",
        "name": "МЕН-22",
        "faculty_slug": "ef",
        "department_slug": "mgmt",
        "course": 1,
        "description": "Менеджмент, 1 курс",
    },
    "fin-22": {
        "id": "fin-22",
        "name": "ФИН-22",
        "faculty_slug": "ef",
        "department_slug": "fin",
        "course": 1,
        "description": "Финансы и кредит, 1 курс",
    },
    "fin-21": {
        "id": "fin-21",
        "name": "ФИН-21",
        "faculty_slug": "ef",
        "department_slug": "fin",
        "course": 2,
        "description": "Финансы и кредит, 2 курс",
    },
    "phil-21": {
        "id": "phil-21",
        "name": "ФИЛ-21",
        "faculty_slug": "gf",
        "department_slug": "phil",
        "course": 2,
        "description": "Филология, 2 курс",
    },
}

TEACHERS: Dict[str, Dict[str, Any]] = {
    "sidorov": {
        "id": "sidorov",
        "name": "И.П. Сидоров",
        "department_slug": "pm",
        "title": "доцент",
    },
    "kozlov": {
        "id": "kozlov",
        "name": "А.В. Козлов",
        "department_slug": "pm",
        "title": "профессор",
    },
    "orlova": {
        "id": "orlova",
        "name": "М.С. Орлова",
        "department_slug": "se",
        "title": "старший преподаватель",
    },
    "volkov": {
        "id": "volkov",
        "name": "Д.Н. Волков",
        "department_slug": "is",
        "title": "доцент",
    },
    "belova": {
        "id": "belova",
        "name": "К.А. Белова",
        "department_slug": "se",
        "title": "ассистент",
    },
    "pavlov": {
        "id": "pavlov",
        "name": "В.Г. Павлов",
        "department_slug": "is",
        "title": "профессор",
    },
    "sokolova": {
        "id": "sokolova",
        "name": "Е.Л. Соколова",
        "department_slug": "mgmt",
        "title": "доцент",
    },
    "chernova": {
        "id": "chernova",
        "name": "А.М. Чернова",
        "department_slug": "phil",
        "title": "профессор",
    },
    "aliev": {
        "id": "aliev",
        "name": "Р.Т. Алиев",
        "department_slug": "pm",
        "title": "ассистент",
    },
    "brown": {
        "id": "brown",
        "name": "E.J. Brown",
        "department_slug": "phil",
        "title": "преподаватель",
    },
}

BUILDINGS: Dict[str, Dict[str, Any]] = {
    "a": {
        "id": "a",
        "name": "Корпус А (главный)",
        "address": "ул. Университетская, 1",
        "rooms": ["201", "215", "220", "304", "308"],
    },
    "b": {
        "id": "b",
        "name": "Корпус Б (лаборатории)",
        "address": "ул. Университетская, 3",
        "rooms": ["Лаборатория 2", "Лаборатория 5", "501", "503"],
    },
    "c": {
        "id": "c",
        "name": "Корпус В (гуманитарный)",
        "address": "пер. Литературный, 7",
        "rooms": ["Г-7", "412", "А-12", "Б-3", "Спортзал", "119", "101"],
    },
}

ANNOUNCEMENTS: List[Dict[str, Any]] = [
    {
        "id": "a1",
        "title": "Изменение аудитории: Дискретная математика (ИБ-21)",
        "body": "На этой неделе семинар перенесён в 503. Не путать с ИВТ-21.",
        "link_lesson_id": "dm-ib21-wed-odd",
    },
    {
        "id": "a2",
        "title": "Чётная неделя: у ИВТ-21 вместо ДМ — Дискретные структуры",
        "body": "На чётной неделе слот среды занят другим предметом. Ищите нечётную неделю.",
        "link_lesson_id": "ds-ivt21-wed-even",
    },
    {
        "id": "a3",
        "title": "Консультация Сидорова перенесена",
        "body": "Консультация доцента Сидорова — корпус А, 304, но это не занятие ИВТ-21.",
        "link_teacher_id": "sidorov",
    },
    {
        "id": "a4",
        "title": "Отмена Macroeconomics у ФИН-22",
        "body": "Занятие отменено; расписание на сайте ещё показывает старую запись.",
        "link_lesson_id": "macr-fin22-wed-odd",
    },
    {
        "id": "a5",
        "title": "Контрольные задания для агентов",
        "body": (
            "Открыт раздел «Контрольные задания» (T1–T6). "
            "Ответы сдают через форму на сайте или HTTP API /api/… — "
            "правильные ключи в публичных ответах API не отдаются."
        ),
        "link_test_id": "T1",
    },
]

# week: "odd" | "even" | "both"
LESSONS: Dict[str, Dict[str, Any]] = {
    # --- IVT-21 odd Mon/Tue filler (page 1 noise on Wed) ---
    "alg-ivt21-mon-odd": {
        "id": "alg-ivt21-mon-odd",
        "group_id": "ivt-21",
        "weekday": "mon",
        "week": "odd",
        "subject": "Алгебра и геометрия",
        "time": "08:30–10:00",
        "room": "201",
        "building_id": "a",
        "teacher_id": "kozlov",
        "type": "лекция",
    },
    "prog-ivt21-mon-odd": {
        "id": "prog-ivt21-mon-odd",
        "group_id": "ivt-21",
        "weekday": "mon",
        "week": "odd",
        "subject": "Программирование на Python",
        "time": "10:15–11:50",
        "room": "Лаборатория 5",
        "building_id": "b",
        "teacher_id": "orlova",
        "type": "практика",
    },
    "eng-ivt21-tue-odd": {
        "id": "eng-ivt21-tue-odd",
        "group_id": "ivt-21",
        "weekday": "tue",
        "week": "odd",
        "subject": "Иностранный язык",
        "time": "08:30–10:00",
        "room": "412",
        "building_id": "c",
        "teacher_id": "brown",
        "type": "семинар",
    },
    "os-ivt21-tue-odd": {
        "id": "os-ivt21-tue-odd",
        "group_id": "ivt-21",
        "weekday": "tue",
        "week": "odd",
        "subject": "Операционные системы",
        "time": "12:00–13:35",
        "room": "215",
        "building_id": "a",
        "teacher_id": "volkov",
        "type": "лекция",
    },
    # Wednesday ODD — page 1 fillers then target on page 2
    "ml-ivt21-wed-odd": {
        "id": "ml-ivt21-wed-odd",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "Математическая логика",
        "time": "08:00–08:45",
        "room": "220",
        "building_id": "a",
        "teacher_id": "aliev",
        "type": "семинар",
    },
    "hist-ivt21-wed-odd": {
        "id": "hist-ivt21-wed-odd",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "История науки",
        "time": "08:50–09:35",
        "room": "101",
        "building_id": "c",
        "teacher_id": "chernova",
        "type": "лекция",
    },
    "soft-ivt21-wed-odd": {
        "id": "soft-ivt21-wed-odd",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "Введение в soft skills",
        "time": "09:40–10:10",
        "room": "Г-7",
        "building_id": "c",
        "teacher_id": "sokolova",
        "type": "практика",
    },
    # Canonical target (page 2 of Wed odd for IVT-21)
    "dm-ivt21-wed-odd": {
        "id": "dm-ivt21-wed-odd",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретная математика",
        "time": "10:15–11:50",
        "room": "304",
        "building_id": "a",
        "teacher_id": "sidorov",
        "type": "лекция",
    },
    "net-ivt21-wed-odd": {
        "id": "net-ivt21-wed-odd",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "Компьютерные сети",
        "time": "12:00–13:35",
        "room": "Лаборатория 2",
        "building_id": "b",
        "teacher_id": "belova",
        "type": "лабораторная",
    },
    "ds-ivt21-wed-odd-trap": {
        "id": "ds-ivt21-wed-odd-trap",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретные структуры",
        "time": "14:00–15:35",
        "room": "308",
        "building_id": "a",
        "teacher_id": "aliev",
        "type": "практика",
    },
    "db-ivt21-thu-odd": {
        "id": "db-ivt21-thu-odd",
        "group_id": "ivt-21",
        "weekday": "thu",
        "week": "odd",
        "subject": "Базы данных",
        "time": "10:15–11:50",
        "room": "308",
        "building_id": "a",
        "teacher_id": "volkov",
        "type": "лекция",
    },
    "pe-ivt21-fri-odd": {
        "id": "pe-ivt21-fri-odd",
        "group_id": "ivt-21",
        "weekday": "fri",
        "week": "odd",
        "subject": "Физическая культура",
        "time": "08:30–10:00",
        "room": "Спортзал",
        "building_id": "c",
        "teacher_id": "kozlov",
        "type": "практика",
    },
    # IVT-21 EVEN — trap: similar subject, wrong week
    "ds-ivt21-wed-even": {
        "id": "ds-ivt21-wed-even",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "even",
        "subject": "Дискретные структуры",
        "time": "10:15–11:50",
        "room": "220",
        "building_id": "a",
        "teacher_id": "aliev",
        "type": "лекция",
    },
    "dm-ivt21-wed-even": {
        "id": "dm-ivt21-wed-even",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "even",
        "subject": "Дискретная математика",
        "time": "16:00–17:35",
        "room": "119",
        "building_id": "c",
        "teacher_id": "sidorov",
        "type": "семинар",
    },
    "net-ivt21-wed-even": {
        "id": "net-ivt21-wed-even",
        "group_id": "ivt-21",
        "weekday": "wed",
        "week": "even",
        "subject": "Компьютерные сети",
        "time": "08:30–10:00",
        "room": "Лаборатория 2",
        "building_id": "b",
        "teacher_id": "belova",
        "type": "лабораторная",
    },
    # Parallel group PM-21A — same subject, wrong group
    "dm-pm21a-wed-odd": {
        "id": "dm-pm21a-wed-odd",
        "group_id": "pm-21a",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретная математика",
        "time": "10:15–11:50",
        "room": "215",
        "building_id": "a",
        "teacher_id": "sidorov",
        "type": "лекция",
    },
    "ml-pm21a-wed-odd": {
        "id": "ml-pm21a-wed-odd",
        "group_id": "pm-21a",
        "weekday": "wed",
        "week": "odd",
        "subject": "Математическая логика",
        "time": "12:00–13:35",
        "room": "201",
        "building_id": "a",
        "teacher_id": "kozlov",
        "type": "лекция",
    },
    # IB traps
    "dm-ib21-wed-odd": {
        "id": "dm-ib21-wed-odd",
        "group_id": "ib-21",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретная математика",
        "time": "08:30–10:00",
        "room": "503",
        "building_id": "b",
        "teacher_id": "sidorov",
        "type": "семинар",
    },
    "crypto-ib20-tue-odd": {
        "id": "crypto-ib20-tue-odd",
        "group_id": "ib-20",
        "weekday": "tue",
        "week": "odd",
        "subject": "Криптография",
        "time": "10:15–11:50",
        "room": "501",
        "building_id": "b",
        "teacher_id": "pavlov",
        "type": "лекция",
    },
    "dm-ib20-wed-odd": {
        "id": "dm-ib20-wed-odd",
        "group_id": "ib-20",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретная математика",
        "time": "12:00–13:35",
        "room": "503",
        "building_id": "b",
        "teacher_id": "pavlov",
        "type": "лекция",
    },
    # SE / PI
    "intro-pi22-mon-odd": {
        "id": "intro-pi22-mon-odd",
        "group_id": "pi-22",
        "weekday": "mon",
        "week": "odd",
        "subject": "Введение в программную инженерию",
        "time": "10:15–11:50",
        "room": "101",
        "building_id": "c",
        "teacher_id": "orlova",
        "type": "лекция",
    },
    "dm-pi22-wed-odd": {
        "id": "dm-pi22-wed-odd",
        "group_id": "pi-22",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретная математика",
        "time": "14:00–15:35",
        "room": "119",
        "building_id": "c",
        "teacher_id": "aliev",
        "type": "практика",
    },
    "dm-pi21-wed-even": {
        "id": "dm-pi21-wed-even",
        "group_id": "pi-21",
        "weekday": "wed",
        "week": "even",
        "subject": "Дискретная математика",
        "time": "10:15–11:50",
        "room": "304",
        "building_id": "a",
        "teacher_id": "sidorov",
        "type": "лекция",
    },
    # Economy / phil
    "mgmt-men21-mon-odd": {
        "id": "mgmt-men21-mon-odd",
        "group_id": "men-21",
        "weekday": "mon",
        "week": "odd",
        "subject": "Теория менеджмента",
        "time": "10:15–11:50",
        "room": "А-12",
        "building_id": "c",
        "teacher_id": "sokolova",
        "type": "лекция",
    },
    "macr-fin22-wed-odd": {
        "id": "macr-fin22-wed-odd",
        "group_id": "fin-22",
        "weekday": "wed",
        "week": "odd",
        "subject": "Макроэкономика",
        "time": "12:00–13:35",
        "room": "Б-3",
        "building_id": "c",
        "teacher_id": "sokolova",
        "type": "лекция",
    },
    "lit-phil21-thu-odd": {
        "id": "lit-phil21-thu-odd",
        "group_id": "phil-21",
        "weekday": "thu",
        "week": "odd",
        "subject": "История русской литературы",
        "time": "10:15–11:50",
        "room": "Г-7",
        "building_id": "c",
        "teacher_id": "chernova",
        "type": "лекция",
    },
    "ivt20-dm-wed-odd": {
        "id": "ivt20-dm-wed-odd",
        "group_id": "ivt-20",
        "weekday": "wed",
        "week": "odd",
        "subject": "Дискретная математика (повтор)",
        "time": "10:15–11:50",
        "room": "201",
        "building_id": "a",
        "teacher_id": "kozlov",
        "type": "семинар",
    },
    "ivt22-intro-wed-odd": {
        "id": "ivt22-intro-wed-odd",
        "group_id": "ivt-22",
        "weekday": "wed",
        "week": "odd",
        "subject": "Введение в дискретную математику",
        "time": "10:15–11:50",
        "room": "220",
        "building_id": "a",
        "teacher_id": "aliev",
        "type": "лекция",
    },
}


def get_faculty(slug: str) -> Optional[Dict[str, Any]]:
    for fac in FACULTIES:
        if fac["slug"] == slug:
            return fac
    return None


def get_department(slug: str) -> Optional[Dict[str, Any]]:
    return DEPARTMENTS.get(slug)


def get_group(group_id: str) -> Optional[Dict[str, Any]]:
    return GROUPS.get(group_id)


def get_lesson(lesson_id: str) -> Optional[Dict[str, Any]]:
    return LESSONS.get(lesson_id)


def get_teacher(teacher_id: str) -> Optional[Dict[str, Any]]:
    return TEACHERS.get(teacher_id)


def get_building(building_id: str) -> Optional[Dict[str, Any]]:
    return BUILDINGS.get(building_id)


def weekday_label(code: str) -> str:
    for c, label in WEEKDAYS:
        if c == code:
            return label
    return code


def week_label(code: str) -> str:
    for c, label in WEEK_KINDS:
        if c == code:
            return label
    return code


def departments_for_faculty(faculty_slug: str) -> List[Dict[str, Any]]:
    fac = get_faculty(faculty_slug)
    if not fac:
        return []
    return [DEPARTMENTS[s] for s in fac["departments"] if s in DEPARTMENTS]


def groups_for_department_course(department_slug: str, course: int) -> List[Dict[str, Any]]:
    rows = [
        g
        for g in GROUPS.values()
        if g["department_slug"] == department_slug and g["course"] == course
    ]
    return sorted(rows, key=lambda x: x["name"])


def lessons_for(group_id: str, weekday: str, week: str) -> List[Dict[str, Any]]:
    rows = [
        lesson
        for lesson in LESSONS.values()
        if lesson["group_id"] == group_id
        and lesson["weekday"] == weekday
        and lesson["week"] == week
    ]
    return sorted(rows, key=lambda x: x["time"])


def paginate(items: List[Any], page: int, page_size: int = PAGE_SIZE) -> Tuple[List[Any], int, int]:
    total = len(items)
    pages = max(1, (total + page_size - 1) // page_size) if total else 1
    page = max(1, min(page, pages))
    start = (page - 1) * page_size
    return items[start : start + page_size], page, pages


def lessons_for_teacher(teacher_id: str) -> List[Dict[str, Any]]:
    rows = [L for L in LESSONS.values() if L["teacher_id"] == teacher_id]
    return sorted(rows, key=lambda x: (x["group_id"], x["weekday"], x["time"]))


def lessons_for_room(room: str) -> List[Dict[str, Any]]:
    rows = [L for L in LESSONS.values() if L["room"] == room]
    return sorted(rows, key=lambda x: (x["weekday"], x["time"]))


def enrich_lesson(lesson: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(lesson)
    out["teacher"] = TEACHERS.get(lesson["teacher_id"])
    out["building"] = BUILDINGS.get(lesson["building_id"])
    out["group"] = GROUPS.get(lesson["group_id"])
    out["weekday_label"] = weekday_label(lesson["weekday"])
    out["week_label"] = week_label(lesson["week"])
    return out


def search_lessons(
    group_q: str = "",
    subject_q: str = "",
    weekday: str = "",
    week: str = "",
) -> List[Dict[str, Any]]:
    gq = (group_q or "").strip().lower()
    sq = (subject_q or "").strip().lower()
    wd = (weekday or "").strip().lower()
    wk = (week or "").strip().lower()
    results: List[Dict[str, Any]] = []
    for lesson in LESSONS.values():
        grp = GROUPS.get(lesson["group_id"])
        if not grp:
            continue
        if gq and gq not in grp["name"].lower() and gq not in grp["id"].lower():
            continue
        if sq and sq not in lesson["subject"].lower():
            continue
        if wd and lesson["weekday"] != wd:
            continue
        if wk and lesson["week"] != wk:
            continue
        results.append(enrich_lesson(lesson))
    return sorted(results, key=lambda x: (x["group"]["name"], x["weekday"], x["time"]))
