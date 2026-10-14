"""Main control-plane settings (env + defaults)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


@dataclass
class MainSettings:
    """Runtime knobs for Orchestra Main."""

    worker_runtime: str = "subprocess"  # subprocess | firecracker
    # If set, POST /v1/command requires Authorization: Bearer <token>.
    # If empty/None — auth disabled (dev).
    main_token: Optional[str] = None

    @classmethod
    def from_env(cls) -> "MainSettings":
        runtime = (
            os.getenv("ORCHESTRA_WORKER_RUNTIME")
            or os.getenv("WORKER_RUNTIME")
            or "subprocess"
        ).strip().lower()
        if runtime not in {"subprocess", "firecracker"}:
            raise ValueError(
                f"Invalid worker_runtime '{runtime}'. "
                "Use 'subprocess' or 'firecracker'."
            )
        token = os.getenv("ORCHESTRA_MAIN_TOKEN") or os.getenv("MAIN_TOKEN") or ""
        token = token.strip() or None
        return cls(worker_runtime=runtime, main_token=token)


def load_main_settings() -> MainSettings:
    return MainSettings.from_env()
