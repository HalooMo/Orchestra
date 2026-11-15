# Orchestra — инженерное описание продукта

Документ фиксирует **фактическую** архитектуру репозитория `Orchestra` по коду. Цели и видение — в `PRD.md`; здесь только то, что уже есть в дереве проекта.

---

## 1. Что это

Orchestra — локальный control plane + runtime агентов на базе OpenManus:

- **Main** (`admin/`) — FastAPI-сервис: очередь задач оркестратора, жизненный цикл воркеров, коннекторы, таймер notes, чат UI, медиа.
- **Оркестратор** — долгоживущий процесс `OpenManus/main.py --daemon` (агент Manus без `--agent-id`).
- **Воркеры** — отдельные процессы `OpenManus/main.py --agent-id <id>` по профилям из `agents/`.
- **Клиент** — Electron + React UI (`ui/`), чат с Main.
- **LongMemory** — Qdrant, коллекция на агента (`agent_{id}`).

Текущий runtime воркеров: **subprocess** на хосте. `worker_runtime = "firecracker"` в конфиге **отклонён** (`NotImplementedError` в `admin/settings.py` / `admin/worker_runtime.py`).

Не используется: OpenManus PlanningFlow / FlowFactory (см. `PRD.md`).

---

## 2. Карта каталогов

| Путь | Роль |
|------|------|
| `admin/` | Control plane: API, MainService, таймер, коннекторы, vault, runtime |
| `OpenManus/` | Runtime агента (Manus / ToolCallAgent), инструменты, LLM, MCP |
| `agents/` | Профили агентов: `agent.json`, `tools.json`, `rules.md`, опционально `mcp.json`, `dynamic_tools.json` |
| `ui/` | Desktop-клиент (Vite + Electron) |
| `data/` | `connectors.json`, vault, static-медиа, каталог MCP |
| `Qdrant/` | Локальный Qdrant + storage коллекций |
| `scripts/` | Вспомогательные bat/ps1 для поднятия стека |
| `PRD.md` | Продуктовое видение (не runtime-спека) |

Корень OpenManus для агента: workspace обычно `OpenManus/workspace`. Конфиг: `OpenManus/config/config.toml` (образец — `config.example.toml`).

---

## 3. Роли и потоки

### 3.1 Main (администратор)

Точка входа: `uvicorn admin.api:app` → `admin.api.create_app()`.

При старте lifespan:

1. `MainService` — обработка команд (`/v1/command` и внутренний queue-bridge).
2. `NotesTimer` — опрос `OpenManus/config/notes.json`.
3. `OrchestratorRuntime` — subprocess `main.py --daemon` + watchdog (если не `dry_run`).

Секреты коннекторов: Vault (`file` или Windows Credential Manager). Метаданные без секретов — `data/connectors.json`.

### 3.2 Оркестратор (Manus daemon)

`OrchestratorRuntime` запускает:

```text
python OpenManus/main.py --daemon --main-url <url> [--main-token <token>]
```

Цикл (`_daemon_loop` в `OpenManus/main.py`):

1. `POST /v1/orchestrator/tasks/claim`
2. если задача есть — `agent.run(...)` с текстом задачи
3. `POST /v1/orchestrator/tasks/{id}/complete` со статусом и результатом
4. `terminate` завершает **задачу**, не процесс

Лимит шагов: `[orchestra].daemon_max_steps` (по умолчанию 16, clamp 4…25).

Инструменты оркестратора по умолчанию (`_default_manus_tools` + при наличии Main):

- `python_execute`, `str_replace_editor`, `ask_human`
- `long_memory` (`agent_id=manus`)
- `time_space`, `connector_tool`, `terminate`
- `main_tool` (динамические tools)
- `child_manage` (только у оркестратора)
- при bind Main также `mcp_connector`, `media_tool`
- MCP из `agents/manus/mcp.json` (+ legacy `[mcp]` из config.toml)

### 3.3 Воркеры

Профиль: `agents/{agent_id}/`. Запуск через Main (`child_manage` → `MainService` → `SubprocessRuntime`):

```text
python OpenManus/main.py --agent-id programmer [--prompt "..."] --main-url ... [--main-token ...]
```

`Manus.create(agent_id=...)` грузит профиль: `rules.md` → system prompt, `tools.json` → набор tools. `child_manage` в профиле воркера **игнорируется**. Автодобавление: `terminate`, `connector_tool`.

Пример: пользователь просит «почини скрипт» → оркестратор `child_manage(action=start, agent_id=programmer, prompt=...)` → воркер крутит ReAct с `python_execute` / `str_replace_editor` в workspace.

### 3.4 Клиент (UI)

`ui/`: Electron (`electron/main.cjs`) + React (`src/App.tsx`). Настройки: `mainUrl`, `mainToken` (через `window.orchestra`).

Типичный цикл:

1. `GET /v1/chat/session` — сессия (in-memory, MVP)
2. пользователь шлёт текст/файлы → `POST /v1/media` + `POST /v1/chat/sessions/{id}/messages`
3. Main ставит задачу в `OrchestratorTaskRegistry` с `source=ui:{session_id}`
4. UI поллит сессию (`thinking` / `idle`), статус оркестратора — `GET /v1/orchestrator/status`
5. ответ агента может уйти в UI через коннектор `ui_desktop` (`connector_tool` → `send_message` / `send_document` / …)

Без Electron (`npm run electron:dev`) приложение предупреждает, что браузерного режима недостаточно.

### 3.5 Сквозной пример (UI → ответ)

```text
[Electron UI]  POST /v1/chat/sessions/{id}/messages  text="Найди PDF и пришли"
       ↓
[Main]  enqueue OrchestratorTask  source=ui:<session>
       ↓
[Manus daemon]  claim → think/act (tools) → complete
       ↓
[Manus]  connector_tool execute ui_desktop send_message / send_document
       ↓
[Main]  пишет в ChatSession → UI видит сообщение при poll
```

Приоритет claim: `inbound:*` > `ui:*` > остальное (`api`, timer).

---

## 4. Профили агентов (`agents/`)

Обязательные файлы (для воркера): `agent.json`, `tools.json`, `rules.md`. Опционально: `mcp.json`, `dynamic_tools.json` (MainTool).

| agent_id | Назначение (из description / tools) |
|----------|-------------------------------------|
| `manus` | Профиль оркестратора: hints + `mcp.json`; runtime-tools — default Manus, не `tools.json`. MCP refs: `browser_use`, `fetch`, `higgsfield`, `tavily`, `vk`, `rapidocr` |
| `programmer` | Код: `python_execute`, `str_replace_editor`, `ask_human`, `long_memory`, `terminate`. MCP: `fetch`, `github`, `git` |
| `doc_worker` | Документы: python/editor/media + `mcp_kitchensink_*`. MCP: `yandex`, `kitchensink`, `kitchensink_xl`, `kitchensink_ppt` |
| `browser_worker` | Скриншоты: tools `["browser_use"]` (отдельного `mcp.json` нет) |
| `example_worker` | Минимальный пример: `long_memory`, `python_execute`, `terminate` |

Создание профиля с нуля: `child_manage` action `create` → `MainService.write_worker_profile` пишет каталог с `description`, `rules`, `tools`, опционально `mcpServers` / `include_higgsfield_mcp`.

---

## 5. Инструменты (узлы Tool)

Базовый контракт: `BaseTool` в `OpenManus/app/tool/base.py`, коллекция — `ToolCollection`. Агент — `ToolCallAgent` (ReAct: think → call tools → observe).

### 5.1 Ядро Orchestra

| Tool | Кто | Что делает |
|------|-----|------------|
| `child_manage` | только оркестратор | `create` / `start` / `stop` / `delete` / `list_workers` через Main transport |
| `main_tool` | оркестратор или воркер с именем в profile | CRUD кастомных tools → `agents/{id}/dynamic_tools.json`; код в sandbox builtins, результат в `result` |
| `long_memory` | по профилю | Qdrant: write/search/list/get/update/delete; коллекция `{collection_prefix}{agent_id}` |
| `time_space` | по профилю | CRUD notes в `OpenManus/config/notes.json`; **не** исполняет события |
| `connector_tool` | почти все | `list` / `execute` на Main; секреты не отдаются агенту |
| `mcp_connector` | при Main | удалённый MCP через Main (`mcp_list` / `mcp_execute`) |
| `media_tool` | при Main | регистрация файлов в Main media store, публичные URL |
| `terminate` | все | конец задачи / run |

Пример вызова `child_manage` (смысл, не дословный JSON LLM):

```json
{
  "action": "create",
  "agent_id": "med_helper",
  "environment": {
    "description": "Медицинский помощник по справочникам",
    "rules": "Отвечай кратко. Не ставь диагнозов.",
    "tools": ["long_memory", "web_search", "terminate"]
  }
}
```

Пример `time_space` create:

```json
{
  "action": "create",
  "id": "morning_brief",
  "event": { "type": "time", "at": "2026-11-01T07:00:00Z" },
  "action_spec": {
    "type": "orchestrator_task",
    "prompt": "Краткий утренний статус задач"
  },
  "one_shot": true
}
```

События notes: `time` | `interval`. Действия: `start` | `stop` | `delete` | `run_tool` | `notify` | `orchestrator_task`. Исполнитель — `admin.timer.NotesTimer`. Для `run_tool` поднимается `admin/tool_runner.py`; whitelist инструментов — только `python_execute`.

### 5.2 Общие OpenManus tools (часто в профилях)

`python_execute`, `str_replace_editor`, `ask_human`, `web_search`, `bash`, и др. в `OpenManus/app/tool/`. В профиле попадают только имена из `tools.json` (плюс авто-добавления).

`computer_use_tool` — наследие Daytona/sandbox OpenManus; это **не** клиентский Controller из PRD.

---

## 6. Main HTTP API (сжато)

Авторизация: если `[orchestra].main_token` непустой — `Authorization: Bearer …`. Пустой token = auth выключен (dev).

| Метод | Путь | Назначение |
|-------|------|------------|
| GET | `/health` | ok + статус оркестратора |
| POST | `/v1/command` | те же actions, что Queue/ChildManage/MainTool |
| GET | `/v1/orchestrator/status` | running/stopped, pid, queued_tasks |
| POST | `/v1/orchestrator/tasks` | поставить задачу |
| POST | `/v1/orchestrator/tasks/claim` | daemon забирает задачу |
| POST | `/v1/orchestrator/tasks/{id}/complete` | завершение |
| CRUD | `/v1/connectors…` | реестр коннекторов + secrets |
| GET | `/v1/oauth/callback` | OAuth redirect |
| POST | `/v1/connectors/{id}/telegram/webhook` | inbound Telegram |
| POST | `/v1/inbound/{connector_id}` | ручной/общий inbound текст → задача оркестратора |
| POST | `/v1/media` | upload |
| * | `/static/…` | раздача медиа |
| GET/POST | `/v1/chat/session(s)…` | чат UI |

Команды `MainService.handle`: `create|start|stop|delete`, `list_workers`, `list_active_tools`, `connector_list|connector_execute`, `mcp_list|mcp_execute`, `media_put_path|media_url`.

---

## 7. Коннекторы и MCP

### 7.1 Коннекторы

Реестр: `data/connectors.json` + Vault. Типы в коде/данных: `telegram`, `desktop_ui` (алиас `orchestra_ui`), `mcp_remote`. Auth: `oauth` | `bot_token` | `api_key`. У каждого — `action_whitelist` (агент не вызовет незарегистрированное действие).

Агент отвечает пользователю явно через `connector_tool` (Main **не** авто-доставляет ответ в канал при `complete`; UI-сессия лишь снимает `thinking` после задачи).

### 7.2 MCP

- Каталог: `data/mcp_catalog.json` (пример — `mcp_catalog.example.json`): stdio (`uvx …`) и remote (OAuth через connector).
- Профиль ссылается через `"ref": "browser_use"` и т.п. в `mcp.json`.
- Удалённый MCP: агент → Main → OAuth/token → upstream (Higgsfield, GitHub, …).

Оркестратор `agents/manus/mcp.json` сейчас ссылается на: `browser_use`, `fetch`, `higgsfield`, `tavily`, `vk`, `rapidocr`.

---

## 8. LongMemory и Qdrant

- Клиент: `OpenManus/app/tool/long_memory.py` + `AsyncQdrantClient`.
- Конфиг: `[long_memory]` в `config.toml` (`qdrant_url`, `collection_prefix` по умолчанию `agent_`, embeddings из `[llm]`).
- Изоляция: оркестратор → `agent_manus`, programmer → `agent_programmer` (имена в storage Qdrant это подтверждают).
- Опционально: inject индекса в think (`inject_on_think`).

Локальный бинарь/данные: каталог `Qdrant/` (например `scripts/long_memory.bat` / `qdrant.exe`).

---

## 9. Конфигурация Orchestra

Секция `[orchestra]` в `OpenManus/config/config.toml` (строго из файла, без env-fallback для этих ключей):

| Ключ | Смысл |
|------|--------|
| `main_url` | URL Main для daemon/workers (и публичный tunnel, если есть) |
| `main_token` | Bearer для API |
| `public_base` | база для `/static` URL (tunnel) |
| `main_local_url` | loopback Main, если `main_url` — публичный tunnel |
| `worker_runtime` | только `subprocess` |
| `vault` | `file` \| `credential_manager` |
| `daemon_max_steps` | лимит шагов daemon |

LLM: `[llm]` / `[llm.vision]`. Шаблон — `config.example.toml`.

---

## 10. Транспорт агент ↔ Main

`OpenManus/app/tool/main_transport.py`:

- **HttpTransport** — production: HTTP на Main (`--main-url`).
- **QueueTransport** — stub/tests: in-process queues (`admin/stub_main.py`).

Tools с bind transport: `child_manage`, `main_tool` (часть операций), `connector_tool`, `mcp_connector`, `media_tool`.

---

## 11. UI (детали узла)

Файлы: `ui/src/App.tsx`, `api.ts`, `SettingsDialog.tsx`, `dropFiles.ts`, `electron/main.cjs`.

Возможности клиента по коду:

- чат (роли user/assistant/system/error)
- статус оркестратора
- drag-and-drop / выбор файлов → upload на Main
- настройки URL/token Main

Controller OS (мышь/клавиатура/системные вызовы с клиентской машины как отдельный продукт из PRD) **в UI не реализован**; UI — канал сообщений и медиа.

---

## 12. Скрипты запуска (ориентиры)

| Скрипт | Наблюдаемое назначение |
|--------|------------------------|
| `scripts/second.bat` | CDP браузер + `uvicorn admin.api:app --host 0.0.0.0 --port 8000` |
| `scripts/client_start.bat` | `npm run electron:dev` в `ui/` |
| `scripts/long_memory.bat` | старт Qdrant |
| `scripts/first.bat` | ngrok на 8000 (черновик) |
| `scripts/start_browser_cdp.ps1` | Chrome с remote debugging для browser_use |

Точный порядок «что поднимать» зависит от машины; минимально для чата: Qdrant (если нужен LongMemory) → Main (поднимает daemon) → Electron UI.

---

## 13. Тесты и stub

- `admin/tests/` — timer, telegram files и др.
- `admin/stub_main.py` — Main без полного HTTP, через очереди.
- `dry_run` в `create_app` — без реального daemon, file vault.

---

## 14. Граница «есть в коде» vs «видение PRD»

| Тема | Статус по коду |
|------|----------------|
| Оркестратор + воркеры + профили | есть |
| Main FastAPI + chat UI + Telegram connector | есть |
| LongMemory / Qdrant per agent | есть |
| TimeSpace notes + NotesTimer | есть |
| MainTool dynamic tools | есть |
| ChildManage lifecycle | есть (subprocess) |
| Коннекторы + surrogate secrets на Main | есть |
| Firecracker / VM isolation | **не реализовано** |
| Двойной агент / security LLM gate | **не как отдельный узел** |
| Controller на клиенте (OS automation) | **нет** (есть legacy sandbox computer_use) |
| PlanningFlow OpenManus | не использовать (PRD) |

---

## 15. Схема компонентов

```text
                 ┌──────────────┐     ┌─────────────┐
  Telegram ─────►│              │     │   Qdrant    │
                 │  Main        │◄───►│ LongMemory  │
  Electron UI ──►│  admin.api   │     └─────────────┘
                 │              │
                 │  notes.json  │◄── TimeSpace (CRUD)
                 │  NotesTimer  │──► start/stop/run_tool/orchestrator_task
                 │  connectors  │──► Telegram / ui_desktop / remote MCP
                 └──────┬───────┘
                        │ claim / complete / command
           ┌────────────┼────────────┐
           ▼            ▼            ▼
     Manus daemon   worker A     worker B
     (orchestrator) programmer   doc_worker …
           │            │
           └── tools ───┘  (LLM + MCP local/remote)
```

---

*Источник истины для поведения — код в `admin/`, `OpenManus/`, `agents/`, `ui/`. При расхождении с этим файлом верить коду.*
