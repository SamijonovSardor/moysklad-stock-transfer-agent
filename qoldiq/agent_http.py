"""The tool-calling loop of agent.py over plain HTTP, for the Make version.

Make's Python has `requests` but not the `openai` package, and a Code module must finish within
its time limit. So this loop posts JSON to OpenRouter itself and stops waiting at a deadline.
The prompt, tools, limits and texts are the bot's (prompt.py), so both answer the same way.
"""
from __future__ import annotations

import json
import time

from . import prompt
from .prompt import FUNCTIONS, MAX_STEPS, MAX_TOKENS, OPENROUTER_URL, SYSTEM, Reply
from .tools import Toolbox, ToolError

REQUEST_TIMEOUT = 120.0
MIN_STEP_S = 3.0  # don't start a model call with less time than this left


class ModelError(RuntimeError):
    """An error OpenRouter reports inside an HTTP 200 response."""


class OutOfTime(RuntimeError):
    pass


def body_error(data: dict) -> str | None:
    """OpenRouter may answer 200 with an `error` object at the top level or on the choice."""
    err = data.get("error")
    choices = data.get("choices") or []
    if err is None and choices:
        err = choices[0].get("error")
        if err is None and choices[0].get("finish_reason") == "error":
            err = {"message": "generation failed"}
    if err is None and not choices:
        err = {"message": "empty response"}
    if err is None:
        return None
    if isinstance(err, dict):
        return f"{err.get('code', '')} {err.get('message', err)}".strip()
    return str(err)


def _kind(exc: Exception) -> str | None:
    """'timeout' or 'connection' for network errors of requests/httpx/urllib3, else None."""
    names = " ".join(cls.__name__ for cls in type(exc).__mro__)
    if "Timeout" in names:
        return "timeout"
    if "Connection" in names or isinstance(exc, OSError):
        return "connection"
    return None


class HttpAgent:
    def __init__(self, toolbox: Toolbox, model: str, fallback_model: str, effort: str, api_key: str,
                 session, deadline: float | None = None, clock=time.monotonic, url: str = OPENROUTER_URL):
        """session: anything with post(url, json=, headers=, timeout=), e.g. requests.Session."""
        self.toolbox = toolbox
        self.model = model
        self.fallback_model = fallback_model
        self.effort = effort
        self.api_key = api_key
        self.session = session
        self.deadline = deadline
        self.clock = clock
        self.url = url.rstrip("/") + "/chat/completions"

    def _run_tool(self, name: str, raw_args: str) -> tuple[str, bool]:
        try:
            return self.toolbox.call(name, json.loads(raw_args or "{}")), False
        except json.JSONDecodeError:
            return "Arguments were not valid JSON.", True
        except ToolError as e:
            return str(e), True
        except Exception as e:  # data source down etc.: tell the model, it will tell the user
            return f"Tool failed: {type(e).__name__}: {e}", True

    def _post(self, body: dict) -> tuple[int, dict]:
        remaining = REQUEST_TIMEOUT if self.deadline is None else self.deadline - self.clock()
        if remaining < MIN_STEP_S:
            raise OutOfTime("no time left for another model call")
        r = self.session.post(self.url, json=body, timeout=min(REQUEST_TIMEOUT, remaining),
                              headers={"Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json"})
        try:
            data = r.json()
        except ValueError:
            data = {"error": {"message": (r.text or "")[:300]}}
        return r.status_code, data if isinstance(data, dict) else {}

    def answer(self, question: str, history: list[dict] | tuple = ()) -> Reply:
        """history: earlier {"role", "content"} pairs of this chat, oldest first."""
        started = self.clock()
        reply = Reply(text="")
        if not self.api_key:
            reply.error = "OPENROUTER_API_KEY is not set"
            reply.text = prompt.NOT_CONFIGURED
            return reply

        messages = [{"role": "system", "content": SYSTEM}, *history, {"role": "user", "content": question}]
        try:
            for _ in range(MAX_STEPS):
                status, data = self._post({
                    "model": self.model,
                    "messages": messages,
                    "tools": FUNCTIONS,
                    "max_tokens": MAX_TOKENS,
                    **prompt.extra_body(self.effort, self.fallback_model),
                })
                if status >= 400:
                    message = (data.get("error") or {}).get("message", "") if isinstance(data.get("error"), dict) else ""
                    reply.error = f"api {status}: {message}".strip()
                    reply.text = (prompt.NO_CREDITS if status == 402 else
                                  prompt.RATE_LIMITED if status == 429 else prompt.FAILED)
                    break
                problem = body_error(data)
                if problem:
                    raise ModelError(problem)
                usage = data.get("usage") or {}
                reply.input_tokens += usage.get("prompt_tokens") or 0
                reply.output_tokens += usage.get("completion_tokens") or 0
                reply.model = data.get("model")
                choice = data["choices"][0]
                msg = choice.get("message") or {}

                if msg.get("tool_calls"):
                    # Sent back unchanged: reasoning models need their reasoning_details with the tool calls.
                    messages.append({k: v for k, v in msg.items() if v is not None})
                    for call in msg["tool_calls"]:
                        fn = call.get("function") or {}
                        reply.tools_used.append(fn.get("name", ""))
                        content, is_error = self._run_tool(fn.get("name", ""), fn.get("arguments", ""))
                        messages.append({"role": "tool", "tool_call_id": call.get("id"),
                                         "content": f"ERROR: {content}" if is_error else content})
                    continue

                if choice.get("finish_reason") == "content_filter" or msg.get("refusal"):
                    reply.text = prompt.REFUSED
                    break
                reply.text = (msg.get("content") or "").strip()
                if choice.get("finish_reason") == "length":
                    reply.text += prompt.CUT_SHORT
                break
            else:
                reply.text = prompt.TOO_MANY_STEPS
        except OutOfTime as e:
            reply.error = f"timeout: {e}"
            reply.text = prompt.OUT_OF_TIME
        except ModelError as e:
            reply.error = f"ModelError: {e}"
            reply.text = prompt.FAILED
        except Exception as e:
            kind = _kind(e)
            if kind is None:
                raise
            reply.error = f"{kind}: {type(e).__name__}: {e}"
            reply.text = prompt.OUT_OF_TIME if kind == "timeout" else prompt.NO_CONNECTION

        if not reply.text:
            reply.text = prompt.EMPTY
        reply.latency_ms = int((self.clock() - started) * 1000)
        return reply
