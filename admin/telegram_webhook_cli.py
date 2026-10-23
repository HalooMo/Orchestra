"""CLI: register Telegram webhook for a connector (default tg_main).

Requires Main running and [orchestra].main_token in config.toml.

Webhook URL (Telegram must reach it — usually ngrok/tunnel):
  1) --url full webhook URL, or
  2) --base https://xxx.ngrok-free.dev  → {base}/v1/connectors/{id}/telegram/webhook, or
  3) [orchestra].public_base from config.toml (same), or
  4) env TELEGRAM_WEBHOOK_BASE / TELEGRAM_WEBHOOK_URL

Examples:
  python -m admin.telegram_webhook_cli
  python -m admin.telegram_webhook_cli --connector-id tg_main
  python -m admin.telegram_webhook_cli --base https://abc.ngrok-free.dev
  python -m admin.telegram_webhook_cli --url https://abc.ngrok-free.dev/v1/connectors/tg_main/telegram/webhook
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.settings import load_main_settings  # noqa: E402

DEFAULT_CONNECTOR_ID = "tg_main"


def _http_json(
    method: str,
    url: str,
    *,
    body: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
) -> Dict[str, Any]:
    data = None
    headers = {"Accept": "application/json"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"HTTP {exc.code} {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise SystemExit(
            f"Cannot reach Main at {url}: {exc}\n"
            "Start Main first: scripts\\main.bat"
        ) from exc
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise SystemExit(f"Expected JSON object from {url}")
    return parsed


def _resolve_hook_url(
    *,
    connector_id: str,
    url: Optional[str],
    base: Optional[str],
    public_base: str,
) -> str:
    explicit = (url or os.getenv("TELEGRAM_WEBHOOK_URL") or "").strip()
    if explicit:
        return explicit.rstrip("/")

    base_s = (
        (base or "").strip()
        or (os.getenv("TELEGRAM_WEBHOOK_BASE") or "").strip()
        or (public_base or "").strip()
    ).rstrip("/")
    if base_s:
        return f"{base_s}/v1/connectors/{connector_id}/telegram/webhook"

    raise SystemExit(
        "No public webhook URL.\n"
        "Telegram cannot call http://127.0.0.1 — use a tunnel.\n"
        "  1) scripts\\tunnel.bat  (ngrok http 8000)\n"
        "  2) set [orchestra].public_base = \"https://YOUR.ngrok-free.dev\" in config.toml\n"
        "     (restart Main), then: scripts\\telegram-webhook.bat\n"
        "  or: scripts\\telegram-webhook.bat --base https://YOUR.ngrok-free.dev\n"
        "  or: scripts\\telegram-webhook.bat --url https://YOUR…/v1/connectors/"
        f"{connector_id}/telegram/webhook"
    )


def cmd_set(
    *,
    connector_id: str,
    url: Optional[str],
    base: Optional[str],
) -> None:
    settings = load_main_settings()
    token = (settings.main_token or "").strip()
    if not token:
        raise SystemExit(
            "Set [orchestra].main_token in OpenManus/config/config.toml "
            "(and restart Main)."
        )
    main = settings.main_url.rstrip("/")
    hook = _resolve_hook_url(
        connector_id=connector_id,
        url=url,
        base=base,
        public_base=settings.public_base,
    )
    if "127.0.0.1" in hook or "localhost" in hook:
        print(
            "WARNING: webhook URL looks local — Telegram Bot API cannot reach it. "
            "Prefer public_base / --base with ngrok.",
            file=sys.stderr,
        )

    api = f"{main}/v1/connectors/{connector_id}/telegram/set_webhook"
    print(f"POST {api}")
    print(f"  webhook url → {hook}")
    out = _http_json("POST", api, body={"url": hook}, token=token)
    print(json.dumps(out, indent=2, ensure_ascii=False))
    if out.get("status") == "success":
        print("OK — Telegram webhook registered. Send a message to the bot to test.")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Register Telegram webhook via Main set_webhook API"
    )
    parser.add_argument(
        "--connector-id",
        default=DEFAULT_CONNECTOR_ID,
        help=f"Telegram connector id (default: {DEFAULT_CONNECTOR_ID})",
    )
    parser.add_argument(
        "--url",
        default="",
        help="Full webhook URL (overrides --base / public_base)",
    )
    parser.add_argument(
        "--base",
        default="",
        help="Public base (ngrok HTTPS origin), appends /v1/connectors/…/webhook",
    )
    args = parser.parse_args(argv)
    cmd_set(
        connector_id=(args.connector_id or DEFAULT_CONNECTOR_ID).strip(),
        url=args.url or None,
        base=args.base or None,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
