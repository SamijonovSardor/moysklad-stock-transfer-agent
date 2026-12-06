"""The Telegram bot as one Make Code run per update: the Make version of bot.py.

Make calls run() for every Telegram update (and for the daily schedule ping). Nothing survives
between runs, so what the bot keeps in SQLite and in memory travels in `state`: JSON text kept in
a Make data store record, read before the run and written back after it. The MoySklad snapshot is
cached the same way, in `snapshot`, for 15 minutes, like the bot's Toolbox cache.

Make must process the updates one at a time (scenario setting "Sequential processing"); that is
what makes reading and writing `state` safe without locks.

run() never raises. With sequential processing a failed run stops Make's whole queue, so an error
is reported to the chat and in the output, and the state is still returned.
"""
from __future__ import annotations

import json
import secrets
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime, timedelta, timezone

from . import botcore, engine, fmt
from .agent_http import HttpAgent
from .engine import Line, Params, Route
from .models import Product, Snapshot, Store
from .sheets import HEADER, journal_rows
from .sources.moysklad import BASE_URL, MoySkladSource
from .tg import Telegram
from .tools import Toolbox

TZ = timezone(timedelta(hours=5))  # Tashkent, no daylight saving
STATE_VERSION = 1
KEEP_DAYS = 8  # decisions and questions kept for the weekly report
SNAPSHOT_TTL_S = 900  # as in the bot
SNAPSHOT_CACHE_MAX = 2_000_000  # bytes of JSON; a bigger snapshot is fetched fresh for every question
MEMORY_TURNS = 3  # question/answer pairs remembered per chat, as in the bot
REPLY_RESERVE_S = 2.0  # time kept after the model's answer for sending it
DEFAULT_MODEL = "openai/gpt-6-luna"
DEFAULT_FALLBACK = "deepseek/deepseek-v4.1-flash-1017"
LINE_FIELDS = [f.name for f in fields(Line)]
SHEET_KEYS = ["sana", "hujjat", "qayerdan", "qayerga", "tovar", "artikul", "soni", "tannarx", "summa", "tasdiqladi"]
COMMANDS = {"start", "help", "takliflar", "hisobot", "bekor"}
ENTITY_PREFIX = BASE_URL + "/entity/"

assert len(SHEET_KEYS) == len(HEADER)


@dataclass
class Config:
    telegram_token: str
    moysklad_token: str
    openrouter_api_key: str
    manager_chat_ids: set[int]
    cron_secret: str = ""
    model: str = DEFAULT_MODEL
    fallback_model: str = DEFAULT_FALLBACK
    effort: str = "low"
    moysklad_org_id: str = ""
    time_limit_s: float = 25.0
    workers: int = 4

    @classmethod
    def from_input(cls, inp: dict) -> "Config":
        def text(name: str, default: str = "") -> str:
            value = inp.get(name)
            value = "" if value is None else str(value).strip()
            return value or default  # an empty Make field means the default

        fallback = text("fallback_model", DEFAULT_FALLBACK)
        return cls(
            telegram_token=text("telegram_token"),
            moysklad_token=text("moysklad_token"),
            openrouter_api_key=text("openrouter_api_key"),
            manager_chat_ids={int(x) for x in text("manager_chat_ids").replace(" ", "").split(",") if x},
            cron_secret=text("cron_secret"),
            model=text("model", DEFAULT_MODEL),
            fallback_model="" if fallback.lower() in ("off", "none", "-") else fallback,
            effort=text("effort", "low"),
            moysklad_org_id=text("moysklad_org_id"),
            time_limit_s=float(text("time_limit_s", "25")),
            workers=int(text("workers", "4")),
        )


# --- state ------------------------------------------------------------------------------------

def new_state() -> dict:
    return {
        "v": STATE_VERSION,
        "uid": secrets.token_hex(4),  # makes MoySklad external codes unique to this state
        "next_route": 1,
        "next_qa": 1,
        "routes": {},  # route id -> proposal record (what the bot keeps in the routes/lines tables)
        "pending_edit": {},  # chat id -> route id waiting for "1=4 3=0"
        "history": {},  # chat id -> last question/answer messages
        "qa": [],  # questions asked: numbers for the weekly report, no text
        "org_id": "",
        "commands_set": False,
    }


def load_state(raw) -> dict:
    data = raw if isinstance(raw, dict) else json.loads(raw) if raw else None
    if not data or data.get("v") != STATE_VERSION:
        return new_state()
    state = new_state()
    state.update(data)
    return state


def dump_state(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def route_of(rec: dict) -> Route:
    lines = [Line(**{k: line[k] for k in LINE_FIELDS}) for line in rec["lines"]]
    return Route(rec["source_id"], rec["source_name"], rec["target_id"], rec["target_name"], lines)


def save_run(state: dict, routes: list[Route], window_long: int, now: datetime) -> list[int]:
    """Store a new run. Older proposals still waiting become 'expired': stock has changed."""
    for rec in state["routes"].values():
        if rec["status"] == "pending":
            rec["status"] = "expired"
    ids = []
    for r in routes:
        rid = state["next_route"]
        state["next_route"] += 1
        state["routes"][str(rid)] = {
            "id": rid, "run_at": iso(now), "status": "pending", "edited": False,
            "source_id": r.source_id, "source_name": r.source_name,
            "target_id": r.target_id, "target_name": r.target_name,
            "window_long": window_long,
            "lines": [asdict(line) for line in r.lines[:fmt.MAX_LINES]],
            "messages": [],
        }
        ids.append(rid)
    return ids


def recently_approved(state: dict, now: datetime, days: int) -> set[tuple[str, str]]:
    """(product_id, target store) of transfers approved in the last `days` days."""
    since = iso(now - timedelta(days=days))
    return {(line["product_id"], rec["target_id"])
            for rec in state["routes"].values()
            if rec["status"] == "approved" and (rec.get("decided_at") or "") >= since
            for line in rec["lines"] if line["qty"] > 0}


def weekly_stats(state: dict, until: datetime, days: int = 7) -> dict:
    """The same figures as Storage.weekly_stats, from the state."""
    since = until - timedelta(days=days)
    lo, hi = iso(since), iso(until)
    routes = [r for r in state["routes"].values() if lo <= r["run_at"] <= hi]
    count = {s: 0 for s in ("approved", "rejected", "expired", "pending")}
    qty = value = 0.0
    for r in routes:
        status = "pending" if r["status"] == "approving" else r["status"]
        count[status] += 1
        if status == "approved":
            for line in r["lines"]:
                qty += line["qty"]
                value += line["qty"] * line["unit_cost"]
    qa = [q for q in state["qa"] if lo <= q["t"] <= hi]
    return {
        "since": since.strftime("%d.%m"),
        "until": until.strftime("%d.%m"),
        "routes_total": len(routes),
        **count,
        "edited": sum(1 for r in routes if r["edited"]),
        "approved_qty": qty,
        "approved_value": value,
        "questions": len(qa),
        "thumbs_up": sum(1 for q in qa if q.get("fb") == 1),
        "thumbs_down": sum(1 for q in qa if q.get("fb") == -1),
        "avg_latency_s": (sum(q["ms"] for q in qa) / len(qa) / 1000) if qa else 0,
        "errors": sum(1 for q in qa if q.get("err")),
    }


def compact(state: dict, now: datetime) -> None:
    """Keeps the state small: old records go, decided proposals keep only what the report needs."""
    cutoff = iso(now - timedelta(days=KEEP_DAYS))
    for key, rec in list(state["routes"].items()):
        if rec["status"] in ("pending", "approving"):
            continue
        if rec["run_at"] < cutoff:
            del state["routes"][key]
            continue
        rec["messages"] = []
        if rec["status"] == "approved":
            rec["lines"] = [{"product_id": l["product_id"], "qty": l["qty"], "unit_cost": l["unit_cost"]}
                            for l in rec["lines"] if l["qty"] > 0]
        else:
            rec["lines"] = []
    state["qa"] = [q for q in state["qa"] if q["t"] >= cutoff]
    for chat, msgs in state["history"].items():
        state["history"][chat] = msgs[-MEMORY_TURNS * 2:]


# --- snapshot cache ---------------------------------------------------------------------------

def _short(id_: str) -> str:
    return "~" + id_[len(ENTITY_PREFIX):] if id_.startswith(ENTITY_PREFIX) else id_


def _long(id_: str) -> str:
    return ENTITY_PREFIX + id_[1:] if id_.startswith("~") else id_


def snapshot_to_text(snap: Snapshot) -> str:
    stores = list(snap.stores.values())
    products = list(snap.products.values())
    si = {s.id: i for i, s in enumerate(stores)}
    pi = {p.id: i for i, p in enumerate(products)}
    rows = [[pi[pid], si[sid], snap.stock.get(key), snap.stock_days.get(key),
             snap.sold_long.get(key), snap.sold_short.get(key)]
            for key in sorted(snap.keys()) for pid, sid in [key] if pid in pi and sid in si]
    return json.dumps({
        "t": iso(snap.taken_at), "wl": snap.window_long, "ws": snap.window_short,
        "stores": [[_short(s.id), s.name] for s in stores],
        "products": [[_short(p.id), p.name, p.article, p.category, p.unit_cost] for p in products],
        "rows": rows,
    }, ensure_ascii=False, separators=(",", ":"))


def snapshot_from_text(text: str) -> Snapshot:
    d = json.loads(text)
    stores = [Store(_long(i), n) for i, n in d["stores"]]
    products = [Product(_long(i), n, a, c, u) for i, n, a, c, u in d["products"]]
    snap = Snapshot(taken_at=datetime.fromisoformat(d["t"]), window_long=d["wl"], window_short=d["ws"],
                    stores={s.id: s for s in stores}, products={p.id: p for p in products})
    for p, s, stock, days, sold_long, sold_short in d["rows"]:
        key = (products[p].id, stores[s].id)
        for target, value in ((snap.stock, stock), (snap.stock_days, days),
                              (snap.sold_long, sold_long), (snap.sold_short, sold_short)):
            if value is not None:
                target[key] = value
    return snap


# --- one run ----------------------------------------------------------------------------------

def tashkent_now() -> datetime:
    return datetime.now(TZ).replace(tzinfo=None, microsecond=0)


class Run:
    def __init__(self, cfg: Config, state: dict, snapshot_text: str, http, now=tashkent_now,
                 clock=time.monotonic, started: float | None = None):
        self.cfg = cfg
        self.state = state
        self.snapshot_text = snapshot_text or ""
        self.http = http
        self.now = now
        self.clock = clock
        self.deadline = (clock() if started is None else started) + cfg.time_limit_s
        self.tg = Telegram(cfg.telegram_token, http, self.deadline, clock)
        self.params = Params()
        self.sheet_rows: list[dict] = []
        self.notes: list[str] = []

    def note(self, text: str) -> None:
        self.notes.append(text)

    # data

    def source(self) -> MoySkladSource:
        if not self.cfg.moysklad_token:
            raise RuntimeError("moysklad_token is empty")
        return MoySkladSource(self.cfg.moysklad_token, org_id=self.state["org_id"] or self.cfg.moysklad_org_id,
                              client=self.http, workers=self.cfg.workers, deadline=self.deadline,
                              now=self.now, clock=self.clock)

    def snapshot(self, refresh: bool = False) -> Snapshot:
        if not refresh and self.snapshot_text:
            try:
                snap = snapshot_from_text(self.snapshot_text)
                if (self.now() - snap.taken_at).total_seconds() < SNAPSHOT_TTL_S:
                    return snap
            except (ValueError, KeyError, TypeError, IndexError):
                self.note("snapshot cache unreadable, fetching")
        started = self.clock()
        snap = self.source().snapshot()
        text = snapshot_to_text(snap)
        size = len(text.encode())
        self.snapshot_text = text if size <= SNAPSHOT_CACHE_MAX else ""
        self.note(f"snapshot: {len(snap.stores)} stores, {len(snap.products)} products, "
                  f"{self.clock() - started:.1f} s, {size // 1024} KB{'' if self.snapshot_text else ' (too big to cache)'}")
        return snap

    # proposals

    def send_proposals(self, chat_ids) -> int:
        snap = self.snapshot(refresh=True)
        now = self.now()
        routes = engine.propose(snap, self.params)
        routes = engine.without(routes, recently_approved(self.state, now, botcore.APPROVED_HOLD_DAYS))
        routes = routes[:botcore.MAX_ROUTES]
        ids = save_run(self.state, routes, snap.window_long, now)
        header = fmt.run_header(routes, snap.taken_at.strftime("%d.%m.%Y %H:%M"))
        for chat_id in chat_ids:
            self.tg.send(chat_id, header)
            for rid in ids:
                rec = self.state["routes"][str(rid)]
                mid = self.tg.send(chat_id, fmt.route_text(route_of(rec), rec["window_long"]),
                                   botcore.route_keyboard(rid))
                rec["messages"].append([chat_id, mid])
        self.note(f"proposals: {len(ids)} routes to {len(list(chat_ids))} chat(s)")
        return len(ids)

    def refresh_cards(self, rec: dict, status: str = "", buttons: bool = False) -> None:
        text = fmt.route_text(route_of(rec), rec["window_long"], status)
        for chat_id, message_id in rec["messages"]:
            try:
                self.tg.edit(chat_id, message_id, text, botcore.route_keyboard(rec["id"]) if buttons else None)
            except Exception as e:  # message deleted etc.
                self.note(f"could not edit card {rec['id']} in {chat_id}: {e}")

    def weekly_text(self) -> str:
        return fmt.weekly_text(weekly_stats(self.state, self.now()))

    # messages

    def allowed(self, chat_id: int) -> bool:
        return chat_id in self.cfg.manager_chat_ids

    def deny(self, chat_id: int) -> bool:
        if self.allowed(chat_id):
            return False
        self.tg.send(chat_id, botcore.deny_text(chat_id))
        self.note(f"chat {chat_id} is not in manager_chat_ids")
        return True

    def on_message(self, msg: dict) -> None:
        chat_id = msg["chat"]["id"]
        text = msg.get("text") or ""
        word = text.split()[0] if text.split() else ""
        command = word[1:].split("@")[0].lower() if word.startswith("/") else None

        if command in COMMANDS:
            if self.deny(chat_id):
                return
            self.note(f"/{command} from {chat_id}")
            if command in ("start", "help"):
                self.tg.send(chat_id, fmt.escape(botcore.HELP))
            elif command == "takliflar":
                self.tg.typing(chat_id)
                try:
                    self.send_proposals([chat_id])
                except Exception as e:
                    self.note(f"proposals failed: {type(e).__name__}: {e}")
                    self.tg.send(chat_id, botcore.data_failed(str(e)))
            elif command == "hisobot":
                self.tg.send(chat_id, self.weekly_text())
            elif command == "bekor":
                self.state["pending_edit"].pop(str(chat_id), None)
                self.tg.send(chat_id, botcore.CANCELLED)
            return

        if self.deny(chat_id):
            return
        pending = self.state["pending_edit"].get(str(chat_id))
        if pending is not None:
            return self.apply_edit(chat_id, text, pending)
        if text.startswith("/"):
            self.tg.send(chat_id, botcore.UNKNOWN_COMMAND)
            return
        self.question(chat_id, text)

    def question(self, chat_id: int, text: str) -> None:
        self.tg.typing(chat_id)
        toolbox = Toolbox(lambda: self.snapshot(), self.params, ttl_s=10 ** 9)
        agent = HttpAgent(toolbox, self.cfg.model, self.cfg.fallback_model, self.cfg.effort,
                          self.cfg.openrouter_api_key, self.http, deadline=self.deadline - REPLY_RESERVE_S,
                          clock=self.clock)
        history = self.state["history"].get(str(chat_id), [])
        reply = agent.answer(text, history)
        qa_id = self.state["next_qa"]
        self.state["next_qa"] += 1
        self.state["qa"].append({
            "id": qa_id, "t": iso(self.now()), "chat": chat_id, "ms": reply.latency_ms,
            "err": (reply.error or "")[:200] or None, "fb": None, "model": reply.model,
            "tools": reply.tools_used, "tin": reply.input_tokens, "tout": reply.output_tokens,
        })
        if reply.error is None:
            history = (history + [{"role": "user", "content": text},
                                  {"role": "assistant", "content": reply.text}])[-MEMORY_TURNS * 2:]
            self.state["history"][str(chat_id)] = history
        self.note(f"question from {chat_id}: model={reply.model} tools={','.join(reply.tools_used) or '-'} "
                  f"{reply.latency_ms} ms tokens={reply.input_tokens}/{reply.output_tokens}"
                  f"{' error=' + reply.error if reply.error else ''}")
        self.tg.send(chat_id, reply.text[:4000], botcore.feedback_keyboard(qa_id), html=False)

    def apply_edit(self, chat_id: int, text: str, route_id: int) -> None:
        if fmt.parse_edit(text) is None:
            self.tg.send(chat_id, botcore.EDIT_UNCLEAR)
            return
        rec = self.state["routes"].get(str(route_id))
        if rec is None or rec["status"] != "pending":
            self.state["pending_edit"].pop(str(chat_id), None)
            self.tg.send(chat_id, botcore.STATUS_TEXT.get(rec["status"] if rec else "", botcore.NOT_FOUND))
            return
        error, changes, notes = botcore.check_edit(text, route_of(rec).lines)
        if error:
            self.tg.send(chat_id, error)
            return
        for n, qty in changes.items():
            rec["lines"][n - 1]["qty"] = qty
        rec["edited"] = True
        self.state["pending_edit"].pop(str(chat_id), None)
        self.note(f"route {route_id} edited: {changes}")
        self.refresh_cards(rec, botcore.EDITED_STATUS, buttons=True)
        self.tg.send(chat_id, "\n".join(notes + [botcore.EDIT_DONE]))

    # buttons

    def on_callback(self, cb: dict) -> None:
        data = cb.get("data") or ""
        kind, _, rest = data.partition(":")
        message = cb.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        if kind == "fb":
            qa_id, value = rest.split(":")
            for q in self.state["qa"]:
                if q["id"] == int(qa_id):
                    q["fb"] = int(value)
            self.tg.answer_callback(cb["id"], botcore.THANKS)
            try:
                self.tg.remove_keyboard(chat_id, message["message_id"])
            except Exception:
                pass
            return
        if kind not in ("ok", "no", "ed"):
            self.tg.answer_callback(cb["id"])
            return
        if chat_id is None or not self.allowed(chat_id):
            self.tg.answer_callback(cb["id"], botcore.NO_ACCESS, alert=True)
            return
        route_id = int(rest)
        rec = self.state["routes"].get(str(route_id))
        if rec is None:
            self.tg.answer_callback(cb["id"], botcore.NOT_FOUND, alert=True)
            return
        if rec["status"] != "pending":
            self.tg.answer_callback(cb["id"], botcore.STATUS_TEXT.get(rec["status"], rec["status"]), alert=True)
            return
        by = botcore.full_name(cb.get("from") or {})
        if kind == "ok":
            self.approve(cb["id"], chat_id, rec, by)
        elif kind == "no":
            rec.update(status="rejected", decided_at=iso(self.now()), decided_by=by)
            self.note(f"route {route_id} rejected by {by}")
            self.tg.answer_callback(cb["id"], botcore.REJECTED)
            self.refresh_cards(rec, botcore.rejected_status(by))
        else:
            self.state["pending_edit"][str(chat_id)] = route_id
            self.tg.answer_callback(cb["id"])
            self.tg.send(chat_id, botcore.EDIT_PROMPT)

    def approve(self, callback_id: str, chat_id: int, rec: dict, by: str) -> None:
        lines = [(l["product_id"], l["qty"]) for l in rec["lines"] if l["qty"] > 0]
        if not lines:
            self.tg.answer_callback(callback_id, botcore.ALL_ZERO, alert=True)
            return
        self.tg.answer_callback(callback_id, botcore.CREATING)
        try:
            source = self.source()
            # The external code makes a repeated tap after a cut-off run return the same document.
            move = source.create_move(rec["source_id"], rec["target_id"], lines,
                                      botcore.move_comment(rec["id"], by),
                                      external_code=f"qoldiq-{self.state['uid']}-{rec['id']}")
            self.state["org_id"] = source.org_id
        except Exception as e:
            self.note(f"create_move for route {rec['id']} failed: {type(e).__name__}: {e}")
            self.tg.send(chat_id, botcore.move_failed(str(e)))
            return
        rec.update(status="approved", decided_at=iso(self.now()), decided_by=by,
                   move_id=move.id, move_name=move.name, move_link=move.link)
        self.note(f"route {rec['id']} approved by {by}: move {move.name}")
        self.sheet_rows += [dict(zip(SHEET_KEYS, row))
                            for row in journal_rows(route_of(rec), move.name, by, self.now())]
        self.refresh_cards(rec, botcore.approved_status(by, move.name, move.link))

    # schedule

    def on_schedule(self, ping: dict) -> None:
        if not self.cfg.cron_secret or ping.get("secret") != self.cfg.cron_secret:
            self.note("schedule ping with a wrong secret: ignored")
            return
        chats = sorted(self.cfg.manager_chat_ids)
        kind = ping.get("qoldiq")
        if kind == "daily":
            try:
                self.send_proposals(chats)
            except Exception as e:
                self.note(f"scheduled proposals failed: {type(e).__name__}: {e}")
                for chat_id in chats:
                    self.tg.send(chat_id, botcore.data_failed(str(e)))
            if self.now().weekday() == 0:  # Monday: last week's quality report
                text = self.weekly_text()
                for chat_id in chats:
                    self.tg.send(chat_id, text)
        elif kind == "hisobot":
            text = self.weekly_text()
            for chat_id in chats:
                self.tg.send(chat_id, text)
        else:
            self.note(f"unknown schedule ping {kind!r}")

    def handle(self, update: dict) -> None:
        if not self.state["commands_set"] and self.cfg.telegram_token:
            try:
                self.tg.set_commands(botcore.COMMANDS)
                self.state["commands_set"] = True
            except Exception as e:
                self.note(f"setMyCommands failed: {e}")
        if "qoldiq" in update:
            return self.on_schedule(update)
        if "callback_query" in update:
            return self.on_callback(update["callback_query"])
        msg = update.get("message")
        if msg and msg.get("text") is not None:
            return self.on_message(msg)
        self.note("update without text or buttons: ignored")


def _session(workers: int):
    import requests
    from requests.adapters import HTTPAdapter

    session = requests.Session()
    session.mount("https://", HTTPAdapter(pool_connections=4, pool_maxsize=max(4, workers)))
    return session


UPDATE_PARTS = ("message", "callback_query", "qoldiq", "secret")


def parse_update(inp: dict) -> dict:
    """The update as one JSON text (webhook with JSON pass-through) or a dict; or, when the
    webhook splits it into fields, from separate inputs message / callback_query / qoldiq / secret."""
    raw = inp.get("update")
    if raw:
        return raw if isinstance(raw, dict) else json.loads(raw)
    update = {}
    for key in UPDATE_PARTS:
        value = inp.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, str) and value.lstrip().startswith("{"):
            value = json.loads(value)
        update[key] = value
    return update


def _chat_of(update: dict):
    msg = update.get("message") or (update.get("callback_query") or {}).get("message") or {}
    return (msg.get("chat") or {}).get("id")


def run(inp: dict, http=None, now=tashkent_now, clock=time.monotonic) -> dict:
    """One Make Code run. inp: the module's inputs. Returns the module's outputs:
    state and snapshot (written back to the data store), sheet_rows (approved lines for an
    optional Google Sheets step), log (what happened) and error (empty when all went well)."""
    started = clock()
    notes, error = [], ""
    try:
        state = load_state(inp.get("state"))
    except (ValueError, TypeError) as e:
        notes.append(f"state unreadable, starting fresh: {e}")
        state = new_state()
    out = {"snapshot": str(inp.get("snapshot") or ""), "sheet_rows": []}
    r = None
    try:
        cfg = Config.from_input(inp)
        r = Run(cfg, state, out["snapshot"], http if http is not None else _session(cfg.workers),
                now=now, clock=clock, started=started)
        update = parse_update(inp)
        try:
            r.handle(update)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            chat_id = _chat_of(update)
            if chat_id is not None and r.allowed(chat_id):
                try:
                    r.tg.send(chat_id, f"Kechirasiz, xatolik yuz berdi: {fmt.escape(error)[:300]}")
                except Exception:
                    pass
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
    if r is not None:
        notes += r.notes
        out["snapshot"] = r.snapshot_text
        out["sheet_rows"] = r.sheet_rows
    try:
        compact(state, now())
    except Exception as e:  # never lose the state over housekeeping
        notes.append(f"compact failed: {e}")
    out.update(state=dump_state(state), log="\n".join(notes), error=error,
               seconds=round(clock() - started, 2))
    return out
