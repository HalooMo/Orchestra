import asyncio
import os
from contextlib import AsyncExitStack
from typing import Dict, List, Optional

from mcp import ClientSession, StdioServerParameters
from mcp.client.sse import sse_client
from mcp.client.stdio import stdio_client
from mcp.types import ImageContent, ListToolsResult, TextContent

from app.logger import logger
from app.tool.base import BaseTool, ToolResult
from app.tool.tool_collection import ToolCollection

_BROWSER_EXEC_TEXT_HINT = (
    "\nHINT: page_info() is metadata only (url/title/size) — no text/content keys. "
    'Read the page with: print(js("document.body.innerText")). '
    "Prefer new_tab/goto_url to known paths; avoid blind click_at_xy. "
    'js() takes an expression (not `return ...`): js("document.body.innerText").'
)


def _stdio_env(extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """Merge host env with MCP extras. Drop stale BU_CDP_WS (causes HTTP 404)."""
    merged = {str(k): str(v) for k, v in os.environ.items() if v is not None}
    if extra:
        merged.update({str(k): str(v) for k, v in extra.items()})
    # Empty string keeps key set so browser-harness setdefault won't reload .env WS.
    merged["BU_CDP_WS"] = ""
    if not (merged.get("BU_CDP_URL") or "").strip():
        merged["BU_CDP_URL"] = "http://127.0.0.1:9222"
    return merged


def _enrich_browser_exec_output(code: str, output: str) -> str:
    """Append a short repair hint when the worker misuses page_info/js."""
    out = output or ""
    code_l = code or ""
    needs = (
        "KeyError" in out
        and ("'text'" in out or '"text"' in out or "'content'" in out or '"content"' in out)
    ) or (
        "page_info()" in code_l
        and (
            "['text']" in code_l
            or '["text"]' in code_l
            or "['content']" in code_l
            or '["content"]' in code_l
            or ".get(\"text\"" in code_l
            or ".get('text'" in code_l
        )
    ) or ("Illegal return statement" in out) or (
        "JavaScript evaluation failed" in out and "return " in code_l
    )
    if needs and "HINT: page_info()" not in out:
        return out + _BROWSER_EXEC_TEXT_HINT
    return out


class MCPClientTool(BaseTool):
    """Represents a tool proxy that can be called on the MCP server from the client side."""

    session: Optional[ClientSession] = None
    server_id: str = ""  # Add server identifier
    original_name: str = ""

    async def execute(self, **kwargs) -> ToolResult:
        """Execute the tool by making a remote call to the MCP server."""
        if not self.session:
            return ToolResult(error="Not connected to MCP server")

        try:
            logger.info(f"Executing tool: {self.original_name}")
            result = await self.session.call_tool(self.original_name, kwargs)
            content_str = ", ".join(
                item.text for item in result.content if isinstance(item, TextContent)
            )
            image = next(
                (
                    item.data
                    for item in result.content
                    if isinstance(item, ImageContent)
                ),
                None,
            )
            output = content_str or (
                "Image returned." if image else "No output returned."
            )
            if self.original_name == "browser_exec":
                output = _enrich_browser_exec_output(
                    str(kwargs.get("code") or ""), output
                )
            if image and self.original_name == "browser_screenshot":
                output = (
                    (output or "Image returned.")
                    + "\nHINT: read the attached screenshot image visually next; "
                    "do not call rapidocr / ocr_by_path / ocr_by_content for it."
                )
            return ToolResult(
                output=output,
                base64_image=image,
            )
        except Exception as e:
            return ToolResult(error=f"Error executing tool: {str(e)}")


class MCPClients(ToolCollection):
    """
    A collection of tools that connects to multiple MCP servers and manages available tools through the Model Context Protocol.
    """

    sessions: Dict[str, ClientSession] = {}
    exit_stacks: Dict[str, AsyncExitStack] = {}
    server_instructions: Dict[str, str] = {}
    description: str = "MCP client tools for server interaction"

    def __init__(self):
        super().__init__()  # Initialize with empty tools list
        self.name = "mcp"  # Keep name for backward compatibility
        self.sessions = {}
        self.exit_stacks = {}
        self.server_instructions = {}

    async def connect_sse(self, server_url: str, server_id: str = "") -> None:
        """Connect to an MCP server using SSE transport."""
        if not server_url:
            raise ValueError("Server URL is required.")

        server_id = server_id or server_url

        # Always ensure clean disconnection before new connection
        if server_id in self.sessions:
            await self.disconnect(server_id)

        exit_stack = AsyncExitStack()
        self.exit_stacks[server_id] = exit_stack

        streams_context = sse_client(url=server_url)
        streams = await exit_stack.enter_async_context(streams_context)
        session = await exit_stack.enter_async_context(ClientSession(*streams))
        self.sessions[server_id] = session

        await self._initialize_and_list_tools(server_id)

    async def connect_stdio(
        self,
        command: str,
        args: List[str],
        server_id: str = "",
        tool_name_prefix: bool = True,
        env: Optional[Dict[str, str]] = None,
    ) -> None:
        """Connect to an MCP server using stdio transport."""
        if not command:
            raise ValueError("Server command is required.")

        server_id = server_id or command

        # Always ensure clean disconnection before new connection
        if server_id in self.sessions:
            await self.disconnect(server_id)

        exit_stack = AsyncExitStack()
        self.exit_stacks[server_id] = exit_stack

        server_params = StdioServerParameters(
            command=command, args=args, env=_stdio_env(env)
        )
        stdio_transport = await exit_stack.enter_async_context(
            stdio_client(server_params)
        )
        read, write = stdio_transport
        session = await exit_stack.enter_async_context(ClientSession(read, write))
        self.sessions[server_id] = session

        await self._initialize_and_list_tools(server_id, tool_name_prefix)

    async def _initialize_and_list_tools(
        self, server_id: str, tool_name_prefix: bool = True
    ) -> None:
        """Initialize session and populate tool map."""
        session = self.sessions.get(server_id)
        if not session:
            raise RuntimeError(f"Session not initialized for server {server_id}")

        initialization = await session.initialize()
        if initialization.instructions:
            self.server_instructions[server_id] = initialization.instructions
        response = await session.list_tools()

        # Create proper tool objects for each server tool
        for tool in response.tools:
            original_name = tool.name
            tool_name = (
                f"mcp_{server_id}_{original_name}"
                if tool_name_prefix
                else original_name
            )
            tool_name = self._sanitize_tool_name(tool_name)

            server_tool = MCPClientTool(
                name=tool_name,
                description=tool.description,
                parameters=tool.inputSchema,
                session=session,
                server_id=server_id,
                original_name=original_name,
            )
            self.tool_map[tool_name] = server_tool

        # Update tools tuple
        self.tools = tuple(self.tool_map.values())
        logger.info(
            f"Connected to server {server_id} with tools: {[tool.name for tool in response.tools]}"
        )

    def _sanitize_tool_name(self, name: str) -> str:
        """Sanitize tool name to match MCPClientTool requirements."""
        import re

        # Replace invalid characters with underscores
        sanitized = re.sub(r"[^a-zA-Z0-9_-]", "_", name)

        # Remove consecutive underscores
        sanitized = re.sub(r"_+", "_", sanitized)

        # Remove leading/trailing underscores
        sanitized = sanitized.strip("_")

        # Truncate to 64 characters if needed
        if len(sanitized) > 64:
            sanitized = sanitized[:64]

        return sanitized

    async def list_tools(self) -> ListToolsResult:
        """List all available tools."""
        tools_result = ListToolsResult(tools=[])
        for session in self.sessions.values():
            response = await session.list_tools()
            tools_result.tools += response.tools
        return tools_result

    def _drop_server_refs(self, server_id: str) -> None:
        """Remove session/tool refs for one server (always safe after aclose attempts)."""
        self.sessions.pop(server_id, None)
        self.exit_stacks.pop(server_id, None)
        self.server_instructions.pop(server_id, None)
        self.tool_map = {
            k: v for k, v in self.tool_map.items() if v.server_id != server_id
        }
        self.tools = tuple(self.tool_map.values())

    async def disconnect(self, server_id: str = "") -> None:
        """Disconnect from a specific MCP server or all servers if no server_id provided.

        Never raises CancelledError / cancel-scope errors — daemon must survive
        per-task cleanup. Refs are always cleared even if aclose fails.
        """
        if server_id:
            if server_id not in self.sessions and server_id not in self.exit_stacks:
                return
            exit_stack = self.exit_stacks.get(server_id)
            if exit_stack:
                try:
                    await exit_stack.aclose()
                except BaseException as e:  # noqa: BLE001 — include CancelledError
                    msg = str(e).lower()
                    if (
                        isinstance(e, (asyncio.CancelledError, GeneratorExit))
                        or "cancel scope" in msg
                        or "cancelled" in msg
                    ):
                        logger.warning(
                            "Cancel/scope error during disconnect from {}, "
                            "continuing with cleanup: {}",
                            server_id,
                            e,
                        )
                    else:
                        logger.error(
                            "Error disconnecting from server {}: {}", server_id, e
                        )
            self._drop_server_refs(server_id)
            logger.info(f"Disconnected from MCP server {server_id}")
            return

        for sid in sorted(list(self.sessions.keys()) or list(self.exit_stacks.keys())):
            await self.disconnect(sid)
        self.tool_map = {}
        self.tools = tuple()
        logger.info("Disconnected from all MCP servers")
