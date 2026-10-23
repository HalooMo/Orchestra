"""CLI: ensure higgsfield_main connector + start OAuth (browser).

Usage (Main must be running for callback):
  python -m admin.mcp_oauth_cli ensure
  python -m admin.mcp_oauth_cli oauth-start
  python -m admin.mcp_oauth_cli register-client   # dynamic client registration

Reads [orchestra] from OpenManus/config/config.toml (main_url, main_token).
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.main_service import (  # noqa: E402
    HIGGSFIELD_CONNECTOR_ID,
    HIGGSFIELD_MCP_URL,
)
from admin.settings import load_main_settings  # noqa: E402
from admin.vault import build_vault  # noqa: E402
from admin.connector_registry import ConnectorRegistry  # noqa: E402

HIGGSFIELD_AUTHORIZE = "https://mcp.higgsfield.ai/oauth2/authorize"
HIGGSFIELD_TOKEN = "https://mcp.higgsfield.ai/oauth2/token"
HIGGSFIELD_REGISTER = "https://mcp.higgsfield.ai/oauth2/register"
HIGGSFIELD_SCOPES = ["openid", "email", "offline_access"]


def _main_base() -> str:
    return load_main_settings().main_url.rstrip("/")


def _main_token() -> str:
    return (load_main_settings().main_token or "").strip()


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
    if not raw.strip():
        return {}
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise SystemExit(f"Expected JSON object from {url}")
    return parsed


def cmd_register_client(redirect_uri: str) -> Dict[str, str]:
    """RFC 7591-style dynamic registration against Higgsfield."""
    payload = {
        "client_name": "Orchestra Main",
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "client_secret_post",
    }
    print(f"Registering OAuth client at {HIGGSFIELD_REGISTER} ...")
    out = _http_json("POST", HIGGSFIELD_REGISTER, body=payload)
    client_id = str(out.get("client_id") or "").strip()
    client_secret = str(out.get("client_secret") or "").strip()
    if not client_id or not client_secret:
        raise SystemExit(f"Registration missing client_id/secret: {out}")
    print(f"client_id={client_id}")
    return {"client_id": client_id, "client_secret": client_secret}


def cmd_ensure(
    *,
    client_id: Optional[str],
    client_secret: Optional[str],
    register: bool,
) -> None:
    settings = load_main_settings()
    vault = build_vault(kind=settings.vault)
    regs = ConnectorRegistry(vault)
    redirect = f"{_main_base()}/v1/oauth/callback"

    existing = regs.get(HIGGSFIELD_CONNECTOR_ID)
    if existing is not None:
        print(f"Connector {HIGGSFIELD_CONNECTOR_ID} already exists (status={existing.status})")
        oauth = existing.oauth or {}
        print(f"  client_id={oauth.get('client_id')}")
        print(f"  mcp_url={oauth.get('mcp_url')}")
        print("  Use: python -m admin.mcp_oauth_cli oauth-start")
        return

    if register or not client_id or not client_secret:
        registered = cmd_register_client(redirect)
        client_id = registered["client_id"]
        client_secret = registered["client_secret"]
    assert client_id and client_secret

    rec = regs.create(
        connector_id=HIGGSFIELD_CONNECTOR_ID,
        type="mcp_remote",
        auth_kind="oauth",
        action_whitelist=["mcp_list", "mcp_call"],
        secret=client_secret,
        display_name="Higgsfield MCP",
        oauth={
            "authorize_url": HIGGSFIELD_AUTHORIZE,
            "token_url": HIGGSFIELD_TOKEN,
            "client_id": client_id,
            "scopes": HIGGSFIELD_SCOPES,
            "redirect_uri": redirect,
            "mcp_url": HIGGSFIELD_MCP_URL,
        },
    )
    print(f"Created connector {rec.connector_id}")
    print(f"  redirect_uri={redirect}")
    print("Next: start Main, then python -m admin.mcp_oauth_cli oauth-start")


def cmd_oauth_start(*, open_browser: bool) -> None:
    token = _main_token()
    if not token:
        raise SystemExit(
            "Set [orchestra].main_token in OpenManus/config/config.toml"
        )
    base = _main_base()
    url = f"{base}/v1/connectors/{HIGGSFIELD_CONNECTOR_ID}/oauth/start"
    out = _http_json("GET", url, token=token)
    authorize = out.get("authorize_url")
    if not authorize:
        raise SystemExit(f"No authorize_url in response: {out}")
    print(authorize)
    if open_browser:
        webbrowser.open(str(authorize))
        print("Browser opened. After login, Main callback stores tokens in vault.")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Higgsfield MCP OAuth CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_ensure = sub.add_parser("ensure", help="Create higgsfield_main connector")
    p_ensure.add_argument("--client-id", default="")
    p_ensure.add_argument("--client-secret", default="")
    p_ensure.add_argument(
        "--register",
        action="store_true",
        help="Dynamic client registration at Higgsfield (default if no client flags)",
    )
    p_ensure.add_argument(
        "--no-register",
        action="store_true",
        help="Require --client-id and --client-secret",
    )

    sub.add_parser("register-client", help="Only register OAuth client; print ids")

    p_start = sub.add_parser("oauth-start", help="Start OAuth via Main API")
    p_start.add_argument("--no-browser", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "ensure":
        register = not args.no_register
        if args.no_register and (not args.client_id or not args.client_secret):
            raise SystemExit("--no-register requires --client-id and --client-secret")
        cmd_ensure(
            client_id=args.client_id or None,
            client_secret=args.client_secret or None,
            register=register,
        )
    elif args.cmd == "register-client":
        redirect = f"{_main_base()}/v1/oauth/callback"
        out = cmd_register_client(redirect)
        print(json.dumps(out, indent=2))
    elif args.cmd == "oauth-start":
        cmd_oauth_start(open_browser=not args.no_browser)
    else:
        parser.error(f"unknown cmd {args.cmd}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
