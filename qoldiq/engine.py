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
