"""In-memory dialogue history for inbound messengers (Telegram etc.)."""

from __future__ import annotations

import threading
from typing import Dict, List, Optional

from admin.notes_io import utc_now_iso


def dialogue_key(connector_id: str, chat_id: str) -> str:
    """Stable key: connector_id:chat_id."""
    cid = (connector_id or "").strip()
    chat = str(chat_id or "").strip()
    return f"{cid}:{chat}"


class InboundDialogueRegistry:
    """Prior turns for inbound claims (role/content/created_at), oldest→newest."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._turns: Dict[str, List[Dict[str, str]]] = {}

    def append(
        self,
        connector_id: str,
        chat_id: str,
        *,
        role: str,
        content: str,
    ) -> None:
        body = (content or "").strip()
        if not body:
            return
        cid = (connector_id or "").strip()
        chat = str(chat_id or "").strip()
        if not cid or not chat:
            return
        key = dialogue_key(cid, chat)
        role_s = str(role or "user").strip().lower() or "user"
        if role_s not in {"user", "assistant", "system", "error"}:
            role_s = "user"
        with self._lock:
            bucket = self._turns.setdefault(key, [])
            bucket.append(
                {
                    "role": role_s,
                    "content": body,
                    "created_at": utc_now_iso(),
                }
            )
            # Cap stored turns to avoid unbounded RAM growth.
            if len(bucket) > 100:
                del bucket[:-100]

    def prior_for_prompt(
        self, connector_id: str, chat_id: str, *, limit: int = 20
    ) -> List[Dict[str, str]]:
        lim = max(1, min(int(limit), 50))
        cid = (connector_id or "").strip()
        chat = str(chat_id or "").strip()
        if not cid or not chat:
            return []
        key = dialogue_key(cid, chat)
        with self._lock:
            turns = self._turns.get(key) or []
            return [dict(t) for t in turns[-lim:]]
