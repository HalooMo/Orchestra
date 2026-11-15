import asyncio
import json
import re
from typing import Any, List, Optional, Union

from pydantic import Field

from app.agent.react import ReActAgent
from app.config import config
from app.exceptions import TokenLimitExceeded
from app.logger import logger
from app.prompt.toolcall import NEXT_STEP_PROMPT, SYSTEM_PROMPT
from app.schema import TOOL_CHOICE_TYPE, AgentState, Message, ToolCall, ToolChoice
from app.tool import CreateChatCompletion, Terminate, ToolCollection
from app.tool.long_memory import build_index_text



TOOL_CALL_REQUIRED = "Tool calls required but none provided"

# Second send_message that is only a greeter after a real reply (UI spam).
_FILLER_GREETING_RE = re.compile(
    r"^(?:привет[!.,]?\s*)?"
    r"(?:как(?:ая)?\s+я\s+могу\s+помочь|чем(?:\s+я)?\s+могу\s+помочь|чем\s+помочь)"
    r"(?:\s+вам)?(?:\s+сегодня)?[!?.…]*$",
    re.IGNORECASE,
)


class ToolCallAgent(ReActAgent):
    """Base agent class for handling tool/function calls with enhanced abstraction"""

    name: str = "toolcall"
    description: str = "an agent that can execute tool calls."

    system_prompt: str = SYSTEM_PROMPT
    next_step_prompt: str = NEXT_STEP_PROMPT

    available_tools: ToolCollection = ToolCollection(
        CreateChatCompletion(), Terminate()
    )
    tool_choices: TOOL_CHOICE_TYPE = ToolChoice.AUTO  # type: ignore
    special_tool_names: List[str] = Field(default_factory=lambda: [Terminate().name])

    tool_calls: List[ToolCall] = Field(default_factory=list)
    _current_base64_image: Optional[str] = None
    # Successful connector send_message count in this run (filler-guard).
    _origin_send_count: int = 0

    max_steps: int = 30
    max_observe: Optional[Union[int, bool]] = None

    @staticmethod
    def _is_filler_greeting_text(text: str) -> bool:
        t = (text or "").strip()
        if not t or len(t) > 80:
            return False
        return bool(_FILLER_GREETING_RE.match(t))

    def _connector_send_text(self, args: Any) -> Optional[str]:
        if not isinstance(args, dict):
            return None
        if (args.get("operation") or "execute").strip() != "execute":
            return None
        if (args.get("action") or "").strip() != "send_message":
            return None
        params = args.get("params") if isinstance(args.get("params"), dict) else {}
        text = params.get("text")
        if text is None:
            text = params.get("message")
        return text if isinstance(text, str) else None

    def _should_block_filler_connector(self, name: str, args: Any) -> bool:
        if name != "connector_tool" or self._origin_send_count < 1:
            return False
        text = self._connector_send_text(args)
        return bool(text and self._is_filler_greeting_text(text))

    async def think(self) -> bool:
        """Process current state and decide next actions using tools"""
        # NEXT_STEP is ephemeral: shown to the LLM this turn only — not stored in memory
        # (storing it every step caused greeting loops and token bloat).
        llm_messages = list(self.messages)
        if self.next_step_prompt:
            llm_messages.append(Message.user_message(self.next_step_prompt))

        system_msgs: Optional[List[Message]] = None
        if self.system_prompt:
            system_msgs = [Message.system_message(self.system_prompt)]
        index_msg = await self._long_memory_index_message()
        if index_msg is not None:
            system_msgs = (system_msgs or []) + [index_msg]

        try:
            # Get response with tool options
            response = await self.llm.ask_tool(
                messages=llm_messages,
                system_msgs=system_msgs,
                tools=self.available_tools.to_params(),
                tool_choice=self.tool_choices,
            )
        except ValueError:
            raise
        except Exception as e:
            # Check if this is a RetryError containing TokenLimitExceeded
            if hasattr(e, "__cause__") and isinstance(e.__cause__, TokenLimitExceeded):
                token_limit_error = e.__cause__
                logger.error(
                    f"🚨 Token limit error (from RetryError): {token_limit_error}"
                )
                self.memory.add_message(
                    Message.assistant_message(
                        f"Maximum token limit reached, cannot continue execution: {str(token_limit_error)}"
                    )
                )
                self.state = AgentState.FINISHED
                return False
            raise

        self.tool_calls = tool_calls = (
            response.tool_calls if response and response.tool_calls else []
        )
        # Enforce one tool call per step (models often return connector+child_manage).
        if len(tool_calls) > 1:
            logger.warning(
                "Multiple tool calls (%s); keeping only the first: %s",
                len(tool_calls),
                tool_calls[0].function.name if tool_calls[0].function else "?",
            )
            self.tool_calls = tool_calls = tool_calls[:1]
        content = response.content if response and response.content else ""

        # Log response info
        logger.info(f"✨ {self.name}'s thoughts: {content}")
        logger.info(
            f"🛠️ {self.name} selected {len(tool_calls) if tool_calls else 0} tools to use"
        )
        if tool_calls:
            logger.info(
                f"🧰 Tools being prepared: {[call.function.name for call in tool_calls]}"
            )
            logger.info(f"🔧 Tool arguments: {tool_calls[0].function.arguments}")

        try:
            if response is None:
                raise RuntimeError("No response received from the LLM")

            # Handle different tool_choices modes
            if self.tool_choices == ToolChoice.NONE:
                if tool_calls:
                    logger.warning(
                        f"🤔 Hmm, {self.name} tried to use tools when they weren't available!"
                    )
                if content:
                    self.memory.add_message(Message.assistant_message(content))
                    return True
                return False

            # Create and add assistant message
            assistant_msg = (
                Message.from_tool_calls(content=content, tool_calls=self.tool_calls)
                if self.tool_calls
                else Message.assistant_message(content)
            )
            self.memory.add_message(assistant_msg)

            if self.tool_choices == ToolChoice.REQUIRED and not self.tool_calls:
                return True  # Will be handled in act()

            # For 'auto' mode, continue with content if no commands but content exists
            if self.tool_choices == ToolChoice.AUTO and not self.tool_calls:
                return bool(content)

            return bool(self.tool_calls)
        except Exception as e:
            logger.error(f"🚨 Oops! The {self.name}'s thinking process hit a snag: {e}")
            self.memory.add_message(
                Message.assistant_message(
                    f"Error encountered while processing: {str(e)}"
                )
            )
            return False

    async def act(self) -> str:
        """Execute tool calls and handle their results"""
        if not self.tool_calls:
            if self.tool_choices == ToolChoice.REQUIRED:
                raise ValueError(TOOL_CALL_REQUIRED)

            # Return last message content if no tool calls
            return self.messages[-1].content or "No content or commands to execute"

        results = []
        image_messages = []
        for command in self.tool_calls:
            # Reset base64_image for each tool call
            self._current_base64_image = None

            result = await self.execute_tool(command)

            if self.max_observe:
                result = result[: self.max_observe]

            logger.info(
                f"🎯 Tool '{command.function.name}' completed its mission! Result: {result}"
            )

            # Add tool response to memory
            tool_msg = Message.tool_message(
                content=result,
                tool_call_id=command.id,
                name=command.function.name,
            )
            self.memory.add_message(tool_msg)
            if self._current_base64_image:
                image_messages.append(
                    Message.user_message(
                        content=f"Image returned by {command.function.name}:",
                        base64_image=self._current_base64_image,
                    )
                )
            results.append(result)

        self.memory.add_messages(image_messages)
        return "\n\n".join(results)

    @staticmethod
    def _observation_looks_like_failure(observation: str) -> bool:
        """MCP often returns Traceback/NameError as plain text, not ToolResult.error."""
        obs = observation or ""
        if not obs.strip():
            return False
        if obs.lstrip().startswith("Error:"):
            return True
        markers = (
            "Traceback (most recent call last):",
            "\nNameError:",
            "NameError: ",
            "\nRuntimeError:",
            "RuntimeError: ",
            "\nTypeError:",
            "\nValueError:",
            "\nException:",
            "JavaScript evaluation failed",
        )
        return any(m in obs for m in markers)

    def _track_tool_outcome(
        self,
        result: Any,
        observation: str,
        *,
        tool_name: Optional[str] = None,
        tool_arguments: Optional[str] = None,
    ) -> None:
        """Update BaseAgent tool-fail / success-fingerprint tracking."""
        if hasattr(result, "error") and result.error:
            self.note_tool_fail(str(result.error))
            return
        obs = (observation or "").strip()
        if self._observation_looks_like_failure(obs):
            self.note_tool_fail(obs)
            return
        if tool_name and not self._is_special_tool(tool_name):
            self.note_tool_success(name=tool_name, arguments=tool_arguments or "{}")
        else:
            self.note_tool_success()

    async def execute_tool(self, command: ToolCall) -> str:
        """Execute a single tool call with robust error handling"""
        if not command or not command.function or not command.function.name:
            observation = "Error: Invalid command format"
            self._track_tool_outcome(None, observation)
            return observation

        name = command.function.name
        raw_args = command.function.arguments or "{}"
        if name not in self.available_tools.tool_map:
            observation = f"Error: Unknown tool '{name}'"
            self._track_tool_outcome(None, observation)
            return observation

        # Block identical successful spam (e.g. same send_message forever).
        if not self._is_special_tool(name) and self.would_repeat_successful_tool(
            name, raw_args
        ):
            logger.warning(
                "Identical successful tool call repeated (%s) — finishing agent",
                name,
            )
            self.state = AgentState.FINISHED
            return (
                "Stopped: identical successful tool call would repeat. "
                "Do not resend the same message; use terminate if the task is done."
            )

        try:
            # Parse arguments
            args = json.loads(raw_args)

            if self._should_block_filler_connector(name, args):
                logger.warning(
                    "Filler greeting send_message after a real reply — finishing agent"
                )
                self.state = AgentState.FINISHED
                return (
                    "Stopped: filler greeting after a real origin reply. "
                    "Call terminate(success); do not send «как помочь»."
                )

            # Execute the tool
            logger.info(f"🔧 Activating tool: '{name}'...")
            result = await self.available_tools.execute(name=name, tool_input=args)

            # Handle special tools
            await self._handle_special_tool(name=name, result=result)

            # Hook C: persist successful child_manage outcomes into orchestrator LongMemory
            await self._record_child_manage_success(name=name, result=result, args=args)

            # Check if result is a ToolResult with base64_image
            if hasattr(result, "base64_image") and result.base64_image:
                # Store the base64_image for later use in tool_message
                self._current_base64_image = result.base64_image

            # Format result for display (standard case)
            observation = (
                f"Observed output of cmd `{name}` executed:\n{str(result)}"
                if result
                else f"Cmd `{name}` completed with no output"
            )
            self._track_tool_outcome(
                result,
                observation,
                tool_name=name,
                tool_arguments=raw_args,
            )
            if (
                name == "connector_tool"
                and self._connector_send_text(args) is not None
                and not (hasattr(result, "error") and result.error)
                and not self._observation_looks_like_failure(observation)
            ):
                self._origin_send_count += 1
            return observation
        except json.JSONDecodeError:
            error_msg = f"Error parsing arguments for {name}: Invalid JSON format"
            logger.error(
                f"📝 Oops! The arguments for '{name}' don't make sense - invalid JSON, arguments:{command.function.arguments}"
            )
            observation = f"Error: {error_msg}"
            self._track_tool_outcome(None, observation)
            return observation
        except Exception as e:
            error_msg = f"⚠️ Tool '{name}' encountered a problem: {str(e)}"
            logger.exception(error_msg)
            observation = f"Error: {error_msg}"
            self._track_tool_outcome(None, observation)
            return observation

    async def _handle_special_tool(self, name: str, result: Any, **kwargs):
        """Handle special tool execution and state changes"""
        if not self._is_special_tool(name):
            return

        if self._should_finish_execution(name=name, result=result, **kwargs):
            # Set agent state to finished
            logger.info(f"🏁 Special tool '{name}' has completed the task!")
            self.state = AgentState.FINISHED

    async def _long_memory_index_message(self) -> Optional[Message]:
        """Build a one-shot system message with LongMemory index (not stored in memory)."""
        settings = config.long_memory
        if not settings.inject_on_think:
            return None
        long_memory = self.available_tools.get_tool("long_memory")
        if long_memory is None:
            return None
        try:
            result = await long_memory.execute(
                action="list",
                limit=settings.inject_max_records,
            )
        except Exception as e:
            logger.error("LongMemory list for inject failed: %s", e)
            return None
        if getattr(result, "error", None):
            logger.warning("LongMemory list for inject error: %s", result.error)
            return None
        try:
            payload = json.loads(result.output or "{}")
        except json.JSONDecodeError:
            return None
        entries = payload.get("entries") or []
        if not entries:
            return None
        text = build_index_text(entries, settings.inject_max_chars)
        if not text.strip():
            return None
        return Message.system_message(text)

    async def _record_child_manage_success(
        self, name: str, result: Any, args: dict
    ) -> None:
        """Programmatically store worker lifecycle facts in LongMemory (hook C)."""
        if name != "child_manage":
            return
        if hasattr(result, "error") and result.error:
            return

        action = (args.get("action") or "").strip().lower()
        if action not in {"create", "start", "stop", "delete"}:
            return

        long_memory = self.available_tools.get_tool("long_memory")
        if long_memory is None:
            return

        worker_id = args.get("agent_id")
        content = (
            f"Worker lifecycle via child_manage: action={action}, "
            f"worker_agent_id={worker_id}, result={result}"
        )
        metadata = {
            "type": "worker_registry",
            "action": action,
            "worker_agent_id": worker_id,
            "title": f"worker:{worker_id}:{action}",
            "summary": f"child_manage {action} for {worker_id}",
        }
        try:
            await long_memory.execute(
                action="write",
                content=content,
                metadata=metadata,
            )
        except Exception as e:
            logger.error(
                "Failed to record child_manage success in LongMemory: %s", e
            )

    @staticmethod
    def _should_finish_execution(**kwargs) -> bool:
        """Determine if tool execution should finish the agent"""
        return True

    def _is_special_tool(self, name: str) -> bool:
        """Check if tool name is in special tools list"""
        return name.lower() in [n.lower() for n in self.special_tool_names]

    async def cleanup(self):
        """Clean up resources used by the agent's tools."""
        logger.info(f"🧹 Cleaning up resources for agent '{self.name}'...")
        for tool_name, tool_instance in self.available_tools.tool_map.items():
            if hasattr(tool_instance, "cleanup") and asyncio.iscoroutinefunction(
                tool_instance.cleanup
            ):
                try:
                    logger.debug(f"🧼 Cleaning up tool: {tool_name}")
                    await tool_instance.cleanup()
                except Exception as e:
                    logger.error(
                        f"🚨 Error cleaning up tool '{tool_name}': {e}", exc_info=True
                    )
        logger.info(f"✨ Cleanup complete for agent '{self.name}'.")

    async def run(self, request: Optional[str] = None) -> str:
        """Run the agent with cleanup when done."""
        try:
            return await super().run(request)
        finally:
            await self.cleanup()
