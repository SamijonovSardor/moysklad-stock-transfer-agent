"""Answers staff questions in Telegram with an LLM on OpenRouter and the read-only tools (tool-calling loop).

OpenRouter speaks the OpenAI Chat Completions format, so the official `openai` client is used
with OpenRouter's base URL. If the main model fails (downtime, rate limit, moderation), OpenRouter
retries the request on the fallback model given in `models`.

The prompt, tool definitions and user-facing texts live in prompt.py, shared with agent_http.py
(the same loop over plain HTTP, for the Make version).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import defaultdict, deque

import openai

from . import prompt
from .prompt import FUNCTIONS, MAX_STEPS, MAX_TOKENS, OPENROUTER_URL, SYSTEM, Reply  # noqa: F401 (re-exported)
from .tools import Toolbox, ToolError

log = logging.getLogger(__name__)


class ModelError(RuntimeError):
    """An error OpenRouter reports inside an HTTP 200 response."""


def _body_error(resp) -> str | None:
    """OpenRouter may answer 200 with an `error` object at the top level or on the choice."""
    err = getattr(resp, "error", None)
    if err is None and resp.choices:
        choice = resp.choices[0]
        err = getattr(choice, "error", None)
        if err is None and choice.finish_reason == "error":
            err = {"message": "generation failed"}
    if err is None and not resp.choices:
        err = {"message": "empty response"}
    if err is None:
        return None
    if isinstance(err, dict):
        return f"{err.get('code', '')} {err.get('message', err)}".strip()
    return str(err)


class Agent:
    def __init__(self, toolbox: Toolbox, model: str = "openai/gpt-6-luna",
                 fallback_model: str = "deepseek/deepseek-v4.1-flash-1017", effort: str = "low",
                 api_key: str = "", client=None, memory_turns: int = 3):
        self.toolbox = toolbox
        self.model = model
        self.fallback_model = fallback_model
        self.effort = effort
        self.client = client or (openai.AsyncOpenAI(api_key=api_key, base_url=OPENROUTER_URL) if api_key else None)
        # The last few question/answer pairs per chat, as plain text, for follow-ups like "and in Sergeli?"
        self.history: dict[int, deque] = defaultdict(lambda: deque(maxlen=memory_turns * 2))

    def _extra_body(self) -> dict:
        return prompt.extra_body(self.effort, self.fallback_model)

    async def _run_tool(self, name: str, raw_args: str) -> tuple[str, bool]:
        try:
            args = json.loads(raw_args or "{}")
            return await asyncio.to_thread(self.toolbox.call, name, args), False
        except json.JSONDecodeError:
            return "Arguments were not valid JSON.", True
        except ToolError as e:
            return str(e), True
        except Exception as e:  # data source down etc.: tell the model, it will tell the user
            return f"Tool failed: {type(e).__name__}: {e}", True

    async def answer(self, chat_id: int, question: str) -> Reply:
        started = time.monotonic()
        reply = Reply(text="")
        if self.client is None:
            reply.error = "OPENROUTER_API_KEY is not set"
            reply.text = prompt.NOT_CONFIGURED
            return reply

        messages = [{"role": "system", "content": SYSTEM}, *self.history[chat_id],
                    {"role": "user", "content": question}]
        try:
            for _ in range(MAX_STEPS):
                resp = await self.client.chat.completions.create(
                    model=self.model,
                    messages=messages,
                    tools=FUNCTIONS,
                    max_tokens=MAX_TOKENS,
                    extra_body=self._extra_body(),
                )
                problem = _body_error(resp)
                if problem:
                    raise ModelError(problem)
                if resp.usage:
                    reply.input_tokens += resp.usage.prompt_tokens or 0
                    reply.output_tokens += resp.usage.completion_tokens or 0
                reply.model = resp.model
                choice = resp.choices[0]
                msg = choice.message

                if msg.tool_calls:
                    # Sent back unchanged: reasoning models need their reasoning_details with the tool calls.
                    messages.append(msg.model_dump(exclude_none=True))
                    for call in msg.tool_calls:
                        reply.tools_used.append(call.function.name)
                        content, is_error = await self._run_tool(call.function.name, call.function.arguments)
                        messages.append({"role": "tool", "tool_call_id": call.id,
                                         "content": f"ERROR: {content}" if is_error else content})
                    continue

                if choice.finish_reason == "content_filter" or msg.refusal:
                    reply.text = prompt.REFUSED
                    break
                reply.text = (msg.content or "").strip()
                if choice.finish_reason == "length":
                    reply.text += prompt.CUT_SHORT
                break
            else:
                reply.text = prompt.TOO_MANY_STEPS
        except openai.APIConnectionError as e:
            reply.error = f"connection: {e}"
            reply.text = prompt.NO_CONNECTION
        except openai.RateLimitError as e:
            reply.error = f"rate_limit: {e}"
            reply.text = prompt.RATE_LIMITED
        except openai.APIStatusError as e:
            reply.error = f"api {e.status_code}: {e.message}"
            reply.text = prompt.NO_CREDITS if e.status_code == 402 else prompt.FAILED
        except (ModelError, openai.OpenAIError) as e:
            reply.error = f"{type(e).__name__}: {e}"
            reply.text = prompt.FAILED

        if not reply.text:
            reply.text = prompt.EMPTY
        if reply.error is None:
            self.history[chat_id].append({"role": "user", "content": question})
            self.history[chat_id].append({"role": "assistant", "content": reply.text})
        if reply.model and not reply.model.startswith(self.model):
            log.info("answered by fallback model %s", reply.model)
        reply.latency_ms = int((time.monotonic() - started) * 1000)
        return reply


def tools_json() -> str:
    """The tool definitions, for docs and debugging."""
    return json.dumps(FUNCTIONS, ensure_ascii=False, indent=2)
