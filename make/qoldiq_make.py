# Qoldiq agenti: Make "Make Code > Run code" moduli uchun skript (Python 3.12).
# Bu faylni make/build.py yig'adi. Qo'lda o'zgartirmang: kod qoldiq/ papkasida o'zgartiriladi,
# testlardan o'tadi va qayta yig'iladi. Ichida botning o'sha modullari matn sifatida turibdi.
# Build: e2a3cf76e0f7
import base64
import sys
import textwrap
import types
import zlib

BUILD = "e2a3cf76e0f7"
PACKED = False

_MODULES = [
    ('qoldiq', True, r'''
"""Qoldiq agenti: transfers stock between a retail chain's branches before anyone buys more."""
'''),
    ('qoldiq.models', False, r'''
"""Data the agent works on: one snapshot of stock and sales across all branches."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

Key = tuple[str, str]  # (product_id, store_id)


@dataclass(frozen=True)
class Store:
    id: str
    name: str


@dataclass(frozen=True)
class Product:
    id: str
    name: str
    article: str = ""
    category: str = ""
    unit_cost: float = 0.0  # so'm, average cost price


@dataclass
class Snapshot:
    """Stock now and sales over two windows, per product per store."""

    taken_at: datetime
    window_long: int  # days, e.g. 60
    window_short: int  # days, e.g. 14
    stores: dict[str, Store]
    products: dict[str, Product]
    stock: dict[Key, float] = field(default_factory=dict)
    stock_days: dict[Key, int] = field(default_factory=dict)  # days the goods have sat in that store
    sold_long: dict[Key, float] = field(default_factory=dict)
    sold_short: dict[Key, float] = field(default_factory=dict)

    def keys(self) -> set[Key]:
        return set(self.stock) | set(self.sold_long) | set(self.sold_short)


@dataclass(frozen=True)
class MoveResult:
    """A transfer document created in the accounting system."""

    id: str
    name: str
    link: str | None = None
'''),
    ('qoldiq.engine', False, r'''
"""Finds goods stuck in one branch and running out in another, and pairs them into transfers.

All numbers are computed here, in plain Python. The language model never calculates
quantities; it only reads what these functions return.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field

from .models import Key, Snapshot


@dataclass(frozen=True)
class Params:
    min_cover_days: float = 7  # a branch with less stock than this many days of sales is running out
    target_cover_days: float = 21  # a transfer fills the receiving branch up to this many days
    surplus_cover_days: float = 60  # more stock than this many days of sales is surplus
    keep_cover_days: float = 30  # a sending branch keeps this many days of its own sales
    dead_days: int = 45  # unsold for the whole window and sitting at least this long = dead stock
    min_line_qty: int = 2  # lines below this quantity are dropped...
    min_line_value: float = 200_000  # ...unless worth at least this many so'm


@dataclass(frozen=True)
class Position:
    """One product in one store, with the figures every rule below uses."""

    product_id: str
    store_id: str
    stock: float
    sold_long: float
    sold_short: float
    rate: float  # units per day
    stock_days: int | None

    @property
    def cover(self) -> float:
        """Days the current stock lasts at the current rate (inf when nothing sells)."""
        if self.rate <= 0:
            return math.inf
        return max(self.stock, 0) / self.rate


def daily_rate(sold_long: float, sold_short: float, window_long: int, window_short: int) -> float:
    """The higher of the long and the short average.

    Taking the higher one means stock is never taken away from a branch where a product
    has just started selling, and a branch that sells faster lately gets enough.
    """
    long_rate = sold_long / window_long if window_long else 0.0
    short_rate = sold_short / window_short if window_short else 0.0
    return max(long_rate, short_rate, 0.0)


def positions(snap: Snapshot) -> dict[Key, Position]:
    out: dict[Key, Position] = {}
    for key in sorted(snap.keys()):  # sorted: the same data always gives the same proposals
        pid, sid = key
        if pid not in snap.products or sid not in snap.stores:
            continue
        sl = snap.sold_long.get(key, 0.0)
        ss = snap.sold_short.get(key, 0.0)
        out[key] = Position(
            product_id=pid,
            store_id=sid,
            stock=snap.stock.get(key, 0.0),
            sold_long=sl,
            sold_short=ss,
            rate=daily_rate(sl, ss, snap.window_long, snap.window_short),
            stock_days=snap.stock_days.get(key),
        )
    return out


def is_dead(pos: Position, p: Params) -> bool:
    """Nothing sold over the whole window and the goods are not a fresh arrival."""
    return pos.stock > 0 and pos.rate == 0 and pos.stock_days is not None and pos.stock_days >= p.dead_days


def surplus_qty(pos: Position, p: Params) -> int:
    """Whole units this store can give away without running short itself."""
    if pos.stock <= 0:
        return 0
    if pos.rate == 0:
        return int(math.floor(pos.stock)) if is_dead(pos, p) else 0
    if pos.cover > p.surplus_cover_days:
        keep = math.ceil(p.keep_cover_days * pos.rate)
        return max(0, int(math.floor(pos.stock - keep)))
    return 0


def need_qty(pos: Position, p: Params) -> int:
    """Whole units this store needs to reach the target cover, if it is running out."""
    if pos.rate <= 0 or pos.cover >= p.min_cover_days:
        return 0
    return max(0, math.ceil(p.target_cover_days * pos.rate - max(pos.stock, 0)))


@dataclass
class Line:
    product_id: str
    product_name: str
    article: str
    qty: int
    unit_cost: float
    max_qty: int  # what the sending store can spare in total for this line
    target_stock: float
    target_rate: float
    source_stock: float
    source_rate: float
    source_sold_long: float
    source_stock_days: int | None

    @property
    def value(self) -> float:
        return self.qty * self.unit_cost


@dataclass
class Route:
    """All transfers from one store to another: one transfer document."""

    source_id: str
    source_name: str
    target_id: str
    target_name: str
    lines: list[Line] = field(default_factory=list)

    @property
    def total_value(self) -> float:
        return sum(line.value for line in self.lines)

    @property
    def total_qty(self) -> int:
        return sum(line.qty for line in self.lines)


def propose(snap: Snapshot, p: Params = Params()) -> list[Route]:
    """Transfer proposals grouped into routes, most valuable first."""
    pos = positions(snap)
    by_product: dict[str, list[Position]] = defaultdict(list)
    for ps in pos.values():
        by_product[ps.product_id].append(ps)

    routes: dict[tuple[str, str], Route] = {}
    for pid, plist in by_product.items():
        product = snap.products[pid]
        sources = [[ps, surplus_qty(ps, p)] for ps in plist]
        sources = [s for s in sources if s[1] > 0]
        targets = [(ps, need_qty(ps, p)) for ps in plist]
        targets = [t for t in targets if t[1] > 0]
        if not sources or not targets:
            continue
        # Dead stock leaves first, then the biggest surplus.
        sources.sort(key=lambda s: (s[0].rate > 0, -s[1]))
        # The branch that runs out soonest gets served first.
        targets.sort(key=lambda t: (t[0].cover, -t[0].rate))

        made: list[tuple[list, Line]] = []
        for tps, need in targets:
            remaining = need
            for src in sources:
                sps, avail = src
                if remaining <= 0:
                    break
                if avail <= 0 or sps.store_id == tps.store_id:
                    continue
                qty = min(avail, remaining)
                if qty < p.min_line_qty and qty * product.unit_cost < p.min_line_value:
                    continue
                line = Line(
                    product_id=pid,
                    product_name=product.name,
                    article=product.article,
                    qty=qty,
                    unit_cost=product.unit_cost,
                    max_qty=qty,
                    target_stock=tps.stock,
                    target_rate=tps.rate,
                    source_stock=sps.stock,
                    source_rate=sps.rate,
                    source_sold_long=sps.sold_long,
                    source_stock_days=sps.stock_days,
                )
                src[1] -= qty
                remaining -= qty
                made.append((src, line))
                key = (sps.store_id, tps.store_id)
                if key not in routes:
                    routes[key] = Route(
                        source_id=sps.store_id,
                        source_name=snap.stores[sps.store_id].name,
                        target_id=tps.store_id,
                        target_name=snap.stores[tps.store_id].name,
                    )
                routes[key].lines.append(line)
        # A line may be raised later by hand up to what its source still has left.
        for src, line in made:
            line.max_qty = line.qty + src[1]

    out = list(routes.values())
    for route in out:
        route.lines.sort(key=lambda line: -line.value)
    out.sort(key=lambda r: -r.total_value)
    return out


def without(routes: list[Route], skip: set[tuple[str, str]]) -> list[Route]:
    """Drops lines whose (product_id, target store) is in skip, and routes left empty.

    Used for transfers approved in the last days: a draft document does not change stock
    until the warehouse posts it, so the same need would otherwise be proposed again.
    """
    out = []
    for route in routes:
        lines = [line for line in route.lines if (line.product_id, route.target_id) not in skip]
        if lines:
            out.append(Route(route.source_id, route.source_name, route.target_id, route.target_name, lines))
    out.sort(key=lambda r: -r.total_value)
    return out


def slow_movers(snap: Snapshot, p: Params = Params(), store_id: str | None = None) -> list[Position]:
    """Dead stock, most money tied up first."""
    rows = [ps for ps in positions(snap).values() if is_dead(ps, p) and (store_id is None or ps.store_id == store_id)]
    rows.sort(key=lambda ps: -ps.stock * snap.products[ps.product_id].unit_cost)
    return rows


def running_out(snap: Snapshot, p: Params = Params(), store_id: str | None = None) -> list[Position]:
    """Selling goods that last less than min_cover_days, soonest first."""
    rows = [ps for ps in positions(snap).values() if need_qty(ps, p) > 0 and (store_id is None or ps.store_id == store_id)]
    rows.sort(key=lambda ps: (ps.cover, -ps.rate))
    return rows


def branch_summary(snap: Snapshot, store_id: str, p: Params = Params()) -> dict:
    stock_qty = stock_value = dead_qty = dead_value = sold_qty = sold_value = 0.0
    running = 0
    for ps in positions(snap).values():
        if ps.store_id != store_id:
            continue
        cost = snap.products[ps.product_id].unit_cost
        if ps.stock > 0:
            stock_qty += ps.stock
            stock_value += ps.stock * cost
        sold_qty += ps.sold_long
        sold_value += ps.sold_long * cost
        if is_dead(ps, p):
            dead_qty += ps.stock
            dead_value += ps.stock * cost
        if need_qty(ps, p) > 0:
            running += 1
    return {
        "store": snap.stores[store_id].name,
        "stock_qty": round(stock_qty),
        "stock_value_som": round(stock_value),
        "dead_stock_qty": round(dead_qty),
        "dead_stock_value_som": round(dead_value),
        "running_out_items": running,
        f"sold_last_{snap.window_long}_days_qty": round(sold_qty),
        f"sold_last_{snap.window_long}_days_cost_som": round(sold_value),
    }
'''),
    ('qoldiq.fmt', False, r'''
"""Uzbek text for Telegram: numbers, transfer cards, reports, and parsing quantity edits."""
from __future__ import annotations

import math
import re
from html import escape as _escape

from .engine import Line, Route

MAX_LINES = 20  # lines shown and sent per transfer; the rest come back in the next run


def escape(text: str) -> str:
    """Telegram HTML needs only <, > and & escaped; apostrophes stay readable (Mirzo Ulug'bek)."""
    return _escape(text, quote=False)


def num(x: float) -> str:
    """1234567 -> '1 234 567', 1.25 -> '1,3' (Uzbek decimal comma)."""
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}".replace(",", " ")
    return f"{x:,.1f}".replace(",", " ").replace(".", ",")


def som(x: float) -> str:
    return f"{num(round(x))} so'm"


def mln(x: float) -> str:
    """Short money form for headlines: 9 400 000 -> '9,4 mln so'm'."""
    if x >= 1_000_000:
        return f"{num(round(x / 1_000_000, 1))} mln so'm"
    return som(x)


def pace(rate: float) -> str:
    """Sales speed in words: 'kuniga ~1,4 dona' or, for slow goods, 'oyiga ~3 dona'."""
    if rate >= 1:
        return f"kuniga ~{num(round(rate, 1))} dona"
    return f"oyiga ~{num(max(1, round(rate * 30)))} dona"


def _target_reason(line: Line, target: str) -> str:
    if line.target_stock <= 0:
        return f"{target}: tugagan, {pace(line.target_rate)} sotiladi"
    days = line.target_stock / line.target_rate if line.target_rate else math.inf
    return f"{target}: {num(round(line.target_stock))} dona qolgan, {num(math.floor(days))} kunga yetadi ({pace(line.target_rate)} sotiladi)"


def _source_reason(line: Line, source: str, window_long: int) -> str:
    if line.source_rate == 0:
        sat = f", {line.source_stock_days} kundan beri turibdi" if line.source_stock_days is not None else ""
        return f"{source}: {window_long} kunda sotilmagan{sat}"
    days = line.source_stock / line.source_rate
    return f"{source}: {num(round(line.source_stock))} dona, {num(math.floor(days))} kunlik zaxira"


def route_text(route: Route, window_long: int, status: str = "") -> str:
    lines = [l for l in route.lines[:MAX_LINES] if l.qty > 0]
    src, dst = escape(route.source_name), escape(route.target_name)
    qty = sum(l.qty for l in lines)
    value = sum(l.value for l in lines)
    out = [f"<b>{src} → {dst}</b>", f"{num(qty)} dona · {som(value)}lik tovar", ""]
    for i, line in enumerate(route.lines[:MAX_LINES], 1):
        if line.qty <= 0:
            out.append(f"<s>{i}. {escape(line.product_name)}</s> — olib tashlandi")
            continue
        out.append(f"{i}. <b>{escape(line.product_name)}</b> — {num(line.qty)} dona")
        out.append(f"    {escape(_target_reason(line, route.target_name))}")
        out.append(f"    {escape(_source_reason(line, route.source_name, window_long))}")
    if status:
        out += ["", status]
    return "\n".join(out)


def run_header(routes: list[Route], taken_at_text: str) -> str:
    if not routes:
        return f"Bugun ko'chirish kerak bo'lgan tovar topilmadi (ma'lumot: {taken_at_text})."
    qty = sum(sum(l.qty for l in r.lines[:MAX_LINES]) for r in routes)
    value = sum(sum(l.value for l in r.lines[:MAX_LINES]) for r in routes)
    return (
        f"<b>Bugungi ko'chirish takliflari</b> (ma'lumot: {taken_at_text})\n"
        f"{len(routes)} ta yo'nalish, {num(qty)} dona, {mln(value)}lik tovar.\n"
        "Har birini tasdiqlang, sonini o'zgartiring yoki rad eting."
    )


def weekly_text(s: dict) -> str:
    sent = s["routes_total"]
    lines = [
        f"<b>Haftalik hisobot</b> ({s['since']} – {s['until']})",
        "",
        f"Takliflar: {sent} ta yo'nalish — {s['approved']} tasdiqlandi, {s['rejected']} rad etildi, "
        f"{s['expired']} eskirdi, {s['pending']} kutilmoqda.",
    ]
    if sent:
        decided = s["approved"] + s["rejected"]
        share = f"{round(100 * s['approved'] / decided)}%" if decided else "—"
        lines.append(f"Tasdiqlanish ulushi: {share}; qo'lda tahrirlangan: {s['edited']} ta.")
    lines.append(f"Tasdiqlangan ko'chirishlar: {num(s['approved_qty'])} dona, {som(s['approved_value'])}lik tovar.")
    lines += [
        "",
        f"Savollar: {s['questions']} ta, 👍 {s['thumbs_up']} / 👎 {s['thumbs_down']}, "
        f"o'rtacha javob vaqti {num(round(s['avg_latency_s'], 1))} s, xato: {s['errors']}.",
    ]
    return "\n".join(lines)


_EDIT = re.compile(r"(\d+)\s*=\s*(\d+)")


def parse_edit(text: str) -> dict[int, int] | None:
    """'1=4 3=0' -> {1: 4, 3: 0}. None when the text holds no such pair."""
    pairs = _EDIT.findall(text)
    if not pairs:
        return None
    return {int(i): int(q) for i, q in pairs}
'''),
    ('qoldiq.tools', False, r'''
"""Read-only tools over the stock snapshot. The Telegram agent and the MCP server share them.

Each tool returns JSON. Every figure comes from the snapshot and the engine; nothing here
asks a language model for a number.
"""
from __future__ import annotations

import difflib
import json
import math
import re
import threading
import time
from typing import Callable

from . import engine
from .engine import Params
from .models import Product, Snapshot, Store


class ToolError(ValueError):
    """A problem the model can fix itself, e.g. a store name that does not exist."""


_APOSTROPHES = re.compile(r"[ʻʼ‘’`´']")


def norm(text: str) -> str:
    text = _APOSTROPHES.sub("'", text.lower())
    return re.sub(r"\s+", " ", text).strip()


class Toolbox:
    def __init__(self, load: Callable[[], Snapshot], params: Params = Params(), ttl_s: int = 900):
        self._load = load
        self.params = params
        self.ttl_s = ttl_s
        self._snap: Snapshot | None = None
        self._loaded_at = 0.0
        self._lock = threading.Lock()

    def snapshot(self, refresh: bool = False) -> Snapshot:
        with self._lock:
            if refresh or self._snap is None or time.monotonic() - self._loaded_at > self.ttl_s:
                self._snap = self._load()
                self._loaded_at = time.monotonic()
            return self._snap

    # --- name resolution --------------------------------------------------------------------

    def resolve_store(self, name: str) -> Store:
        snap = self.snapshot()
        wanted = norm(name)
        stores = list(snap.stores.values())
        by_norm = {norm(s.name): s for s in stores}
        if wanted in by_norm:
            return by_norm[wanted]
        hits = [s for s in stores if wanted and (norm(s.name) in wanted or wanted in norm(s.name))]
        if len(hits) == 1:
            return hits[0]
        close = difflib.get_close_matches(wanted, list(by_norm), n=1, cutoff=0.6)
        if close:
            return by_norm[close[0]]
        raise ToolError(f"Store '{name}' not found. Stores: {', '.join(s.name for s in stores)}")

    def _store_filter(self, name: str) -> str | None:
        return self.resolve_store(name).id if name.strip() else None

    def search_products(self, query: str) -> list[tuple[float, Product]]:
        snap = self.snapshot()
        tokens = [t for t in re.split(r"[\s,()]+", norm(query)) if t]
        if not tokens:
            return []
        scored = []
        for p in snap.products.values():
            hay = norm(f"{p.name} {p.article} {p.category}")
            words = re.split(r"[\s,()]+", hay)
            score = 0.0
            for t in tokens:
                if t in words:
                    score += 1.0
                elif any(w.startswith(t) or (len(t) >= 4 and t[:4] == w[:4]) for w in words):
                    score += 0.6
            if score:
                scored.append((score / len(tokens), p))
        scored.sort(key=lambda x: (-x[0], x[1].name))
        return scored

    # --- tools ------------------------------------------------------------------------------

    def list_stores(self) -> dict:
        snap = self.snapshot()
        return {"data_taken_at": snap.taken_at.isoformat(timespec="minutes"),
                "stores": [s.name for s in snap.stores.values()]}

    def find_products(self, query: str, limit: int = 10) -> dict:
        snap = self.snapshot()
        out = []
        for score, p in self.search_products(query)[: max(1, min(limit, 30))]:
            total = sum(q for (pid, _), q in snap.stock.items() if pid == p.id and q > 0)
            out.append({"product": p.name, "article": p.article, "category": p.category,
                        "stock_all_stores": round(total), "match": round(score, 2)})
        return {"query": query, "products": out}

    def product_stock(self, product: str) -> dict:
        snap = self.snapshot()
        found = self.search_products(product)
        if not found:
            raise ToolError(f"No product matches '{product}'. Try find_products with fewer words.")
        best = found[0][0]
        top = [p for s, p in found if s == best]
        if len(top) > 1:
            return {"ambiguous": True, "candidates": [p.name for p in top[:15]],
                    "hint": "Several products match equally; ask which one, or call again with the exact name."}
        p = top[0]
        pos = engine.positions(snap)
        rows = []
        for sid, store in snap.stores.items():
            ps = pos.get((p.id, sid))
            if ps is None:
                rows.append({"store": store.name, "stock": 0, "sold_last_long": 0, "sold_last_short": 0})
                continue
            rows.append({
                "store": store.name,
                "stock": round(ps.stock),
                "sold_last_long": round(ps.sold_long),
                "sold_last_short": round(ps.sold_short),
                "per_day": round(ps.rate, 2),
                "days_left": None if math.isinf(ps.cover) else math.floor(ps.cover),
                "days_in_store": ps.stock_days,
                "dead_stock": engine.is_dead(ps, self.params),
                "running_out": engine.need_qty(ps, self.params) > 0,
            })
        return {"product": p.name, "article": p.article, "unit_cost_som": round(p.unit_cost),
                "window_long_days": snap.window_long, "window_short_days": snap.window_short,
                "data_taken_at": snap.taken_at.isoformat(timespec="minutes"), "by_store": rows}

    def branch_overview(self, store: str) -> dict:
        snap = self.snapshot()
        s = self.resolve_store(store)
        return {**engine.branch_summary(snap, s.id, self.params),
                "data_taken_at": snap.taken_at.isoformat(timespec="minutes")}

    def slow_movers(self, store: str = "", limit: int = 10) -> dict:
        snap = self.snapshot()
        rows = engine.slow_movers(snap, self.params, self._store_filter(store))
        total = sum(ps.stock * snap.products[ps.product_id].unit_cost for ps in rows)
        return {
            "rule": f"no sales in {snap.window_long} days and in store for at least {self.params.dead_days} days",
            "items_total": len(rows),
            "value_total_som": round(total),
            "items": [{"store": snap.stores[ps.store_id].name, "product": snap.products[ps.product_id].name,
                       "stock": round(ps.stock), "days_in_store": ps.stock_days,
                       "value_som": round(ps.stock * snap.products[ps.product_id].unit_cost)}
                      for ps in rows[: max(1, min(limit, 50))]],
        }

    def running_out(self, store: str = "", limit: int = 10) -> dict:
        snap = self.snapshot()
        rows = engine.running_out(snap, self.params, self._store_filter(store))
        pos = engine.positions(snap)
        items = []
        for ps in rows[: max(1, min(limit, 50))]:
            spare = [snap.stores[sid].name for (pid, sid), other in pos.items()
                     if pid == ps.product_id and sid != ps.store_id and engine.surplus_qty(other, self.params) > 0]
            items.append({"store": snap.stores[ps.store_id].name, "product": snap.products[ps.product_id].name,
                          "stock": round(ps.stock), "per_day": round(ps.rate, 2), "days_left": math.floor(ps.cover),
                          "stores_with_surplus": spare})
        return {"rule": f"selling, and stock lasts less than {self.params.min_cover_days:g} days",
                "items_total": len(rows), "items": items}

    def transfer_proposals(self, limit: int = 10) -> dict:
        snap = self.snapshot()
        routes = engine.propose(snap, self.params)
        return {
            "note": "Proposals are approved with the buttons in the morning message or after /takliflar, not here.",
            "routes_total": len(routes),
            "value_total_som": round(sum(r.total_value for r in routes)),
            "routes": [{"from": r.source_name, "to": r.target_name, "qty": r.total_qty,
                        "value_som": round(r.total_value),
                        "lines": [{"product": l.product_name, "qty": l.qty} for l in r.lines[:10]]}
                       for r in routes[: max(1, min(limit, 30))]],
        }

    # --- dispatch ---------------------------------------------------------------------------

    def call(self, name: str, args: dict) -> str:
        fn = getattr(self, name, None)
        if name not in TOOL_NAMES or fn is None:
            raise ToolError(f"Unknown tool {name}")
        return json.dumps(fn(**args), ensure_ascii=False)


def _schema(props: dict) -> dict:
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


_STORE = {"type": "string", "description": "Store (branch) name as the user wrote it; empty string for all stores."}
_LIMIT = {"type": "integer", "description": "How many rows to return (1-50). Use 10 unless the user asks for more."}

TOOLS = [
    {"name": "list_stores", "description": "List the chain's stores (branches) and when the data was taken.",
     "input_schema": _schema({})},
    {"name": "find_products",
     "description": "Search products by name, size, article or category. Returns names to use with product_stock.",
     "input_schema": _schema({"query": {"type": "string", "description": "Words from the product name, e.g. 'kombinezon 74'."},
                              "limit": _LIMIT})},
    {"name": "product_stock",
     "description": "Stock, sales, daily rate and days left of one product in every store.",
     "input_schema": _schema({"product": {"type": "string", "description": "Product name or words from it."}})},
    {"name": "branch_overview",
     "description": "Totals for one store: stock value, dead stock, items running out, sales over the long window.",
     "input_schema": _schema({"store": {"type": "string", "description": "Store name."}})},
    {"name": "slow_movers",
     "description": "Dead stock: goods with no sales over the long window that have sat in the store a long time, most money first.",
     "input_schema": _schema({"store": _STORE, "limit": _LIMIT})},
    {"name": "running_out",
     "description": "Goods that sell but will run out within a week, soonest first, with stores that have surplus of them.",
     "input_schema": _schema({"store": _STORE, "limit": _LIMIT})},
    {"name": "transfer_proposals",
     "description": "Today's proposed transfers between stores (read-only summary).",
     "input_schema": _schema({"limit": _LIMIT})},
]
TOOL_NAMES = {t["name"] for t in TOOLS}
'''),
    ('qoldiq.prompt', False, r'''
"""What the agent is told and what it answers with, shared by both tool loops.

agent.py runs the loop with the `openai` client (the Telegram bot); agent_http.py runs the same
loop over plain HTTP (the Make version, where only `requests` is available).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .tools import TOOLS

OPENROUTER_URL = "https://openrouter.ai/api/v1"

SYSTEM = """You are the stock assistant of a chain of children's goods stores. Branch managers and \
warehouse staff ask you questions in Telegram about stock, sales, dead stock and transfers between stores.

Rules:
- Answer in the language of the question: usually Uzbek (Latin script), sometimes Uzbek Cyrillic or Russian.
- Every quantity, amount of money, number of days and date in your answer must come from a tool result in \
this conversation. Never estimate or round beyond what the tool returned. If the tools do not have the \
answer, say so plainly.
- If a store or product name is unclear, call list_stores or find_products. If it is still ambiguous, \
ask one short question.
- You cannot create, approve or change transfers. Transfer proposals arrive every morning with buttons, \
or on demand with the /takliflar command; that is where they are approved.
- Write for a phone screen: a few short sentences or a short list, plain text without Markdown, no tables. \
Money is in so'm; write thousands with spaces (1 250 000 so'm).
- Mention when the data was taken if the user asks about "now" or "today"."""

MAX_STEPS = 8
MAX_TOKENS = 4000  # reasoning tokens count towards this too

# The tools in Chat Completions format. Strict: arguments always match the schema.
FUNCTIONS = [
    {"type": "function",
     "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"], "strict": True}}
    for t in TOOLS
]

# What the user sees when something goes wrong.
NOT_CONFIGURED = "AI xizmati sozlanmagan. Administratorga xabar bering."
REFUSED = "Kechirasiz, bu savolga javob bera olmayman."
CUT_SHORT = "\n\n(Javob uzun bo'lib ketdi, savolni toraytiring.)"
TOO_MANY_STEPS = "Javob topish uchun juda ko'p qadam kerak bo'ldi. Savolni aniqroq yozing."
NO_CONNECTION = "AI xizmatiga ulanib bo'lmadi, birozdan keyin qayta urinib ko'ring."
RATE_LIMITED = "Hozir so'rovlar ko'p, bir daqiqadan keyin qayta urinib ko'ring."
NO_CREDITS = "AI xizmati hisobida mablag' tugagan. Administratorga xabar bering."
FAILED = "AI xizmatida xatolik yuz berdi, birozdan keyin qayta urinib ko'ring."
EMPTY = "Javob bo'sh qaytdi, savolni boshqacha yozib ko'ring."
OUT_OF_TIME = "Javob vaqtida tayyor bo'lmadi. Savolni qisqaroq yozing yoki birozdan keyin qayta urinib ko'ring."


@dataclass
class Reply:
    text: str
    tools_used: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    error: str | None = None
    model: str | None = None  # the model that actually answered (the fallback, if the main one failed)


def extra_body(effort: str, fallback_model: str) -> dict:
    """OpenRouter fields beyond the OpenAI format: reasoning effort and the fallback model."""
    body = {"reasoning": {"effort": effort}}
    if fallback_model:
        body["models"] = [fallback_model]  # tried if the main model fails
    return body
'''),
    ('qoldiq.botcore', False, r'''
"""The Telegram side's texts, buttons, limits and edit rules, shared by bot.py (aiogram) and
make_app.py (the Make version), so both behave and read the same. Plain Python, no Telegram library."""
from __future__ import annotations

from . import fmt
from .engine import Line

MAX_ROUTES = 15  # transfer cards per run; the rest come back in the next run
APPROVED_HOLD_DAYS = 3  # an approved transfer is not proposed again for this long (the draft may not be posted yet)

HELP = (
    "Men filiallar orasida tovar ko'chirishni taklif qiladigan yordamchiman.\n\n"
    "Har kuni ertalab qaysi tovarni qaysi filialdan qaysi filialga ko'chirish kerakligini yuboraman — "
    "tasdiqlasangiz, MoySklad'da ko'chirish hujjati qoralama holida yaratiladi.\n\n"
    "/takliflar — takliflarni hozir olish\n"
    "/hisobot — haftalik hisobot\n"
    "/bekor — sonni o'zgartirishni bekor qilish\n\n"
    "Savolni oddiy yozing, masalan: «Sergelida nima sotilmay yotibdi?» yoki «Kombinezon 74 qaysi filialda bor?»"
)

COMMANDS = [
    ("takliflar", "Ko'chirish takliflari"),
    ("hisobot", "Haftalik hisobot"),
    ("bekor", "Tahrirni bekor qilish"),
    ("help", "Yordam"),
]

STATUS_TEXT = {
    "approving": "Bu taklif hozir tasdiqlanmoqda.",
    "approved": "Bu taklif allaqachon tasdiqlangan.",
    "rejected": "Bu taklif rad etilgan.",
    "expired": "Bu taklif eskirgan. /takliflar bilan yangisini oling.",
}

NOT_FOUND = "Taklif topilmadi."
NO_ACCESS = "Ruxsat yo'q."
ALL_ZERO = "Hamma qatorlar 0 ta. Rad eting yoki sonlarni o'zgartiring."
CREATING = "Hujjat yaratilmoqda…"
REJECTED = "Rad etildi."
THANKS = "Rahmat!"
CANCELLED = "Bekor qilindi."
UNKNOWN_COMMAND = "Bunday buyruq yo'q. /help"
EDIT_PROMPT = ("Yangi sonlarni qator raqami bilan yozing, masalan: <code>1=4 3=0</code>\n"
               "0 — qatorni olib tashlash. Bekor qilish: /bekor")
EDIT_UNCLEAR = "Tushunmadim. Masalan: <code>1=4 3=0</code>. Bekor qilish: /bekor"
EDIT_DONE = "Yangilandi. Endi kartadagi tugma bilan tasdiqlang."
EDITED_STATUS = "✏️ Sonlar o'zgartirildi."


def deny_text(chat_id: int) -> str:
    return (f"Bu bot faqat ruxsat berilgan xodimlar uchun.\nChat ID: <code>{chat_id}</code> "
            "— uni administratorga yuboring.")


def move_comment(route_id: int, by: str) -> str:
    return f"Qoldiq agenti taklifi #{route_id}. Tasdiqladi: {by}"


def approved_status(by: str, move_name: str, move_link: str | None) -> str:
    doc = (f'<a href="{fmt.escape(move_link)}">MoySklad: ko\'chirish №{fmt.escape(move_name)}</a> (qoralama)'
           if move_link else f"Hujjat: {fmt.escape(move_name)} (demo rejim)")
    return f"✅ Tasdiqladi: {fmt.escape(by)}. {doc}"


def rejected_status(by: str) -> str:
    return f"❌ Rad etdi: {fmt.escape(by)}"


def move_failed(error: str) -> str:
    return f"Hujjat yaratilmadi: {fmt.escape(error)[:500]}\nKeyinroq qayta tasdiqlab ko'ring."


def data_failed(error: str) -> str:
    return f"Ma'lumotni olishda xatolik: {fmt.escape(error)[:500]}"


def full_name(user: dict) -> str:
    """Telegram user object -> 'First Last', like aiogram's User.full_name."""
    first = user.get("first_name") or ""
    last = user.get("last_name") or ""
    return f"{first} {last}".strip() if last else first


def route_keyboard(route_id: int) -> dict:
    """Inline keyboard of a transfer card, in Bot API form."""
    return {"inline_keyboard": [
        [{"text": "✅ Tasdiqlash", "callback_data": f"ok:{route_id}"},
         {"text": "❌ Rad etish", "callback_data": f"no:{route_id}"}],
        [{"text": "✏️ Sonini o'zgartirish", "callback_data": f"ed:{route_id}"}],
    ]}


def feedback_keyboard(qa_id: int) -> dict:
    return {"inline_keyboard": [[
        {"text": "👍 Foydali", "callback_data": f"fb:{qa_id}:1"},
        {"text": "👎 Foydasiz", "callback_data": f"fb:{qa_id}:-1"},
    ]]}


def check_edit(text: str, lines: list[Line]) -> tuple[str | None, dict[int, int], list[str]]:
    """A reply like '1=4 3=0' checked against a card's lines.

    Returns (error text or None, {line number: quantity}, notes). A quantity above what the
    sending store can spare is lowered to that, with a note.
    """
    changes = fmt.parse_edit(text or "")
    if changes is None:
        return EDIT_UNCLEAR, {}, []
    bad = [n for n in changes if n < 1 or n > len(lines)]
    if bad:
        return f"Bunday qator yo'q: {', '.join(map(str, bad))}. Qatorlar: 1–{len(lines)}.", {}, []
    notes = []
    for n, qty in list(changes.items()):
        cap = lines[n - 1].max_qty
        if qty > cap:
            changes[n] = cap
            notes.append(f"{n}-qator: {fmt.num(cap)} donadan ko'p yuborib bo'lmaydi, {fmt.num(cap)} qo'yildi.")
    return None, changes, notes
'''),
    ('qoldiq.sheets', False, r'''
"""Google Sheets journal of approved transfers, for people who track stock in a spreadsheet.

Optional: without GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SHEET_ID nothing is written.
Share the sheet with the service account's e-mail as an editor.
"""
from __future__ import annotations

import logging
from datetime import datetime

from .engine import Route

log = logging.getLogger(__name__)

HEADER = ["Sana", "Hujjat", "Qayerdan", "Qayerga", "Tovar", "Artikul", "Soni", "Tannarx, so'm", "Summa, so'm", "Tasdiqladi"]
WORKSHEET = "Ko'chirishlar"


def journal_rows(route: Route, move_name: str, approved_by: str, when: datetime | None = None) -> list[list]:
    when = when or datetime.now()
    return [
        [when.strftime("%Y-%m-%d %H:%M"), move_name, route.source_name, route.target_name, line.product_name,
         line.article, line.qty, round(line.unit_cost), round(line.value), approved_by]
        for line in route.lines if line.qty > 0
    ]


class SheetsJournal:
    def __init__(self, service_account_file: str, sheet_id: str):
        import gspread  # imported here so the rest of the project runs without Google libraries

        book = gspread.service_account(filename=service_account_file).open_by_key(sheet_id)
        try:
            self.ws = book.worksheet(WORKSHEET)
        except gspread.WorksheetNotFound:
            self.ws = book.add_worksheet(WORKSHEET, rows=1000, cols=len(HEADER))
        if not self.ws.row_values(1):
            self.ws.append_row(HEADER)

    def append(self, rows: list[list]) -> None:
        if rows:
            self.ws.append_rows(rows, value_input_option="USER_ENTERED")


def make_journal(service_account_file: str, sheet_id: str) -> SheetsJournal | None:
    if not (service_account_file and sheet_id):
        return None
    try:
        return SheetsJournal(service_account_file, sheet_id)
    except Exception:  # a broken sheet must not stop the bot; approvals still go to MoySklad
        log.exception("Google Sheets journal is off")
        return None
'''),
    ('qoldiq.sources', True, r'''
"""qoldiq.sources: package (only the modules the Make version needs)."""
'''),
    ('qoldiq.sources.moysklad', False, r'''
"""MoySklad JSON API 1.2 source: reads stock and sales per store, writes transfer drafts.

Endpoints used (https://dev.moysklad.ru/doc/api/remap/1.2/):
  GET  /entity/store                     branches (склады)
  GET  /report/stock/all?filter=store=…  stock, days on store and cost per product/modification
  GET  /report/profit/byvariant          sold and returned quantity per product/modification,
                                         filtered by store and period
  GET  /entity/organization              legal entity a document belongs to
  GET  /entity/move?filter=externalCode  a transfer created earlier for the same proposal
  POST /entity/move                      transfer (Перемещение), created unposted: applicable=false

Sizes and colours kept as modifications are handled at modification level, so a transfer
names the exact size. Money in the API is in kopecks (1/100); this module returns so'm.

The HTTP client is anything with `request(method, url, params=, json=, headers=, timeout=)`
returning a response with status_code, headers, content, text and json(): httpx.Client in the
bot, requests.Session in the Make version. The per-store reports are fetched in parallel
(MoySklad allows 5 parallel requests per user), and an optional deadline stops waiting in time.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

from ..models import MoveResult, Product, Snapshot, Store

BASE_URL = "https://api.moysklad.ru/api/remap/1.2"
GOODS = {"product", "variant"}
PAGE = 1000
WORKERS = 4  # parallel report requests; MoySklad's limit is 5 per user


class MoySkladError(RuntimeError):
    pass


def clean_href(href: str) -> str:
    """Report rows carry hrefs like …/product/<id>?expand=supplier; the id is the href without the query."""
    parts = urlsplit(href)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def entity_type(href: str) -> str:
    """…/entity/variant/<id> -> 'variant'."""
    segments = urlsplit(href).path.rstrip("/").split("/")
    return segments[-2] if len(segments) >= 2 else ""


def meta(href: str, type_: str | None = None) -> dict:
    return {"meta": {"href": href, "type": type_ or entity_type(href), "mediaType": "application/json"}}


def add_stock(snap: Snapshot, sid: str, rows) -> None:
    """Rows of /report/stock/all for one store."""
    for row in rows:
        if row["meta"].get("type") not in GOODS:
            continue
        pid = clean_href(row["meta"]["href"])
        if pid not in snap.products:
            snap.products[pid] = Product(
                id=pid,
                name=row.get("name", ""),
                article=row.get("article") or row.get("code") or "",
                category=(row.get("folder") or {}).get("name", ""),
                unit_cost=(row.get("price") or 0) / 100,
            )
        snap.stock[(pid, sid)] = float(row.get("stock", 0))
        if row.get("stockDays") is not None:
            snap.stock_days[(pid, sid)] = int(row["stockDays"])


def add_sales(snap: Snapshot, target: dict, sid: str, rows) -> None:
    """Rows of /report/profit/byvariant for one store and one period, into sold_long or sold_short."""
    for row in rows:
        a = row.get("assortment", {})
        if a.get("meta", {}).get("type") not in GOODS:
            continue
        pid = clean_href(a["meta"]["href"])
        qty = float(row.get("sellQuantity", 0)) - float(row.get("returnQuantity", 0))
        if qty:
            target[(pid, sid)] = qty
        if pid not in snap.products:  # sold here but out of stock everywhere
            snap.products[pid] = Product(pid, a.get("name", ""), a.get("article") or a.get("code") or "",
                                         "", (row.get("sellCost") or 0) / 100)


def move_result(doc: dict) -> MoveResult:
    link = doc.get("meta", {}).get("uuidHref") or f"https://online.moysklad.ru/app/#move/edit?id={doc['id']}"
    return MoveResult(id=doc["id"], name=doc.get("name", doc["id"]), link=link)


class MoySkladSource:
    name = "moysklad"

    def __init__(self, token: str, window_long: int = 60, window_short: int = 14, org_id: str = "",
                 base_url: str = BASE_URL, transport=None, sleep=time.sleep, client=None,
                 workers: int = WORKERS, deadline: float | None = None, now=datetime.now,
                 clock=time.monotonic):
        """client: an HTTP client (see the module docstring); without one an httpx.Client is made.
        transport: an httpx transport for that client (tests). deadline: a clock() value after which
        no request is started. now: the local time used for report periods and the snapshot time."""
        self.window_long = window_long
        self.window_short = window_short
        self.org_id = org_id
        self.base_url = base_url.rstrip("/")
        self.workers = max(1, workers)
        self.deadline = deadline
        self._sleep = sleep
        self._now = now
        self._clock = clock
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept-Encoding": "gzip",  # the API refuses requests without exactly this
            "Accept": "application/json;charset=utf-8",
        }
        if client is None:
            import httpx  # imported here: the Make version passes a requests.Session instead

            client = httpx.Client(timeout=60, transport=transport)
        self._http = client

    # --- HTTP -------------------------------------------------------------------------------

    def _remaining(self) -> float:
        return float("inf") if self.deadline is None else self.deadline - self._clock()

    def _request(self, method: str, path: str, params: dict | None = None, json=None):
        for attempt in range(6):
            remaining = self._remaining()
            if remaining <= 1:
                raise MoySkladError(f"MoySklad: time limit reached before {method} {path}")
            r = self._http.request(method, self.base_url + path, params=params, json=json,
                                   headers=self._headers, timeout=min(60.0, remaining))
            if (r.status_code == 429 or r.status_code >= 500) and attempt < 5:
                wait_ms = r.headers.get("X-Lognex-Retry-After") or r.headers.get("X-Lognex-Reset")
                wait = int(wait_ms) / 1000 if wait_ms and wait_ms.isdigit() else 2 ** attempt
                if wait >= self._remaining() - 1:
                    raise MoySkladError(f"MoySklad {r.status_code} {method} {path}: busy, no time left to retry")
                self._sleep(wait)
                continue
            if r.status_code >= 400:
                try:
                    errors = r.json().get("errors", [])
                    detail = "; ".join(e.get("error", "") for e in errors) or r.text[:300]
                except ValueError:
                    detail = r.text[:300]
                raise MoySkladError(f"MoySklad {r.status_code} {method} {path}: {detail}")
            return r.json() if r.content else None
        raise MoySkladError(f"MoySklad: {method} {path} failed after retries")

    def _rows(self, path: str, params: dict | None = None):
        offset = 0
        while True:
            data = self._request("GET", path, params={**(params or {}), "limit": PAGE, "offset": offset})
            rows = data.get("rows", [])
            yield from rows
            size = data.get("meta", {}).get("size", len(rows))
            offset += PAGE
            if not rows or offset >= size:
                break

    def _fetch_all(self, jobs: list[tuple[str, dict]]) -> list[list]:
        """All rows of every (path, params) job, in job order; several jobs at a time."""
        if self.workers == 1 or len(jobs) < 2:
            return [list(self._rows(path, params)) for path, params in jobs]
        with ThreadPoolExecutor(max_workers=min(self.workers, len(jobs))) as pool:
            futures = [pool.submit(lambda job: list(self._rows(*job)), job) for job in jobs]
            try:
                return [f.result() for f in futures]
            except BaseException:
                for f in futures:
                    f.cancel()
                raise

    # --- reading ----------------------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        now = self._now().replace(microsecond=0)
        stores = {
            clean_href(s["meta"]["href"]): Store(clean_href(s["meta"]["href"]), s["name"])
            for s in self._rows("/entity/store")
            if not s.get("archived")
        }
        snap = Snapshot(taken_at=now, window_long=self.window_long, window_short=self.window_short,
                        stores=stores, products={})

        jobs, sinks = [], []
        for sid in stores:
            jobs.append(("/report/stock/all", {"filter": f"store={sid};stockMode=positiveOnly", "groupBy": "variant"}))
            sinks.append((sid, None))
        for days, target in ((self.window_long, snap.sold_long), (self.window_short, snap.sold_short)):
            period = {
                "momentFrom": (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"),
                "momentTo": now.strftime("%Y-%m-%d %H:%M:%S"),
            }
            for sid in stores:
                jobs.append(("/report/profit/byvariant", {**period, "filter": f"store={sid}"}))
                sinks.append((sid, target))

        # Rows are applied in job order, so the snapshot is the same however the requests interleave.
        for (sid, target), rows in zip(sinks, self._fetch_all(jobs)):
            if target is None:
                add_stock(snap, sid, rows)
            else:
                add_sales(snap, target, sid, rows)
        return snap

    # --- writing ----------------------------------------------------------------------------

    def _organization_href(self) -> str:
        if self.org_id:
            return f"{self.base_url}/entity/organization/{self.org_id}"
        rows = self._request("GET", "/entity/organization", params={"limit": 1}).get("rows", [])
        if not rows:
            raise MoySkladError("MoySklad: no organization (юрлицо) on the account")
        self.org_id = rows[0]["id"]
        return clean_href(rows[0]["meta"]["href"])

    def create_move(self, source_id: str, target_id: str, lines: list[tuple[str, int]], comment: str,
                    external_code: str = "") -> MoveResult:
        """external_code makes the call safe to repeat: if a transfer with that code exists, it is
        returned instead of creating a second one (e.g. after a run that was cut off midway)."""
        if external_code:
            found = self._request("GET", "/entity/move",
                                  params={"filter": f"externalCode={external_code}", "limit": 1}).get("rows", [])
            if found:
                return move_result(found[0])
        body = {
            "organization": meta(self._organization_href(), "organization"),
            "sourceStore": meta(source_id, "store"),
            "targetStore": meta(target_id, "store"),
            "applicable": False,  # a draft: the warehouse posts it after the goods actually move
            "description": comment,
            "positions": [{"quantity": qty, "assortment": meta(pid)} for pid, qty in lines if qty > 0],
        }
        if external_code:
            body["externalCode"] = external_code
        return move_result(self._request("POST", "/entity/move", json=body))
'''),
    ('qoldiq.agent_http', False, r'''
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
'''),
    ('qoldiq.tg', False, r'''
"""A small Telegram Bot API client over plain HTTP, for the Make version (no aiogram there)."""
from __future__ import annotations

import time

API = "https://api.telegram.org"


class TelegramError(RuntimeError):
    def __init__(self, method: str, code: int, description: str):
        super().__init__(f"Telegram {method}: {code} {description}")
        self.code = code
        self.description = description


class Telegram:
    def __init__(self, token: str, session, deadline: float | None = None, clock=time.monotonic,
                 sleep=time.sleep, api: str = API):
        """session: anything with post(url, json=, timeout=), e.g. requests.Session."""
        self.base = f"{api}/bot{token}/"
        self.session = session
        self.deadline = deadline
        self.clock = clock
        self.sleep = sleep

    def call(self, method: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        for _ in range(3):
            remaining = 30.0 if self.deadline is None else self.deadline - self.clock()
            if remaining <= 0.5:
                raise TelegramError(method, 0, "time limit reached")
            r = self.session.post(self.base + method, json=params, timeout=min(30.0, remaining))
            try:
                data = r.json()
            except ValueError:
                data = {"ok": False, "error_code": r.status_code, "description": (r.text or "")[:200]}
            if data.get("ok"):
                return data.get("result")
            wait = (data.get("parameters") or {}).get("retry_after")
            if data.get("error_code") == 429 and wait is not None and wait < remaining - 1:
                self.sleep(wait)  # flood control: Telegram says how long to wait
                continue
            raise TelegramError(method, data.get("error_code", r.status_code), data.get("description", ""))
        raise TelegramError(method, 429, "too many requests")

    def send(self, chat_id: int, text: str, keyboard: dict | None = None, html: bool = True) -> int:
        result = self.call("sendMessage", chat_id=chat_id, text=text, reply_markup=keyboard,
                           parse_mode="HTML" if html else None)
        return result["message_id"]

    def edit(self, chat_id: int, message_id: int, text: str, keyboard: dict | None = None) -> None:
        try:
            self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                      parse_mode="HTML", reply_markup=keyboard)
        except TelegramError as e:
            if "not modified" not in e.description:
                raise

    def remove_keyboard(self, chat_id: int, message_id: int) -> None:
        self.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id)

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> bool:
        """The toast under a tapped button. Never fatal: when an update waited in Make's queue,
        Telegram may refuse a late answer ("query is too old"), and the work must still be done."""
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text or None,
                      show_alert=alert or None)
            return True
        except TelegramError:
            return False

    def typing(self, chat_id: int) -> None:
        self.call("sendChatAction", chat_id=chat_id, action="typing")

    def set_commands(self, commands: list[tuple[str, str]]) -> None:
        self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])
'''),
    ('qoldiq.make_app', False, r'''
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
'''),
]


def _load_qoldiq():
    for name, is_package, source in _MODULES:
        module = types.ModuleType(name)
        module.__file__ = "<" + name + ">"
        module.__package__ = name if is_package else name.rpartition(".")[0]
        if is_package:
            module.__path__ = []
        sys.modules[name] = module
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, module)
        if PACKED:
            source = zlib.decompress(base64.b64decode(source)).decode("utf-8")
        else:  # dedent: in case the runner indents the script to wrap it in a function
            source = textwrap.dedent(source)
        exec(compile(source, module.__file__, "exec"), module.__dict__)
    return sys.modules["qoldiq.make_app"]


return _load_qoldiq().run(input)
