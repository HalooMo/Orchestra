"""Read/write [orchestra].mode in config.toml without rewriting the whole file."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from app.orchestra_settings import DEFAULT_CONFIG_PATH

MODES = frozenset({"work", "train"})
_ALIASES = {
    "work": "work",
    "working": "work",
    "работа": "work",
    "train": "train",
    "training": "train",
    "learn": "train",
    "обучение": "train",
}
_MODE_LINE = re.compile(
    r"(?m)^([ \t]*mode[ \t]*=[ \t]*)([\"']?)([^\"'\n#]+)\2[ \t]*(#.*)?$"
)
_ORCHESTRA_HEADER = re.compile(r"(?m)^\[orchestra\][ \t]*$")


def normalize_mode(raw: Optional[str], *, strict: bool = False) -> str:
    key = str(raw or "work").strip().lower()
    mapped = _ALIASES.get(key, key)
    if mapped in MODES:
        return mapped
    if strict:
        raise ValueError(f"mode must be work or train, got {raw!r}")
    return "work"


def read_mode(path: Optional[Path] = None) -> str:
    cfg = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg.is_file():
        return "work"
    text = cfg.read_text(encoding="utf-8")
    m = _MODE_LINE.search(text)
    if not m:
        return "work"
    return normalize_mode(m.group(3).strip())


def write_mode(mode: str, path: Optional[Path] = None) -> str:
    value = normalize_mode(mode, strict=True)
    cfg = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg.is_file():
        raise FileNotFoundError(f"config.toml not found: {cfg}")
    text = cfg.read_text(encoding="utf-8")
    line = f'mode = "{value}"'
    if _MODE_LINE.search(text):
        new = _MODE_LINE.sub(lambda _m: f"{_m.group(1)}\"{value}\"", text, count=1)
    elif _ORCHESTRA_HEADER.search(text):
        new = _ORCHESTRA_HEADER.sub(f"[orchestra]\n{line}", text, count=1)
    else:
        raise ValueError("[orchestra] table missing in config.toml")
    if new != text:
        cfg.write_text(new, encoding="utf-8", newline="\n")
    return value
