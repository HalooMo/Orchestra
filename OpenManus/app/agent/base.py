from abc import ABC, abstractmethod
from contextlib import asynccontextmanager
from typing import List, Optional

from pydantic import BaseModel, Field, model_validator

from app.llm import LLM
from app.logger import logger
from app.sandbox.client import SANDBOX_CLIENT
from app.schema import ROLE_TYPE, AgentState, Memory, Message


class BaseAgent(BaseModel, ABC):
    """Abstract base class for managing agent state and execution.

    Provides foundational functionality for state transitions, memory management,
    and a step-based execution loop. Subclasses must implement the `step` method.
    """

    # Core attributes
    name: str = Field(..., description="Unique name of the agent")
    description: Optional[str] = Field(None, description="Optional agent description")

    # Prompts
    system_prompt: Optional[str] = Field(
        None, description="System-level instruction prompt"
    )
    next_step_prompt: Optional[str] = Field(
        None, description="Prompt for determining next action"
    )

    # Dependencies
    llm: LLM = Field(default_factory=LLM, description="Language model instance")
    memory: Memory = Field(default_factory=Memory, description="Agent's memory store")
    state: AgentState = Field(
        default=AgentState.IDLE, description="Current agent state"
    )

    # Execution control
    max_steps: int = Field(default=10, description="Maximum steps before termination")
    current_step: int = Field(default=0, description="Current step in execution")

    duplicate_threshold: int = 2
    # Consecutive identical tool-fail error strings (see note_tool_fail).
    tool_fail_threshold: int = 2
    last_tool_fail_obs: Optional[str] = Field(default=None, exclude=True)
    tool_fail_streak: int = Field(default=0, exclude=True)
    # Identical successful tool calls (name+args) — stop greeting/spam loops.
    tool_success_repeat_threshold: int = 1  # block when about to repeat once
    last_tool_success_key: Optional[str] = Field(default=None, exclude=True)
    tool_success_streak: int = Field(default=0, exclude=True)
    # Original next_step_prompt (stuck handler may prepend; restore on reset_for_task).
    baseline_next_step_prompt: Optional[str] = Field(default=None, exclude=True)

    class Config:
        arbitrary_types_allowed = True
        extra = "allow"  # Allow extra fields for flexibility in subclasses

    @model_validator(mode="after")
    def initialize_agent(self) -> "BaseAgent":
        """Initialize agent with default settings if not provided."""
        if self.llm is None or not isinstance(self.llm, LLM):
            self.llm = LLM(config_name=self.name.lower())
        if not isinstance(self.memory, Memory):
            self.memory = Memory()
        return self

    @asynccontextmanager
    async def state_context(self, new_state: AgentState):
        """Context manager for safe agent state transitions.

        Args:
            new_state: The state to transition to during the context.

        Yields:
            None: Allows execution within the new state.

        Raises:
            ValueError: If the new_state is invalid.
        """
        if not isinstance(new_state, AgentState):
            raise ValueError(f"Invalid state: {new_state}")

        previous_state = self.state
        self.state = new_state
        try:
            yield
        except Exception as e:
            self.state = AgentState.ERROR  # Transition to ERROR on failure
            raise e
        finally:
            self.state = previous_state  # Revert to previous state

    def update_memory(
        self,
        role: ROLE_TYPE,  # type: ignore
        content: str,
        base64_image: Optional[str] = None,
        **kwargs,
    ) -> None:
        """Add a message to the agent's memory.

        Args:
            role: The role of the message sender (user, system, assistant, tool).
            content: The message content.
            base64_image: Optional base64 encoded image.
            **kwargs: Additional arguments (e.g., tool_call_id for tool messages).

        Raises:
            ValueError: If the role is unsupported.
        """
        message_map = {
            "user": Message.user_message,
            "system": Message.system_message,
            "assistant": Message.assistant_message,
            "tool": lambda content, **kw: Message.tool_message(content, **kw),
        }

        if role not in message_map:
            raise ValueError(f"Unsupported message role: {role}")

        # Create message with appropriate parameters based on role
        kwargs = {"base64_image": base64_image, **(kwargs if role == "tool" else {})}
        self.memory.add_message(message_map[role](content, **kwargs))

    def reset_for_task(self, clear_memory: bool = False) -> None:
        """Prepare the agent to run a new task (e.g. next daemon claim).

        Resets the step counter and forces IDLE so the agent can be reused.
        Daemon inbox tasks should pass clear_memory=True so claims do not bleed.
        """
        self.current_step = 0
        self.state = AgentState.IDLE
        self.reset_tool_fail_streak()
        self.reset_tool_success_streak()
        if hasattr(self, "_origin_send_count"):
            self._origin_send_count = 0
        if hasattr(self, "no_tool_streak"):
            self.no_tool_streak = 0
        if self.baseline_next_step_prompt is not None:
            self.next_step_prompt = self.baseline_next_step_prompt
        if clear_memory:
            self.memory.clear()

    def reset_tool_fail_streak(self) -> None:
        """Clear consecutive identical tool-fail tracking."""
        self.last_tool_fail_obs = None
        self.tool_fail_streak = 0

    def reset_tool_success_streak(self) -> None:
        """Clear identical successful tool-call tracking."""
        self.last_tool_success_key = None
        self.tool_success_streak = 0

    @staticmethod
    def tool_call_fingerprint(name: str, arguments: str) -> str:
        """Stable key for tool name + JSON args (order-insensitive when possible)."""
        import json

        raw = (arguments or "").strip() or "{}"
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                raw = json.dumps(parsed, sort_keys=True, ensure_ascii=False)
        except (TypeError, ValueError, json.JSONDecodeError):
            pass
        return f"{(name or '').strip()}:{raw}"

    def would_repeat_successful_tool(self, name: str, arguments: str) -> bool:
        """True if this call matches the last successful tool fingerprint."""
        key = self.tool_call_fingerprint(name, arguments)
        if not self.last_tool_success_key or key != self.last_tool_success_key:
            return False
        return self.tool_success_streak >= self.tool_success_repeat_threshold

    def note_tool_fail(self, error_text: str) -> None:
        """Record a tool failure keyed by exact error string; reset if text changes."""
        key = (error_text or "").strip()
        if not key:
            self.reset_tool_fail_streak()
            return
        if key == self.last_tool_fail_obs:
            self.tool_fail_streak += 1
        else:
            self.last_tool_fail_obs = key
            self.tool_fail_streak = 1
        # A failure breaks identical-success spam tracking.
        self.reset_tool_success_streak()

    def note_tool_success(self, *, name: Optional[str] = None, arguments: Optional[str] = None) -> None:
        """Successful tool outcome breaks the fail streak; optionally track fingerprint."""
        self.reset_tool_fail_streak()
        if name:
            key = self.tool_call_fingerprint(name, arguments or "{}")
            if key == self.last_tool_success_key:
                self.tool_success_streak += 1
            else:
                self.last_tool_success_key = key
                self.tool_success_streak = 1

    async def run(self, request: Optional[str] = None) -> str:
        """Execute the agent's main loop asynchronously.

        Args:
            request: Optional initial user request to process.

        Returns:
            A string summarizing the execution results.

        Raises:
            RuntimeError: If the agent is not in IDLE state at start.
        """
        if self.state != AgentState.IDLE:
            raise RuntimeError(f"Cannot run agent from state: {self.state}")

        if request:
            self.update_memory("user", request)

        results: List[str] = []
        async with self.state_context(AgentState.RUNNING):
            while (
                self.current_step < self.max_steps and self.state != AgentState.FINISHED
            ):
                self.current_step += 1
                logger.info(f"Executing step {self.current_step}/{self.max_steps}")
                step_result = await self.step()

                # Check for stuck state
                if self.is_stuck():
                    self.handle_stuck_state()
                    if self.state == AgentState.FINISHED:
                        flusher = getattr(
                            self, "_flush_orphan_thoughts_and_finish", None
                        )
                        if callable(flusher):
                            await flusher(reason="stuck")

                results.append(f"Step {self.current_step}: {step_result}")

            if self.current_step >= self.max_steps:
                results.append(f"Terminated: Reached max steps ({self.max_steps})")
                flusher = getattr(self, "_flush_orphan_thoughts_and_finish", None)
                if callable(flusher):
                    await flusher(reason="max_steps")
            # Always reset so the agent can be reused (e.g. next PlanningFlow step)
            self.current_step = 0
        await SANDBOX_CLIENT.cleanup()
        return "\n".join(results) if results else "No steps executed"

    @abstractmethod
    async def step(self) -> str:
        """Execute a single step in the agent's workflow.

        Must be implemented by subclasses to define specific behavior.
        """

    def handle_stuck_state(self):
        """Handle stuck state by adding a prompt to change strategy."""
        if self.tool_fail_streak >= self.tool_fail_threshold:
            err = (self.last_tool_fail_obs or "").lower()
            # Soft stuck prompts are ignored by some models (empty send_message loop).
            if "params.text" in err or "send_message needs non-empty" in err:
                logger.warning(
                    "Hard-stop: repeating empty send_message params.text"
                )
                self.state = AgentState.FINISHED
                self.reset_tool_fail_streak()
                return
            stuck_prompt = (
                "Observed the same tool error repeating. Change the tool arguments "
                "or send_message on origin then terminate — do not repeat the same "
                "failing call."
            )
            # Allow another pair of identical fails before re-injecting.
            self.reset_tool_fail_streak()
        else:
            logger.warning("Hard-stop: duplicate assistant content (thoughts-only loop)")
            self.state = AgentState.FINISHED
            return
        self.next_step_prompt = f"{stuck_prompt}\n{self.next_step_prompt or ''}"
        logger.warning(f"Agent detected stuck state. Added prompt: {stuck_prompt}")

    def is_stuck(self) -> bool:
        """Stuck if identical tool errors repeat, or duplicate assistant content."""
        if self.tool_fail_streak >= self.tool_fail_threshold:
            return True

        if len(self.memory.messages) < 2:
            return False

        last_message = self.memory.messages[-1]
        if not last_message.content:
            return False

        # Count identical content occurrences
        duplicate_count = sum(
            1
            for msg in reversed(self.memory.messages[:-1])
            if msg.role == "assistant" and msg.content == last_message.content
        )

        return duplicate_count >= self.duplicate_threshold

    @property
    def messages(self) -> List[Message]:
        """Retrieve a list of messages from the agent's memory."""
        return self.memory.messages

    @messages.setter
    def messages(self, value: List[Message]):
        """Set the list of messages in the agent's memory."""
        self.memory.messages = value
