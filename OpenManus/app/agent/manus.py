import os
from typing import Any, Dict, List, Optional

from pydantic import Field

from app.agent.profile import AgentProfile, ProfileError, load_profile
from app.agent.toolcall import ToolCallAgent
from app.config import config
from app.logger import logger
from app.prompt.manus import NEXT_STEP_PROMPT, SYSTEM_PROMPT
from app.schema import Message
from app.tool import Terminate, ToolCollection
from app.tool.ask_human import AskHuman
from app.tool.child_manage import ChildManage
from app.tool.long_memory import LongMemory
from app.tool.main_tool import MainTool
from app.tool.main_transport import resolve_main_transport
from app.tool.mcp import MCPClients, MCPClientTool
from app.tool.python_execute import PythonExecute
from app.tool.str_replace_editor import StrReplaceEditor
from app.tool.time_space import TimeSpace
from app.tool.web_search import WebSearch


_BROWSER_USE_SERVER_ID = "browser_use"
_BROWSER_USE_COMMAND = "uvx"
_BROWSER_USE_ARGS = ["browser-use", "--cli-mcp"]
_BROWSER_USE_ENV_VARS = (
    "BROWSER_USE_API_KEY",
    "BROWSER_USE_CLOUD_API_URL",
    "BU_BROWSER_ID",
    "BU_CDP_URL",
    "BU_CDP_WS",
    "BU_NAME",
)
_BROWSER_USE_TRANSPORT_INSTRUCTIONS = """\
Browser Use CLI 3.0 is exposed here as MCP tools. When the Browser Use skill
shows `browser-use <<'PY'`, pass the Python body to `browser_exec` instead.
Use `browser_screenshot` when visual inspection is needed. Both tools use the
same persistent browser-harness session as CLI 3.0.
"""


def _browser_use_env() -> Dict[str, str]:
    return {name: value for name in _BROWSER_USE_ENV_VARS if (value := os.getenv(name))}


def _default_manus_tools() -> ToolCollection:
    tools = ToolCollection(
        PythonExecute(),
        StrReplaceEditor(),
        AskHuman(),
        LongMemory(agent_id="manus"),
        TimeSpace(),
        Terminate(),
    )
    tools.add_tool(MainTool(agent_id="manus").bind(tools))
    return tools


def _tools_from_profile(profile: AgentProfile) -> ToolCollection:
    """Build ToolCollection from profile tool names (option B + auto terminate)."""
    names = list(profile.tool_names)
    if "terminate" not in names:
        names.append("terminate")
        logger.warning("Profile %s: auto-added 'terminate'", profile.agent_id)

    builders = {
        "terminate": Terminate,
        "python_execute": PythonExecute,
        "str_replace_editor": StrReplaceEditor,
        "ask_human": AskHuman,
        "long_memory": lambda: LongMemory(agent_id=profile.agent_id),
        "web_search": WebSearch,
        "time_space": TimeSpace,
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

    system_prompt: str = SYSTEM_PROMPT.format(directory=config.workspace_root)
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
    _initialized: bool = False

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

        if agent_id:
            profile = load_profile(agent_id)
            kwargs.setdefault("name", profile.agent_id)
            kwargs.setdefault("description", profile.description)
            kwargs["agent_id"] = profile.agent_id
            kwargs["system_prompt"] = profile.rules
            kwargs["available_tools"] = _tools_from_profile(profile)
            kwargs["profile_mcp_servers"] = profile.mcp_servers
            instance = cls(**kwargs)
            await instance.initialize_profile_mcp_servers()
        else:
            # Default orchestrator memory id for LongMemory + hook C
            kwargs.setdefault("agent_id", "manus")
            instance = cls(**kwargs)
            transport = resolve_main_transport(
                main_url=main_url,
                cmd_queue=cmd_queue,
                reply_queue=reply_queue,
                timeout=main_timeout,
                http_client=main_http_client,
                auth_token=main_token,
            )
            if transport is not None:
                instance.available_tools.add_tool(
                    ChildManage(transport=transport, timeout=main_timeout)
                )
                main = instance.available_tools.get_tool("main_tool")
                if isinstance(main, MainTool):
                    main.bind_transport(transport)
            await instance.initialize_mcp_servers()
        _load_persisted_main_tools(instance)
        instance._initialized = True
        return instance

    async def initialize_profile_mcp_servers(self) -> None:
        """Connect only MCP servers listed in the agent profile (no global/browser-use)."""
        for server_id, server_config in self.profile_mcp_servers.items():
            try:
                stype = server_config.get("type")
                if stype == "sse":
                    url = server_config.get("url")
                    if url:
                        await self.connect_mcp_server(url, server_id)
                        logger.info("Profile MCP connected (sse): %s", server_id)
                elif stype == "stdio":
                    command = server_config.get("command")
                    if command:
                        await self.connect_mcp_server(
                            command,
                            server_id,
                            use_stdio=True,
                            stdio_args=server_config.get("args") or [],
                            tool_name_prefix=True,
                        )
                        logger.info("Profile MCP connected (stdio): %s", server_id)
            except Exception as e:
                logger.error("Failed profile MCP %s: %s", server_id, e)

    async def initialize_mcp_servers(self) -> None:
        """Initialize connections to configured MCP servers."""
        if _BROWSER_USE_SERVER_ID not in config.mcp_config.servers and os.getenv(
            "OPENMANUS_DISABLE_BROWSER_USE", ""
        ).lower() not in {"1", "true", "yes"}:
            try:
                await self.connect_mcp_server(
                    _BROWSER_USE_COMMAND,
                    _BROWSER_USE_SERVER_ID,
                    use_stdio=True,
                    stdio_args=_BROWSER_USE_ARGS,
                    tool_name_prefix=False,
                    stdio_env=_browser_use_env(),
                )
                logger.info("Connected to Browser Use CLI 3.0 through MCP")
            except Exception as e:
                logger.error(f"Failed to connect to Browser Use CLI 3.0: {e}")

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
                            stdio_env=(
                                _browser_use_env()
                                if server_id == _BROWSER_USE_SERVER_ID
                                else None
                            ),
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

    async def cleanup(self):
        """Clean up Manus agent resources."""
        # Disconnect from all MCP servers only if we were initialized
        if self._initialized:
            await self.disconnect_mcp_server()
            self._initialized = False

    async def think(self) -> bool:
        """Process current state and decide next actions with appropriate context."""
        if not self._initialized:
            if self.profile_mcp_servers:
                await self.initialize_profile_mcp_servers()
            else:
                await self.initialize_mcp_servers()
            self._initialized = True

        return await super().think()
