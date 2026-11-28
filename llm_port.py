#!/usr/bin/env python3
"""
TCP proxy: JSON-line request from OpenManus LLM → neural net → ChatCompletionMessage.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

OPENMANUS_ROOT = Path(__file__).resolve().parent / "OpenManus"
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from openai import AsyncOpenAI  # noqa: E402

from app.config import config  # noqa: E402
from app.llm_port_protocol import (  # noqa: E402
    FRAME_NEWLINE,
    MAX_PORT_FRAME,
    encode_frame,
    message_to_obj,
    request_to_openai_params,
)


def _llm_settings():
    return config.llm["default"]


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    client: AsyncOpenAI,
    settings,
) -> None:
    peer = writer.get_extra_info("peername")
    try:
        raw = await reader.readuntil(FRAME_NEWLINE)
        req = json.loads(raw[:-1].decode("utf-8") if raw.endswith(FRAME_NEWLINE) else raw.decode("utf-8"))
        op = req.get("op")
        n_msgs = len(req.get("messages") or [])
        print(f"[*] {peer} op={op} messages={n_msgs} bytes={len(raw)}")
        params = request_to_openai_params(
            req,
            default_model=settings.model,
            default_max_tokens=settings.max_tokens,
            default_temperature=settings.temperature,
        )
        response = await client.chat.completions.create(**params)
        if not response.choices or not response.choices[0].message:
            raise RuntimeError("empty completion from neural net")
        writer.write(encode_frame(message_to_obj(response.choices[0].message)))
        await writer.drain()
    except asyncio.IncompleteReadError:
        print(f"[!] {peer} connection closed before a full frame")
    except Exception as exc:
        print(f"[!] {peer} {type(exc).__name__}: {exc}")
        try:
            writer.write(encode_frame({"error": str(exc)}))
            await writer.drain()
        except Exception:
            pass
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:
            pass


async def run_server(host: str, port: int) -> None:
    settings = _llm_settings()
    client = AsyncOpenAI(api_key=settings.api_key, base_url=settings.base_url)
    server = await asyncio.start_server(
        lambda r, w: handle_client(r, w, client, settings),
        host,
        port,
        limit=MAX_PORT_FRAME,
    )
    sockets = server.sockets or []
    bind = sockets[0].getsockname() if sockets else (host, port)
    print(f"[*] llm_port listening {bind[0]}:{bind[1]}")
    print("[*] Relays ask/ask_tool/ask_with_images to the configured neural net.")
    async with server:
        await server.serve_forever()


def main() -> None:
    settings = _llm_settings()
    parser = argparse.ArgumentParser(
        description="TCP proxy: OpenManus LLM frames → neural net ChatCompletionMessage"
    )
    parser.add_argument("--host", default=getattr(settings, "llm_port_host", None) or "127.0.0.1")
    parser.add_argument(
        "--port",
        type=int,
        default=int(getattr(settings, "llm_port_port", None) or 9000),
    )
    args = parser.parse_args()
    if not (1 <= args.port <= 65535):
        print("Port must be 1–65535", file=sys.stderr)
        sys.exit(1)
    try:
        asyncio.run(run_server(args.host, args.port))
    except KeyboardInterrupt:
        print("\n[*] Stopped")


if __name__ == "__main__":
    main()
