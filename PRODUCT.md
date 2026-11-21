Orchestra это локальный control plane и runtime агентов на OpenManus. Оркестратор работает в режиме work или train. Ключ mode лежит в секции orchestra файла config.toml и каждый think вставляется в system prompt. Смена только инструментом my_mode у оркестратора, action get_mode читает, set_mode пишет work или train. Воркеры этот инструмент не получают. Это офисный сотрудник для задач бизнеса. Main это FastAPI в admin, оркестратор это долгоживущий процесс OpenManus main.py daemon, воркеры это отдельные процессы по профилям из agents, клиент это Electron с React в ui, память это Qdrant с коллекцией на агента. Воркеры сейчас только subprocess на хосте. Firecracker в конфиге отклонён. PlanningFlow OpenManus не используется.

Каталоги. admin это API, MainService, таймер, коннекторы, vault. OpenManus это агент, инструменты, LLM, MCP. agents это профили с agent.json, tools.json, rules.md. ui это desktop клиент. data это connectors.json, vault, медиа, каталог MCP. Qdrant это локальная база памяти. Workspace агента обычно OpenManus workspace. Конфиг OpenManus config config.toml.

Main поднимается uvicorn admin.api app на порту 8000. При старте создаётся MainService, NotesTimer по notes.json и OrchestratorRuntime с watchdog, который запускает daemon. Секреты коннекторов в Vault, метаданные без секретов в data connectors.json. Авторизация Bearer по main token, пустой токен в dev отключает auth.

Оркестратор крутит цикл claim задачи, run, complete. terminate заканчивает задачу, не процесс. Лимит шагов daemon max steps, верхняя граница 25. Инструменты оркестратора python execute, str replace editor, ask human, long memory, time space, connector tool, terminate, main tool, child manage, при bind к Main ещё mcp connector и media tool. Системный промпт и next step оркестратора сейчас на русском в OpenManus app prompt manus.py.

Модель делегирования B. start воркера асинхронный, в ответе только pid. Воркер сам пишет в канал через connector tool. После успешного start оркестратор делает terminate без ack в чат и не перезапускает того же воркера. Повторный start уже живого агента для child manage это ошибка already running. Документы всегда doc worker, браузер всегда browser worker, оркестратор сам не вызывает browser exec и не пишет docx xlsx pptx.

Воркеры грузятся из agents id. programmer это код в workspace. doc worker это Word Excel PowerPoint через kitchensink MCP. browser worker это навигация через MCP browser use, текст страницы через innerText, скриншот отдельным MCP tool. example worker это минимальный шаблон. child manage в профиле воркера игнорируется. Воркеру автоматически дают terminate и connector tool.

Клиент Electron ходит в Main за сессией чата. Сообщение ставит задачу с source ui session id. UI держит thinking пока в сессию не придёт assistant через send message. complete без текста в чат thinking не снимает, это нужно чтобы дождаться ответа воркера. Telegram идёт webhook на Main, публичный URL обычно ngrok на 8000. Ответ в канал только явным connector tool. Main при complete текст в Telegram и UI сам не кладёт.

Коннекторы telegram, desktop ui как ui desktop, mcp remote. Действия режет action whitelist. MCP каталог data mcp catalog.json, профили ссылаются ref. У оркестратора в mcp.json сейчас browser use, fetch, higgsfield, tavily, vk, rapidocr. Удалённый MCP идёт агент Main OAuth upstream.

Long memory это Qdrant localhost 6333, префикс коллекций agent, эмбеддинги из секции llm. Оркестратор пишет в agent manus, programmer в agent programmer. LLM сейчас google gemini 2.5 flash lite через Polza. Браузерный CDP Chrome на 9222 с профилем bh chrome profile, BU CDP URL задаётся при старте Main.

HTTP. health, command как внутренние actions, очередь оркестратора claim complete status, CRUD коннекторов, oauth callback, telegram webhook, inbound, media, static, чат сессии, локальная запись экрана POST v1 capture sessions frames audio stop. Транспорт агента к Main это HTTP в проде и очереди в тестах.

Запись экрана в Electron только пока нажата кнопка. Кадры JPEG и микрофон без звука системы уходят в Main SQLite data capture. Похожие кадры клиент не шлёт, на Main одинаковый sha256 это duplicate без второго файла и без повторного OCR. OCR уникальных кадров в фоне, отчёт схлопывает сегменты, только текст. Оркестратор к этой базе в v1 не ходит.

Запуск по LAUNCH. Qdrant, ngrok, Chrome CDP, Main с PYTHONPATH Orchestra и OpenManus, telegram webhook, Electron. Один daemon. Перед Main сначала CDP. При рестарте агента Electron закрывают и открывают снова.

Нет в коде. Изоляция воркеров в VM. Отдельный security LLM gate. Controller мыши и клавиатуры на клиентской машине как в PRD. Автодоставка ответа канала при complete.

Источник поведения код в admin, OpenManus, agents, ui. При расхождении с этим файлом верить коду.


