"""make/qoldiq_make.py itself, run the way Make runs it: wrapped in a function, `input` given,
the result taken from a top-level return, `requests` as the only HTTP library. Here `requests`
is a fake that answers for MoySklad and Telegram, so the whole path runs with no network.
"""
import importlib.util
import json
import sys
import textwrap
import types
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

ROOT = Path(__file__).resolve().parent.parent
BUNDLES = [ROOT / "make" / "qoldiq_make.py", ROOT / "make" / "qoldiq_make_min.py"]
MS = "https://api.moysklad.ru/api/remap/1.2"
S1, S2 = f"{MS}/entity/store/s1", f"{MS}/entity/store/s2"
KZ74 = f"{MS}/entity/variant/v74"


class Resp:
    def __init__(self, status, data, headers=None):
        self.status_code = status
        self._data = data
        self.headers = headers or {}
        self.text = json.dumps(data)
        self.content = self.text.encode()

    def json(self):
        return self._data


class FakeRequestsSession:
    """What requests.Session would get from MoySklad and Telegram, plus a record of the calls."""

    def __init__(self):
        self.ms_calls, self.tg_calls, self.moves, self.mounted = [], [], [], False
        self.busy_once = True
        self.next_message = 40

    def mount(self, prefix, adapter):
        self.mounted = True

    # MoySklad
    def request(self, method, url, params=None, json=None, headers=None, timeout=None):
        assert headers["Authorization"] == "Bearer MS-TOKEN" and headers["Accept-Encoding"] == "gzip"
        assert 0 < timeout <= 60
        path = urlsplit(url).path.removeprefix("/api/remap/1.2")
        q = dict(params or {})
        self.ms_calls.append((method, path, q))
        if path == "/report/stock/all" and self.busy_once:  # MoySklad says "too many requests" once
            self.busy_once = False
            return Resp(429, {}, {"X-Lognex-Retry-After": "10"})
        if path == "/entity/store":
            return self.page([{"meta": {"href": S1}, "name": "Chilonzor"}, {"meta": {"href": S2}, "name": "Sergeli"}])
        if path == "/report/stock/all":
            store = q["filter"].split(";")[0].removeprefix("store=")
            row = ({"stock": 7.0, "stockDays": 50} if store == S1 else {"stock": 1.0, "stockDays": 3})
            return self.page([{"meta": {"href": KZ74 + "?expand=product", "type": "variant"},
                               "name": "Kombinezon qishki (74)", "article": "KZQ", "price": 18_500_000, **row}])
        if path == "/report/profit/byvariant":
            if q["filter"] != f"store={S2}":
                return self.page([])
            days = (datetime.fromisoformat(q["momentTo"]) - datetime.fromisoformat(q["momentFrom"])).days
            return self.page([{"assortment": {"meta": {"href": KZ74, "type": "variant"}, "name": "Kombinezon qishki (74)"},
                               "sellQuantity": 20 if days == 60 else 6, "returnQuantity": 2 if days == 60 else 0}])
        if path == "/entity/organization":
            return self.page([{"id": "org1", "meta": {"href": f"{MS}/entity/organization/org1"}}])
        if path == "/entity/move" and method == "GET":
            code = q["filter"].removeprefix("externalCode=")
            return self.page([m for m in self.moves if m["externalCode"] == code])
        if path == "/entity/move" and method == "POST":
            doc = {**json, "id": f"m{len(self.moves) + 1}", "name": f"0004{len(self.moves) + 1}",
                   "meta": {"uuidHref": f"https://online.moysklad.ru/app/#move/edit?id=m{len(self.moves) + 1}"}}
            self.moves.append(doc)
            return Resp(200, doc)
        return Resp(404, {"errors": [{"error": f"no route {path}"}]})

    @staticmethod
    def page(rows):
        return Resp(200, {"meta": {"size": len(rows)}, "rows": rows})

    # Telegram
    def post(self, url, json=None, headers=None, timeout=None):
        assert url.startswith("https://api.telegram.org/botTG-TOKEN/")
        method = url.rsplit("/", 1)[1]
        self.tg_calls.append((method, json))
        if method == "sendMessage":
            self.next_message += 1
            return Resp(200, {"ok": True, "result": {"message_id": self.next_message}})
        return Resp(200, {"ok": True, "result": True})


@pytest.fixture
def fake_requests(monkeypatch):
    session = FakeRequestsSession()
    requests = types.ModuleType("requests")
    adapters = types.ModuleType("requests.adapters")
    adapters.HTTPAdapter = lambda **kw: object()
    requests.adapters = adapters
    requests.Session = lambda: session
    monkeypatch.setitem(sys.modules, "requests", requests)
    monkeypatch.setitem(sys.modules, "requests.adapters", adapters)
    return session


@pytest.fixture
def isolated_qoldiq():
    """The bundle installs its own qoldiq modules; put the real ones back afterwards."""
    ours = lambda name: name == "qoldiq" or name.startswith("qoldiq.")  # noqa: E731
    saved = {k: v for k, v in sys.modules.items() if ours(k)}
    yield
    for k in [k for k in sys.modules if ours(k)]:
        del sys.modules[k]
    sys.modules.update(saved)


def run_bundle(path: Path, inp: dict) -> dict:
    """Wrap the script in a function the way a runner with top-level `return` must, then call it."""
    wrapped = "def make_code(input):\n" + textwrap.indent(path.read_text(encoding="utf-8"), "    ")
    namespace = {}
    exec(compile(wrapped, str(path), "exec"), namespace)
    return namespace["make_code"](inp)


def inputs(update, state=""):
    return {"update": json.dumps(update), "state": state, "snapshot": "", "telegram_token": "TG-TOKEN",
            "moysklad_token": "MS-TOKEN", "openrouter_api_key": "", "manager_chat_ids": "111",
            "cron_secret": "s3cret", "workers": "3"}


def test_bundle_is_up_to_date():
    spec = importlib.util.spec_from_file_location("make_build", ROOT / "make" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    for path, packed in zip(BUNDLES, (False, True)):
        assert path.read_text(encoding="utf-8") == build.build(packed), "run: python make/build.py"


@pytest.mark.parametrize("bundle", BUNDLES, ids=lambda p: p.name)
def test_bundle_runs_end_to_end_like_make(bundle, fake_requests, isolated_qoldiq, monkeypatch):
    from qoldiq import prompt as real_prompt

    monkeypatch.setattr("time.sleep", lambda s: None)  # the 429 retry waits 10 ms; skip it anyway
    out = run_bundle(bundle, inputs({"qoldiq": "daily", "secret": "s3cret"}))
    assert out["error"] == "", out["log"]
    assert sys.modules["qoldiq.prompt"].SYSTEM == real_prompt.SYSTEM  # embedded text came back exactly
    assert sys.modules["qoldiq.make_app"].__file__ == "<qoldiq.make_app>"
    assert fake_requests.mounted

    stock_calls = [c for c in fake_requests.ms_calls if c[1] == "/report/stock/all"]
    assert len(stock_calls) == 3  # two stores + the retried 429
    sends = [p for m, p in fake_requests.tg_calls if m == "sendMessage"]
    assert "1 ta yo'nalish, 7 dona" in sends[0]["text"]
    card = sends[1]
    assert card["text"].startswith("<b>Chilonzor → Sergeli</b>\n7 dona · 1 295 000 so'mlik tovar")
    assert card["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "ok:1"

    approve = {"callback_query": {"id": "cb", "data": "ok:1", "from": {"first_name": "Aziz"},
                                  "message": {"message_id": 42, "chat": {"id": 111}}}}
    out2 = run_bundle(bundle, inputs(approve, out["state"]))
    assert out2["error"] == "", out2["log"]
    (move,) = fake_requests.moves
    assert move["applicable"] is False and move["externalCode"].endswith("-1")
    assert move["positions"] == [{"quantity": 7, "assortment": {"meta": {"href": KZ74, "type": "variant",
                                                                          "mediaType": "application/json"}}}]
    assert out2["sheet_rows"][0]["soni"] == 7

    # The same tap again after a run that was cut off before its state was saved:
    out3 = run_bundle(bundle, inputs(approve, out["state"]))
    assert out3["error"] == "" and len(fake_requests.moves) == 1  # found by external code, no second document
    assert "00041" in [p for m, p in fake_requests.tg_calls if m == "editMessageText"][-1]["text"]
