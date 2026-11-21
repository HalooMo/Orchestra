"""In-memory chat sessions for the agent UI (step 5)."""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from admin.notes_io import utc_now_iso

UI_SOURCE_PREFIX = "ui:"


def parse_ui_session_id(source: Optional[str]) -> Optional[str]:
    """Extract session_id from source like 'ui:{session_id}'."""
    if not source or not isinstance(source, str):
        return None
    if not source.startswith(UI_SOURCE_PREFIX):
        return None
    sid = source[len(UI_SOURCE_PREFIX) :].strip()
    return sid or None


@dataclass
class ChatMessage:
    message_id: str
    role: str  # user | assistant | system | error
    content: str
    created_at: str = field(default_factory=utc_now_iso)
    task_id: Optional[str] = None
    media_urls: List[str] = field(default_factory=list)

    def to_public_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "message_id": self.message_id,
            "role": self.role,
            "content": self.content,
            "created_at": self.created_at,
            "task_id": self.task_id,
        }
        if self.media_urls:
            out["media_urls"] = list(self.media_urls)
        return out


@dataclass
class ChatSession:
    session_id: str
    status: str = "idle"  # idle | thinking | error
    messages: List[ChatMessage] = field(default_factory=list)
    active_task_id: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)
    updated_at: str = field(default_factory=utc_now_iso)

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "status": self.status,
            "active_task_id": self.active_task_id,
            "messages": [m.to_public_dict() for m in self.messages],
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class ChatSessionRegistry:
    """Singleton-friendly in-memory chat store (one session for MVP UI)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: Dict[str, ChatSession] = {}
        self._default_id: Optional[str] = None
        # Last session that received a user turn (for Model B workers that
        # reply after the orchestrator already cleared status=thinking).
        self._last_user_session_id: Optional[str] = None

    def create(self, *, session_id: Optional[str] = None) -> ChatSession:
        sid = (session_id or "").strip() or str(uuid.uuid4())
        with self._lock:
            if sid in self._sessions:
                raise ValueError(f"session_id already exists: {sid}")
            session = ChatSession(session_id=sid)
            self._sessions[sid] = session
            if self._default_id is None:
                self._default_id = sid
            return session

    def get_or_create_default(self) -> ChatSession:
        with self._lock:
            if self._default_id and self._default_id in self._sessions:
                return self._sessions[self._default_id]
            sid = str(uuid.uuid4())
            session = ChatSession(session_id=sid)
            self._sessions[sid] = session
            self._default_id = sid
            return session

    def get(self, session_id: str) -> Optional[ChatSession]:
        with self._lock:
            return self._sessions.get(session_id)

    def dialogue_for_prompt(
        self, session_id: str, *, limit: int = 20
    ) -> List[Dict[str, str]]:
        """Prior turns for daemon claim (role/content/created_at), oldest→newest."""
        lim = max(1, min(int(limit), 50))
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return []
            msgs = session.messages[-lim:]
            out: List[Dict[str, str]] = []
            for m in msgs:
                content = (m.content or "").strip()
                if not content and not (m.media_urls or []):
                    continue
                out.append(
                    {
                        "role": str(m.role or "user"),
                        "content": content,
                        "created_at": str(m.created_at or ""),
                    }
                )
            return out

    def add_user_message(
        self,
        session_id: str,
        text: str,
        *,
        task_id: Optional[str] = None,
        media_urls: Optional[List[str]] = None,
    ) -> ChatSession:
        body = (text or "").strip()
        urls = [
            u.strip()
            for u in (media_urls or [])
            if isinstance(u, str) and u.strip()
        ]
        if not body and not urls:
            raise ValueError("message text or media_urls is required")
        if not body:
            body = "[File]" if len(urls) == 1 else f"[{len(urls)} files]"
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"Unknown session_id: {session_id}")
            msg = ChatMessage(
                message_id=str(uuid.uuid4()),
                role="user",
                content=body,
                task_id=task_id,
                media_urls=urls,
            )
            session.messages.append(msg)
            session.status = "thinking"
            session.active_task_id = task_id
            session.updated_at = utc_now_iso()
            self._last_user_session_id = session_id
            return session

    def append_assistant(
        self,
        text: str,
        *,
        session_id: Optional[str] = None,
        task_id: Optional[str] = None,
        media_urls: Optional[List[str]] = None,
    ) -> ChatSession:
        """Push an assistant message into a session (default if omitted).

        Used by the desktop_ui connector so Telegram (or other) tasks can
        write into the Electron chat without going through task complete.
        Creates the default session if none exists yet.
        """
        body = (text or "").strip()
        urls = [
            u.strip()
            for u in (media_urls or [])
            if isinstance(u, str) and u.strip()
        ]
        if not body and not urls:
            raise ValueError("message text or media_urls is required")
        if not body:
            body = "[File]" if len(urls) == 1 else f"[{len(urls)} files]"
        with self._lock:
            sid = (session_id or "").strip()
            if sid:
                session = self._sessions.get(sid)
                if session is None:
                    raise KeyError(f"Unknown session_id: {sid}")
            else:
                # Prefer the single active UI turn so agents that omit
                # params.session_id still reply into the waiting chat.
                thinking = [
                    s for s in self._sessions.values() if s.status == "thinking"
                ]
                if len(thinking) == 1:
                    session = thinking[0]
                elif (
                    self._last_user_session_id
                    and self._last_user_session_id in self._sessions
                ):
                    session = self._sessions[self._last_user_session_id]
                elif self._default_id and self._default_id in self._sessions:
                    session = self._sessions[self._default_id]
                else:
                    new_id = str(uuid.uuid4())
                    session = ChatSession(session_id=new_id)
                    self._sessions[new_id] = session
                    self._default_id = new_id
            msg = ChatMessage(
                message_id=str(uuid.uuid4()),
                role="assistant",
                content=body,
                task_id=task_id,
                media_urls=urls,
            )
            session.messages.append(msg)
            # Worker/orchestrator ui_desktop reply unblocks the UI.
            session.status = "idle"
            session.active_task_id = None
            session.updated_at = utc_now_iso()
            return session

    def release_after_task(
        self,
        session_id: str,
        *,
        task_id: str,
        status: str,
    ) -> Optional[ChatSession]:
        """Orchestrator complete does not append chat text.

        Fail → error. Success with an assistant message after the last user
        turn → idle. Success with no such reply → stay thinking (Model B
        worker still delivering via ui_desktop).
        """
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if status != "success":
                session.status = "error"
                if session.active_task_id == task_id:
                    session.active_task_id = None
            else:
                last_user = last_asst = -1
                for i, m in enumerate(session.messages):
                    role = (m.role or "").lower()
                    if role == "user":
                        last_user = i
                    elif role in ("assistant", "agent", "bot"):
                        last_asst = i
                if last_asst > last_user:
                    session.status = "idle"
                    if session.active_task_id == task_id:
                        session.active_task_id = None
                # else: keep thinking + active_task_id until append_assistant
            session.updated_at = utc_now_iso()
            return session

    def apply_task_result(
        self,
        session_id: str,
        *,
        task_id: str,
        status: str,
        result: Optional[str] = None,
        error: Optional[str] = None,
    ) -> Optional[ChatSession]:
        """Deprecated path: append result text. Prefer release_after_task + connector."""
        with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                return None
            if status == "success":
                content = (result or "").strip() or "(empty reply)"
                role = "assistant"
                session.status = "idle"
            else:
                content = (error or result or "task failed").strip()
                role = "error"
                session.status = "error"
            session.messages.append(
                ChatMessage(
                    message_id=str(uuid.uuid4()),
                    role=role,
                    content=content,
                    task_id=task_id,
                )
            )
            if session.active_task_id == task_id:
                session.active_task_id = None
            session.updated_at = utc_now_iso()
            return session
