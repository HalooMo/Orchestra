import os
import sys

from app.tool import BaseTool


class AskHuman(BaseTool):
    """Add a tool to ask human for help."""

    name: str = "ask_human"
    description: str = "Use this tool to ask human for help."
    parameters: str = {
        "type": "object",
        "properties": {
            "inquire": {
                "type": "string",
                "description": "The question you want to ask human.",
            }
        },
        "required": ["inquire"],
    }

    async def execute(self, inquire: str) -> str:
        # Daemon / non-interactive: never block on stdin (hangs Electron UI forever).
        daemon = (os.getenv("ORCHESTRA_DAEMON") or "").strip() == "1"
        interactive = False
        try:
            interactive = sys.stdin is not None and sys.stdin.isatty()
        except Exception:
            interactive = False

        if daemon or not interactive:
            return (
                "[ask_human unavailable without an interactive console] "
                f"Question was: {inquire}. "
                "Do not call ask_human again; answer the user directly and call terminate."
            )
        return input(f"""Bot: {inquire}\n\nYou: """).strip()
