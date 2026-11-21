from typing import Any, Dict, List, Optional

from pydantic import Field

from app.agent.profile import (
    AgentProfile,
    ProfileError,
    load_profile,
    resolve_profile_mcp_legacy,
)
from app.agent.toolcall import ToolCallAgent
from app.config import config
from app.logger import logger
from app.prompt.manus import (
    NEXT_STEP_PROMPT,
    SYSTEM_PROMPT,
    WORKER_NEXT_STEP_PROMPT,
)
from app.schema import Message
from app.tool import Terminate, ToolCollection
from app.tool.ask_human import AskHuman
from app.tool.child_manage import ChildManage
from app.tool.connector_tool import ConnectorTool
from app.tool.long_memory import LongMemory
from app.tool.main_tool import MainTool
from app.tool.main_transport import resolve_main_transport
from app.tool.mcp import MCPClients, MCPClientTool
from app.tool.mcp_connector import McpConnector
from app.tool.media_tool import MediaTool
from app.tool.my_mode import MyMode
from app.tool.python_execute import PythonExecute
from app.tool.str_replace_editor import StrReplaceEditor
from app.tool.time_space import TimeSpace
from app.tool.web_search import WebSearch
from app.tool.whisper_transcribe import WhisperTranscribe


_BROWSER_USE_SERVER_ID = "browser_use"
_BROWSER_USE_TRANSPORT_INSTRUCTIONS = """\
Browser Use CLI 3.0 is exposed here as MCP tools. When the Browser Use skill
shows `browser-use <<'PY'`, pass the Python body to `browser_exec` instead.
Use `browser_screenshot` when visual inspection is needed. Both tools use the
same persistent browser-harness session as CLI 3.0.
"""
_ORCH_BROWSER_TOOL_MARKERS = (
    "browser_exec",
    "browser_screenshot",
    "browser_login",
    "browser_feedback",
)


def _is_orchestrator_instance(instance: "Manus") -> bool:
    aid = (getattr(instance, "agent_id", None) or "").strip().lower()
    return aid in {"", "manus"}


def _is_browser_mcp_tool(tool: Any) -> bool:
    orig = (getattr(tool, "original_name", None) or getattr(tool, "name", "") or "")
    orig_l = str(orig).lower()
    name_l = str(getattr(tool, "name", "") or "").lower()
    sid = str(getattr(tool, "server_id", "") or "").lower()
    if sid == _BROWSER_USE_SERVER_ID:
        return True
    markers = _ORCH_BROWSER_TOOL_MARKERS
    return any(m in orig_l or m in name_l for m in markers)


def _strip_orchestrator_browser_tools(instance: "Manus") -> None:
    """Orchestrator must not expose browser_use MCP (workers own those tools)."""
    if not _is_orchestrator_instance(instance):
        return
    names = [
        t.name
        for t in instance.available_tools.tools
        if _is_browser_mcp_tool(t)
    ]
    for name in names:
        instance.available_tools.remove_tool(name)
        logger.warning("Stripped orchestrator browser MCP tool %s", name)
    if names:
        main = instance.available_tools.get_tool("main_tool")
        if isinstance(main, MainTool):
            main.bind(instance.available_tools)


def _default_manus_tools() -> ToolCollection:
    tools = ToolCollection(
        PythonExecute(),
        StrReplaceEditor(),
        AskHuman(),
        LongMemory(agent_id="manus"),
        TimeSpace(),
        ConnectorTool(),
        WhisperTranscribe(),
        MyMode(),
        Terminate(),
    )
    tools.add_tool(MainTool(agent_id="manus").bind(tools))
    return tools


def _bind_main_transport(
    instance: "Manus",
    transport: Any,
    *,
    remote_mcp: Optional[Dict[str, Dict[str, Any]]] = None,
) -> None:
    """Attach Main transport to tools that need it; ensure mcp_connector when Main is up.

    remote_mcp is ignored here — remote servers are registered only via McpRuntime
    (RemoteMcpAdapter → mcp_connector.set_remote_servers).
    """
    del remote_mcp  # API kept for callers; Runtime owns remote registration.
    main = instance.available_tools.get_tool("main_tool")
    if isinstance(main, MainTool):
        main.bind_transport(transport)
    conn = instance.available_tools.get_tool("connector_tool")
    if isinstance(conn, ConnectorTool):
        conn.bind_transport(transport)

    mcp_conn = instance.available_tools.get_tool("mcp_connector")
    if mcp_conn is None:
        mcp_conn = McpConnector()
        instance.available_tools.add_tool(mcp_conn)
    if isinstance(mcp_conn, McpConnector):
        mcp_conn.bind_transport(transport)

    media = instance.available_tools.get_tool("media_tool")
    if media is None:
        media = MediaTool()
        instance.available_tools.add_tool(media)
    if isinstance(media, MediaTool):
        media.bind_transport(transport)


def _tools_from_profile(profile: AgentProfile) -> ToolCollection:
    """Build ToolCollection from profile tool names (option B + auto terminate)."""
    names = list(profile.tool_names)
    if "terminate" not in names:
        names.append("terminate")
        logger.warning("Profile %s: auto-added 'terminate'", profile.agent_id)
    # Workers need connector_tool for Connector+action via Main.
    if "connector_tool" not in names:
        names.append("connector_tool")
        logger.warning("Profile %s: auto-added 'connector_tool'", profile.agent_id)

    builders = {
        "terminate": Terminate,
        "python_execute": PythonExecute,
        "str_replace_editor": StrReplaceEditor,
        "ask_human": AskHuman,
        "long_memory": lambda: LongMemory(agent_id=profile.agent_id),
        "web_search": WebSearch,
        "time_space": TimeSpace,
        "connector_tool": ConnectorTool,
        "mcp_connector": McpConnector,
        "media_tool": MediaTool,
        "whisper_transcribe": WhisperTranscribe,
    }

    collected = []
    want_main = False
    for name in names:
        if name == "main_tool":
            want_main = True
            continue
        if name == "child_manage":
            logger.warning(
                "Skipping child_manage for worker profile %s", profile.agent_id
            )
            continue
        factory = builders.get(name)
        if factory is None:
            logger.warning(
                "Unknown tool '%s' in profile %s — skipped", name, profile.agent_id
            )
            continue
        collected.append(factory())

    if not collected:
        raise ProfileError(f"No valid tools left for profile {profile.agent_id}")

    tools = ToolCollection(*collected)
    if want_main:
        tools.add_tool(MainTool(agent_id=profile.agent_id).bind(tools))
    return tools


def _load_persisted_main_tools(instance: "Manus") -> None:
    """Reload DynamicTools from disk; load errors go into agent memory."""
    main = instance.available_tools.get_tool("main_tool")
    if not isinstance(main, MainTool):
        return
    agent_id = instance.agent_id or "manus"
    main.agent_id = agent_id
    main.bind(instance.available_tools)

    def report_error(message: str) -> None:
        logger.warning(message)
        instance.memory.add_message(Message.system_message(message))

    main.set_error_reporter(report_error)
    main.load_persisted(report_error=report_error)


class Manus(ToolCallAgent):
    """A versatile general-purpose agent with support for both local and MCP tools."""

    name: str = "Manus"
    description: str = "A versatile agent that can solve various tasks using multiple tools including MCP-based tools"

    system_prompt: str = SYSTEM_PROMPT.format(
        directory=config.workspace_root, mode="work"
    )
    next_step_prompt: str = NEXT_STEP_PROMPT

    max_observe: int = 10000
    max_steps: int = 20

    agent_id: Optional[str] = None
    profile_mcp_servers: Dict[str, Dict[str, Any]] = Field(
        default_factory=dict, exclude=True
    )

    # MCP clients for remote tool access
    mcp_clients: MCPClients = Field(default_factory=MCPClients)

    # Add general-purpose tools to the tool collection
    available_tools: ToolCollection = Field(default_factory=_default_manus_tools)

    special_tool_names: list[str] = Field(default_factory=lambda: [Terminate().name])

    # Track connected MCP servers
    connected_servers: Dict[str, str] = Field(
        default_factory=dict
    )  # server_id -> url/command
    mcp_instruction_servers: set[str] = Field(default_factory=set, exclude=True)
    mcp_runtime: Any = Field(default=None, exclude=True)
    _initialized: bool = False

    async def _attach_mcp_runtime(self) -> None:
        """Build/attach McpRuntime for profile_mcp_servers (local + remote).

        Never raises — a broken MCP must not prevent agent create().
        """
        from app.mcp.runtime import McpRuntime

        try:
            mcp_conn = self.available_tools.get_tool("mcp_connector")
            if not isinstance(mcp_conn, McpConnector):
                mcp_conn = None
            runtime = McpRuntime.for_manus(self, mcp_conn)
            self.mcp_runtime = runtime
            if self.profile_mcp_servers:
                await runtime.attach(self.profile_mcp_servers)
        except Exception as exc:  # noqa: BLE001
            logger.error("_attach_mcp_runtime failed (agent continues): %s", exc)

    @classmethod
    async def create(cls, **kwargs) -> "Manus":
        """Factory method to create and properly initialize a Manus instance.

        Pass agent_id=... to load Orchestra/agents/{id}/ profile (worker mode).
        Omit agent_id for default orchestrator-style Manus (global MCP).
        Pass main_url=... for HTTP Main (preferred), or cmd_queue+reply_queue for stub Queue.
        """
        agent_id = kwargs.pop("agent_id", None)
        main_url = kwargs.pop("main_url", None)
        cmd_queue = kwargs.pop("cmd_queue", None)
        reply_queue = kwargs.pop("reply_queue", None)
        main_http_client = kwargs.pop("main_http_client", None)
        main_token = kwargs.pop("main_token", None)
        main_timeout = float(kwargs.pop("main_timeout", 30.0))

        if main_url is None or main_token is None:
            from app.orchestra_settings import load_orchestra_settings

            orch = load_orchestra_settings()
            if main_url is None:
                main_url = orch.main_url or None
            if main_token is None:
                main_token = orch.main_token

        transport = resolve_main_transport(
            main_url=main_url,
            cmd_queue=cmd_queue,
            reply_queue=reply_queue,
            timeout=main_timeout,
            http_client=main_http_client,
            auth_token=main_token,
        )

        if agent_id:
            profile = load_profile(agent_id)
            kwargs.setdefault("name", profile.agent_id)
            kwargs.setdefault("description", profile.description)
            kwargs["agent_id"] = profile.agent_id
            kwargs["system_prompt"] = profile.rules
            # Workers must not use orchestrator NEXT_STEP (forces connector greetings).
            kwargs.setdefault("next_step_prompt", WORKER_NEXT_STEP_PROMPT)
            kwargs["available_tools"] = _tools_from_profile(profile)
            # Catalog refs + legacy → normalized dicts (stdio/sse/remote).
            resolved_mcp = resolve_profile_mcp_legacy(profile.agent_id)
            kwargs["profile_mcp_servers"] = resolved_mcp
            instance = cls(**kwargs)
            if transport is not None:
                _bind_main_transport(instance, transport)
            await instance._attach_mcp_runtime()
        else:
            # Default orchestrator memory id for LongMemory + hook C
            kwargs.setdefault("agent_id", "manus")
            # agents/manus/mcp.json via catalog (refs) or legacy inline
            orchestrator_mcp = resolve_profile_mcp_legacy("manus")
            if orchestrator_mcp:
                kwargs["profile_mcp_servers"] = orchestrator_mcp
            instance = cls(**kwargs)
            if transport is not None:
                instance.available_tools.add_tool(
                    ChildManage(transport=transport, timeout=main_timeout)
                )
                _bind_main_transport(instance, transport)
            # Profile/catalog MCP (fetch, higgsfield, …) via Runtime first.
            await instance._attach_mcp_runtime()
            # Legacy OpenManus config.toml [mcp] servers only (no auto browser_use).
            if config.mcp_config.servers:
                await instance.initialize_mcp_servers()
            _strip_orchestrator_browser_tools(instance)
        instance.baseline_next_step_prompt = instance.next_step_prompt
        _load_persisted_main_tools(instance)
        instance._initialized = True
        return instance

    async def initialize_profile_mcp_servers(self) -> None:
        """Attach profile MCP via McpRuntime (stdio/sse local, remote via Main)."""
        await self._attach_mcp_runtime()

    async def initialize_mcp_servers(self) -> None:
        """Connect MCP servers listed in OpenManus config.toml [mcp] (legacy)."""
        for server_id, server_config in config.mcp_config.servers.items():
            try:
                if server_config.type == "sse":
                    if server_config.url:
                        await self.connect_mcp_server(server_config.url, server_id)
                        logger.info(
                            f"Connected to MCP server {server_id} at {server_config.url}"
                        )
                elif server_config.type == "stdio":
                    if server_config.command:
                        await self.connect_mcp_server(
                            server_config.command,
                            server_id,
                            use_stdio=True,
                            stdio_args=server_config.args,
                            tool_name_prefix=server_id != _BROWSER_USE_SERVER_ID,
                        )
                        logger.info(
                            f"Connected to MCP server {server_id} using command {server_config.command}"
                        )
            except Exception as e:
                logger.error(f"Failed to connect to MCP server {server_id}: {e}")

    async def connect_mcp_server(
        self,
        server_url: str,
        server_id: str = "",
        use_stdio: bool = False,
        stdio_args: Optional[List[str]] = None,
        tool_name_prefix: bool = True,
        stdio_env: Optional[Dict[str, str]] = None,
    ) -> None:
        """Connect to an MCP server and add its tools."""
        if _is_orchestrator_instance(self) and (
            server_id == _BROWSER_USE_SERVER_ID
        ):
            logger.warning("Skipping browser_use MCP on orchestrator")
            return
        if use_stdio:
            await self.mcp_clients.connect_stdio(
                server_url,
                stdio_args or [],
                server_id,
                tool_name_prefix=tool_name_prefix,
                env=stdio_env,
            )
            self.connected_servers[server_id or server_url] = server_url
        else:
            await self.mcp_clients.connect_sse(server_url, server_id)
            self.connected_servers[server_id or server_url] = server_url

        # Update available tools with only the new tools from this server
        new_tools = [
            tool for tool in self.mcp_clients.tools if tool.server_id == server_id
        ]
        self.available_tools.add_tools(*new_tools)
        _strip_orchestrator_browser_tools(self)

        resolved_server_id = server_id or server_url
        instructions = self.mcp_clients.server_instructions.get(resolved_server_id)
        if instructions and resolved_server_id not in self.mcp_instruction_servers:
            transport_instructions = (
                f"{_BROWSER_USE_TRANSPORT_INSTRUCTIONS}\n"
                if resolved_server_id == _BROWSER_USE_SERVER_ID
                else ""
            )
            self.memory.add_message(
                Message.system_message(
                    f"{transport_instructions}MCP server instructions:\n{instructions}"
                )
            )
            self.mcp_instruction_servers.add(resolved_server_id)

    async def disconnect_mcp_server(self, server_id: str = "") -> None:
        """Disconnect from an MCP server and remove its tools."""
        await self.mcp_clients.disconnect(server_id)
        if server_id:
            self.connected_servers.pop(server_id, None)
        else:
            self.connected_servers.clear()

        # Rebuild available tools without the disconnected server's tools
        base_tools = [
            tool
            for tool in self.available_tools.tools
            if not isinstance(tool, MCPClientTool)
        ]
        self.available_tools = ToolCollection(*base_tools)
        self.available_tools.add_tools(*self.mcp_clients.tools)
        main = self.available_tools.get_tool("main_tool")
        if isinstance(main, MainTool):
            main.bind(self.available_tools)

    async def cleanup(self, *, detach_mcp: Optional[bool] = None) -> None:
        """Clean up Manus resources.

        detach_mcp:
          None → detach unless ORCHESTRA_DAEMON=1 (keep MCP between claim tasks).
          True → always detach (process shutdown).
          False → never detach.
        """
        import os

        if detach_mcp is None:
            detach_mcp = (os.getenv("ORCHESTRA_DAEMON") or "").strip() != "1"

        if not detach_mcp:
            logger.debug("Skipping MCP detach (daemon keeps MCP across tasks)")
            return

        if not self._initialized and self.mcp_runtime is None:
            return

        if self.mcp_runtime is not None:
            try:
                await self.mcp_runtime.detach()
            except BaseException as exc:  # noqa: BLE001 — CancelledError too
                logger.error("mcp_runtime.detach failed: %s", exc)
            self.mcp_runtime = None
        else:
            try:
                await self.disconnect_mcp_server()
            except BaseException as exc:  # noqa: BLE001
                logger.error("disconnect_mcp_server failed: %s", exc)
        self._initialized = False

    async def think(self) -> bool:
        """Process current state and decide next actions with appropriate context."""
        if not self._initialized:
            if self.profile_mcp_servers:
                await self.initialize_profile_mcp_servers()
            else:
                await self.initialize_mcp_servers()
            self._initialized = True

        if self.available_tools.get_tool("my_mode") is not None:
            from app.orchestra_mode import read_mode

            mode = read_mode()
            self.system_prompt = SYSTEM_PROMPT.format(
                directory=config.workspace_root, mode=mode
            )
            base = self.baseline_next_step_prompt or NEXT_STEP_PROMPT
            stuck = ""
            nsp = self.next_step_prompt or ""
            if nsp.startswith("Observed"):
                stuck = nsp.split("\n", 1)[0] + "\n"
            self.next_step_prompt = (
                stuck
                + f"Сейчас режим {mode}. Смена только через my_mode.\n"
                + base.lstrip()
            )

        return await super().think()
