"""Main control-plane settings from OpenManus/config/config.toml [orchestra].

Strict policy (variant A): no ORCHESTRA_* / MAIN_TOKEN env fallback for these knobs.
CLI --main-url / --main-token on workers still win when Main spawns them.
"""

from __future__ import annotations

import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = ORCHESTRA_ROOT / "OpenManus" / "config" / "config.toml"


@dataclass
class MainSettings:
    """Runtime knobs for Orchestra Main."""

    worker_runtime: str = "subprocess"  # subprocess | firecracker
    # If set, POST /v1/command requires Authorization: Bearer <token>.
    # If empty/None — auth disabled (dev).
    main_token: Optional[str] = None
    # URL the orchestrator subprocess uses to call back into Main.
    main_url: str = "http://127.0.0.1:8000"
    # Public base for /static media URLs (tunnel). Empty → fall back to main_url.
    public_base: str = ""
    # Loopback Main for daemon when main_url is a public tunnel.
    main_local_url: str = ""
    # file | credential_manager (default: credential_manager on Windows, else file)
    vault: str = "file"
    # Cap for daemon agent.max_steps (OpenManus --daemon).
    daemon_max_steps: int = 16
    # Orchestrator operating mode: work | train
    mode: str = "work"

    @staticmethod
    def _normalize_vault(raw: str) -> str:
        vault = (raw or "").strip().lower()
        if not vault:
            vault = "credential_manager" if sys.platform == "win32" else "file"
        if vault not in {
            "file",
            "filesystem",
            "credential_manager",
            "cred",
            "windows",
            "dpapi",
        }:
            raise ValueError(
                f"Invalid [orchestra].vault={vault!r}. "
                "Use 'file' or 'credential_manager' in config.toml."
            )
        if vault == "filesystem":
            return "file"
        if vault in {"cred", "windows", "dpapi"}:
            return "credential_manager"
        return vault

    @staticmethod
    def _normalize_runtime(raw: str) -> str:
        runtime = (raw or "subprocess").strip().lower() or "subprocess"
        if runtime == "firecracker":
            raise ValueError(
                "worker_runtime 'firecracker' is not implemented yet. "
                "Set [orchestra].worker_runtime = \"subprocess\" in config.toml."
            )
        if runtime != "subprocess":
            raise ValueError(
                f"Invalid [orchestra].worker_runtime '{runtime}'. "
                "Use 'subprocess' in config.toml."
            )
        return runtime

    @classmethod
    def from_mapping(cls, data: Optional[Dict[str, Any]] = None) -> "MainSettings":
        raw = dict(data or {})
        runtime = cls._normalize_runtime(str(raw.get("worker_runtime") or "subprocess"))
        token = str(raw.get("main_token") or "").strip() or None
        main_url = (
            str(raw.get("main_url") or "http://127.0.0.1:8000").strip().rstrip("/")
            or "http://127.0.0.1:8000"
        )
        public_base = str(raw.get("public_base") or "").strip().rstrip("/")
        main_local_url = str(raw.get("main_local_url") or "").strip().rstrip("/")
        vault = cls._normalize_vault(str(raw.get("vault") or ""))
        try:
            daemon_max_steps = int(raw.get("daemon_max_steps") or 16)
        except (TypeError, ValueError):
            daemon_max_steps = 16
        daemon_max_steps = max(4, min(daemon_max_steps, 25))
        mode = str(raw.get("mode") or "work").strip().lower()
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
        return cls(
            worker_runtime=runtime,
            main_token=token,
            main_url=main_url,
            public_base=public_base,
            main_local_url=main_local_url,
            vault=vault,
            daemon_max_steps=daemon_max_steps,
            mode=mode,
        )

    @classmethod
    def from_toml(cls, path: Optional[Path] = None) -> "MainSettings":
        cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
        if not cfg_path.is_file():
            return cls.from_mapping({})
        with cfg_path.open("rb") as fh:
            doc = tomllib.load(fh)
        section = doc.get("orchestra")
        if section is None:
            return cls.from_mapping({})
        if not isinstance(section, dict):
            raise ValueError(
                f"[orchestra] in {cfg_path} must be a table, got {type(section).__name__}"
            )
        return cls.from_mapping(section)


def load_orchestra_toml(path: Optional[Path] = None) -> Dict[str, Any]:
    """Return raw [orchestra] table (empty dict if missing)."""
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not cfg_path.is_file():
        return {}
    with cfg_path.open("rb") as fh:
        doc = tomllib.load(fh)
    section = doc.get("orchestra")
    return dict(section) if isinstance(section, dict) else {}


def load_main_settings(path: Optional[Path] = None) -> MainSettings:
    return MainSettings.from_toml(path)
