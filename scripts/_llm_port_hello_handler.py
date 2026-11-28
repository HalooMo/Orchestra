#!/usr/bin/env python3
"""Test llm_port: decode frames, reply ChatCompletionMessage so Manus can greet."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from pathlib import Path

OPENMANUS_ROOT = Path(__file__).resolve().parents[1] / "OpenManus"
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.llm_port_protocol import (  # noqa: E402
    FRAME_NEWLINE,
    MAX_PORT_FRAME,
    encode_frame,
)

LOG = Path(__file__).resolve().parents[1] / "scripts" / "_llm_port_hello_last.json"
_SID = re.compile(r"session_id:\s*([0-9a-fA-F-]{36})")
_n = 0


def _session_id(req: dict) -> str:
    blob = json.dumps(req.get("messages") or [], ensure_ascii=False)
    m = _SID.search(blob)
    return m.group(1) if m else ""


def _already_sent(req: dict) -> bool:
    for msg in req.get("messages") or []:
        if (msg.get("role") or "").lower() != "tool":
            continue
        content = str(msg.get("content") or "")
        if "error" in content.lower() and "WARN" not in content:
            continue
        return True
        # any tool result after a call means send happened or failed
    for msg in req.get("messages") or []:
        for tc in msg.get("tool_calls") or []:
            fn = ((tc.get("function") or {}).get("name") or "")
            if fn == "connector_tool":
                return True
    return False


def _reply(req: dict) -> dict:
    global _n
    _n += 1
    op = req.get("op")
    if op in ("ask", "ask_with_images") and not _already_sent(req):
        return {"role": "assistant", "content": "Привет!"}
    if _already_sent(req):
        return {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": f"call_term_{_n}",
                    "type": "function",
                    "function": {
                        "name": "terminate",
                        "arguments": '{"status":"success"}',
                    },
                }
            ],
        }
    sid = _session_id(req)
    args = {
        "operation": "execute",
        "connector_id": "ui_desktop",
        "action": "send_message",
        "params": {"session_id": sid, "text": "Привет!"},
    }
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": f"call_send_{_n}",
                "type": "function",
                "function": {
                    "name": "connector_tool",
                    "arguments": json.dumps(args, ensure_ascii=False),
                },
            }
        ],
    }


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    peer = writer.get_extra_info("peername")
    try:
        raw = await reader.readuntil(FRAME_NEWLINE)
        text = raw[:-1].decode("utf-8")
        print(f"\n===== bytes {len(raw)} from {peer} =====")
        print(text[:4000])
        req = json.loads(text)
        LOG.write_text(
            json.dumps({"n": _n + 1, "op": req.get("op"), "text": text}, ensure_ascii=False)[
                :200000
            ],
            encoding="utf-8",
        )
        reply = _reply(req)
        print("===== reply =====")
        print(json.dumps(reply, ensure_ascii=False)[:2000])
        writer.write(encode_frame(reply))
        await writer.drain()
    except Exception as exc:
        print(f"[!] {type(exc).__name__}: {exc}")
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


async def main() -> None:
    host = "127.0.0.1"
    port = 9000
    server = await asyncio.start_server(handle, host, port, limit=MAX_PORT_FRAME)
    print(f"[*] hello handler on {host}:{port}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[*] stopped")
