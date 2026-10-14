"""FastAPI Main control plane: POST /v1/command (+ optional Bearer auth)."""

from __future__ import annotations

import queue
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from admin.main_service import MainService
from admin.notes_io import DEFAULT_NOTES_PATH
from admin.registry import AgentRegistry
from admin.settings import MainSettings, load_main_settings
from admin.timer import NotesTimer
from admin.tool_job_registry import ToolJobRegistry

_bearer_scheme = HTTPBearer(auto_error=False)


class CommandRequest(BaseModel):
    """Same shape as Queue messages used by ChildManage / MainTool / Timer."""

    request_id: Optional[str] = None
    action: str
    agent_id: Optional[str] = None
    environment: Optional[Dict[str, Any]] = None
    prompt: Optional[str] = None
    source: Optional[str] = None

    model_config = {"extra": "allow"}


def create_app(
    *,
    dry_run: bool = False,
    notes_path: Optional[Path] = None,
    settings: Optional[MainSettings] = None,
) -> FastAPI:
    registry = AgentRegistry()
    tool_jobs = ToolJobRegistry()
    cmd_q: queue.Queue = queue.Queue()
    reply_q: queue.Queue = queue.Queue()
    main_settings = settings or load_main_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        service = MainService(
            dry_run=dry_run,
            registry=registry,
            tool_jobs=tool_jobs,
            settings=main_settings,
        )
        bridge_stop = threading.Event()

        def bridge_loop() -> None:
            while not bridge_stop.is_set():
                try:
                    msg = cmd_q.get(timeout=0.2)
                except Exception:
                    continue
                if not isinstance(msg, dict):
                    continue
                reply = service.handle(msg)
                try:
                    reply_q.put(reply)
                except Exception:
                    pass

        bridge_thread = threading.Thread(
            target=bridge_loop, name="api-timer-bridge", daemon=True
        )
        bridge_thread.start()

        timer = NotesTimer(
            cmd_q,
            reply_q,
            notes_path=Path(notes_path) if notes_path else DEFAULT_NOTES_PATH,
            dry_run_tools=dry_run,
            tool_jobs=tool_jobs,
        )
        timer.start()

        app.state.service = service
        app.state.timer = timer
        app.state.registry = registry
        app.state.tool_jobs = tool_jobs
        app.state.settings = main_settings
        app.state.bridge_stop = bridge_stop
        try:
            yield
        finally:
            timer.stop()
            bridge_stop.set()
            bridge_thread.join(timeout=2.0)

    app = FastAPI(title="Orchestra Main", version="0.1.0", lifespan=lifespan)

    def require_main_token(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    ) -> None:
        expected = main_settings.main_token
        if not expected:
            return
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(status_code=401, detail="Missing Bearer token")
        if not secrets.compare_digest(credentials.credentials, expected):
            raise HTTPException(status_code=401, detail="Invalid Bearer token")

    @app.get("/health")
    def health() -> Dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/command", dependencies=[Depends(require_main_token)])
    def command(body: CommandRequest, request: Request) -> Dict[str, Any]:
        service: MainService = request.app.state.service
        payload = body.model_dump()
        return service.handle(payload)

    return app


# Default app for: uvicorn admin.api:app --host 127.0.0.1 --port 8000
app = create_app(dry_run=False)
