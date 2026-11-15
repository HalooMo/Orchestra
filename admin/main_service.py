"""Core Main control-plane logic (shared by StubMain Queue and FastAPI)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, Optional

from admin.connector_credentials import CredentialResolver
from admin.connector_registry import ConnectorRegistry
from admin.connector_runtime import execute_connector_action
from admin.mcp_remote import McpRemotePool, get_mcp_remote_pool
from admin.media_store import MediaStore, effective_public_base
from admin.registry import AgentRegistry
from admin.settings import MainSettings, load_main_settings
from admin.tool_job_registry import ToolJobRegistry
from admin.worker_runtime import (
    WorkerHandle,
    WorkerRuntime,
    build_worker_runtime,
)

# Shared remote MCP connector id (orchestrator + workers).
HIGGSFIELD_CONNECTOR_ID = "higgsfield_main"
HIGGSFIELD_MCP_URL = "https://mcp.higgsfield.ai/mcp"
HIGGSFIELD_MCP_SERVERS_TEMPLATE = {
    "higgsfield": {
        "type": "remote",
        "url": HIGGSFIELD_MCP_URL,
        "auth": "oauth",
        "connector_id": HIGGSFIELD_CONNECTOR_ID,
    }
}

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
AGENTS_ROOT = ORCHESTRA_ROOT / "agents"
OPENMANUS_ROOT = ORCHESTRA_ROOT / "OpenManus"


def validate_worker_environment(environment: Any) -> Dict[str, Any]:
    """Same rules as ChildManage.create (raises ValueError)."""
    if not isinstance(environment, dict):
        raise ValueError("create requires environment object")
    if not environment.get("description"):
        raise ValueError("environment.description is required")
    if not environment.get("rules"):
        raise ValueError("environment.rules is required")
    tools = environment.get("tools")
    if not isinstance(tools, list) or not tools:
        raise ValueError("environment.tools must be a non-empty list")
    return environment


def write_worker_profile(
    agent_id: str,
    environment: Dict[str, Any],
    *,
    agents_root: Optional[Path] = None,
) -> Path:
    """Create Orchestra/agents/{agent_id}/ from ChildManage environment."""
    validate_worker_environment(environment)
    root = (Path(agents_root) if agents_root else AGENTS_ROOT) / agent_id
    if root.exists():
        raise FileExistsError(
            f"Profile already exists: {root}. Use action=start with prompt instead."
        )

    root.mkdir(parents=True)
    agent_doc = {
        "agent_id": agent_id,
        "description": environment["description"],
    }
    (root / "agent.json").write_text(
        json.dumps(agent_doc, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    (root / "tools.json").write_text(
        json.dumps({"tools": environment["tools"]}, indent=2, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    (root / "rules.md").write_text(
        str(environment["rules"]).strip() + "\n", encoding="utf-8"
    )

    mcp = environment.get("mcpServers") or environment.get("mcp_servers")
    if mcp is None and environment.get("include_higgsfield_mcp"):
        mcp = dict(HIGGSFIELD_MCP_SERVERS_TEMPLATE)
    if isinstance(mcp, dict) and mcp:
        (root / "mcp.json").write_text(
            json.dumps({"mcpServers": mcp}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return root


def delete_worker_profile(
    agent_id: str, *, agents_root: Optional[Path] = None
) -> None:
    root = (Path(agents_root) if agents_root else AGENTS_ROOT) / agent_id
    if root.is_dir():
        shutil.rmtree(root)


class MainService:
    """Agent lifecycle + registries used by stub Queue and FastAPI."""

    def __init__(
        self,
        *,
        dry_run: bool = False,
        registry: Optional[AgentRegistry] = None,
        tool_jobs: Optional[ToolJobRegistry] = None,
        agents_root: Optional[Path] = None,
        settings: Optional[MainSettings] = None,
        worker_runtime: Optional[WorkerRuntime] = None,
        openmanus_root: Optional[Path] = None,
        connectors: Optional[ConnectorRegistry] = None,
        credential_resolver: Optional[CredentialResolver] = None,
        chat_sessions: Any = None,
        inbound_dialogue: Any = None,
        mcp_pool: Optional[McpRemotePool] = None,
        media_store: Optional[MediaStore] = None,
    ):
        self.dry_run = dry_run
        self.registry = registry or AgentRegistry()
        self.tool_jobs = tool_jobs or ToolJobRegistry()
        self.agents_root = Path(agents_root) if agents_root else AGENTS_ROOT
        self.settings = settings or load_main_settings()
        self.openmanus_root = Path(openmanus_root) if openmanus_root else OPENMANUS_ROOT
        self.connectors = connectors
        self.credential_resolver = credential_resolver
        self.chat_sessions = chat_sessions
        self.inbound_dialogue = inbound_dialogue
        self.mcp_pool = mcp_pool
        self.media_store = media_store or MediaStore()
        self.worker_runtime = worker_runtime or build_worker_runtime(
            self.settings,
            openmanus_root=self.openmanus_root,
        )

    def handle(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        request_id = msg.get("request_id")
        action = (msg.get("action") or "").lower()
        agent_id = msg.get("agent_id")
        base = {"request_id": request_id, "agent_id": agent_id}

        try:
            if action == "list_workers":
                return {**base, **self._list_workers()}
            if action == "list_active_tools":
                return {**base, **self._list_active_tools(msg)}
            if action == "connector_execute":
                return {**base, **self._connector_execute(msg)}
            if action == "connector_list":
                return {**base, **self._connector_list()}
            if action == "mcp_list":
                return {**base, **self._mcp_list(msg)}
            if action == "mcp_execute":
                return {**base, **self._mcp_execute(msg)}
            if action == "media_put_path":
                return {**base, **self._media_put_path(msg)}
            if action == "media_url":
                return {**base, **self._media_url(msg)}
            if not agent_id:
                raise ValueError("agent_id is required")
            if action == "create":
                return {**base, **self._create(agent_id, msg)}
            if action == "start":
                prompt = msg.get("prompt")
                if not (isinstance(prompt, str) and prompt.strip()):
                    raise ValueError(
                        "prompt is required for start "
                        "(non-empty worker brief)"
                    )
                return {**base, **self._start(agent_id, msg)}
            if action == "stop":
                return {**base, **self._stop_agent(agent_id)}
            if action == "delete":
                return {**base, **self._delete(agent_id)}
            raise ValueError(f"Unknown action: {action}")
        except Exception as exc:  # noqa: BLE001
            return {
                **base,
                "status": "failed",
                "error": str(exc),
                "pid": None,
            }

    def _connector_list(self) -> Dict[str, Any]:
        if self.connectors is None:
            raise RuntimeError("Connector registry is not configured on Main")
        items = [c.to_public_dict() for c in self.connectors.list()]
        return {
            "status": "success",
            "action": "connector_list",
            "connectors": items,
        }

    def _public_base(self) -> str:
        return effective_public_base(
            self.settings.public_base, self.settings.main_url
        )

    def _media_put_path(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        path = Path(str(msg.get("path") or "").strip())
        if not path.is_file():
            raise FileNotFoundError(f"file not found: {path}")
        mime = str(msg.get("mime") or "").strip() or None
        rec = self.media_store.put_file(path, mime=mime)
        base = self._public_base()
        return {
            "status": "success",
            "action": "media_put_path",
            **rec.to_public_dict(base),
        }

    def _media_url(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        key = str(msg.get("media_id") or msg.get("filename") or "").strip()
        if not key:
            raise ValueError("media_id or filename is required")
        rec = self.media_store.resolve(key)
        if rec is None:
            raise FileNotFoundError(f"Unknown media: {key}")
        base = self._public_base()
        return {
            "status": "success",
            "action": "media_url",
            **rec.to_public_dict(base),
        }

    def _connector_execute(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        if self.connectors is None:
            raise RuntimeError("Connector registry is not configured on Main")
        connector_id = msg.get("connector_id")
        conn_action = msg.get("connector_action") or msg.get("connector_action_name")
        # Prefer explicit fields; also accept nested "params"
        params = msg.get("params")
        if params is None and isinstance(msg.get("connector_params"), dict):
            params = msg.get("connector_params")
        result = execute_connector_action(
            self.connectors,
            connector_id=str(connector_id or ""),
            action=str(conn_action or ""),
            params=params if isinstance(params, dict) else {},
            resolver=self.credential_resolver,
            chat_sessions=self.chat_sessions,
            inbound_dialogue=self.inbound_dialogue,
            media_store=self.media_store,
            public_base=self._public_base(),
        )
        return {
            "status": "success",
            "action": "connector_execute",
            "connector_id": connector_id,
            "result": result,
        }

    def _resolve_mcp_url(self, msg: Dict[str, Any], connector_id: str) -> str:
        """Prefer url from agent mcp.json (msg); fall back to connector oauth.mcp_url."""
        url = str(msg.get("url") or "").strip()
        if url:
            return url
        if self.connectors is None:
            raise ValueError("url is required when connector registry is missing")
        rec = self.connectors.get(connector_id)
        if rec is None:
            raise KeyError(f"Unknown connector_id: {connector_id}")
        oauth = rec.oauth or {}
        fallback = str(oauth.get("mcp_url") or "").strip()
        if not fallback:
            raise ValueError(
                "url is required (pass from mcp.json; or set oauth.mcp_url on connector)"
            )
        return fallback

    def _mcp_credentials(self, connector_id: str):
        if self.connectors is None:
            raise RuntimeError("Connector registry is not configured on Main")
        cid = (connector_id or "").strip()
        if not cid:
            raise ValueError("connector_id is required")
        rec = self.connectors.get(cid)
        if rec is None:
            raise KeyError(f"Unknown connector_id: {cid}")
        if rec.status != "active":
            raise PermissionError(f"Connector '{cid}' is {rec.status}")
        resolver = self.credential_resolver or CredentialResolver()
        return resolver.resolve(self.connectors, cid)

    def _get_mcp_pool(self) -> McpRemotePool:
        if self.mcp_pool is not None:
            return self.mcp_pool
        return get_mcp_remote_pool()

    def _mcp_list(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        connector_id = str(msg.get("connector_id") or "").strip()
        url = self._resolve_mcp_url(msg, connector_id)
        creds = self._mcp_credentials(connector_id)
        pool = self._get_mcp_pool()
        try:
            tools = pool.list_tools(
                connector_id=connector_id, url=url, token=creds.token
            )
        except Exception as exc:  # noqa: BLE001 — raw error to agent
            # Token may have rotated; drop session and surface raw error.
            pool.drop_session(connector_id)
            raise RuntimeError(str(exc)) from exc
        return {
            "status": "success",
            "action": "mcp_list",
            "connector_id": connector_id,
            "url": url,
            "tools": tools,
        }

    def _mcp_execute(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        connector_id = str(msg.get("connector_id") or "").strip()
        url = self._resolve_mcp_url(msg, connector_id)
        tool = str(msg.get("tool") or msg.get("mcp_tool") or "").strip()
        arguments = msg.get("arguments")
        if arguments is None:
            arguments = msg.get("params") or {}
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be an object")
        creds = self._mcp_credentials(connector_id)
        pool = self._get_mcp_pool()
        try:
            text = pool.call_tool(
                connector_id=connector_id,
                url=url,
                token=creds.token,
                tool=tool,
                arguments=arguments,
            )
        except Exception as exc:  # noqa: BLE001 — raw error to agent
            pool.drop_session(connector_id)
            # One retry after credential re-resolve (refresh).
            try:
                if self.credential_resolver is not None:
                    self.credential_resolver.clear_access(connector_id)
                creds = self._mcp_credentials(connector_id)
                text = pool.call_tool(
                    connector_id=connector_id,
                    url=url,
                    token=creds.token,
                    tool=tool,
                    arguments=arguments,
                )
            except Exception:
                raise RuntimeError(str(exc)) from exc
        return {
            "status": "success",
            "action": "mcp_execute",
            "connector_id": connector_id,
            "url": url,
            "tool": tool,
            "result": text,
        }

    def _list_workers(self) -> Dict[str, Any]:
        self._refresh_running_statuses()
        workers = {
            agent_id: record.status for agent_id, record in self.registry.agents.items()
        }
        return {"status": "success", "workers": workers}

    def _refresh_running_statuses(self) -> None:
        for agent_id, record in list(self.registry.agents.items()):
            if record.status != "running":
                continue
            handle = self._record_handle(record)
            try:
                alive = self.worker_runtime.is_alive(handle)
            except NotImplementedError:
                continue
            if not alive:
                self.registry.mark_stopped(agent_id)

    def _list_active_tools(self, msg: Dict[str, Any]) -> Dict[str, Any]:
        include_finished = bool(msg.get("include_finished"))
        return {
            "status": "success",
            "include_finished": include_finished,
            "tools": self.tool_jobs.as_dict(include_finished=include_finished),
        }

    def _create(self, agent_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        environment = validate_worker_environment(msg.get("environment"))
        write_worker_profile(
            agent_id, environment, agents_root=self.agents_root
        )
        try:
            return self._start(agent_id, msg)
        except Exception:
            delete_worker_profile(agent_id, agents_root=self.agents_root)
            self.registry.remove(agent_id)
            raise

    def _record_handle(self, record: Any) -> WorkerHandle:
        return WorkerHandle(
            pid=getattr(record, "pid", None),
            process=getattr(record, "process", None),
            runtime=getattr(self.worker_runtime, "name", "subprocess"),
        )

    def _start(self, agent_id: str, msg: Dict[str, Any]) -> Dict[str, Any]:
        profile = self.agents_root / agent_id
        if not profile.is_dir():
            raise FileNotFoundError(f"Profile not found: {profile}")

        existing = self.registry.get(agent_id)
        if existing and existing.status == "running":
            handle = self._record_handle(existing)
            if self.worker_runtime.is_alive(handle):
                return {
                    "status": "success",
                    "pid": existing.pid,
                    "already_started": True,
                }
            self.registry.mark_stopped(agent_id)

        if self.dry_run:
            self.registry.register(agent_id, process=None, pid=0)
            self.registry.agents[agent_id].status = "running"
            return {"status": "success", "pid": 0}

        prompt = msg.get("prompt")
        handle = self.worker_runtime.start(
            agent_id, prompt=str(prompt) if prompt else None
        )
        self.registry.register(agent_id, process=handle.process, pid=handle.pid)
        return {"status": "success", "pid": handle.pid}

    def _stop_agent(self, agent_id: str) -> Dict[str, Any]:
        record = self.registry.get(agent_id)
        if not record:
            return {"status": "success", "pid": None}

        handle = self._record_handle(record)
        if record.process is not None or (
            handle.pid is not None and self.worker_runtime.name != "subprocess"
        ):
            try:
                self.worker_runtime.stop(handle)
            except NotImplementedError:
                # dry_run / placeholder backends: just mark stopped
                pass
            except Exception:
                # Best-effort stop; still mark registry stopped
                pass

        pid = record.pid
        self.registry.mark_stopped(agent_id)
        return {"status": "success", "pid": pid}

    def _delete(self, agent_id: str) -> Dict[str, Any]:
        self._stop_agent(agent_id)
        delete_worker_profile(agent_id, agents_root=self.agents_root)
        self.registry.remove(agent_id)
        return {"status": "success", "pid": None}
