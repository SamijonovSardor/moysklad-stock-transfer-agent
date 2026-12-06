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
