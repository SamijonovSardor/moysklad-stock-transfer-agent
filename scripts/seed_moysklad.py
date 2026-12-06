"""Loads the demo chain into a MoySklad account (use a fresh trial account, not a working one).

Creates 5 stores, 53 products in 7 folders, one retail counterparty, and backdated documents
so the reports show the demo's stock, sales and days on shelf:

  * an enter (оприходование) 61 days ago with exactly the quantity sold later;
  * enters for today's stock, dated by how long the goods have been on the shelf;
  * two demands (отгрузки) per store: one 30 days ago, one 4 days ago (the last 14 days).

Days on shelf are rounded to a few dates (7, 14, 21, 30, 45, 60, 75, 90 days ago) to keep
the number of documents small, never across the 45-day dead-stock line.

    python scripts/seed_moysklad.py          # shows what would be created, writes nothing
    python scripts/seed_moysklad.py --yes    # writes to the account in MOYSKLAD_TOKEN
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from qoldiq.config import Settings  # noqa: E402
from qoldiq.sources.moysklad import MoySkladSource, clean_href, meta  # noqa: E402

PREFIX = "QD"  # document names start with this, so a second run is detected
COUNTERPARTY = "Chakana xaridor (demo)"
BUCKETS = [7, 14, 21, 30, 45, 60, 75, 90]
DEAD_LINE = 45
MARKUP = 1.35  # sale price = cost * MARKUP; only the cost matters to the agent


def shelf_bucket(days: int | None) -> int:
    """Nearest bucket on the same side of the dead-stock line."""
    days = 7 if days is None else days
    side = [b for b in BUCKETS if (b >= DEAD_LINE) == (days >= DEAD_LINE)]
    return min(side, key=lambda b: (abs(b - days), b))


def moment(now: datetime, days_ago: int) -> str:
    return (now - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")


def plan(data: dict) -> dict[str, dict]:
    """Per store name: what to receive and sell. Pure function, no network."""
    stores = {s["id"]: s["name"] for s in data["stores"]}
    products = {p["id"]: p for p in data["products"]}
    out: dict[str, dict] = {name: {"old": [], "stock": defaultdict(list), "sold_early": [], "sold_late": []}
                            for name in stores.values()}
    for row in data["positions"]:
        store, product = stores[row["store_id"]], products[row["product_id"]]
        p = out[store]
        sold_long, sold_short, stock = int(row["sold_long"]), int(row["sold_short"]), int(row["stock"])
        if sold_long:
            p["old"].append((product, sold_long))
        if sold_long - sold_short:
            p["sold_early"].append((product, sold_long - sold_short))
        if sold_short:
            p["sold_late"].append((product, sold_short))
        if stock:
            p["stock"][shelf_bucket(row.get("stock_days"))].append((product, stock))
    return out


def documents(store_plan: dict[str, dict], refs: dict, now: datetime) -> tuple[list[dict], list[dict]]:
    """Enter and demand bodies. refs: org, agent, store[name], product[name], each a meta dict."""
    enters, demands = [], []

    def positions(items, price_of):
        return [{"quantity": qty, "price": round(price_of(p) * 100), "assortment": refs["product"][p["name"]]}
                for p, qty in items]

    for i, (store, p) in enumerate(sorted(store_plan.items()), 1):
        base = {"organization": refs["org"], "store": refs["store"][store],
                "description": "Qoldiq agenti demo ma'lumoti"}
        if p["old"]:
            enters.append({**base, "name": f"{PREFIX}-{i}-OLD", "moment": moment(now, 61),
                           "positions": positions(p["old"], lambda x: x["unit_cost"])})
        for days, items in sorted(p["stock"].items()):
            enters.append({**base, "name": f"{PREFIX}-{i}-D{days}", "moment": moment(now, days),
                           "positions": positions(items, lambda x: x["unit_cost"])})
        for name, days, items in (("S1", 30, p["sold_early"]), ("S2", 4, p["sold_late"])):
            if items:
                demands.append({**base, "agent": refs["agent"], "name": f"{PREFIX}-{i}-{name}",
                                "moment": moment(now, days),
                                "positions": positions(items, lambda x: x["unit_cost"] * MARKUP)})
    return enters, demands


class Seeder:
    def __init__(self, ms: MoySkladSource):
        self.ms = ms

    def _post(self, path: str, bodies: list[dict]) -> list[dict]:
        """Bulk create. MoySklad answers 200 even when single items fail; those carry 'errors'."""
        rows = self.ms._request("POST", path, json=bodies)
        failed = [e.get("error", "") for row in rows for e in row.get("errors", [])]
        if failed:
            raise SystemExit(f"MoySklad refused some {path} items: {'; '.join(failed)[:800]}")
        return rows

    def _all(self, path: str) -> dict[str, dict]:
        return {row["name"]: meta(clean_href(row["meta"]["href"]), row["meta"]["type"]) for row in self.ms._rows(path)}

    def _ensure(self, path: str, bodies: list[dict]) -> dict[str, dict]:
        """Name -> meta for every body, creating the ones that do not exist yet (in one request)."""
        have = self._all(path)
        missing = [b for b in bodies if b["name"] not in have]
        if missing:
            for row in self._post(path, missing):
                have[row["name"]] = meta(clean_href(row["meta"]["href"]), row["meta"]["type"])
        return have

    def already_seeded(self) -> bool:
        rows = self.ms._request("GET", "/entity/enter", params={"filter": f"name={PREFIX}-1-OLD", "limit": 1})
        return bool(rows.get("rows"))

    def references(self, data: dict) -> dict:
        orgs = self.ms._request("GET", "/entity/organization", params={"limit": 1})["rows"]
        if not orgs:
            raise SystemExit("The account has no legal entity (юрлицо). Create one in MoySklad first.")
        folders = self._ensure("/entity/productfolder",
                               [{"name": c} for c in sorted({p["category"] for p in data["products"]})])
        products = self._ensure("/entity/product", [
            {"name": p["name"], "article": p["article"], "productFolder": folders[p["category"]]}
            for p in data["products"]
        ])
        return {
            "org": meta(clean_href(orgs[0]["meta"]["href"]), "organization"),
            "agent": self._ensure("/entity/counterparty", [{"name": COUNTERPARTY, "companyType": "individual"}])[COUNTERPARTY],
            "store": self._ensure("/entity/store", [{"name": s["name"]} for s in data["stores"]]),
            "product": products,
        }

    def post_all(self, path: str, bodies: list[dict], batch: int = 20) -> None:
        for i in range(0, len(bodies), batch):
            self._post(path, bodies[i:i + batch])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--yes", action="store_true", help="really write to the MoySklad account")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")

    data = json.loads((ROOT / "data" / "demo.json").read_text(encoding="utf-8"))
    store_plan = plan(data)
    n_enters = sum(bool(p["old"]) + len(p["stock"]) for p in store_plan.values())
    n_demands = sum(bool(p["sold_early"]) + bool(p["sold_late"]) for p in store_plan.values())
    print(f"Will create: {len(data['stores'])} stores, {len(data['products'])} products, "
          f"{n_enters} enters, {n_demands} demands (names start with {PREFIX}-).")
    if not args.yes:
        print("Nothing written. Run again with --yes to load the data into the account in MOYSKLAD_TOKEN.")
        return

    settings = Settings.load()
    if not settings.moysklad_token:
        raise SystemExit("MOYSKLAD_TOKEN is not set (put it in .env).")
    seeder = Seeder(MoySkladSource(settings.moysklad_token))
    if seeder.already_seeded():
        raise SystemExit(f"Documents named {PREFIX}-… already exist: the account is seeded. Nothing written.")
    refs = seeder.references(data)
    enters, demands = documents(store_plan, refs, datetime.now().replace(microsecond=0))
    seeder.post_all("/entity/enter", enters)
    seeder.post_all("/entity/demand", demands)
    print("Done. Check: python -m qoldiq takliflar")


if __name__ == "__main__":
    main()
