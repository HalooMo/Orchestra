"""media_tool put_path / url via QueueTransport."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

OPENMANUS_ROOT = Path(__file__).resolve().parents[2]
ORCHESTRA_ROOT = OPENMANUS_ROOT.parent
for _root in (ORCHESTRA_ROOT, OPENMANUS_ROOT):
    if str(_root) not in sys.path:
        sys.path.insert(0, str(_root))

from app.tool.main_transport import QueueTransport  # noqa: E402
from app.tool.media_tool import MediaTool  # noqa: E402


class _EchoQueues:
    """put stores message; get returns success with matching request_id."""

    def __init__(self, payload: dict) -> None:
        self._payload = payload
        self.messages = []
        self._pending = None

    def put(self, msg, block=True, timeout=None):  # noqa: ANN001
        self.messages.append(msg)
        self._pending = {**self._payload, "request_id": msg.get("request_id")}

    def get(self, block=True, timeout=None):  # noqa: ANN001
        if self._pending is None:
            raise Exception("empty")
        out = self._pending
        self._pending = None
        return out


@pytest.mark.asyncio
async def test_put_path_via_queue(tmp_path: Path):
    src = tmp_path / "shot.png"
    src.write_bytes(b"png-bytes")
    q = _EchoQueues(
        {
            "status": "success",
            "media_id": "abc",
            "filename": "abc.png",
            "url": "https://pub.example/static/abc.png",
            "mime": "image/png",
            "size": 9,
        }
    )
    tool = MediaTool()
    tool.transport = QueueTransport(q, q, timeout=5.0)

    result = await tool.execute(operation="put_path", path=str(src))
    assert not result.error
    assert "https://pub.example/static/abc.png" in str(result)
    assert q.messages[0]["action"] == "media_put_path"


@pytest.mark.asyncio
async def test_url_via_queue():
    q = _EchoQueues(
        {
            "status": "success",
            "media_id": "abc",
            "filename": "abc.png",
            "url": "https://pub.example/static/abc.png",
            "mime": "image/png",
            "size": 1,
        }
    )
    tool = MediaTool()
    tool.transport = QueueTransport(q, q, timeout=5.0)
    result = await tool.execute(operation="url", media_id="abc")
    assert not result.error
    assert q.messages[0]["action"] == "media_url"
