import argparse
import asyncio
import os
import sys
from typing import Optional

import httpx

from app.agent.manus import Manus, _bind_main_transport
from app.agent.profile import ProfileError
from app.logger import logger
from app.orchestra_settings import load_orchestra_settings
from app.orchestra_task_context import (
    build_daemon_user_prompt,
    resolve_local_main_url,
)
from app.schema import AgentState
from app.tool.main_transport import HttpTransport


def _auth_headers(token: Optional[str]) -> dict:
    if not token:
        return {}
    return {"Authorization": f"Bearer {token}"}


def _last_assistant_text(agent: Manus) -> Optional[str]:
    """Prefer the longest non-empty assistant text (skip empty terminate-only stubs)."""
    memory = getattr(agent, "memory", None)
    messages = getattr(memory, "messages", None) or []
    best: Optional[str] = None
    for msg in messages:
        role = getattr(msg, "role", None)
        role_val = getattr(role, "value", role)
        if str(role_val).lower() != "assistant":
            continue
        content = getattr(msg, "content", None)
        if not isinstance(content, str):
            continue
        text = content.strip()
        if not text:
            continue
        if best is None or len(text) >= len(best):
            best = text
    return best


async def _daemon_loop(agent: Manus, main_url: str, main_token: Optional[str]) -> None:
    """Claim tasks from Main forever; terminate ends one task, not the process."""
    orch = load_orchestra_settings()
    base, rewrite_reason = resolve_local_main_url(
        main_url, local_override=orch.main_local_url
    )
    if rewrite_reason:
        logger.warning("Daemon Main URL: {}", rewrite_reason)
    local_transport = HttpTransport(base, timeout=30.0, auth_token=main_token)
    _bind_main_transport(agent, local_transport)
    child = agent.available_tools.get_tool("child_manage")
    if child is not None and hasattr(child, "bind_transport"):
        child.bind_transport(local_transport)
    headers = _auth_headers(main_token)
    # Chat/daemon: allow enough steps for ack + list connectors + real work.
    # Cap from [orchestra].daemon_max_steps in config.toml (default 16, hard max 20).
    cap = orch.daemon_max_steps
    agent.max_steps = min(int(getattr(agent, "max_steps", 20) or 20), cap)
    os.environ["ORCHESTRA_DAEMON"] = "1"
    logger.warning(
        "Orchestrator daemon started; polling {} (max_steps={})",
        base,
        agent.max_steps,
    )

    # trust_env=False: do not send localhost Main traffic through HTTP_PROXY
    # (that yields empty/bogus 503 on Windows).
    async with httpx.AsyncClient(
        base_url=base, timeout=60.0, trust_env=False
    ) as client:
        while True:
            try:
                resp = await client.post(
                    "/v1/orchestrator/tasks/claim", headers=headers
                )
            except Exception as exc:  # noqa: BLE001
                logger.error("Claim failed: {}", exc)
                await asyncio.sleep(1.0)
                continue

            if resp.status_code >= 400:
                logger.error(
                    "Claim HTTP {}: {}", resp.status_code, resp.text
                )
                await asyncio.sleep(1.0)
                continue

            data = resp.json()
            if data.get("status") == "empty":
                await asyncio.sleep(0.5)
                continue

            task = data.get("task") or {}
            task_id = task.get("task_id")
            text = (task.get("text") or "").strip()
            if not task_id or not text:
                await asyncio.sleep(0.2)
                continue

            mcp_block = None
            runtime = getattr(agent, "mcp_runtime", None)
            if runtime is not None and hasattr(runtime, "prompt_block"):
                try:
                    mcp_block = runtime.prompt_block()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("mcp_runtime.prompt_block failed: {}", exc)
            prompt = build_daemon_user_prompt(task, mcp_block=mcp_block)
            logger.warning("Daemon task {}: {}", task_id, text[:120])
            # Fresh context per UI/inbox task — avoid growing memory / stuck state.
            if hasattr(agent, "reset_for_task"):
                agent.reset_for_task(clear_memory=False)
            else:
                agent.state = AgentState.IDLE
                agent.current_step = 0
            try:
                run_dump = await agent.run(prompt)
                reply = _last_assistant_text(agent) or run_dump
                status = "success"
                error = None
            except Exception as exc:  # noqa: BLE001
                logger.exception("Daemon task {} failed", task_id)
                reply = None
                status = "failed"
                error = str(exc)

            # Ready for the next task even if terminate left FINISHED mid-run.
            agent.state = AgentState.IDLE
            agent.current_step = 0

            payload = {
                "status": status,
                "result": reply,
                "error": error,
            }
            try:
                done = await client.post(
                    f"/v1/orchestrator/tasks/{task_id}/complete",
                    headers=headers,
                    json=payload,
                )
                if done.status_code >= 400:
                    logger.error(
                        "Complete HTTP {}: {}", done.status_code, done.text
                    )
            except Exception as exc:  # noqa: BLE001
                logger.error("Complete failed: {}", exc)


async def main():
    parser = argparse.ArgumentParser(description="Run Manus agent with a prompt")
    parser.add_argument(
        "--prompt", type=str, required=False, help="Input prompt for the agent"
    )
    parser.add_argument(
        "--agent-id",
        type=str,
        required=False,
        help="Worker profile id under Orchestra/agents/{id}/ (omit for default Manus)",
    )
    parser.add_argument(
        "--main-url",
        type=str,
        required=False,
        help="Main HTTP base URL (overrides [orchestra].main_url in config.toml)",
    )
    parser.add_argument(
        "--main-token",
        type=str,
        required=False,
        help="Bearer token for Main (overrides [orchestra].main_token in config.toml)",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Long-lived orchestrator: poll Main task inbox forever",
    )
    args = parser.parse_args()

    try:
        orch = load_orchestra_settings()
        raw_main_url = (
            (args.main_url or "").strip() or orch.main_url or ""
        ).rstrip("/") or None
        main_token = (args.main_token or "").strip() or orch.main_token
        if args.daemon:
            raw_main_url = raw_main_url or "http://127.0.0.1:8000"
            main_url, rewrite_reason = resolve_local_main_url(
                raw_main_url, local_override=orch.main_local_url
            )
            if rewrite_reason:
                logger.warning("Daemon Main URL: {}", rewrite_reason)
        else:
            main_url = raw_main_url

        create_kwargs = {}
        if main_url:
            create_kwargs["main_url"] = main_url
        if main_token:
            create_kwargs["main_token"] = main_token

        if args.agent_id:
            if args.daemon:
                logger.error("--daemon is only for the orchestrator (no --agent-id)")
                sys.exit(2)
            agent = await Manus.create(agent_id=args.agent_id, **create_kwargs)
        else:
            agent = await Manus.create(**create_kwargs)
    except ProfileError as e:
        logger.error("Profile error: %s", e)
        sys.exit(1)

    try:
        if args.daemon:
            await _daemon_loop(agent, main_url or "http://127.0.0.1:8000", main_token)
            return

        prompt = args.prompt if args.prompt else input("Enter your prompt: ")
        if not prompt.strip():
            logger.warning("Empty prompt provided.")
            return

        logger.warning("Processing your request...")
        await agent.run(prompt)
        logger.info("Request processing completed.")
    except KeyboardInterrupt:
        logger.warning("Operation interrupted.")
    finally:
        await agent.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
