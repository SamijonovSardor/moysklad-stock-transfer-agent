"""The plain-HTTP tool loop (Make version) against a fake OpenRouter: no network, no API key."""
import copy

import pytest

from qoldiq import prompt
from qoldiq.agent_http import HttpAgent
from qoldiq.tools import Toolbox

MAIN, FALLBACK = "openai/gpt-6-luna", "deepseek/deepseek-v4.1-flash-1017"


def completion(content=None, tool_calls=None, finish="stop", model=MAIN, **message_extra):
    message = {"role": "assistant", "content": content, "refusal": None, **message_extra}
    if tool_calls:
        message["tool_calls"] = [{"id": i, "type": "function", "function": {"name": n, "arguments": a}}
                                 for i, n, a in tool_calls]
    return {"id": "gen-1", "model": model,
            "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tool_calls else finish}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


class Resp:
    def __init__(self, status, data):
        self.status_code, self._data, self.text = status, data, str(data)

    def json(self):
        return self._data


class FakeSession:
    def __init__(self, *items):
        self.items = list(items)
        self.posts = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.posts.append({"url": url, "json": copy.deepcopy(json), "headers": headers, "timeout": timeout})
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        status, data = item if isinstance(item, tuple) else (200, item)
        return Resp(status, data)


@pytest.fixture
def tb(demo_source):
    return Toolbox(demo_source.snapshot)


def agent(tb, session, **kw):
    return HttpAgent(tb, MAIN, FALLBACK, "low", "KEY", session, **kw)


def test_tool_loop_matches_the_bot(tb):
    reasoning = [{"type": "reasoning.encrypted", "id": "r1", "index": 0, "data": "xyz"}]
    session = FakeSession(
        completion("Qarayman.", tool_calls=[("c1", "product_stock", '{"product": "kombinezon 74"}'),
                                            ("c2", "branch_overview", '{"store": "Toshkent"}')],
                   reasoning_details=reasoning),
        completion("Chilonzorda tugagan.", model=FALLBACK),
    )
    history = [{"role": "user", "content": "salom"}, {"role": "assistant", "content": "Salom!"}]
    reply = agent(tb, session).answer("Kombinezon 74 qayerda bor?", history)

    assert reply.text == "Chilonzorda tugagan."
    assert reply.tools_used == ["product_stock", "branch_overview"]
    assert (reply.input_tokens, reply.output_tokens, reply.error, reply.model) == (200, 40, None, FALLBACK)

    first, second = (p["json"] for p in session.posts)
    assert session.posts[0]["url"] == "https://openrouter.ai/api/v1/chat/completions"
    assert session.posts[0]["headers"]["Authorization"] == "Bearer KEY"
    assert first["model"] == MAIN and first["models"] == [FALLBACK] and first["reasoning"] == {"effort": "low"}
    assert first["tools"] == prompt.FUNCTIONS and first["max_tokens"] == prompt.MAX_TOKENS
    assert [m["role"] for m in first["messages"]] == ["system", "user", "assistant", "user"]

    assistant, ok, bad = second["messages"][-3:]
    assert assistant["reasoning_details"] == reasoning and "refusal" not in assistant  # None fields dropped
    assert "Kombinezon qishki 74" in ok["content"]
    assert bad["content"].startswith("ERROR: Store 'Toshkent' not found")


@pytest.mark.parametrize("status,text", [(402, prompt.NO_CREDITS), (429, prompt.RATE_LIMITED), (500, prompt.FAILED)])
def test_http_errors(tb, status, text):
    reply = agent(tb, FakeSession((status, {"error": {"message": "nope"}}))).answer("?")
    assert reply.text == text and reply.error == f"api {status}: nope"


def test_error_inside_a_200_and_refusal(tb):
    reply = agent(tb, FakeSession({"error": {"code": 502, "message": "provider down"}})).answer("?")
    assert (reply.text, reply.error) == (prompt.FAILED, "ModelError: 502 provider down")
    assert agent(tb, FakeSession(completion(None, refusal="no"))).answer("?").text == prompt.REFUSED
    cut = agent(tb, FakeSession(completion("Uzun", finish="length"))).answer("?")
    assert cut.text == "Uzun" + prompt.CUT_SHORT


def test_stops_at_the_deadline(tb):
    now = [100.0]
    reply = agent(tb, FakeSession(), deadline=102.0, clock=lambda: now[0]).answer("?")
    assert reply.text == prompt.OUT_OF_TIME and reply.error.startswith("timeout")


def test_network_errors_by_kind(tb):
    class ConnectTimeout(Exception):
        pass

    class ConnectionError_(Exception):
        pass

    ConnectionError_.__name__ = "ConnectionError"
    assert agent(tb, FakeSession(ConnectTimeout("slow"))).answer("?").text == prompt.OUT_OF_TIME
    assert agent(tb, FakeSession(ConnectionError_("dns"))).answer("?").text == prompt.NO_CONNECTION
    with pytest.raises(KeyError):  # a bug is not hidden as a network problem
        agent(tb, FakeSession(KeyError("x"))).answer("?")


def test_without_key(tb):
    reply = HttpAgent(tb, MAIN, FALLBACK, "low", "", FakeSession()).answer("?")
    assert reply.text == prompt.NOT_CONFIGURED
