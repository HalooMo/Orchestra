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

# Brief asks for a multiple-choice letter before terminate.
_ANSWER_LETTER_REQ_RE = re.compile(
    r"ANSWER\s*=\s*<\s*[A-D](?:\s*\|\s*[A-D])*\s*>|ANSWER\s*=\s*\{?[A-D](?:\s*\|\s*[A-D])*\}?",
    re.IGNORECASE,
)
_ANSWER_LETTER_DELIVERED_RE = re.compile(
    r"ANSWER\s*=\s*([A-D])\b",
    re.IGNORECASE,
)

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
    # Consecutive think() steps with no tool call (thoughts-only loop).
    no_tool_streak: int = 0
    no_tool_threshold: int = 2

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

    def _is_orchestrator(self) -> bool:
        """True for default Manus; workers have a profile agent_id."""
        aid = (getattr(self, "agent_id", None) or "").strip().lower()
        if not aid:
            return self.name in {"Manus", "manus", "toolcall"}
        return aid == "manus"

    def _should_block_filler_connector(self, name: str, args: Any) -> bool:
        if name != "connector_tool" or self._origin_send_count < 1:
            return False
        text = self._connector_send_text(args)
        return bool(text and self._is_filler_greeting_text(text))

    def _brief_requires_answer_letter(self) -> bool:
        """True when the user brief demands ANSWER=<A|B|C|D> before finish."""
        for msg in self.memory.messages:
            if getattr(msg, "role", None) != "user":
                continue
            content = getattr(msg, "content", None) or ""
            if _ANSWER_LETTER_REQ_RE.search(content):
                return True
        return False

    def _delivered_answer_letter(self) -> bool:
        """True if a connector send_message (or thoughts) already carried ANSWER=X."""
        for msg in self.memory.messages:
            role = getattr(msg, "role", None)
            content = getattr(msg, "content", None) or ""
            if role == "assistant" and getattr(msg, "tool_calls", None):
                for tc in msg.tool_calls or []:
                    if isinstance(tc, dict):
                        fn = tc.get("function") or {}
                        name = fn.get("name") if isinstance(fn, dict) else None
                        raw = fn.get("arguments") if isinstance(fn, dict) else ""
                    else:
                        fn = getattr(tc, "function", None)
                        name = getattr(fn, "name", None) if fn else None
                        raw = getattr(fn, "arguments", None) if fn else ""
                    if name != "connector_tool":
                        continue
                    if _ANSWER_LETTER_DELIVERED_RE.search(raw or ""):
                        return True
            if role in ("assistant", "tool") and _ANSWER_LETTER_DELIVERED_RE.search(
                content
            ):
                return True
        return False

    def _should_block_terminate_without_answer(self, name: str) -> bool:
        # Only workers that browse/answer MCQs — not Main (Model B terminates after start).
        if name != "terminate":
            return False
        agent_id = (getattr(self, "agent_id", None) or self.name or "").strip().lower()
        if agent_id not in {"browser_worker", "browser"}:
            return False
        if not self._brief_requires_answer_letter():
            return False
        return not self._delivered_answer_letter()

    def _fallback_send_text_from_memory(self) -> Optional[str]:
        """Recover reply body when the model omits params.text (DeepSeek quirk)."""
        # 1) This-step assistant thoughts (content alongside the tool call).
        for msg in reversed(self.memory.messages):
            if getattr(msg, "role", None) != "assistant":
                continue
            content = (getattr(msg, "content", None) or "").strip()
            if content and len(content) > 5:
                return content[:4000]
            break  # last assistant had empty thoughts — try whisper next
        # 2) Last whisper_transcribe JSON "text" in a tool observation.
        for msg in reversed(self.memory.messages):
            content = getattr(msg, "content", None) or ""
            if "whisper_transcribe" not in content or '"text"' not in content:
                continue
            try:
                start = content.find("{")
                end = content.rfind("}")
                if start < 0 or end <= start:
                    continue
                payload = json.loads(content[start : end + 1])
                transcribed = (payload.get("text") or "").strip()
                if transcribed:
                    return (
                        f"Расшифровка голосового: {transcribed}"
                    )[:4000]
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
        return None

    def _repair_empty_send_message(self, args: dict) -> dict:
        """If send_message lacks params.text, fill from thoughts/whisper once."""
        if (args.get("action") or "").strip() != "send_message":
            return args
        params = args.get("params") if isinstance(args.get("params"), dict) else {}
        existing = params.get("text")
        if existing is None:
            existing = params.get("message")
        if isinstance(existing, str) and existing.strip():
            return args
        filled = self._fallback_send_text_from_memory()
        if not filled:
            return args
        repaired = dict(args)
        new_params = dict(params)
        new_params["text"] = filled
        repaired["params"] = new_params
        logger.warning(
            "Repaired connector send_message missing params.text (%s chars)",
            len(filled),
        )
        return repaired

    async def _flush_orphan_thoughts_and_finish(self, *, reason: str = "no_tool") -> None:
        """Deliver last thoughts to origin once, then stop (thoughts-only / max_steps)."""
        if self._origin_send_count >= 1:
            self.state = AgentState.FINISHED
            return
        text = (self._fallback_send_text_from_memory() or "").strip()
        if not text:
            if reason == "max_steps":
                text = "Остановлено: лимит шагов. Уточните запрос."
            else:
                text = "Уточните запрос — без темы поиск не запустить."
        elif reason == "max_steps":
            text = (text[:3800] + "\n(остановлено: лимит шагов)").strip()
        prompt = ""
        for msg in self.memory.messages:
            if getattr(msg, "role", None) == "user":
                prompt = getattr(msg, "content", None) or ""
                if prompt:
                    break
        kwargs = None
        try:
            from app.orchestra_task_context import origin_send_kwargs_from_prompt

            kwargs = origin_send_kwargs_from_prompt(prompt)
        except Exception as exc:  # noqa: BLE001
            logger.warning("origin_send_kwargs_from_prompt failed: %s", exc)
        conn = self.available_tools.get_tool("connector_tool")
        if conn is not None and kwargs:
            params = dict(kwargs.get("params") or {})
            params["text"] = text[:4000]
            kwargs["params"] = params
            try:
                result = await conn.execute(**kwargs)
                if not (hasattr(result, "error") and result.error):
                    self._origin_send_count += 1
                    logger.warning(
                        "Flushed orphan thoughts to origin (%s, %s chars)",
                        reason,
                        len(params["text"]),
                    )
                else:
                    logger.warning("Flush send_message failed: %s", result.error)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Flush send_message raised: %s", exc)
        self.state = AgentState.FINISHED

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
                if content:
                    self.no_tool_streak += 1
                    if self.no_tool_streak >= self.no_tool_threshold:
                        logger.warning(
                            "Hard-stop: %s consecutive steps with no tool call",
                            self.no_tool_streak,
                        )
                        await self._flush_orphan_thoughts_and_finish(reason="no_tool")
                        return False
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
        if self.tool_calls:
            self.no_tool_streak = 0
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
            "\nKeyError:",
            "KeyError: ",
            "\nRuntimeError:",
            "RuntimeError: ",
            "\nTypeError:",
            "\nValueError:",
            "\nException:",
            "JavaScript evaluation failed",
            "HINT: page_info()",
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
            if name == "connector_tool" and isinstance(args, dict):
                args = self._repair_empty_send_message(args)
                raw_args = json.dumps(args, ensure_ascii=False)

            if self._should_block_filler_connector(name, args):
                logger.warning(
                    "Filler greeting send_message after a real reply — finishing agent"
                )
                self.state = AgentState.FINISHED
                return (
                    "Stopped: filler greeting after a real reply. "
                    "Call terminate(success); do not send «как помочь»."
                )

            if (
                self._is_orchestrator()
                and self._origin_send_count >= 1
                and name != "terminate"
            ):
                observation = (
                    "Error: after send_message on origin the next tool must be "
                    "terminate(success). Do not call my_mode or other tools."
                )
                logger.warning("Blocked %s after origin send_message", name)
                self._track_tool_outcome(None, observation)
                return observation

            if self._should_block_terminate_without_answer(name):
                logger.warning(
                    "Blocked terminate: brief requires ANSWER=<A|B|C|D> first"
                )
                observation = (
                    "Error: brief requires connector send_message with "
                    "ANSWER=<A|B|C|D> (and short evidence) before terminate. "
                    "Re-open the target page, read it, send the answer, then terminate."
                )
                self._track_tool_outcome(None, observation)
                return observation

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
