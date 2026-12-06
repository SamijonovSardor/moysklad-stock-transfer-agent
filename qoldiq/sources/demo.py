"""Demo data source: a fictional 5-branch chain stored in data/demo.json.

It behaves like the MoySklad source, so the bot, the agent and the MCP server run the same
way without an account. Transfers are written to a local JSON file instead of MoySklad.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from ..models import MoveResult, Product, Snapshot, Store


class DemoSource:
    name = "demo"

    def __init__(self, path: Path, moves_path: Path):
        self.path = Path(path)
        self.moves_path = Path(moves_path)

    def snapshot(self) -> Snapshot:
        data = json.loads(self.path.read_text(encoding="utf-8"))
        snap = Snapshot(
            taken_at=datetime.fromisoformat(data["generated_at"]),
            window_long=data["window_long"],
            window_short=data["window_short"],
            stores={s["id"]: Store(s["id"], s["name"]) for s in data["stores"]},
            products={
                p["id"]: Product(p["id"], p["name"], p.get("article", ""), p.get("category", ""), p["unit_cost"])
                for p in data["products"]
            },
        )
        for row in data["positions"]:
            key = (row["product_id"], row["store_id"])
            if row.get("stock"):
                snap.stock[key] = row["stock"]
            if row.get("stock_days") is not None:
                snap.stock_days[key] = row["stock_days"]
            if row.get("sold_long"):
                snap.sold_long[key] = row["sold_long"]
            if row.get("sold_short"):
                snap.sold_short[key] = row["sold_short"]
        return snap

    def create_move(self, source_id: str, target_id: str, lines: list[tuple[str, int]], comment: str) -> MoveResult:
        moves = json.loads(self.moves_path.read_text(encoding="utf-8")) if self.moves_path.exists() else []
        name = f"DEMO-{len(moves) + 1:04d}"
        moves.append({
            "name": name,
            "created_at": datetime.now().isoformat(timespec="seconds"),
            "source_store": source_id,
            "target_store": target_id,
            "comment": comment,
            "applicable": False,
            "positions": [{"product_id": pid, "quantity": qty} for pid, qty in lines],
        })
        self.moves_path.parent.mkdir(parents=True, exist_ok=True)
        self.moves_path.write_text(json.dumps(moves, ensure_ascii=False, indent=2), encoding="utf-8")
        return MoveResult(id=name, name=name, link=None)
