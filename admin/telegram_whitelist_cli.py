"""CLI: add Telegram file-send actions to a connector whitelist.

Usage:
  python -m admin.telegram_whitelist_cli
  python -m admin.telegram_whitelist_cli --connector-id tg_main

Adds: send_document, send_photo, send_audio, send_video (keeps existing).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.connector_runtime import TELEGRAM_FILE_ACTIONS  # noqa: E402
from admin.settings import load_main_settings  # noqa: E402
from admin.vault import build_vault  # noqa: E402

DEFAULT_CONNECTOR_ID = "tg_main"


def cmd_ensure(connector_id: str) -> None:
    settings = load_main_settings()
    vault = build_vault(kind=settings.vault)
    regs = ConnectorRegistry(vault)
    cid = (connector_id or DEFAULT_CONNECTOR_ID).strip()
    rec = regs.get(cid)
    if rec is None:
        raise SystemExit(
            f"Unknown connector_id={cid!r}. Create the Telegram connector first."
        )
    ctype = (rec.type or "").strip().lower()
    if ctype not in {"telegram", "telegram_bot"}:
        raise SystemExit(f"Connector {cid!r} type={rec.type!r} is not telegram")

    current = list(rec.action_whitelist)
    merged = list(current)
    added: list[str] = []
    for act in TELEGRAM_FILE_ACTIONS:
        if act not in merged:
            merged.append(act)
            added.append(act)

    if not added:
        print(f"{cid}: whitelist already has file actions: {list(TELEGRAM_FILE_ACTIONS)}")
        print(f"  current={current}")
        return

    regs.update(cid, action_whitelist=merged)
    print(f"{cid}: added {added}")
    print(f"  whitelist={merged}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Ensure Telegram connector whitelist includes file send actions"
    )
    parser.add_argument(
        "--connector-id",
        default=DEFAULT_CONNECTOR_ID,
        help=f"default: {DEFAULT_CONNECTOR_ID}",
    )
    args = parser.parse_args(argv)
    cmd_ensure(args.connector_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
