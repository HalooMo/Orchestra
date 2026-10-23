# Orchestra Agent UI (Electron)

Desktop agent chat (React + Vite inside Electron). Talks to Main on localhost.

## Run

1. Start Main: `uvicorn admin.api:app --host 127.0.0.1 --port 8000`
2. From `ui/`: `npm install` (once), then `npm run electron:dev`
3. In the window: **Settings** → Main URL + Bearer token (same as `[orchestra].main_token` in config.toml)

Settings are stored under Electron `userData` (`orchestra-ui-settings.json`).

## Notes

- Entry point is Electron only (no browser `npm run dev`).
- Vite still runs as the UI bundler for Electron in development.
- API calls go directly to `mainUrl` (default `http://127.0.0.1:8000`).
