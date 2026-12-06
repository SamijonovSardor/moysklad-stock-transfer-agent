"""The MoySklad client against a fake API (httpx.MockTransport): no network, no account."""
import json
from datetime import datetime
from urllib.parse import parse_qs

import httpx
import pytest

from qoldiq.sources import moysklad
from qoldiq.sources.moysklad import MoySkladError, MoySkladSource, clean_href, entity_type

BASE = "https://api.moysklad.ru/api/remap/1.2"
S1, S2, S3 = (f"{BASE}/entity/store/{i}" for i in ("s1", "s2", "s3"))
KZ74 = f"{BASE}/entity/variant/v74"
TOY = f"{BASE}/entity/product/p1"
GONE = f"{BASE}/entity/product/p2"


def stock_rows(store):
    if store == S1:
        return [
            {"meta": {"href": KZ74 + "?expand=product", "type": "variant"}, "name": "Kombinezon qishki (74)",
             "article": "KZQ", "code": "100", "stock": 7.0, "stockDays": 34, "price": 18_500_000,
             "folder": {"name": "Kiyim"}},
            {"meta": {"href": TOY, "type": "product"}, "name": "Konstruktor", "code": "200", "stock": 3.0,
             "stockDays": 50, "price": 16_500_000},
            {"meta": {"href": f"{BASE}/entity/service/x", "type": "service"}, "name": "Yetkazish", "stock": 0},
        ]
    return [{"meta": {"href": KZ74, "type": "variant"}, "name": "Kombinezon qishki (74)", "article": "KZQ",
             "stock": 1.0, "stockDays": 3, "price": 18_500_000}]


def profit_rows(store, days):
    if store != S2:
        return []
    return [
        {"assortment": {"meta": {"href": KZ74, "type": "variant"}, "name": "Kombinezon qishki (74)"},
         "sellQuantity": 20 if days == 60 else 6, "returnQuantity": 2 if days == 60 else 0, "sellCost": 18_500_000},
        {"assortment": {"meta": {"href": GONE, "type": "product"}, "name": "Botinka 24", "article": "BTQ-24"},
         "sellQuantity": 5, "returnQuantity": 0, "sellCost": 21_000_000},
        {"assortment": {"meta": {"href": f"{BASE}/entity/service/x", "type": "service"}, "name": "Yetkazish"},
         "sellQuantity": 9, "returnQuantity": 0},
    ]


class FakeApi:
    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.fail_first = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.fail_first:
            self.fail_first -= 1
            return httpx.Response(429, headers={"X-Lognex-Retry-After": "1500"})
        path = request.url.path.removeprefix("/api/remap/1.2")
        q = {k: v[0] for k, v in parse_qs(request.url.query.decode()).items()}
        if path == "/entity/store":
            return self.page([{"meta": {"href": S1}, "name": "Chilonzor"}, {"meta": {"href": S2}, "name": "Sergeli"},
                              {"meta": {"href": S3}, "name": "Eski ombor", "archived": True}])
        if path == "/report/stock/all":
            assert q["groupBy"] == "variant" and "stockMode=positiveOnly" in q["filter"]
            return self.page(stock_rows(q["filter"].split(";")[0].removeprefix("store=")))
        if path == "/report/profit/byvariant":
            start = datetime.strptime(q["momentFrom"], "%Y-%m-%d %H:%M:%S")
            end = datetime.strptime(q["momentTo"], "%Y-%m-%d %H:%M:%S")
            return self.page(profit_rows(q["filter"].removeprefix("store="), (end - start).days))
        if path == "/entity/organization":
            return self.page([{"id": "org1", "meta": {"href": f"{BASE}/entity/organization/org1"}}])
        if path == "/entity/move" and request.method == "POST":
            return httpx.Response(200, json={"id": "m1", "name": "00042",
                                             "meta": {"uuidHref": "https://online.moysklad.ru/app/#move/edit?id=m1"}})
        return httpx.Response(404, json={"errors": [{"error": f"no route {path}"}]})

    @staticmethod
    def page(rows):
        return httpx.Response(200, json={"meta": {"size": len(rows)}, "rows": rows})


@pytest.fixture
def api():
    return FakeApi()


@pytest.fixture
def source(api):
    slept = []
    src = MoySkladSource("TOKEN", transport=httpx.MockTransport(api), sleep=slept.append)
    src.slept = slept
    return src


def test_helpers():
    assert clean_href(KZ74 + "?expand=product") == KZ74
    assert entity_type(KZ74) == "variant"


def test_snapshot_maps_stock_sales_and_money(source, api):
    snap = source.snapshot()
    assert {s.name for s in snap.stores.values()} == {"Chilonzor", "Sergeli"}  # archived store skipped
    kz = snap.products[KZ74]
    assert (kz.name, kz.article, kz.category, kz.unit_cost) == ("Kombinezon qishki (74)", "KZQ", "Kiyim", 185_000)
    assert snap.products[TOY].article == "200"  # falls back to the code
    assert snap.stock[(KZ74, S1)] == 7 and snap.stock_days[(KZ74, S1)] == 34
    assert snap.stock[(KZ74, S2)] == 1
    assert snap.sold_long[(KZ74, S2)] == 18  # 20 sold - 2 returned
    assert snap.sold_short[(KZ74, S2)] == 6
    assert snap.products[GONE].unit_cost == 210_000  # out of stock everywhere, known from sales
    assert all("service" not in pid for pid in snap.products)

    first = api.requests[0]
    assert first.headers["Authorization"] == "Bearer TOKEN"
    assert first.headers["Accept-Encoding"] == "gzip"


def test_rate_limit_is_retried_after_the_given_pause(source, api):
    api.fail_first = 2
    assert len(source.snapshot().stores) == 2
    assert source.slept == [1.5, 1.5]


def test_errors_are_reported(api):
    src = MoySkladSource("TOKEN", base_url=f"{BASE}/wrong", transport=httpx.MockTransport(api))
    with pytest.raises(MoySkladError, match="404"):
        src.snapshot()


def test_pagination(api, monkeypatch):
    monkeypatch.setattr(moysklad, "PAGE", 2)
    pages = []

    def paged(request):
        offset = int(request.url.params["offset"])
        pages.append(offset)
        rows = [{"n": i} for i in range(5)][offset:offset + 2]
        return httpx.Response(200, json={"meta": {"size": 5}, "rows": rows})

    src = MoySkladSource("T", transport=httpx.MockTransport(paged))
    assert [r["n"] for r in src._rows("/entity/store")] == [0, 1, 2, 3, 4]
    assert pages == [0, 2, 4]


def test_create_move_makes_an_unposted_draft(source, api):
    result = source.create_move(S1, S2, [(KZ74, 3), (TOY, 0), (GONE, 1)], "Qoldiq agenti #7")
    post = api.requests[-1]
    body = json.loads(post.content)
    assert post.method == "POST" and post.url.path.endswith("/entity/move")
    assert body["applicable"] is False
    assert body["organization"]["meta"]["href"].endswith("/entity/organization/org1")
    assert body["sourceStore"]["meta"] == {"href": S1, "type": "store", "mediaType": "application/json"}
    assert body["targetStore"]["meta"]["href"] == S2
    assert body["positions"] == [
        {"quantity": 3, "assortment": {"meta": {"href": KZ74, "type": "variant", "mediaType": "application/json"}}},
        {"quantity": 1, "assortment": {"meta": {"href": GONE, "type": "product", "mediaType": "application/json"}}},
    ]
    assert body["description"] == "Qoldiq agenti #7"
    assert (result.name, result.link) == ("00042", "https://online.moysklad.ru/app/#move/edit?id=m1")


def test_configured_organization_skips_the_lookup(api):
    src = MoySkladSource("T", org_id="org9", transport=httpx.MockTransport(api))
    src.create_move(S1, S2, [(KZ74, 1)], "")
    body = json.loads(api.requests[-1].content)
    assert body["organization"]["meta"]["href"] == f"{BASE}/entity/organization/org9"
    assert len(api.requests) == 1


def test_deadline_stops_before_starting_a_request(api):
    now = [50.0]
    src = MoySkladSource("T", transport=httpx.MockTransport(api), deadline=50.5, clock=lambda: now[0])
    with pytest.raises(MoySkladError, match="time limit"):
        src.snapshot()
    assert api.requests == []


def test_no_retry_when_the_wait_would_pass_the_deadline(api):
    api.fail_first = 1  # asks to wait 1.5 s
    src = MoySkladSource("T", transport=httpx.MockTransport(api), deadline=12.0, clock=lambda: 10.0)
    with pytest.raises(MoySkladError, match="no time left"):
        src.snapshot()


def test_parallel_and_sequential_give_the_same_snapshot(api):
    one = MoySkladSource("T", transport=httpx.MockTransport(api), workers=1).snapshot()
    four = MoySkladSource("T", transport=httpx.MockTransport(api), workers=4).snapshot()
    assert one.stores == four.stores and list(one.products) == list(four.products)
    assert (one.stock, one.sold_long, one.sold_short) == (four.stock, four.sold_long, four.sold_short)
