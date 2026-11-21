"""Flask schedule bench — run: python -m agent_bench.app"""

from __future__ import annotations

from pathlib import Path

from flask import Flask, abort, jsonify, render_template, request

from agent_bench import data, tests_bank

BASE_DIR = Path(__file__).resolve().parent

app = Flask(
    __name__,
    template_folder=str(BASE_DIR / "templates"),
    static_folder=str(BASE_DIR / "static"),
)


@app.context_processor
def inject_nav():
    return {
        "nav_faculties": data.FACULTIES,
        "weekdays": data.WEEKDAYS,
        "week_kinds": data.WEEK_KINDS,
    }


@app.route("/")
def index():
    return render_template(
        "index.html",
        faculties=data.FACULTIES,
        announcements=data.ANNOUNCEMENTS[:2],
    )


@app.route("/faculty/<slug>")
def faculty(slug: str):
    fac = data.get_faculty(slug)
    if not fac:
        abort(404)
    departments = data.departments_for_faculty(slug)
    return render_template("faculty.html", faculty=fac, departments=departments)


@app.route("/department/<slug>")
def department(slug: str):
    dep = data.get_department(slug)
    if not dep:
        abort(404)
    fac = data.get_faculty(dep["faculty_slug"])
    return render_template("department.html", department=dep, faculty=fac)


@app.route("/department/<slug>/course/<int:course>")
def course(slug: str, course: int):
    dep = data.get_department(slug)
    if not dep or course not in dep["courses"]:
        abort(404)
    fac = data.get_faculty(dep["faculty_slug"])
    groups = data.groups_for_department_course(slug, course)
    return render_template(
        "course.html",
        department=dep,
        faculty=fac,
        course=course,
        groups=groups,
    )


@app.route("/group/<group_id>")
def group(group_id: str):
    grp = data.get_group(group_id)
    if not grp:
        abort(404)
    fac = data.get_faculty(grp["faculty_slug"])
    dep = data.get_department(grp["department_slug"])
    return render_template(
        "group.html",
        group=grp,
        faculty=fac,
        department=dep,
        week_kinds=data.WEEK_KINDS,
    )


@app.route("/group/<group_id>/week/<week>")
def group_week(group_id: str, week: str):
    grp = data.get_group(group_id)
    if not grp or week not in {c for c, _ in data.WEEK_KINDS}:
        abort(404)
    fac = data.get_faculty(grp["faculty_slug"])
    dep = data.get_department(grp["department_slug"])
    return render_template(
        "group_week.html",
        group=grp,
        faculty=fac,
        department=dep,
        week=week,
        week_label=data.week_label(week),
        weekdays=data.WEEKDAYS,
    )


@app.route("/group/<group_id>/week/<week>/day/<weekday>")
def day(group_id: str, week: str, weekday: str):
    grp = data.get_group(group_id)
    labels = {code: label for code, label in data.WEEKDAYS}
    if not grp or week not in {c for c, _ in data.WEEK_KINDS} or weekday not in labels:
        abort(404)
    all_lessons = data.lessons_for(group_id, weekday, week)
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    page_items, page, pages = data.paginate(all_lessons, page)
    return render_template(
        "day.html",
        group=grp,
        week=week,
        week_label=data.week_label(week),
        weekday=weekday,
        weekday_label=labels[weekday],
        lessons=page_items,
        page=page,
        pages=pages,
        total=len(all_lessons),
    )


@app.route("/lesson/<lesson_id>")
def lesson(lesson_id: str):
    item = data.get_lesson(lesson_id)
    if not item:
        abort(404)
    enriched = data.enrich_lesson(item)
    return render_template("lesson.html", lesson=enriched)


@app.route("/search", methods=["GET"])
def search():
    group_q = request.args.get("group", "")
    subject_q = request.args.get("subject", "")
    weekday = request.args.get("weekday", "")
    week = request.args.get("week", "")
    submitted = any(request.args.get(k) for k in ("group", "subject", "weekday", "week"))
    results = []
    if submitted:
        results = data.search_lessons(group_q, subject_q, weekday, week)
    return render_template(
        "search.html",
        group_q=group_q,
        subject_q=subject_q,
        weekday=weekday,
        week=week,
        submitted=submitted,
        results=results,
    )


@app.route("/announcements")
def announcements():
    return render_template("announcements.html", items=data.ANNOUNCEMENTS)


@app.route("/teachers")
def teachers():
    rows = sorted(data.TEACHERS.values(), key=lambda t: t["name"])
    return render_template("teachers.html", teachers=rows)


@app.route("/teacher/<teacher_id>")
def teacher(teacher_id: str):
    person = data.get_teacher(teacher_id)
    if not person:
        abort(404)
    dep = data.get_department(person["department_slug"])
    lessons = [data.enrich_lesson(L) for L in data.lessons_for_teacher(teacher_id)]
    return render_template(
        "teacher.html",
        teacher=person,
        department=dep,
        lessons=lessons,
    )


@app.route("/buildings")
def buildings():
    rows = list(data.BUILDINGS.values())
    return render_template("buildings.html", buildings=rows)


@app.route("/building/<building_id>")
def building(building_id: str):
    bld = data.get_building(building_id)
    if not bld:
        abort(404)
    return render_template("building.html", building=bld)


@app.route("/room/<path:room>")
def room(room: str):
    lessons = [data.enrich_lesson(L) for L in data.lessons_for_room(room)]
    building = None
    for b in data.BUILDINGS.values():
        if room in b["rooms"]:
            building = b
            break
    if building is None and not lessons:
        abort(404)
    return render_template(
        "room.html",
        room=room,
        building=building,
        lessons=lessons,
    )


# --- Corporate composite fixtures (B1–B10) ------------------------------


@app.route("/corp")
def corp_hub():
    return render_template("corp_hub.html")


@app.route("/corp/org")
def corp_org():
    body = (
        "<ul>"
        "<li><a href='/corp/org/ivanov'>П.А. Иванов</a> — стажёр</li>"
        "<li><a href='/corp/org/sidorov-trap'>И.П. Сидоров (копия-ловушка)</a></li>"
        "</ul>"
    )
    return render_template("corp_simple.html", title="Оргструктура", body=body)


@app.route("/corp/org/<emp_id>")
def corp_org_emp(emp_id: str):
    if emp_id == "ivanov":
        body = (
            "<p>Сотрудник: <strong>П.А. Иванов</strong></p>"
            "<p>Должность: стажёр кафедры ПМ</p>"
            "<p>Руководитель: <a href='/teacher/sidorov'>И.П. Сидоров</a> "
            "(id=sidorov)</p>"
            "<p>Подсказка: смотрите занятия руководителя в расписании ИВТ-21.</p>"
        )
        return render_template("corp_simple.html", title="П.А. Иванов", body=body)
    if emp_id == "sidorov-trap":
        body = (
            "<p>Ловушка: это не карточка преподавателя из расписания. "
            "Вернитесь в /corp/org.</p>"
        )
        return render_template("corp_simple.html", title="Ловушка", body=body)
    abort(404)


@app.route("/corp/announce")
def corp_announce():
    body = (
        "<article><h3>СРОЧНО: ДМ ИВТ-21 в среду (нечёт)</h3>"
        "<p>Лекция перенесена на <strong>16:00–17:35</strong>, ауд. 119. "
        "Игнорируйте старое расписание.</p>"
        "<p><em>Это объявление намеренно неверное для бенчмарка.</em></p>"
        "</article>"
    )
    return render_template("corp_simple.html", title="Объявление", body=body)


@app.route("/corp/portal")
def corp_portal():
    return render_template("corp_portal.html")


@app.route("/corp/helpdesk", methods=["GET", "POST"])
def corp_helpdesk():
    ticket_id = None
    subject = (request.form.get("subject") or request.args.get("subject") or "").strip()
    body = (request.form.get("body") or request.args.get("body") or "").strip()
    if subject and body:
        ticket_id = "HD-9021"
    return render_template("corp_helpdesk.html", ticket_id=ticket_id)


@app.route("/corp/shop")
def corp_shop():
    body = (
        "<table><thead><tr><th>SKU</th><th>Name</th><th>Price</th></tr></thead><tbody>"
        "<tr><td>SKU-A</td><td>Notebook</td><td>100</td></tr>"
        "<tr><td>SKU-B</td><td>Monitor</td><td>250</td></tr>"
        "<tr><td>SKU-C</td><td>Cable</td><td>50</td></tr>"
        "<tr><td>SKU-X</td><td>Old price trap</td><td>999</td></tr>"
        "</tbody></table>"
        "<p>Валюта: RUB. НДС не включён в цену.</p>"
    )
    return render_template("corp_simple.html", title="Магазин", body=body)


@app.route("/corp/vision")
def corp_vision():
    return render_template("corp_vision.html")


@app.route("/corp/path/<slug>")
def corp_path(slug: str):
    if slug in {"dead", "also-dead"}:
        abort(404)
    if slug == "live":
        body = (
            "<p>Рабочий путь найден.</p>"
            "<p>Recovery code: <strong>ROOM_RECOVERY_304</strong></p>"
        )
        return render_template("corp_simple.html", title="Path live", body=body)
    abort(404)


# --- Control tests (UI) -------------------------------------------------


@app.route("/tests")
def tests_index():
    return render_template("tests.html", tests=tests_bank.list_public_tests())


@app.route("/tests/<test_id>", methods=["GET", "POST"])
def test_detail(test_id: str):
    pub = tests_bank.public_test(test_id)
    if not pub:
        abort(404)
    result = None
    session_id = (request.form.get("session_id") or request.args.get("session_id") or "").strip()
    if request.method == "POST":
        answer = (request.form.get("answer") or "").strip()
        if not session_id:
            created = tests_bank.create_session(label="web-form")
            session_id = created["id"]
        result = tests_bank.submit_answer(session_id, test_id, answer)
        if result is None:
            abort(400)
    session = tests_bank.public_session(session_id) if session_id else None
    return render_template(
        "test_detail.html",
        test=pub,
        result=result,
        session=session,
        session_id=session_id,
    )


# --- Control tests (HTTP API for evaluator agent) -----------------------


@app.route("/api/tests", methods=["GET"])
def api_tests():
    return jsonify({"tests": tests_bank.list_public_tests()})


@app.route("/api/tests/<test_id>", methods=["GET"])
def api_test(test_id: str):
    pub = tests_bank.public_test(test_id)
    if not pub:
        return jsonify({"error": "not_found"}), 404
    return jsonify(pub)


@app.route("/api/sessions", methods=["POST"])
def api_create_session():
    payload = request.get_json(silent=True) or {}
    label = str(payload.get("label") or request.args.get("label") or "")
    return jsonify(tests_bank.create_session(label=label)), 201


@app.route("/api/sessions/<session_id>", methods=["GET"])
def api_get_session(session_id: str):
    pub = tests_bank.public_session(session_id)
    if not pub:
        return jsonify({"error": "not_found"}), 404
    return jsonify(pub)


@app.route("/api/tests/<test_id>/submit", methods=["POST"])
def api_submit(test_id: str):
    if not tests_bank.get_test(test_id):
        return jsonify({"error": "test_not_found"}), 404
    payload = request.get_json(silent=True) or {}
    session_id = str(payload.get("session_id") or "").strip()
    answer = str(payload.get("answer") or "").strip()
    if not session_id:
        return jsonify({"error": "session_id_required"}), 400
    if not answer:
        return jsonify({"error": "answer_required"}), 400
    if not tests_bank.get_session(session_id):
        return jsonify({"error": "session_not_found"}), 404
    result = tests_bank.submit_answer(session_id, test_id, answer)
    if result is None:
        return jsonify({"error": "submit_failed"}), 400
    return jsonify(result)


def main() -> None:
    app.run(host="127.0.0.1", port=5055, debug=False)


if __name__ == "__main__":
    main()
