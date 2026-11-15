"""whisper_transcribe: local audio/voice file → text via openai-whisper."""

from __future__ import annotations

import asyncio
import json
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from pydantic import Field

from app.config import config
from app.tool.base import BaseTool, ToolResult

_DESCRIPTION = (
    "Transcribe a local audio/voice file to text with OpenAI Whisper "
    "(openai-whisper). Pass absolute path (e.g. media_workspace_path from "
    "Telegram voice/audio in channel context) or a path under Workspace. "
    "Optional language (ISO-639-1, e.g. ru/en); omit to auto-detect. "
    "Requires ffmpeg on PATH and package openai-whisper in the conda env."
)

_DEFAULT_MODEL = "base"
_ALLOWED_MODELS = frozenset(
    {"tiny", "base", "small", "medium", "large", "turbo"}
)

_model_lock = threading.Lock()
_model_cache: Dict[str, Any] = {}


def _resolve_audio_path(path: str) -> Path:
    raw = (path or "").strip()
    if not raw:
        raise ValueError("path is required")
    p = Path(raw)
    if not p.is_absolute():
        p = Path(config.workspace_root) / p
    p = p.resolve()
    if not p.is_file():
        raise FileNotFoundError(f"Audio file not found: {p}")
    return p


def _load_model(model_name: str) -> Any:
    with _model_lock:
        cached = _model_cache.get(model_name)
        if cached is not None:
            return cached
        try:
            import whisper  # type: ignore
        except ImportError as exc:
            raise RuntimeError(
                "openai-whisper is not installed. "
                "In env open_manus: pip install openai-whisper"
            ) from exc
        model = whisper.load_model(model_name)
        _model_cache[model_name] = model
        return model


def _transcribe_sync(
    path: Path,
    *,
    model_name: str,
    language: Optional[str],
) -> Dict[str, Any]:
    model = _load_model(model_name)
    kwargs: Dict[str, Any] = {"fp16": False}
    if language:
        kwargs["language"] = language
    result = model.transcribe(str(path), **kwargs)
    text = (result.get("text") or "").strip() if isinstance(result, dict) else ""
    detected = None
    if isinstance(result, dict):
        detected = result.get("language")
    return {
        "text": text,
        "language": detected or language,
        "path": str(path),
        "model": model_name,
    }


class WhisperTranscribe(BaseTool):
    name: str = "whisper_transcribe"
    description: str = _DESCRIPTION
    parameters: dict = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": (
                    "Local audio file path (absolute or under Workspace). "
                    "For Telegram voice use media_workspace_path from context."
                ),
            },
            "language": {
                "type": "string",
                "description": "Optional ISO-639-1 language code (ru, en, …).",
            },
            "model": {
                "type": "string",
                "description": (
                    "Whisper model size: tiny|base|small|medium|large|turbo "
                    f"(default {_DEFAULT_MODEL})."
                ),
            },
        },
        "required": ["path"],
    }

    default_model: str = Field(default=_DEFAULT_MODEL, exclude=True)

    async def execute(
        self,
        path: Optional[str] = None,
        language: Optional[str] = None,
        model: Optional[str] = None,
        **kwargs: Any,
    ) -> ToolResult:
        try:
            audio = _resolve_audio_path(str(path or ""))
        except (ValueError, FileNotFoundError) as exc:
            return self.fail_response(str(exc))

        model_name = (model or self.default_model or _DEFAULT_MODEL).strip().lower()
        if model_name not in _ALLOWED_MODELS:
            return self.fail_response(
                f"Unknown model '{model_name}'. Use one of: "
                + ", ".join(sorted(_ALLOWED_MODELS))
            )

        lang = (language or "").strip().lower() or None
        if lang and (len(lang) < 2 or len(lang) > 8):
            return self.fail_response("language must be a short ISO code (e.g. ru)")

        try:
            out = await asyncio.to_thread(
                _transcribe_sync,
                audio,
                model_name=model_name,
                language=lang,
            )
        except RuntimeError as exc:
            return self.fail_response(str(exc))
        except FileNotFoundError as exc:
            # ffmpeg missing often surfaces as FileNotFoundError
            msg = str(exc)
            if "ffmpeg" in msg.lower() or "WinError 2" in msg:
                return self.fail_response(
                    "ffmpeg not found on PATH (required by Whisper). "
                    "Install ffmpeg and retry."
                )
            return self.fail_response(msg)
        except Exception as exc:  # noqa: BLE001
            err = str(exc)
            if "ffmpeg" in err.lower():
                return self.fail_response(
                    "ffmpeg error while decoding audio. "
                    "Ensure ffmpeg is installed and on PATH. "
                    f"Detail: {err}"
                )
            return self.fail_response(f"Whisper transcription failed: {err}")

        text = out.get("text") or ""
        if not text:
            out = {
                "text": "",
                "language": out.get("language"),
                "path": out.get("path"),
                "model": out.get("model"),
                "note": "empty transcription",
            }
        # ensure_ascii=False so RU/other scripts stay readable in the agent context
        return self.success_response(
            json.dumps(out, indent=2, ensure_ascii=False)
        )
