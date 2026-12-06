"""The seed script against a fake, empty MoySklad account: the documents must rebuild the demo figures."""
import json
import sys
from collections import defaultdict
from datetime import datetime, timedelta

import httpx

from conftest import ROOT
from qoldiq.sources.moysklad import MoySkladSource

sys.path.insert(0, str(ROOT / "scripts"))
import seed_moysklad as seed  # noqa: E402

BASE = "https://api.moysklad.ru/api/remap/1.2"
NOW = datetime(2026, 12, 5, 9, 0)


class EmptyAccount:
    def __init__(self):
        self.created = defaultdict(list)

    def __call__(self, request):
        path = request.url.path.removeprefix("/api/remap/1.2")
        if request.method == "GET":
            rows = [{"id": "org1", "meta": {"href": f"{BASE}/entity/organization/org1"}}] \
                if path == "/entity/organization" else []
            return httpx.Response(200, json={"meta": {"size": len(rows)}, "rows": rows})
        out = []
        for i, body in enumerate(json.loads(request.content)):
            self.created[path].append(body)
            entity = path.split("/")[-1]
            out.append({**body, "meta": {"href": f"{BASE}{path}/{entity}{len(self.created[path])}", "type": entity}})
        return httpx.Response(200, json=out)


def test_shelf_buckets_never_cross_the_dead_stock_line():
    assert seed.shelf_bucket(44) == 30 and seed.shelf_bucket(45) == 45
    assert seed.shelf_bucket(47) == 45 and seed.shelf_bucket(82) == 75
    assert seed.shelf_bucket(None) == 7


def test_documents_rebuild_the_demo_figures():
    data = json.loads((ROOT / "data" / "demo.json").read_text(encoding="utf-8"))
    account = EmptyAccount()
    seeder = seed.Seeder(MoySkladSource("T", transport=httpx.MockTransport(account)))
    assert seeder.already_seeded() is False
    refs = seeder.references(data)
    enters, demands = seed.documents(seed.plan(data), refs, NOW)
    seeder.post_all("/entity/enter", enters)
    seeder.post_all("/entity/demand", demands)

    assert len(account.created["/entity/store"]) == 5
    assert len(account.created["/entity/product"]) == 53
    assert len(account.created["/entity/counterparty"]) == 1

    href_to_name = {}
    for kind in ("store", "product"):
        for name, m in refs[kind].items():
            href_to_name[m["meta"]["href"]] = name

    stock, sold_long, sold_short = defaultdict(int), defaultdict(int), defaultdict(int)
    for doc in account.created["/entity/enter"]:
        assert doc["organization"] == refs["org"]
        for pos in doc["positions"]:
            stock[(href_to_name[doc["store"]["meta"]["href"]], href_to_name[pos["assortment"]["meta"]["href"]])] += pos["quantity"]
    for doc in account.created["/entity/demand"]:
        assert doc["agent"] == refs["agent"]
        age = (NOW - datetime.strptime(doc["moment"], "%Y-%m-%d %H:%M:%S")).days
        for pos in doc["positions"]:
            key = (href_to_name[doc["store"]["meta"]["href"]], href_to_name[pos["assortment"]["meta"]["href"]])
            stock[key] -= pos["quantity"]
            sold_long[key] += pos["quantity"] if age <= 60 else 0
            sold_short[key] += pos["quantity"] if age <= 14 else 0

    stores = {s["id"]: s["name"] for s in data["stores"]}
    products = {p["id"]: p["name"] for p in data["products"]}
    for row in data["positions"]:
        key = (stores[row["store_id"]], products[row["product_id"]])
        assert (stock[key], sold_long[key], sold_short[key]) == (row["stock"], row["sold_long"], row["sold_short"]), key

    # cost reaches MoySklad in kopecks
    pram = next(p for d in account.created["/entity/enter"] for p in d["positions"]
                if href_to_name[p["assortment"]["meta"]["href"]] == "Aravacha 3 in 1")
    assert pram["price"] == 290_000_000
    assert all(d["moment"] < NOW.strftime("%Y-%m-%d") for d in enters + demands)
    assert min(datetime.strptime(d["moment"], "%Y-%m-%d %H:%M:%S") for d in enters) == NOW - timedelta(days=90)
