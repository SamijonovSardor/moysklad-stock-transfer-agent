"""The tool-calling loop against a fake OpenRouter client: no network, no API key."""
import asyncio
import copy

import httpx
import openai
import pytest
from openai.types.chat import ChatCompletion

from qoldiq.agent import FUNCTIONS, Agent
from qoldiq.tools import Toolbox

MAIN, FALLBACK = "openai/gpt-6-luna", "deepseek/deepseek-v4.1-flash-1017"


def completion(content=None, tool_calls=None, finish="stop", model=MAIN, **message_extra):
    message = {"role": "assistant", "content": content, **message_extra}
    if tool_calls:
        message["tool_calls"] = [
            {"id": id_, "type": "function", "function": {"name": name, "arguments": args}}
            for id_, name, args in tool_calls
        ]
    return ChatCompletion.model_validate({
        "id": "gen-1", "object": "chat.completion", "created": 0, "model": model,
        "choices": [{"index": 0, "message": message, "finish_reason": "tool_calls" if tool_calls else finish}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
    })


class FakeClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

        class Completions:
            async def create(inner, **kwargs):
                self.calls.append(copy.deepcopy(kwargs))
                item = self.responses.pop(0)
                if isinstance(item, Exception):
                    raise item
                return item

        self.chat = type("Chat", (), {"completions": Completions()})()


@pytest.fixture
def tb(demo_source):
    return Toolbox(demo_source.snapshot)


def ask(agent, question, chat=1):
    return asyncio.run(agent.answer(chat, question))


def test_tool_loop(tb):
    reasoning = [{"type": "reasoning.encrypted", "id": "r1", "index": 0, "data": "xyz"}]
    client = FakeClient(
        completion("Qarayman.", tool_calls=[("c1", "product_stock", '{"product": "kombinezon 74"}'),
                                            ("c2", "branch_overview", '{"store": "Toshkent"}')],
                   reasoning_details=reasoning),
        completion("Chilonzorda tugagan, Yakkasaroyda 9 dona bor."),
    )
    reply = ask(Agent(tb, client=client), "Kombinezon 74 qayerda bor?")

    assert reply.text == "Chilonzorda tugagan, Yakkasaroyda 9 dona bor."
    assert reply.tools_used == ["product_stock", "branch_overview"]
    assert (reply.input_tokens, reply.output_tokens, reply.error, reply.model) == (200, 40, None, MAIN)

    first, second = client.calls
    assert first["model"] == MAIN
    assert first["extra_body"] == {"reasoning": {"effort": "low"}, "models": [FALLBACK]}
    assert first["messages"][0]["role"] == "system"
    assert all(t["type"] == "function" and t["function"]["strict"] for t in first["tools"])

    assistant, ok, bad = second["messages"][-3:]
    assert assistant["role"] == "assistant"
    assert assistant["reasoning_details"] == reasoning  # sent back unchanged with the tool calls
    assert [c["id"] for c in assistant["tool_calls"]] == ["c1", "c2"]
    assert ok == {"role": "tool", "tool_call_id": "c1", "content": ok["content"]}
    assert "Kombinezon qishki 74" in ok["content"]
    assert bad["tool_call_id"] == "c2" and bad["content"].startswith("ERROR: Store 'Toshkent' not found")


def test_bad_tool_arguments_go_back_as_an_error(tb):
    client = FakeClient(completion(tool_calls=[("c1", "list_stores", "{not json")]), completion("ok"))
    ask(Agent(tb, client=client), "?")
    assert client.calls[1]["messages"][-1]["content"] == "ERROR: Arguments were not valid JSON."


def test_fallback_model_is_reported(tb):
    reply = ask(Agent(tb, client=FakeClient(completion("javob", model=FALLBACK))), "?")
    assert reply.model == FALLBACK and reply.error is None


def test_fallback_can_be_turned_off(tb):
    client = FakeClient(completion("javob"))
    ask(Agent(tb, fallback_model="", client=client), "?")
    assert client.calls[0]["extra_body"] == {"reasoning": {"effort": "low"}}


def test_follow_up_questions_keep_short_history(tb):
    client = FakeClient(completion("Birinchi javob"), completion("Ikkinchi javob"))
    agent = Agent(tb, client=client)
    ask(agent, "Sergelida nima yotibdi?")
    ask(agent, "Chilonzorda-chi?")
    sent = [m["content"] for m in client.calls[1]["messages"][1:]]
    assert sent == ["Sergelida nima yotibdi?", "Birinchi javob", "Chilonzorda-chi?"]
    other = FakeClient(completion("x"))
    agent.client = other
    ask(agent, "Salom", chat=2)
    assert len(other.calls[0]["messages"]) == 2  # system + the question: other chats do not see it


def test_without_api_key_the_bot_says_so(tb):
    reply = ask(Agent(tb, api_key=""), "?")
    assert reply.error and "sozlanmagan" in reply.text


def test_connection_error_is_friendly_and_not_remembered(tb):
    err = openai.APIConnectionError(request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"))
    agent = Agent(tb, client=FakeClient(err))
    reply = ask(agent, "Sergelida nima yotibdi?")
    assert reply.error.startswith("connection")
    assert "ulanib bo'lmadi" in reply.text
    assert len(agent.history[1]) == 0


def test_no_credits(tb):
    request = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    err = openai.APIStatusError("Insufficient credits", response=httpx.Response(402, request=request), body=None)
    reply = ask(Agent(tb, client=FakeClient(err)), "?")
    assert reply.error.startswith("api 402") and "mablag' tugagan" in reply.text


def test_error_inside_a_200_response(tb):
    broken = ChatCompletion.model_validate({
        "id": "gen-2", "object": "chat.completion", "created": 0, "model": MAIN, "choices": [],
        "error": {"code": 502, "message": "Provider returned error"},
    })
    reply = ask(Agent(tb, client=FakeClient(broken)), "?")
    assert "Provider returned error" in reply.error
    assert "xatolik" in reply.text


def test_content_filter(tb):
    reply = ask(Agent(tb, client=FakeClient(completion("", finish="content_filter"))), "...")
    assert reply.text.startswith("Kechirasiz")


def test_too_many_steps_stops(tb):
    loop = [completion(tool_calls=[(f"c{i}", "list_stores", "{}")]) for i in range(8)]
    reply = ask(Agent(tb, client=FakeClient(*loop)), "?")
    assert "juda ko'p qadam" in reply.text


def test_functions_mirror_the_tools():
    names = {f["function"]["name"] for f in FUNCTIONS}
    assert names == {"list_stores", "find_products", "product_stock", "branch_overview",
                     "slow_movers", "running_out", "transfer_proposals"}
