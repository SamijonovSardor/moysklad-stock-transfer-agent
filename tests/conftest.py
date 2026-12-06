from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from qoldiq.models import Product, Snapshot, Store  # noqa: E402
from qoldiq.sources.demo import DemoSource  # noqa: E402


def make_snapshot(stores: list[str], products: dict[str, float], rows: list[tuple]) -> Snapshot:
    """rows: (product, store, stock, sold_long, sold_short, stock_days)."""
    snap = Snapshot(
        taken_at=datetime(2026, 12, 5, 9, 0),
        window_long=60,
        window_short=14,
        stores={s: Store(s, s) for s in stores},
        products={p: Product(p, p, f"ART-{p}", "test", cost) for p, cost in products.items()},
    )
    for product, store, stock, sold_long, sold_short, stock_days in rows:
        key = (product, store)
        if stock:
            snap.stock[key] = stock
        if sold_long:
            snap.sold_long[key] = sold_long
        if sold_short:
            snap.sold_short[key] = sold_short
        if stock_days is not None:
            snap.stock_days[key] = stock_days
    return snap


@pytest.fixture
def demo_source(tmp_path) -> DemoSource:
    return DemoSource(ROOT / "data" / "demo.json", tmp_path / "moves.json")


@pytest.fixture
def demo_snapshot(demo_source) -> Snapshot:
    return demo_source.snapshot()
