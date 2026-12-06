"""The Make version, one run per update, against fake Telegram, OpenRouter and data source.

Each test passes the state from one run's output into the next run's input, the way the Make
scenario carries it through the data store.
"""
import copy
import json
from datetime import datetime, timedelta

import pytest

from qoldiq import botcore, engine, make_app
from qoldiq.engine import Params
from qoldiq.make_app import load_state, run, snapshot_from_text, snapshot_to_text, weekly_stats
from qoldiq.models import MoveResult
from qoldiq.storage import Storage
from conftest import make_snapshot

MANAGER, STRANGER = 111, 999
MONDAY = datetime(2026, 12, 7, 9, 0)  # demo data is from 2026-12-05 08:30


class Resp:
    def __init__(self, status, data):
        self.status_code, self._data, self.text = status, data, json.dumps(data)

    def json(self):
        return self._data


class FakeHttp:
    """Telegram and OpenRouter by URL. MoySklad is replaced by FakeSource in these tests."""

    def __init__(self, *model_replies, telegram_down=False):
        self.tg = []  # (method, params)
        self.model_replies = list(model_replies)
        self.model_posts = []
        self.telegram_down = telegram_down
        self.next_message = 500

    def post(self, url, json=None, headers=None, timeout=None):
        if url.startswith("https://api.telegram.org/botTG/"):
            method = url.rsplit("/", 1)[1]
            self.tg.append((method, copy.deepcopy(json)))
            if self.telegram_down:
                return Resp(500, {"ok": False, "error_code": 500, "description": "Internal Server Error"})
            if method == "sendMessage":
                self.next_message += 1
                return Resp(200, {"ok": True, "result": {"message_id": self.next_message}})
            return Resp(200, {"ok": True, "result": True})
        if url == "https://openrouter.ai/api/v1/chat/completions":
            self.model_posts.append(copy.deepcopy(json))
            return Resp(200, self.model_replies.pop(0))
        raise AssertionError(f"unexpected POST {url}")

    def sent(self, method="sendMessage"):
        return [p for m, p in self.tg if m == method]


class FakeSource:
    def __init__(self, demo_source):
        self.demo = demo_source
        self.org_id = "org1"
        self.snapshots = 0
        self.moves = []

    def snapshot(self):
        self.snapshots += 1
        return self.demo.snapshot()

    def create_move(self, source_id, target_id, lines, comment, external_code=""):
        self.moves.append((source_id, target_id, lines, comment, external_code))
        return MoveResult("m1", "00042", "https://online.moysklad.ru/app/#move/edit?id=m1")


@pytest.fixture
def source(demo_source, monkeypatch):
    fake = FakeSource(demo_source)
    monkeypatch.setattr(make_app.Run, "source", lambda self: fake)
    return fake


def inputs(update, state="", snapshot="", **extra):
    return {"update": json.dumps(update), "state": state, "snapshot": snapshot, "telegram_token": "TG",
            "moysklad_token": "MS", "openrouter_api_key": "KEY", "manager_chat_ids": f"{MANAGER}, 222",
            "cron_secret": "s3cret", **extra}


def message(text, chat=MANAGER):
    return {"update_id": 1, "message": {"message_id": 7, "chat": {"id": chat}, "from": {"first_name": "Dilnoza"},
                                        "text": text}}


def button(data, message_id, chat=MANAGER):
    return {"update_id": 2, "callback_query": {"id": "cb1", "data": data,
                                               "from": {"first_name": "Aziz", "last_name": "Karimov"},
                                               "message": {"message_id": message_id, "chat": {"id": chat}}}}


def go(http, update, state="", now=MONDAY, **extra):
    out = run(inputs(update, state, **extra), http=http, now=lambda: now)
    assert out["error"] == "", out
    return out


def morning(source, now=MONDAY, state=""):
    http = FakeHttp()
    return http, go(http, {"qoldiq": "daily", "secret": "s3cret"}, state, now=now)


def card_of(http, route_id):
    """message_id of the card with this route's buttons in the manager's chat."""
    sends = [p for m, p in http.tg if m == "sendMessage"]
    ids = range(501, 501 + len(sends))
    for mid, p in zip(ids, sends):
        if p["chat_id"] == MANAGER and p.get("reply_markup") == botcore.route_keyboard(route_id):
            return mid
    raise AssertionError(route_id)


def test_morning_run_sends_the_bots_cards_to_every_manager(source, demo_snapshot):
    http, out = morning(source)
    routes = engine.propose(demo_snapshot, Params())

    assert http.tg[0] == ("setMyCommands", {"commands": [{"command": c, "description": d} for c, d in botcore.COMMANDS]})
    texts = [p["text"] for p in http.sent()]
    per_chat = 1 + len(routes)
    assert len(texts) == 2 * per_chat + 2  # header + cards for 111 and 222, then Monday's report for both
    assert texts[0].startswith("<b>Bugungi ko'chirish takliflari</b> (ma'lumot: 05.12.2026 08:30)")
    assert texts[1] == make_app.fmt.route_text(routes[0], 60)  # the same card text as the bot
    assert http.sent()[1]["reply_markup"] == botcore.route_keyboard(1)
    assert http.sent()[1]["parse_mode"] == "HTML"
    assert texts[-1].startswith("<b>Haftalik hisobot</b>")

    state = load_state(out["state"])
    assert [r["status"] for r in state["routes"].values()] == ["pending"] * len(routes)
    assert state["routes"]["1"]["messages"] == [[MANAGER, 502], [222, 502 + per_chat]]
    assert state["commands_set"] is True
    assert snapshot_from_text(out["snapshot"]) == demo_snapshot  # cached for questions


def test_wrong_secret_does_nothing(source):
    http = FakeHttp()
    out = go(http, {"qoldiq": "daily", "secret": "guess"})
    assert http.sent() == [] and source.snapshots == 0
    assert "wrong secret" in out["log"]


def test_approve_creates_one_draft_and_updates_the_card(source):
    http, out = morning(source)
    mid = card_of(http, 1)
    state = load_state(out["state"])
    route = state["routes"]["1"]

    http2 = FakeHttp()
    out2 = go(http2, button("ok:1", mid), out["state"])
    (src, dst, lines, comment, code), = source.moves
    assert (src, dst) == (route["source_id"], route["target_id"])
    assert lines == [(l["product_id"], l["qty"]) for l in route["lines"]]
    assert comment == "Qoldiq agenti taklifi #1. Tasdiqladi: Aziz Karimov"
    assert code == f"qoldiq-{state['uid']}-1"
    assert http2.sent("answerCallbackQuery")[0]["text"] == botcore.CREATING
    edits = http2.sent("editMessageText")
    assert len(edits) == 2 and "reply_markup" not in edits[0]  # both managers' cards, buttons removed
    assert edits[0]["text"].endswith(botcore.approved_status("Aziz Karimov", "00042",
                                                             "https://online.moysklad.ru/app/#move/edit?id=m1"))
    assert out2["sheet_rows"][0]["hujjat"] == "00042" and out2["sheet_rows"][0]["tasdiqladi"] == "Aziz Karimov"
    assert sum(r["soni"] for r in out2["sheet_rows"]) == sum(l["qty"] for l in route["lines"])

    http3 = FakeHttp()
    go(http3, button("ok:1", mid), out2["state"])  # a second tap
    assert len(source.moves) == 1
    assert http3.sent("answerCallbackQuery") == [{"callback_query_id": "cb1", "text": botcore.STATUS_TEXT["approved"],
                                                  "show_alert": True}]


def test_edit_caps_at_what_the_source_can_spare(source):
    http, out = morning(source)
    state = load_state(out["state"])
    cap = state["routes"]["2"]["lines"][0]["max_qty"]

    h1 = FakeHttp()
    out = go(h1, button("ed:2", card_of(http, 2)), out["state"])
    assert h1.sent()[-1]["text"] == botcore.EDIT_PROMPT
    assert load_state(out["state"])["pending_edit"] == {str(MANAGER): 2}

    h2 = FakeHttp()
    out = go(h2, message(f"1={cap + 50}"), out["state"])
    state = load_state(out["state"])
    rec = state["routes"]["2"]
    assert rec["lines"][0]["qty"] == cap and rec["edited"] is True and rec["status"] == "pending"
    assert state["pending_edit"] == {}
    assert h2.sent("editMessageText")[0]["reply_markup"] == botcore.route_keyboard(2)  # buttons kept
    assert h2.sent()[-1]["text"].endswith(botcore.EDIT_DONE)


def test_bad_edit_and_cancel(source):
    http, out = morning(source)
    out = go(FakeHttp(), button("ed:1", card_of(http, 1)), out["state"])
    h = FakeHttp()
    out = go(h, message("hech narsa"), out["state"])
    assert h.sent()[-1]["text"] == botcore.EDIT_UNCLEAR
    h = FakeHttp()
    out = go(h, message("/bekor"), out["state"])
    assert h.sent()[-1]["text"] == botcore.CANCELLED and load_state(out["state"])["pending_edit"] == {}


def test_reject_and_expire(source):
    http, out = morning(source)
    h = FakeHttp()
    out = go(h, button("no:1", card_of(http, 1)), out["state"])
    assert h.sent("answerCallbackQuery")[0]["text"] == botcore.REJECTED
    assert h.sent("editMessageText")[0]["text"].endswith(botcore.rejected_status("Aziz Karimov"))

    _, out = morning(source, MONDAY + timedelta(days=1), out["state"])  # next morning: open cards expire
    state = load_state(out["state"])
    statuses = {k: r["status"] for k, r in state["routes"].items()}
    assert statuses["1"] == "rejected" and statuses["2"] == "expired"
    assert state["routes"]["2"]["lines"] == [] and state["routes"]["2"]["messages"] == []  # compacted


def test_approved_lines_are_held_back_for_three_days(source):
    http, out = morning(source)
    out = go(FakeHttp(), button("ok:1", card_of(http, 1)), out["state"])
    first = load_state(out["state"])["routes"]["1"]

    def targets_next_morning(days):
        h = FakeHttp()
        o = go(h, {"qoldiq": "daily", "secret": "s3cret"}, out["state"], now=MONDAY + timedelta(days=days))
        new = [r for r in load_state(o["state"])["routes"].values() if r["status"] == "pending"]
        return {(l["product_id"], r["target_id"]) for r in new for l in r["lines"]}

    held = {(l["product_id"], first["target_id"]) for l in first["lines"]}
    assert not held & targets_next_morning(1)
    assert held <= targets_next_morning(4)


def test_stranger_gets_their_chat_id(source):
    h = FakeHttp()
    go(h, message("/takliflar", chat=STRANGER))
    assert h.sent() == [{"chat_id": STRANGER, "text": botcore.deny_text(STRANGER), "parse_mode": "HTML"}]
    h = FakeHttp()
    go(h, button("ok:1", 5, chat=STRANGER))
    assert h.sent("answerCallbackQuery")[0] == {"callback_query_id": "cb1", "text": botcore.NO_ACCESS, "show_alert": True}


def test_question_uses_the_cached_snapshot_and_remembers(source):
    _, out = morning(source, now=datetime(2026, 12, 5, 8, 35))
    assert source.snapshots == 1
    answer = {"model": "openai/gpt-6-luna", "usage": {"prompt_tokens": 10, "completion_tokens": 5},
              "choices": [{"message": {"role": "assistant", "content": "Yakkasaroyda 9 dona."}, "finish_reason": "stop"}]}
    tool = {"model": "openai/gpt-6-luna", "usage": {},
            "choices": [{"message": {"role": "assistant", "content": None, "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "product_stock",
                                                              "arguments": '{"product": "kombinezon 74"}'}}]},
                         "finish_reason": "tool_calls"}]}
    h = FakeHttp(tool, answer)
    out = go(h, message("Kombinezon 74 qayerda bor?"), out["state"], snapshot=out["snapshot"],
             now=datetime(2026, 12, 5, 8, 40))
    assert source.snapshots == 1  # 10 minutes old: the cache answered
    reply = h.sent()[-1]
    assert reply == {"chat_id": MANAGER, "text": "Yakkasaroyda 9 dona.", "reply_markup": botcore.feedback_keyboard(1)}
    assert h.sent("sendChatAction") == [{"chat_id": MANAGER, "action": "typing"}]
    state = load_state(out["state"])
    assert state["history"][str(MANAGER)][-1] == {"role": "assistant", "content": "Yakkasaroyda 9 dona."}
    assert state["qa"][0]["tools"] == ["product_stock"] and state["qa"][0]["err"] is None

    cached = out["snapshot"]
    assert cached  # handed back unchanged, to be written to the data store again

    h = FakeHttp(answer)
    out = go(h, message("Sergelida-chi?"), out["state"], snapshot=cached, now=datetime(2026, 12, 5, 8, 41))
    assert [m["role"] for m in h.model_posts[0]["messages"]] == ["system", "user", "assistant", "user"]

    h = FakeHttp()
    out = go(h, button("fb:1:1", 777), out["state"], snapshot=cached)
    assert load_state(out["state"])["qa"][0]["fb"] == 1
    assert h.sent("editMessageReplyMarkup") == [{"chat_id": MANAGER, "message_id": 777}]

    go(FakeHttp(tool, answer), message("Yana?"), out["state"], snapshot=cached, now=datetime(2026, 12, 5, 9, 0))
    assert source.snapshots == 2  # 30 minutes after the data was taken: fetched again


def test_a_failing_run_still_returns_the_state(source):
    _, out = morning(source)
    h = FakeHttp(telegram_down=True)
    res = run(inputs({"qoldiq": "daily", "secret": "s3cret"}, out["state"]), http=h, now=lambda: MONDAY)
    assert "TelegramError" in res["error"]
    assert load_state(res["state"])["uid"] == load_state(out["state"])["uid"]


def test_broken_inputs_never_raise():
    res = run({"update": "{not json", "state": "also broken", "manager_chat_ids": "x"}, http=FakeHttp())
    assert res["error"] and json.loads(res["state"])["v"] == make_app.STATE_VERSION


def test_weekly_figures_match_the_bots_sqlite_report(demo_snapshot):
    routes = engine.propose(demo_snapshot, Params())
    now = datetime.now().replace(microsecond=0)
    storage = Storage(":memory:")
    ids = storage.save_run("demo", demo_snapshot.taken_at, 60, routes, make_app.fmt.MAX_LINES)
    storage.claim(ids[0])
    storage.approve(ids[0], "A", MoveResult("m", "1", None))
    storage.reject(ids[1], "B")
    storage.set_quantities(ids[2], {1: 0})
    for ms, err in ((1200, None), (3400, "timeout")):
        storage.log_qa(MANAGER, "q", "a", [], ms, 1, 1, err)
    storage.set_feedback(1, 1)

    state = make_app.new_state()
    make_app.save_run(state, routes, 60, now)
    state["routes"]["1"].update(status="approved", decided_at=make_app.iso(now))
    state["routes"]["2"]["status"] = "rejected"
    state["routes"]["3"]["lines"][0]["qty"] = 0
    state["routes"]["3"]["edited"] = True
    state["qa"] = [{"id": 1, "t": make_app.iso(now), "ms": 1200, "err": None, "fb": 1},
                   {"id": 2, "t": make_app.iso(now), "ms": 3400, "err": "timeout", "fb": None}]
    make_app.compact(state, now)  # the report must survive compaction

    until = now + timedelta(seconds=5)
    assert weekly_stats(state, until) == storage.weekly_stats(until)


def test_snapshot_cache_round_trip_with_moysklad_ids(demo_snapshot):
    assert snapshot_from_text(snapshot_to_text(demo_snapshot)) == demo_snapshot

    base = make_app.ENTITY_PREFIX
    snap = make_snapshot([base + "store/s1", base + "store/s2"],
                         {base + "variant/v74": 185_000.0, base + "product/p1": 99_000.0},
                         [(base + "variant/v74", base + "store/s1", 7.0, 0, 0, 50),
                          (base + "variant/v74", base + "store/s2", 0, 18.0, 6.0, None),
                          (base + "product/p1", base + "store/s2", 3.0, 0, 0, 0)])
    text = snapshot_to_text(snap)
    assert '["~variant/v74",' in text  # ids are stored without the long common prefix
    assert snapshot_from_text(text) == snap


def test_config_defaults_and_fallback_off():
    cfg = make_app.Config.from_input({"manager_chat_ids": "1,2", "fallback_model": "off", "model": ""})
    assert cfg.manager_chat_ids == {1, 2} and cfg.fallback_model == "" and cfg.model == "openai/gpt-6-luna"
    assert make_app.Config.from_input({}).fallback_model == "deepseek/deepseek-v4.1-flash-1017"


def test_update_from_split_webhook_fields():
    msg = {"message_id": 7, "chat": {"id": MANAGER}, "text": "/help"}
    assert make_app.parse_update({"message": json.dumps(msg)}) == {"message": msg}
    assert make_app.parse_update({"message": msg, "callback_query": ""}) == {"message": msg}
    assert make_app.parse_update({"qoldiq": "daily", "secret": "s"}) == {"qoldiq": "daily", "secret": "s"}
    assert make_app.parse_update({"update": {"message": msg}}) == {"message": msg}


def test_help_through_split_fields(source):
    h = FakeHttp()
    inp = inputs({}, "")
    inp.update(update="", message={"message_id": 1, "chat": {"id": MANAGER}, "text": "/start"})
    out = run(inp, http=h, now=lambda: MONDAY)
    assert out["error"] == "" and h.sent()[-1]["text"] == make_app.fmt.escape(botcore.HELP)


def test_a_late_button_answer_does_not_stop_the_approval(source):
    http, out = morning(source)

    class LateAnswers(FakeHttp):
        def post(self, url, json=None, headers=None, timeout=None):
            if url.endswith("/answerCallbackQuery"):
                self.tg.append(("answerCallbackQuery", json))
                return Resp(400, {"ok": False, "error_code": 400,
                                  "description": "Bad Request: query is too old and response timeout expired"})
            return super().post(url, json, headers, timeout)

    h = LateAnswers()
    out = go(h, button("ok:1", card_of(http, 1)), out["state"])
    assert len(source.moves) == 1 and load_state(out["state"])["routes"]["1"]["status"] == "approved"
    assert h.sent("editMessageText")  # the cards still show the result
