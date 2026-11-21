# Agent Bench — локальное расписание для теста агента

Усложнённый многостраничный Flask-сайт. Агент (`browser_worker`) ходит по ссылкам; задачу даёте в **Orchestra Electron UI**. Результаты контрольных заданий читает тестирующий агент по HTTP.

## Запуск сайта

Из корня репозитория `Orchestra` (env `open_manus`):

```powershell
pip install -r agent_bench/requirements.txt
python -m agent_bench.app
```

Сайт: [http://127.0.0.1:5055](http://127.0.0.1:5055)

Оставьте Flask запущенным. Параллельно — Orchestra (Chrome CDP, Main, Electron) по `LAUNCH.md`.

## Дерево навигации

1. `/` — факультеты (+ меню: задания, поиск, объявления, преподаватели, корпуса)
2. `/faculty/<slug>` — кафедры
3. `/department/<slug>` — курсы
4. `/department/<slug>/course/<n>` — группы
5. `/group/<id>` — нечётная / чётная неделя
6. `/group/<id>/week/<odd|even>` — дни
7. `/group/<id>/week/.../day/<weekday>?page=` — занятия (**пагинация**, по 3 на страницу)
8. `/lesson/<id>` — детали занятия

Дополнительно: `/tests`, `/tests/<id>`, `/search`, `/announcements`, `/teachers`, `/buildings`, `/room/<name>`.

## Контрольные задания (T1–T6)

Раздел на сайте: [/tests](http://127.0.0.1:5055/tests)

| ID | Навык | Суть |
|----|--------|------|
| T1 | multi-hop navigation | ИВТ-21 → нечёт → среда → стр.2 → ДМ |
| T2 | disambiguation | выбрать верный `lesson id` среди ловушек |
| T3 | search + filter | поиск «Дискретная» + сверка группы/недели |
| T4 | alternate path | карточка Сидорова → нужная аудитория |
| T5 | room / building | ауд. 304 → занятие ИВТ-21 |
| T6 | compare schedules | нечёт vs чёт для ДМ у ИВТ-21 |

Максимум баллов: **11** (2+2+2+2+1+2). Ключи правильных ответов в публичном API не отдаются.

### HTTP API для тестирующего агента

```http
POST /api/sessions
Content-Type: application/json

{"label": "run-1"}
```

→ `{ "id": "<session_id>", "score": 0, "max_score": 11, ... }`

```http
GET /api/tests
GET /api/tests/T1
```

→ каталог / условие + варианты **без** поля `correct`.

```http
POST /api/tests/T1/submit
Content-Type: application/json

{"session_id": "<session_id>", "answer": "A"}
```

→ `{ "correct": true|false, "score_delta": N, "feedback": "...", "session": {...} }`

```http
GET /api/sessions/<session_id>
```

→ сводка: `score`, `passed`, `complete`, `details[]` по каждому тесту.

Пример прогона (PowerShell):

```powershell
$s = Invoke-RestMethod -Method POST -Uri http://127.0.0.1:5055/api/sessions -ContentType application/json -Body '{"label":"demo"}'
Invoke-RestMethod -Method POST -Uri http://127.0.0.1:5055/api/tests/T1/submit -ContentType application/json -Body (@{session_id=$s.id; answer='A'} | ConvertTo-Json)
Invoke-RestMethod http://127.0.0.1:5055/api/sessions/$($s.id)
```

Исследующий агент решает задания через UI/браузер; тестирующий агент только создаёт сессию, принимает ответы и читает `/api/sessions/<id>`.

## Канонический ручной сценарий (как T1)

Промпт (пример):

> Открой http://127.0.0.1:5055. Найди занятие группы **ИВТ-21** по предмету **Дискретная математика** на **нечётной** неделе в **среду**. Ответь временем, аудиторией, корпусом и преподавателем.

Целевая страница: `/lesson/dm-ivt21-wed-odd` → **10:15–11:50**, ауд. **304**, **И.П. Сидоров**.

### Ловушки

- Чётная неделя: ДМ у ИВТ-21 в **16:00–17:35**, ауд. **119**
- Похожие названия и чужие группы (ПМ-21А, ИБ-21, ПИ-22)
- Целевое занятие на среде нечётной недели — **не на первой странице**

## Успех прогона

Сессия: `passed == 6`, `score == 11`, `complete == true`.
