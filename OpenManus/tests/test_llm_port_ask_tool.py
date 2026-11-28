"""Local llm_port JSON-line path for ask / ask_tool / ask_with_images."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[1]
ROOT = OPENMANUS_ROOT.parent
for p in (str(ROOT), str(OPENMANUS_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from app.config import LLMSettings  # noqa: E402
from app.llm import LLM  # noqa: E402
from app.llm_port_protocol import (  # noqa: E402
    FRAME_NEWLINE,
    LLMPortError,
    encode_frame,
    message_from_obj,
    request_to_openai_params,
)


def _settings(port: int) -> LLMSettings:
    return LLMSettings(
        model="gpt-4o-mini",
        base_url="http://127.0.0.1:9",
        api_key="none",
        api_type="openai",
        api_version="",
        max_tokens=128,
        temperature=0.0,
        to_llm_port=True,
        llm_port_host="127.0.0.1",
        llm_port_port=port,
    )


def _make_llm(name: str, port: int) -> LLM:
    LLM._instances.pop(name, None)
    settings = _settings(port)
    return LLM(config_name=name, llm_config={"default": settings, name: settings})


async def _serve_once(reply: dict):
    got = {}

    async def handle(reader, writer):
        data = await reader.readuntil(FRAME_NEWLINE)
        raw = data[:-1].decode("utf-8")
        got["req"] = json.loads(raw)
        writer.write(encode_frame(reply))
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    return server, port, got


def test_request_to_openai_params_ask_tool():
    params = request_to_openai_params(
        {
            "op": "ask_tool",
            "model": "m",
            "messages": [{"role": "user", "content": "hi"}],
            "tools": [{"type": "function", "function": {"name": "send_message"}}],
            "tool_choice": "auto",
            "max_tokens": 10,
            "temperature": 0.2,
        },
        default_model="fallback",
        default_max_tokens=99,
        default_temperature=1.0,
    )
    assert params["stream"] is False
    assert params["tools"][0]["function"]["name"] == "send_message"
    assert params["tool_choice"] == "auto"


def test_message_from_obj_tool_calls():
    msg = message_from_obj(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {
                        "name": "send_message",
                        "arguments": '{"text":"ok"}',
                    },
                }
            ],
        }
    )
    assert msg.tool_calls[0].function.name == "send_message"


def test_ask_ask_tool_ask_with_images_via_port():
    async def main():
        server, port, got = await _serve_once(
            {"role": "assistant", "content": "pong"}
        )
        llm = _make_llm("port_ask", port)
        async with server:
            text = await llm.ask(
                [{"role": "user", "content": "hi"}], stream=False
            )
        assert text == "pong"
        assert got["req"]["op"] == "ask"
        LLM._instances.pop("port_ask", None)

        reply_tool = {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call_1",
                    "type": "function",
                    "function": {"name": "send_message", "arguments": "{}"},
                }
            ],
        }
        server, port, got = await _serve_once(reply_tool)
        llm = _make_llm("port_tool", port)
        async with server:
            msg = await llm.ask_tool(
                [{"role": "user", "content": "hi"}],
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": "send_message",
                            "parameters": {"type": "object", "properties": {}},
                        },
                    }
                ],
            )
        assert msg.tool_calls[0].function.name == "send_message"
        assert got["req"]["op"] == "ask_tool"
        LLM._instances.pop("port_tool", None)

        server, port, got = await _serve_once(
            {"role": "assistant", "content": "seen"}
        )
        llm = _make_llm("port_img", port)
        async with server:
            text = await llm.ask_with_images(
                [{"role": "user", "content": "what"}],
                images=["http://example.test/a.png"],
                stream=False,
            )
        assert text == "seen"
        assert got["req"]["op"] == "ask_with_images"
        LLM._instances.pop("port_img", None)

    asyncio.run(main())


def test_port_refused_is_llm_port_error():
    async def main():
        llm = _make_llm("port_refused", 1)
        with pytest.raises(LLMPortError):
            await llm.ask([{"role": "user", "content": "hi"}], stream=False)
        LLM._instances.pop("port_refused", None)

    asyncio.run(main())


def test_port_bad_json_is_llm_port_error():
    async def main():
        async def handle(reader, writer):
            await reader.readuntil(FRAME_NEWLINE)
            writer.write(b"not-json\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        llm = _make_llm("port_bad", port)
        async with server:
            with pytest.raises(LLMPortError):
                await llm.ask([{"role": "user", "content": "hi"}], stream=False)
        LLM._instances.pop("port_bad", None)

    asyncio.run(main())


def test_to_llm_port_false_does_not_open_port(monkeypatch):
    async def main():
        name = "port_off"
        LLM._instances.pop(name, None)
        settings = _settings(9)
        settings.to_llm_port = False
        llm = LLM(config_name=name, llm_config={"default": settings, name: settings})

        async def boom(*_a, **_k):
            raise AssertionError("port client must not run")

        monkeypatch.setattr("app.llm.complete_via_port", boom)

        async def fake_create(**_k):
            return SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        message=SimpleNamespace(content="direct")
                    )
                ],
                usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1),
            )

        llm.client = SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=fake_create))
        )
        text = await llm.ask([{"role": "user", "content": "hi"}], stream=False)
        assert text == "direct"
        LLM._instances.pop(name, None)

    asyncio.run(main())
