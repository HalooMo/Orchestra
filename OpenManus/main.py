import argparse
import asyncio
import sys

from app.agent.manus import Manus
from app.agent.profile import ProfileError
from app.logger import logger


async def main():
    # Parse command line arguments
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
    args = parser.parse_args()

    try:
        if args.agent_id:
            agent = await Manus.create(agent_id=args.agent_id)
        else:
            agent = await Manus.create()
    except ProfileError as e:
        logger.error("Profile error: %s", e)
        sys.exit(1)

    try:
        # Use command line prompt if provided, otherwise ask for input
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
        # Ensure agent resources are cleaned up before exiting
        await agent.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
