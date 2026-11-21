"""Load [orchestra] from config/config.toml (strict: no ORCHESTRA_* env)."""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

_OPENMANUS_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = _OPENMANUS_ROOT / "config" / "config.toml"


@dataclass(frozen=True)
class OrchestraSettings:
    main_url: str = "http://127.0.0.1:8000"
    main_token: Optional[str] = None
    public_base: str = ""
    main_local_url: str = ""
    worker_runtime: str = "subprocess"
    vault: str = "file"
    daemon_max_steps: int = 16
    mode: str = "work"


def _from_mapping(raw: Optional[Dict[str, Any]]) -> OrchestraSettings:
    data = dict(raw or {})
    token = str(data.get("main_token") or "").strip() or None
    main_url = (
        str(data.get("main_url") or "http://127.0.0.1:8000").strip().rstrip("/")
        or "http://127.0.0.1:8000"
    )
    try:
        steps = int(data.get("daemon_max_steps") or 16)
    except (TypeError, ValueError):
        steps = 16
    steps = max(4, min(steps, 25))
    vault = str(data.get("vault") or "").strip().lower()
    if not vault:
        vault = "credential_manager" if sys.platform == "win32" else "file"
    mode = str(data.get("mode") or "work").strip().lower()
    aliases = {
        "работа": "work",
        "working": "work",
        "обучение": "train",
        "training": "train",
        "learn": "train",
    }
    mode = aliases.get(mode, mode)
    if mode not in {"work", "train"}:
        mode = "work"
    return OrchestraSettings(
        main_url=main_url,
        main_token=token,
        public_base=str(data.get("public_base") or "").strip().rstrip("/"),
        main_local_url=str(data.get("main_local_url") or "").strip().rstrip("/"),
        worker_runtime=str(data.get("worker_runtime") or "subprocess").strip().lower()
        or "subprocess",
        vault=vault,
        daemon_max_steps=steps,
        mode=mode,
    )


def load_orchestra_settings(path: Optional[Path] = None) -> OrchestraSettings:
    """Prefer admin.settings when Orchestra root is on sys.path; else local toml."""
    try:
        from admin.settings import load_main_settings  # type: ignore

        s = load_main_settings(path)
        return OrchestraSettings(
            main_url=s.main_url,
            main_token=s.main_token,
            public_base=s.public_base,
            main_local_url=s.main_local_url,
            worker_runtime=s.worker_runtime,
            vault=s.vault,
            daemon_max_steps=s.daemon_max_steps,
            mode=getattr(s, "mode", "work") or "work",
        )
    except ImportError:
        pass

    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.is_file():
        return _from_mapping({})
    with cfg_path.open("rb") as fh:
        doc = tomllib.load(fh)
    section = doc.get("orchestra")
    if not isinstance(section, dict):
        return _from_mapping({})
    return _from_mapping(section)
