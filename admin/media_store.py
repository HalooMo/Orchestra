"""Local static media store: data/static + public URL builder."""

from __future__ import annotations

import logging
import mimetypes
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATIC_DIR = ORCHESTRA_ROOT / "data" / "static"

MAX_MEDIA_BYTES = 50 * 1024 * 1024  # 50 MB

_SAFE_NAME = re.compile(r"^[a-zA-Z0-9._-]+$")

_ALLOWED_MIME_PREFIXES = (
    "image/",
    "audio/",
    "video/",
    "text/",
    "application/pdf",
    "application/octet-stream",
    "application/msword",
    "application/vnd.",  # Office OpenXML etc.
    "application/zip",
)


@dataclass
class MediaRecord:
    media_id: str
    filename: str
    mime: str
    size: int
    path: Path

    def public_url(self, public_base: str) -> str:
        base = (public_base or "").rstrip("/")
        return f"{base}/static/{self.filename}"

    def to_public_dict(self, public_base: str) -> dict:
        return {
            "media_id": self.media_id,
            "filename": self.filename,
            "mime": self.mime,
            "size": self.size,
            "url": self.public_url(public_base),
        }


def effective_public_base(public_base: str, main_url: str) -> str:
    """Prefer [orchestra].public_base; fall back to main_url with a warning."""
    pb = (public_base or "").strip().rstrip("/")
    if pb:
        return pb
    fallback = (main_url or "http://127.0.0.1:8000").strip().rstrip("/")
    logger.warning(
        "[orchestra].public_base is unset; using main_url=%s for media URLs "
        "(remote MCP may not reach localhost — set public_base to your tunnel "
        "in OpenManus/config/config.toml)",
        fallback,
    )
    return fallback


def filename_from_static_url(url: str) -> Optional[str]:
    """Extract MediaStore filename from …/static/<filename> URL (or bare name)."""
    raw = (url or "").strip()
    if not raw or ".." in raw:
        return None
    # Path may be absolute URL or just the filename.
    name = raw.rstrip("/").rsplit("/", 1)[-1]
    if not name or "/" in name or "\\" in name:
        return None
    if not _SAFE_NAME.match(name):
        return None
    return name


def mime_allowed(mime: str) -> bool:
    m = (mime or "").strip().lower() or "application/octet-stream"
    for p in _ALLOWED_MIME_PREFIXES:
        if p.endswith(".") or p.endswith("/"):
            if m.startswith(p):
                return True
        elif m == p:
            return True
    return False


class MediaStore:
    def __init__(self, root: Optional[Path] = None) -> None:
        self.root = Path(root) if root else DEFAULT_STATIC_DIR
        self.root.mkdir(parents=True, exist_ok=True)

    def put_bytes(
        self,
        data: bytes,
        *,
        mime: str = "application/octet-stream",
        suffix: str = "",
        original_name: str = "",
    ) -> MediaRecord:
        if not isinstance(data, (bytes, bytearray)):
            raise TypeError("data must be bytes")
        raw = bytes(data)
        if len(raw) == 0:
            raise ValueError("empty file")
        if len(raw) > MAX_MEDIA_BYTES:
            raise ValueError(
                f"file too large ({len(raw)} bytes); max is {MAX_MEDIA_BYTES}"
            )
        mime_s = (mime or "application/octet-stream").strip() or "application/octet-stream"
        if not mime_allowed(mime_s):
            raise ValueError(f"mime type not allowed: {mime_s}")

        ext = suffix.strip()
        if ext and not ext.startswith("."):
            ext = f".{ext}"
        if not ext and original_name:
            ext = Path(original_name).suffix
        if not ext:
            guessed = mimetypes.guess_extension(mime_s.split(";")[0].strip()) or ""
            ext = guessed if guessed != ".jpe" else ".jpg"

        mid = uuid.uuid4().hex
        filename = f"{mid}{ext}"
        if not _SAFE_NAME.match(filename):
            raise ValueError(f"unsafe filename: {filename}")
        path = self.root / filename
        path.write_bytes(raw)
        return MediaRecord(
            media_id=mid,
            filename=filename,
            mime=mime_s,
            size=len(raw),
            path=path,
        )

    def put_file(self, src: Path, *, mime: Optional[str] = None) -> MediaRecord:
        src = Path(src)
        if not src.is_file():
            raise FileNotFoundError(f"file not found: {src}")
        data = src.read_bytes()
        guessed, _ = mimetypes.guess_type(str(src))
        return self.put_bytes(
            data,
            mime=mime or guessed or "application/octet-stream",
            suffix=src.suffix,
            original_name=src.name,
        )

    def resolve(self, media_id_or_filename: str) -> Optional[MediaRecord]:
        name = (media_id_or_filename or "").strip()
        if not name or ".." in name or "/" in name or "\\" in name:
            return None
        if not _SAFE_NAME.match(name):
            return None

        direct = self.root / name
        if direct.is_file():
            mime, _ = mimetypes.guess_type(str(direct))
            mid = direct.stem
            return MediaRecord(
                media_id=mid,
                filename=direct.name,
                mime=mime or "application/octet-stream",
                size=direct.stat().st_size,
                path=direct,
            )

        matches = sorted(self.root.glob(f"{name}.*"))
        if len(matches) != 1 or not matches[0].is_file():
            return None
        path = matches[0]
        mime, _ = mimetypes.guess_type(str(path))
        return MediaRecord(
            media_id=name,
            filename=path.name,
            mime=mime or "application/octet-stream",
            size=path.stat().st_size,
            path=path,
        )
