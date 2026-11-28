#!/usr/bin/env python3
"""llm_port kernel: dump ask* frames, extract images, wait for reply.json."""

from __future__ import annotations

import asyncio
import base64
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

OPENMANUS_ROOT = Path(__file__).resolve().parents[1] / "OpenManus"
if str(OPENMANUS_ROOT) not in sys.path:
    sys.path.insert(0, str(OPENMANUS_ROOT))

from app.llm_port_protocol import (  # noqa: E402
    FRAME_NEWLINE,
    MAX_PORT_FRAME,
    encode_frame,
)

INBOX = Path(__file__).resolve().parents[1] / "scripts" / "_llm_kernel_inbox"
DATA_URL = re.compile(r"^data:image/([^;]+);base64,(.+)$", re.DOTALL)
_n = 0
_GATE = asyncio.Lock()


def _clear_images() -> None:
    for p in INBOX.glob("img_*"):
        try:
            p.unlink()
        except OSError:
            pass


def _save_b64(raw: str, idx: int) -> str:
    payload = raw.strip()
    mime = "png"
    m = DATA_URL.match(payload)
    if m:
        mime = (m.group(1) or "png").split("+")[0].lower()
        payload = m.group(2)
    ext = "jpg" if mime in {"jpeg", "jpg"} else "png"
    name = f"img_{idx:02d}.{ext}"
    path = INBOX / name
    path.write_bytes(base64.b64decode(payload))
    return name


def _extract_images(messages: List[Any]) -> Tuple[List[dict], List[str]]:
    slim: List[dict] = []
    files: List[str] = []
    n = 0
    for msg in messages or []:
        if not isinstance(msg, dict):
            slim.append(msg)
            continue
        item = dict(msg)
        if item.get("base64_image"):
            files.append(_save_b64(str(item["base64_image"]), n))
            n += 1
            item["base64_image"] = f"[IMAGE {files[-1]}]"
        content = item.get("content")
        if isinstance(content, list):
            new_c = []
            for part in content:
                if isinstance(part, dict) and part.get("type") == "image_url":
                    url = ((part.get("image_url") or {}) or {}).get("url") or ""
                    if isinstance(url, str) and (
                        url.startswith("data:image") or len(url) > 200
                    ):
                        files.append(_save_b64(url, n))
                        n += 1
                        new_c.append(
                            {
                                "type": "text",
                                "text": f"[IMAGE {files[-1]}]",
                            }
                        )
                        continue
                new_c.append(part)
            item["content"] = new_c
        elif isinstance(content, str) and len(content) > 4000:
            item["content"] = content[:4000] + "\n…[truncated]"
        slim.append(item)
    return slim, files


def _tool_names(req: dict) -> List[str]:
    names = []
    for t in req.get("tools") or []:
        if not isinstance(t, dict):
            continue
        fn = (t.get("function") or {}).get("name") or t.get("name")
        if fn:
            names.append(fn)
    return names


def _write_inbox(req: dict) -> None:
    INBOX.mkdir(parents=True, exist_ok=True)
    _clear_images()
    reply = INBOX / "reply.json"
    if reply.exists():
        reply.unlink()
    slim_msgs, images = _extract_images(list(req.get("messages") or []))
    meta = {
        "n": _n,
        "op": req.get("op"),
        "model": req.get("model"),
        "tools": _tool_names(req),
        "n_messages": len(req.get("messages") or []),
        "images": images,
        "last_roles": [
            {
                "role": (m.get("role") if isinstance(m, dict) else None),
                "preview": str(
                    (m.get("content") if isinstance(m, dict) else m) or ""
                )[:500],
            }
            for m in (req.get("messages") or [])[-6:]
        ],
    }
    (INBOX / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    slim = dict(req)
    slim["messages"] = slim_msgs
    if slim.get("tools"):
        slim["tools"] = _tool_names(req)
    (INBOX / "request_slim.json").write_text(
        json.dumps(slim, ensure_ascii=False), encoding="utf-8"
    )
    (INBOX / "WAIT").write_text("waiting for reply.json\n", encoding="utf-8")
    print(f"[*] n={_n} op={req.get('op')} tools={_tool_names(req)[:8]} images={images}")


async def _wait_reply(timeout: float = 600.0) -> Dict[str, Any]:
    path = INBOX / "reply.json"
    loop = asyncio.get_event_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if path.exists():
            try:
                raw = path.read_text(encoding="utf-8")
                obj = json.loads(raw)
            except (OSError, json.JSONDecodeError):
                await asyncio.sleep(0.15)
                continue
            if isinstance(obj, dict) and (obj.get("role") or obj.get("error") or obj.get("tool_calls") is not None or "content" in obj):
                try:
                    path.unlink()
                except OSError:
                    pass
                wait = INBOX / "WAIT"
                if wait.exists():
                    wait.unlink()
                return obj
        await asyncio.sleep(0.2)
    return {"error": "kernel reply timeout"}


async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    global _n
    peer = writer.get_extra_info("peername")
    try:
        raw = await reader.readuntil(FRAME_NEWLINE)
        text = raw[:-1].decode("utf-8")
        req = json.loads(text)
        async with _GATE:
            _n += 1
            print(f"\n===== frame {_n} bytes={len(raw)} {peer} =====")
            _write_inbox(req)
            reply = await _wait_reply()
            print("===== reply =====")
            print(json.dumps(reply, ensure_ascii=False)[:1500])
            writer.write(encode_frame(reply))
            await writer.drain()
    except asyncio.IncompleteReadError:
        print(f"[!] {peer} incomplete")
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
    INBOX.mkdir(parents=True, exist_ok=True)
    host, port = "127.0.0.1", 9000
    server = await asyncio.start_server(handle, host, port, limit=MAX_PORT_FRAME)
    print(f"[*] kernel handler {host}:{port} inbox={INBOX}")
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\n[*] stopped")
