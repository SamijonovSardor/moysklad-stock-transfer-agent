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
