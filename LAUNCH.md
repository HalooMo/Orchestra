# Orchestra — промпт запуска

Запусти Orchestra в отдельных терминалах (env open_manus), порядок:

1. Qdrant (`Qdrant/qdrant.exe` `:6333`)
2. ngrok `http 8000`
3. Chrome CDP `:9222` (профиль `OpenManus/workspace/bh_chrome_profile`)
4. Main: `PYTHONPATH=Orchestra;OpenManus`, `BU_CDP_URL=http://127.0.0.1:9222`, `BU_CDP_WS=`,
   `python -m uvicorn admin.api:app --host 0.0.0.0 --port 8000`
5. Telegram webhook: `python -m admin.telegram_webhook_cli --connector-id tg_main`
   `--base <ngrok https URL из :4040/api/tunnels>`
6. Electron: `cd ui && npm run electron:dev`


Правила: код не трогай без разрешения; `PRD.md` не редактируй; conda только через
полный путь `…\envs\open_manus\python.exe`. Перед Main всегда сначала CDP-браузер.
Если Main уже был запущен — останови, подними Chrome CDP, снова Main, затем webhook.
При перезапуске агента, закрывай electron и открывай его снова
