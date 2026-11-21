from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import ClientSession
from mcp.types import ImageContent, ListToolsResult, TextContent, Tool


_CONFIG_PATH = Path(__file__).parents[2] / "config" / "config.toml"
_CREATED_TEST_CONFIG = not _CONFIG_PATH.exists()
if _CREATED_TEST_CONFIG:
    _CONFIG_PATH.write_text(
        '[llm]\nmodel = "test"\nbase_url = "http://localhost"\napi_key = "test"\n'
        '\n[daytona]\ndaytona_api_key = "test"\n'
    )

try:
    from app.agent import manus as manus_module
    from app.agent.toolcall import ToolCallAgent
    from app.schema import Function, ToolCall
    from app.tool.base import BaseTool, ToolResult
    from app.tool.mcp import MCPClients, MCPClientTool
    from app.tool.tool_collection import ToolCollection
finally:
    if _CREATED_TEST_CONFIG:
        _CONFIG_PATH.unlink()


class FakeSession(ClientSession):
    def __init__(self, *, instructions="", content=None):
        self.instructions = instructions
        self.content = content or []

    async def initialize(self):
        return SimpleNamespace(instructions=self.instructions)

    async def list_tools(self):
        return ListToolsResult(
            tools=[
                Tool(
                    name="browser_exec",
                    description="Execute Browser Use CLI 3.0 code",
                    inputSchema={"type": "object"},
                ),
                Tool(
                    name="browser_screenshot",
                    description="Capture the current page",
                    inputSchema={"type": "object"},
                ),
            ]
        )

    async def call_tool(self, name, arguments):
        return SimpleNamespace(content=self.content)


class ImageTool(BaseTool):
    name: str = "image_tool"
    description: str = "Return an image"
    parameters: dict = {"type": "object"}

    async def execute(self, **kwargs):
        return ToolResult(output="image ready", base64_image="cG5n")


@pytest.mark.asyncio
async def test_mcp_preserves_server_instructions_and_native_tool_names():
    clients = MCPClients()
    clients.sessions["browser_use"] = FakeSession(instructions="canonical skill")

    await clients._initialize_and_list_tools("browser_use", tool_name_prefix=False)

    assert clients.server_instructions["browser_use"] == "canonical skill"
    assert set(clients.tool_map) == {"browser_exec", "browser_screenshot"}


@pytest.mark.asyncio
async def test_mcp_forwards_text_and_screenshot_content():
    session = FakeSession(
        content=[
            TextContent(type="text", text="done"),
            ImageContent(type="image", data="cG5n", mimeType="image/png"),
        ]
    )
    tool = MCPClientTool(
        name="browser_screenshot",
        description="Capture the current page",
        parameters={"type": "object"},
        session=session,
        server_id="browser_use",
        original_name="browser_screenshot",
    )

    result = await tool.execute()

    assert result.output == "done"
    assert result.base64_image == "cG5n"


@pytest.mark.asyncio
async def test_browser_exec_keyerror_text_gets_hint():
    from app.tool.mcp import _enrich_browser_exec_output

    out = _enrich_browser_exec_output(
        'page_text = page_info()["text"]',
        "KeyError: 'text'",
    )
    assert "HINT: page_info()" in out
    assert "document.body.innerText" in out


@pytest.mark.asyncio
async def test_terminate_blocked_until_answer_letter():
    from app.schema import AgentState, Function, Message, ToolCall
    from app.tool.terminate import Terminate

    agent = ToolCallAgent(
        available_tools=ToolCollection(Terminate()),
        next_step_prompt="",
        name="browser_worker",
    )
    agent.memory.add_message(
        Message.user_message(
            "Finish with ANSWER=<A|B|C|D> after reading the page."
        )
    )
    blocked = await agent.execute_tool(
        ToolCall(
            id="t1",
            type="function",
            function=Function(name="terminate", arguments='{"status":"success"}'),
        )
    )
    assert "brief requires" in blocked
    assert agent.state != AgentState.FINISHED

    agent.memory.add_message(
        Message.from_tool_calls(
            content="",
            tool_calls=[
                ToolCall(
                    id="c1",
                    type="function",
                    function=Function(
                        name="connector_tool",
                        arguments=(
                            '{"action":"send_message","params":{"text":"ANSWER=C ok"}}'
                        ),
                    ),
                )
            ],
        )
    )
    ok = await agent.execute_tool(
        ToolCall(
            id="t2",
            type="function",
            function=Function(name="terminate", arguments='{"status":"success"}'),
        )
    )
    assert "Error: brief requires" not in ok
    assert agent.state == AgentState.FINISHED


@pytest.mark.asyncio
async def test_tool_images_follow_the_tool_result_as_user_messages():
    agent = ToolCallAgent(available_tools=ToolCollection(ImageTool()))
    agent.tool_calls = [
        ToolCall(
            id="call_1",
            function=Function(name="image_tool", arguments="{}"),
        )
    ]

    await agent.act()

    tool_message, image_message = agent.memory.messages
    assert getattr(tool_message.role, "value", tool_message.role) == "tool"
    assert tool_message.base64_image is None
    assert getattr(image_message.role, "value", image_message.role) == "user"
    assert image_message.base64_image == "cG5n"


@pytest.mark.asyncio
async def test_browser_use_comes_from_catalog_env_from(monkeypatch):
    """browser_use is catalog+profile ref; env_from pulls host env (not OPENAI_API_KEY)."""
    from app.mcp.resolve import load_catalog, resolve_mcp_servers
    from app.mcp.runtime import McpRuntime
    from app.mcp.adapters.local import LocalMcpAdapter
    from app.mcp.adapters.remote import RemoteMcpAdapter

    calls = []

    class Host:
        async def connect_mcp_server(self, *args, **kwargs):
            calls.append((args, kwargs))

        async def disconnect_mcp_server(self, server_id: str = ""):
            return None

    monkeypatch.delenv("OPENMANUS_DISABLE_BROWSER_USE", raising=False)
    monkeypatch.setenv("BROWSER_USE_API_KEY", "bu_test")
    monkeypatch.setenv("BU_CDP_URL", "http://127.0.0.1:9237")
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-be-forwarded")

    resolved = resolve_mcp_servers(
        {"browser_use": {"ref": "browser_use"}},
        catalog=load_catalog(),
    )
    defn = resolved["browser_use"]
    assert defn.command == "uvx"
    assert defn.args == ["browser-use", "--cli-mcp"]
    assert defn.tool_prefix is False
    assert defn.env == {
        "BROWSER_USE_API_KEY": "bu_test",
        "BU_CDP_URL": "http://127.0.0.1:9237",
    }
    assert "OPENAI_API_KEY" not in defn.env

    from app.mcp.resolve import server_def_to_legacy_dict

    runtime = McpRuntime(LocalMcpAdapter(Host()), RemoteMcpAdapter())
    await runtime.attach({"browser_use": server_def_to_legacy_dict(defn)})
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args[0] == "uvx"
    assert args[1] == "browser_use"
    assert kwargs["use_stdio"] is True
    assert kwargs["stdio_args"] == ["browser-use", "--cli-mcp"]
    assert kwargs["tool_name_prefix"] is False
    assert kwargs["stdio_env"] == {
        "BROWSER_USE_API_KEY": "bu_test",
        "BU_CDP_URL": "http://127.0.0.1:9237",
    }


@pytest.mark.asyncio
async def test_initialize_mcp_servers_no_auto_browser_use(monkeypatch):
    calls = []

    async def record_connection(self, *args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(manus_module.config.mcp_config, "servers", {})
    monkeypatch.setattr(manus_module.Manus, "connect_mcp_server", record_connection)
    await manus_module.Manus.model_construct().initialize_mcp_servers()
    assert calls == []
