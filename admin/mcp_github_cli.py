"""CLI: ensure github_main connector + start OAuth (browser).

GitHub OAuth App is created manually (no dynamic registration).

Create the App: https://github.com/settings/developers → OAuth Apps → New
  Application name: Orchestra Main
  Homepage URL: http://127.0.0.1:8000
  Authorization callback URL: {ORCHESTRA main_url}/v1/oauth/callback
    (same as [orchestra].main_url in config.toml, e.g.
     http://127.0.0.1:8000/v1/oauth/callback)

Then:
  set GITHUB_OAUTH_CLIENT_ID=...
  set GITHUB_OAUTH_CLIENT_SECRET=...
  python -m admin.mcp_github_cli ensure
  (start Main)
  python -m admin.mcp_github_cli oauth-start

Reads [orchestra] from OpenManus/config/config.toml (main_url, main_token).
Secrets via CLI flags or env — never stored in config.toml / catalog.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional

ORCHESTRA_ROOT = Path(__file__).resolve().parent.parent
if str(ORCHESTRA_ROOT) not in sys.path:
    sys.path.insert(0, str(ORCHESTRA_ROOT))

from admin.connector_registry import ConnectorRegistry  # noqa: E402
from admin.settings import load_main_settings  # noqa: E402
from admin.vault import build_vault  # noqa: E402

GITHUB_CONNECTOR_ID = "github_main"
GITHUB_MCP_URL = "https://api.githubcopilot.com/mcp/"
GITHUB_AUTHORIZE = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN = "https://github.com/login/oauth/access_token"
# Baseline scopes for issues/PRs/repos; tighten in the GitHub App if needed.
GITHUB_SCOPES = ["repo", "read:org", "read:user", "workflow"]

_APP_HELP = """
Create a GitHub OAuth App first (you said you do not have one yet):
  1) https://github.com/settings/developers → OAuth Apps → New OAuth App
  2) Callback URL MUST be:
       {redirect}
  3) Copy Client ID + generate Client Secret
  4) Run ensure with:
       --client-id ID --client-secret SECRET
     or env GITHUB_OAUTH_CLIENT_ID / GITHUB_OAUTH_CLIENT_SECRET
"""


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


def _client_credentials(
    client_id: Optional[str], client_secret: Optional[str]
) -> tuple[str, str]:
    cid = (client_id or os.getenv("GITHUB_OAUTH_CLIENT_ID") or "").strip()
    secret = (client_secret or os.getenv("GITHUB_OAUTH_CLIENT_SECRET") or "").strip()
    return cid, secret


def cmd_print_app_help() -> None:
    redirect = f"{_main_base()}/v1/oauth/callback"
    print(_APP_HELP.format(redirect=redirect).strip())


def cmd_ensure(
    *,
    client_id: Optional[str],
    client_secret: Optional[str],
) -> None:
    settings = load_main_settings()
    vault = build_vault(kind=settings.vault)
    regs = ConnectorRegistry(vault)
    redirect = f"{_main_base()}/v1/oauth/callback"

    existing = regs.get(GITHUB_CONNECTOR_ID)
    if existing is not None:
        print(f"Connector {GITHUB_CONNECTOR_ID} already exists (status={existing.status})")
        oauth = existing.oauth or {}
        print(f"  client_id={oauth.get('client_id')}")
        print(f"  mcp_url={oauth.get('mcp_url')}")
        print("  Next: start Main, then python -m admin.mcp_github_cli oauth-start")
        return

    cid, secret = _client_credentials(client_id, client_secret)
    if not cid or not secret:
        cmd_print_app_help()
        raise SystemExit(
            "Missing client_id/client_secret. "
            "Pass --client-id/--client-secret or set "
            "GITHUB_OAUTH_CLIENT_ID / GITHUB_OAUTH_CLIENT_SECRET."
        )

    rec = regs.create(
        connector_id=GITHUB_CONNECTOR_ID,
        type="mcp_remote",
        auth_kind="oauth",
        action_whitelist=["mcp_list", "mcp_call"],
        secret=secret,
        display_name="GitHub MCP",
        oauth={
            "authorize_url": GITHUB_AUTHORIZE,
            "token_url": GITHUB_TOKEN,
            "client_id": cid,
            "scopes": GITHUB_SCOPES,
            "redirect_uri": redirect,
            "mcp_url": GITHUB_MCP_URL,
        },
    )
    print(f"Created connector {rec.connector_id}")
    print(f"  redirect_uri={redirect}")
    print(f"  mcp_url={GITHUB_MCP_URL}")
    print("Next: start Main, then python -m admin.mcp_github_cli oauth-start")
    print(
        "Note: GitHub Copilot remote MCP may require host allowlisting; "
        "if oauth-start succeeds but mcp_list fails, check GitHub org MCP policy "
        "or open an issue to add PKCE support."
    )


def cmd_oauth_start(*, open_browser: bool) -> None:
    token = _main_token()
    if not token:
        raise SystemExit(
            "Set [orchestra].main_token in OpenManus/config/config.toml"
        )
    base = _main_base()
    url = f"{base}/v1/connectors/{GITHUB_CONNECTOR_ID}/oauth/start"
    out = _http_json("GET", url, token=token)
    authorize = out.get("authorize_url")
    if not authorize:
        raise SystemExit(f"No authorize_url in response: {out}")
    print(authorize)
    if open_browser:
        webbrowser.open(str(authorize))
        print("Browser opened. After login, Main callback stores tokens in vault.")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="GitHub remote MCP OAuth CLI (manual OAuth App)"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("app-help", help="Print GitHub OAuth App creation steps")

    p_ensure = sub.add_parser("ensure", help="Create github_main connector")
    p_ensure.add_argument("--client-id", default="")
    p_ensure.add_argument("--client-secret", default="")

    p_start = sub.add_parser("oauth-start", help="Start OAuth via Main API")
    p_start.add_argument("--no-browser", action="store_true")

    args = parser.parse_args(argv)
    if args.cmd == "app-help":
        cmd_print_app_help()
    elif args.cmd == "ensure":
        cmd_ensure(
            client_id=args.client_id or None,
            client_secret=args.client_secret or None,
        )
    elif args.cmd == "oauth-start":
        cmd_oauth_start(open_browser=not args.no_browser)
    else:
        parser.error(f"unknown cmd {args.cmd}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
