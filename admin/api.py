"""FastAPI Main control plane: command API + orchestrator tasks."""

from __future__ import annotations

import queue
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from admin.capture_store import CaptureStore, MAX_INGEST_BYTES
from admin.chat_sessions import ChatSessionRegistry, parse_ui_session_id
from admin.inbound_dialogue import InboundDialogueRegistry
from admin.connector_credentials import (
    DEFAULT_OAUTH_REDIRECT,
    CredentialResolver,
)
from admin.connector_registry import ConnectorRegistry
from admin.connector_runtime import (
    get_telegram_webhook_secret,
    prepare_telegram_inbound_file,
    register_telegram_webhook,
)
from admin.main_service import OPENMANUS_ROOT, MainService
from admin.mcp_remote import get_mcp_remote_pool
from admin.media_store import (
    DEFAULT_STATIC_DIR,
    MAX_MEDIA_BYTES,
    MediaStore,
    effective_public_base,
    filename_from_static_url,
)
from admin.notes_io import DEFAULT_NOTES_PATH
from admin.orchestrator_runtime import OrchestratorRuntime
from admin.orchestrator_tasks import OrchestratorTaskRegistry
from admin.registry import AgentRegistry
from admin.settings import MainSettings, load_main_settings
from admin.telegram_adapter import parse_telegram_update
from admin.timer import NotesTimer
from admin.tool_job_registry import ToolJobRegistry
from admin.vault import Vault, build_vault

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


class CreateTaskRequest(BaseModel):
    text: str
    source: Optional[str] = "api"
    note_id: Optional[str] = None


class CompleteTaskRequest(BaseModel):
    status: str = Field(description="success or failed")
    result: Optional[str] = None
    error: Optional[str] = None


class CreateConnectorRequest(BaseModel):
    connector_id: str
    type: str
    auth_kind: str
    action_whitelist: list[str]
    secret: str
    capabilities: Optional[Dict[str, bool]] = None
    display_name: Optional[str] = None
    oauth: Optional[Dict[str, Any]] = None


class PatchConnectorRequest(BaseModel):
    action_whitelist: Optional[list[str]] = None
    capabilities: Optional[Dict[str, bool]] = None
    status: Optional[str] = None
    display_name: Optional[str] = None
    type: Optional[str] = None
    oauth: Optional[Dict[str, Any]] = None


class SetConnectorSecretRequest(BaseModel):
    secret: str


class InboundRequest(BaseModel):
    """Manual inbound: plain text (non-Telegram) or optional chat_id."""

    text: str
    chat_id: Optional[str] = None


class ChatMessageRequest(BaseModel):
    text: str = ""
    media_urls: Optional[list[str]] = None


class SetTelegramWebhookRequest(BaseModel):
    """Optional override; default = {main_url}/v1/connectors/{id}/telegram/webhook."""

    url: Optional[str] = None


def create_app(
    *,
    dry_run: bool = False,
    notes_path: Optional[Path] = None,
    settings: Optional[MainSettings] = None,
    start_orchestrator: Optional[bool] = None,
    vault: Optional[Vault] = None,
    connectors_path: Optional[Path] = None,
    credential_resolver: Optional[CredentialResolver] = None,
    media_root: Optional[Path] = None,
    capture_root: Optional[Path] = None,
) -> FastAPI:
    registry = AgentRegistry()
    tool_jobs = ToolJobRegistry()
    orch_tasks = OrchestratorTaskRegistry()
    chat_sessions = ChatSessionRegistry()
    inbound_dialogue = InboundDialogueRegistry()
    cmd_q: queue.Queue = queue.Queue()
    reply_q: queue.Queue = queue.Queue()
    main_settings = settings or load_main_settings()
    static_dir = Path(media_root) if media_root else DEFAULT_STATIC_DIR
    static_dir.mkdir(parents=True, exist_ok=True)
    media_store = MediaStore(static_dir)
    capture_store = CaptureStore(capture_root)
    # dry_run / tests: prefer file vault unless caller injects one.
    if vault is not None:
        vault_impl = vault
    elif dry_run:
        vault_impl = build_vault(kind="file")
    else:
        vault_impl = build_vault(kind=main_settings.vault)
    connectors = ConnectorRegistry(vault_impl, path=connectors_path)
    default_redirect = (
        f"{main_settings.main_url.rstrip('/')}/v1/oauth/callback"
        if main_settings.main_url
        else DEFAULT_OAUTH_REDIRECT
    )
    cred_resolver = credential_resolver or CredentialResolver(
        default_redirect_uri=default_redirect
    )
    # Real Manus daemon is skipped in dry_run tests unless explicitly forced on.
    launch_orch = (
        (not dry_run) if start_orchestrator is None else bool(start_orchestrator)
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        mcp_pool = get_mcp_remote_pool()
        service = MainService(
            dry_run=dry_run,
            registry=registry,
            tool_jobs=tool_jobs,
            settings=main_settings,
            connectors=connectors,
            credential_resolver=cred_resolver,
            chat_sessions=chat_sessions,
            inbound_dialogue=inbound_dialogue,
            mcp_pool=mcp_pool,
            media_store=media_store,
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
            orchestrator_tasks=orch_tasks,
        )
        timer.start()

        orch_runtime: Optional[OrchestratorRuntime] = None
        if launch_orch:
            orch_runtime = OrchestratorRuntime(
                openmanus_root=OPENMANUS_ROOT,
                main_url=main_settings.main_url,
                main_token=main_settings.main_token,
            )
            orch_runtime.start()

        app.state.service = service
        app.state.timer = timer
        app.state.registry = registry
        app.state.tool_jobs = tool_jobs
        app.state.orchestrator_tasks = orch_tasks
        app.state.orchestrator_runtime = orch_runtime
        app.state.settings = main_settings
        app.state.vault = vault_impl
        app.state.connectors = connectors
        app.state.credential_resolver = cred_resolver
        app.state.chat_sessions = chat_sessions
        app.state.inbound_dialogue = inbound_dialogue
        app.state.media_store = media_store
        app.state.capture_store = capture_store
        app.state.bridge_stop = bridge_stop
        try:
            yield
        finally:
            timer.stop()
            if orch_runtime is not None:
                orch_runtime.stop()
            bridge_stop.set()
            bridge_thread.join(timeout=2.0)

    app = FastAPI(title="Orchestra Main", version="0.1.0", lifespan=lifespan)
    # Localhost Vite UI (step 5) — keep CORS narrow.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    # Open static media (uuid filenames). Remote MCP / browsers fetch without Bearer.
    app.mount(
        "/static",
        StaticFiles(directory=str(static_dir)),
        name="static",
    )
    # Expose store before lifespan for rare early access; lifespan overwrites same ref.
    app.state.media_store = media_store
    app.state.capture_store = capture_store
    app.state.settings = main_settings
    app.state.inbound_dialogue = inbound_dialogue
    app.state.chat_sessions = chat_sessions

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
    def health(request: Request) -> Dict[str, Any]:
        runtime: Optional[OrchestratorRuntime] = getattr(
            request.app.state, "orchestrator_runtime", None
        )
        orch = (
            runtime.status()
            if runtime is not None
            else {"status": "disabled", "pid": None}
        )
        return {"status": "ok", "orchestrator": orch}

    @app.post("/v1/command", dependencies=[Depends(require_main_token)])
    def command(body: CommandRequest, request: Request) -> Dict[str, Any]:
        service: MainService = request.app.state.service
        payload = body.model_dump()
        return service.handle(payload)

    @app.get("/v1/orchestrator/status", dependencies=[Depends(require_main_token)])
    def orchestrator_status(request: Request) -> Dict[str, Any]:
        runtime: Optional[OrchestratorRuntime] = getattr(
            request.app.state, "orchestrator_runtime", None
        )
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        base = (
            runtime.status()
            if runtime is not None
            else {"status": "disabled", "pid": None, "main_url": None}
        )
        base["queued_tasks"] = tasks.queued_count()
        return base

    @app.post("/v1/orchestrator/tasks", dependencies=[Depends(require_main_token)])
    def create_task(body: CreateTaskRequest, request: Request) -> Dict[str, Any]:
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        try:
            task = tasks.enqueue(
                body.text, source=body.source or "api", note_id=body.note_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", "task": task.to_public_dict()}

    @app.get(
        "/v1/orchestrator/tasks/{task_id}",
        dependencies=[Depends(require_main_token)],
    )
    def get_task(task_id: str, request: Request) -> Dict[str, Any]:
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        task = tasks.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="Unknown task_id")
        return {"status": "success", "task": task.to_public_dict()}

    @app.post(
        "/v1/orchestrator/tasks/claim",
        dependencies=[Depends(require_main_token)],
    )
    def claim_task(request: Request) -> Dict[str, Any]:
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        task = tasks.claim_next()
        if task is None:
            return {"status": "empty"}
        return {"status": "success", "task": task.to_public_dict()}

    @app.post(
        "/v1/orchestrator/tasks/{task_id}/complete",
        dependencies=[Depends(require_main_token)],
    )
    def complete_task(
        task_id: str, body: CompleteTaskRequest, request: Request
    ) -> Dict[str, Any]:
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        try:
            task = tasks.complete(
                task_id,
                status=body.status,
                result=body.result,
                error=body.error,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        # Delivery is agent-owned via connector_tool (Telegram / ui_desktop).
        # Complete only closes the task and unblocks the UI session.
        chats: ChatSessionRegistry = request.app.state.chat_sessions
        ui_session_id = parse_ui_session_id(task.source)
        if ui_session_id:
            chats.release_after_task(
                ui_session_id,
                task_id=task_id,
                status=body.status,
            )

        return {"status": "success", "task": task.to_public_dict()}

    @app.post("/v1/connectors", dependencies=[Depends(require_main_token)])
    def create_connector(
        body: CreateConnectorRequest, request: Request
    ) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        try:
            rec = regs.create(
                connector_id=body.connector_id,
                type=body.type,
                auth_kind=body.auth_kind,
                action_whitelist=body.action_whitelist,
                secret=body.secret,
                capabilities=body.capabilities,
                display_name=body.display_name,
                oauth=body.oauth,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", "connector": rec.to_public_dict()}

    @app.get("/v1/connectors", dependencies=[Depends(require_main_token)])
    def list_connectors(request: Request) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        items = [c.to_public_dict() for c in regs.list()]
        return {"status": "success", "connectors": items}

    @app.get(
        "/v1/connectors/{connector_id}",
        dependencies=[Depends(require_main_token)],
    )
    def get_connector(connector_id: str, request: Request) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        rec = regs.get(connector_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Unknown connector_id")
        return {"status": "success", "connector": rec.to_public_dict()}

    @app.patch(
        "/v1/connectors/{connector_id}",
        dependencies=[Depends(require_main_token)],
    )
    def patch_connector(
        connector_id: str, body: PatchConnectorRequest, request: Request
    ) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        try:
            rec = regs.update(
                connector_id,
                action_whitelist=body.action_whitelist,
                capabilities=body.capabilities,
                status=body.status,
                display_name=body.display_name,
                type=body.type,
                oauth=body.oauth,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", "connector": rec.to_public_dict()}

    @app.put(
        "/v1/connectors/{connector_id}/secret",
        dependencies=[Depends(require_main_token)],
    )
    def set_connector_secret(
        connector_id: str, body: SetConnectorSecretRequest, request: Request
    ) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        try:
            rec = regs.set_secret(connector_id, body.secret)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", "connector": rec.to_public_dict()}

    @app.delete(
        "/v1/connectors/{connector_id}",
        dependencies=[Depends(require_main_token)],
    )
    def delete_connector(connector_id: str, request: Request) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        try:
            regs.delete(connector_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {"status": "success", "connector_id": connector_id}

    @app.get(
        "/v1/connectors/{connector_id}/oauth/start",
        dependencies=[Depends(require_main_token)],
    )
    def oauth_start(connector_id: str, request: Request) -> Dict[str, Any]:
        regs: ConnectorRegistry = request.app.state.connectors
        resolver: CredentialResolver = request.app.state.credential_resolver
        try:
            started = resolver.begin_oauth(regs, connector_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", **started}

    @app.get("/v1/oauth/callback")
    def oauth_callback(
        request: Request,
        code: Optional[str] = None,
        state: Optional[str] = None,
        error: Optional[str] = None,
        error_description: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Browser redirect target — CSRF via state; no Bearer token."""
        if error:
            detail = error_description or error
            raise HTTPException(status_code=400, detail=f"OAuth error: {detail}")
        regs: ConnectorRegistry = request.app.state.connectors
        resolver: CredentialResolver = request.app.state.credential_resolver
        try:
            result = resolver.complete_oauth_callback(
                regs, code=code or "", state=state or ""
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result

    def _require_inbound_connector(connector_id: str, request: Request):
        regs: ConnectorRegistry = request.app.state.connectors
        rec = regs.get(connector_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Unknown connector_id")
        if rec.status != "active":
            raise HTTPException(
                status_code=403,
                detail=f"Connector is not active (status={rec.status})",
            )
        if not rec.capabilities.get("inbound", False):
            raise HTTPException(
                status_code=403,
                detail="Connector does not allow inbound",
            )
        return regs, rec

    @app.post(
        "/v1/inbound/{connector_id}",
        dependencies=[Depends(require_main_token)],
    )
    def inbound_message(
        connector_id: str, body: InboundRequest, request: Request
    ) -> Dict[str, Any]:
        """Manual inbound (Bearer). Prefer Telegram webhook for bots."""
        _regs, rec = _require_inbound_connector(connector_id, request)
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        dialogue: InboundDialogueRegistry = request.app.state.inbound_dialogue
        meta: Dict[str, Any] = {}
        chat_id_s = str(body.chat_id).strip() if body.chat_id else ""
        if chat_id_s:
            meta["chat_id"] = chat_id_s
            prior = dialogue.prior_for_prompt(rec.connector_id, chat_id_s)
            if prior:
                meta["dialogue"] = prior
        try:
            task = tasks.enqueue(
                body.text,
                source=f"inbound:{rec.connector_id}",
                metadata=meta or None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if chat_id_s:
            dialogue.append(
                rec.connector_id,
                chat_id_s,
                role="user",
                content=body.text,
            )
        return {"status": "success", "task": task.to_public_dict()}

    @app.post("/v1/connectors/{connector_id}/telegram/webhook")
    async def telegram_webhook(
        connector_id: str, request: Request
    ) -> Dict[str, Any]:
        """Telegram posts raw Updates here (no Bearer). Auth via secret_token header."""
        regs, rec = _require_inbound_connector(connector_id, request)
        ctype = (rec.type or "").strip().lower()
        if ctype not in {"telegram", "telegram_bot"}:
            raise HTTPException(
                status_code=400,
                detail="Connector type must be telegram",
            )
        expected = get_telegram_webhook_secret(regs, connector_id)
        if not expected:
            raise HTTPException(
                status_code=403,
                detail="Webhook secret not configured; call set_webhook first",
            )
        got = request.headers.get("X-Telegram-Bot-Api-Secret-Token") or ""
        if not secrets.compare_digest(got, expected):
            raise HTTPException(status_code=403, detail="Invalid webhook secret")

        try:
            update = await request.json()
        except Exception as exc:
            raise HTTPException(
                status_code=400, detail="Invalid JSON body"
            ) from exc
        if not isinstance(update, dict):
            raise HTTPException(status_code=400, detail="Update must be an object")

        try:
            text, _chat_id, meta = parse_telegram_update(update)
        except ValueError as exc:
            # Ignore unsupported updates (stickers, media_group, …) with 200
            # so Telegram stops retrying.
            return {"status": "ignored", "detail": str(exc)}

        settings: MainSettings = request.app.state.settings
        media_store: MediaStore = request.app.state.media_store
        resolver: CredentialResolver = request.app.state.credential_resolver
        public_base = effective_public_base(
            settings.public_base, settings.main_url
        )
        workspace_tg = OPENMANUS_ROOT / "workspace" / "telegram"
        try:
            text, meta = prepare_telegram_inbound_file(
                regs,
                connector_id=rec.connector_id,
                text=text,
                metadata=meta,
                media_store=media_store,
                public_base=public_base,
                workspace_dir=workspace_tg,
                resolver=resolver,
            )
        except Exception as exc:  # noqa: BLE001
            # Still enqueue so the agent can reply (6A); attach error in text.
            err = str(exc)
            meta = dict(meta)
            meta["telegram_file_error"] = err
            text = f"{text.rstrip()}\n\n[Telegram file download failed: {err}]"

        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        dialogue: InboundDialogueRegistry = request.app.state.inbound_dialogue
        meta = dict(meta) if isinstance(meta, dict) else {}
        chat_id_s = str(meta.get("chat_id") or "").strip()
        if chat_id_s:
            prior = dialogue.prior_for_prompt(rec.connector_id, chat_id_s)
            if prior:
                meta["dialogue"] = prior
        try:
            task = tasks.enqueue(
                text,
                source=f"inbound:{rec.connector_id}",
                metadata=meta or None,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if chat_id_s:
            dialogue.append(
                rec.connector_id,
                chat_id_s,
                role="user",
                content=text,
            )
        return {"status": "success", "task": task.to_public_dict()}

    @app.post(
        "/v1/connectors/{connector_id}/telegram/set_webhook",
        dependencies=[Depends(require_main_token)],
    )
    def telegram_set_webhook(
        connector_id: str,
        request: Request,
        body: SetTelegramWebhookRequest = SetTelegramWebhookRequest(),
    ) -> Dict[str, Any]:
        """Register Telegram webhook URL + secret_token with Bot API."""
        regs: ConnectorRegistry = request.app.state.connectors
        rec = regs.get(connector_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Unknown connector_id")
        ctype = (rec.type or "").strip().lower()
        if ctype not in {"telegram", "telegram_bot"}:
            raise HTTPException(
                status_code=400,
                detail="Connector type must be telegram",
            )
        settings: MainSettings = request.app.state.settings
        resolver: CredentialResolver = request.app.state.credential_resolver
        hook_url = (body.url or "").strip() if body.url else ""
        if not hook_url:
            base = settings.main_url.rstrip("/")
            hook_url = f"{base}/v1/connectors/{connector_id}/telegram/webhook"
        try:
            result = register_telegram_webhook(
                regs,
                connector_id=connector_id,
                url=hook_url,
                resolver=resolver,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", "result": result}

    # --- Static media (open GET /static; upload/meta require Bearer) ---

    @app.post("/v1/media", dependencies=[Depends(require_main_token)])
    async def upload_media(
        request: Request,
        file: UploadFile = File(...),
    ) -> Dict[str, Any]:
        store: MediaStore = request.app.state.media_store
        settings: MainSettings = request.app.state.settings
        data = await file.read()
        if len(data) > MAX_MEDIA_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"file too large; max {MAX_MEDIA_BYTES} bytes",
            )
        try:
            rec = store.put_bytes(
                data,
                mime=file.content_type or "application/octet-stream",
                original_name=file.filename or "",
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        base = effective_public_base(settings.public_base, settings.main_url)
        return {"status": "success", **rec.to_public_dict(base)}

    @app.get(
        "/v1/media/{media_id}",
        dependencies=[Depends(require_main_token)],
    )
    def get_media_meta(media_id: str, request: Request) -> Dict[str, Any]:
        store: MediaStore = request.app.state.media_store
        settings: MainSettings = request.app.state.settings
        rec = store.resolve(media_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Unknown media_id")
        base = effective_public_base(settings.public_base, settings.main_url)
        return {"status": "success", **rec.to_public_dict(base)}

    # --- Local screen/mic capture (Electron → SQLite text reports) ---

    @app.post("/v1/capture/sessions", dependencies=[Depends(require_main_token)])
    def capture_start(request: Request) -> Dict[str, Any]:
        store: CaptureStore = request.app.state.capture_store
        return {"status": "success", "session": store.start_session()}

    @app.post(
        "/v1/capture/sessions/{session_id}/frames",
        dependencies=[Depends(require_main_token)],
    )
    async def capture_frame(
        session_id: str,
        request: Request,
        file: UploadFile = File(...),
    ) -> Dict[str, Any]:
        store: CaptureStore = request.app.state.capture_store
        data = await file.read()
        if len(data) > MAX_INGEST_BYTES:
            raise HTTPException(status_code=413, detail="frame too large")
        name = file.filename or "frame.jpg"
        suffix = Path(name).suffix or ".jpg"
        try:
            rec = store.add_frame(session_id, data, suffix=suffix)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown capture session")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", **rec}

    @app.post(
        "/v1/capture/sessions/{session_id}/audio",
        dependencies=[Depends(require_main_token)],
    )
    async def capture_audio(
        session_id: str,
        request: Request,
        file: UploadFile = File(...),
    ) -> Dict[str, Any]:
        store: CaptureStore = request.app.state.capture_store
        data = await file.read()
        if len(data) > MAX_INGEST_BYTES:
            raise HTTPException(status_code=413, detail="audio too large")
        name = file.filename or "mic.webm"
        suffix = Path(name).suffix or ".webm"
        try:
            rec = store.add_audio(session_id, data, suffix=suffix)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown capture session")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", **rec}

    @app.post(
        "/v1/capture/sessions/{session_id}/stop",
        dependencies=[Depends(require_main_token)],
    )
    def capture_stop(session_id: str, request: Request) -> Dict[str, Any]:
        store: CaptureStore = request.app.state.capture_store
        try:
            out = store.stop_and_report(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Unknown capture session")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"status": "success", **out}

    # --- Agent UI chat (step 5): single session + poll ---

    @app.get("/v1/chat/session", dependencies=[Depends(require_main_token)])
    def get_or_create_chat_session(request: Request) -> Dict[str, Any]:
        chats: ChatSessionRegistry = request.app.state.chat_sessions
        session = chats.get_or_create_default()
        return {"status": "success", "session": session.to_public_dict()}

    @app.post("/v1/chat/sessions", dependencies=[Depends(require_main_token)])
    def create_chat_session(request: Request) -> Dict[str, Any]:
        chats: ChatSessionRegistry = request.app.state.chat_sessions
        session = chats.create()
        return {"status": "success", "session": session.to_public_dict()}

    @app.get(
        "/v1/chat/sessions/{session_id}",
        dependencies=[Depends(require_main_token)],
    )
    def get_chat_session(session_id: str, request: Request) -> Dict[str, Any]:
        chats: ChatSessionRegistry = request.app.state.chat_sessions
        session = chats.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Unknown session_id")
        return {"status": "success", "session": session.to_public_dict()}

    @app.post(
        "/v1/chat/sessions/{session_id}/messages",
        dependencies=[Depends(require_main_token)],
    )
    def post_chat_message(
        session_id: str, body: ChatMessageRequest, request: Request
    ) -> Dict[str, Any]:
        chats: ChatSessionRegistry = request.app.state.chat_sessions
        tasks: OrchestratorTaskRegistry = request.app.state.orchestrator_tasks
        session = chats.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Unknown session_id")
        display_text = (body.text or "").strip()
        urls = [
            u.strip()
            for u in (body.media_urls or [])
            if isinstance(u, str) and u.strip()
        ]
        # Agent prompt includes attachment URLs; chat bubble keeps clean text.
        task_text = display_text
        if urls:
            attach = "\n".join(f"- {u}" for u in urls)
            block = f"[Attached media]\n{attach}"
            task_text = f"{display_text}\n\n{block}".strip() if display_text else block
        if not task_text and not urls:
            raise HTTPException(
                status_code=400, detail="text or media_urls is required"
            )
        meta: Dict[str, Any] = {}
        if urls:
            store: MediaStore = request.app.state.media_store
            meta["media_urls"] = urls
            # Resolve first attachment to local MediaStore path for OCR/tools
            # (daemon must not pass https URLs into ocr_by_path).
            for u in urls:
                fname = filename_from_static_url(u)
                if not fname:
                    continue
                rec = store.resolve(fname) or store.resolve(Path(fname).stem)
                if rec is None:
                    continue
                meta["media_id"] = rec.media_id
                meta["media_workspace_path"] = str(rec.path.resolve())
                break
        # Prior turns (before this user message) → daemon claim dialogue block.
        prior = chats.dialogue_for_prompt(session_id, limit=20)
        if prior:
            meta["dialogue"] = prior
        try:
            task = tasks.enqueue(
                task_text,
                source=f"ui:{session_id}",
                metadata=meta or None,
            )
            session = chats.add_user_message(
                session_id,
                display_text or task_text,
                task_id=task.task_id,
                media_urls=urls or None,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "status": "success",
            "session": session.to_public_dict(),
            "task": task.to_public_dict(),
        }

    return app


# Default app for: uvicorn admin.api:app --host 127.0.0.1 --port 8000
app = create_app(dry_run=False)
