import json

import pytest

from qoldiq import engine
from qoldiq.tools import TOOL_NAMES, TOOLS, Toolbox, ToolError


@pytest.fixture
def tb(demo_source):
    return Toolbox(demo_source.snapshot)


@pytest.mark.parametrize("written, store", [
    ("Sergeli", "Sergeli"),
    ("sergelida", "Sergeli"),
    ("Mirzo Ulugʻbek", "Mirzo Ulug'bek"),  # a different apostrophe
    ("mirzo ulugbek", "Mirzo Ulug'bek"),
    ("Yunusobodda", "Yunusobod"),
    ("chilonzor", "Chilonzor"),
])
def test_store_names_as_people_write_them(tb, written, store):
    assert tb.resolve_store(written).name == store


def test_unknown_store_lists_the_real_ones(tb):
    with pytest.raises(ToolError, match="Chilonzor"):
        tb.resolve_store("Toshkent shahri")


def test_product_stock_covers_every_branch(tb):
    out = tb.product_stock("kombinezon 74")
    assert out["product"] == "Kombinezon qishki 74"
    assert len(out["by_store"]) == 5
    assert out["unit_cost_som"] == 185_000
    assert sum(r["stock"] for r in out["by_store"]) >= 0


def test_ambiguous_product_asks_back(tb):
    out = tb.product_stock("kombinezon")
    assert out["ambiguous"] is True
    assert "Kombinezon qishki 68" in out["candidates"]


def test_unknown_product(tb):
    with pytest.raises(ToolError):
        tb.product_stock("televizor")


def test_find_products(tb):
    names = [p["product"] for p in tb.find_products("taglik")["products"]]
    assert "Taglik 4 (7-14 kg), 52 dona" in names


def test_slow_movers_and_running_out_match_the_engine(tb):
    snap = tb.snapshot()
    slow = tb.slow_movers("Sergeli", 50)
    sid = tb.resolve_store("Sergeli").id
    assert slow["items_total"] == len(engine.slow_movers(snap, tb.params, sid))
    assert all(i["store"] == "Sergeli" for i in slow["items"])
    out = tb.running_out("", 50)
    assert out["items_total"] == len(engine.running_out(snap, tb.params))
    assert all(i["days_left"] < 7 for i in out["items"])


def test_transfer_proposals_match_the_engine(tb):
    out = tb.transfer_proposals(30)
    routes = engine.propose(tb.snapshot(), tb.params)
    assert out["routes_total"] == len(routes)
    assert out["value_total_som"] == round(sum(r.total_value for r in routes))


def test_branch_overview(tb):
    out = tb.branch_overview("yakkasaroy")
    assert out["store"] == "Yakkasaroy" and out["stock_value_som"] > 0


def test_call_returns_json_and_refuses_unknown_tools(tb):
    data = json.loads(tb.call("list_stores", {}))
    assert len(data["stores"]) == 5
    with pytest.raises(ToolError):
        tb.call("create_move", {})
    with pytest.raises(ToolError):
        tb.call("snapshot", {})  # a real method, but not a tool


def test_snapshot_is_cached():
    calls = []

    def load():
        calls.append(1)
        return "snap"

    tb = Toolbox(load, ttl_s=900)
    tb.snapshot(), tb.snapshot()
    assert len(calls) == 1
    tb.snapshot(refresh=True)
    assert len(calls) == 2


def test_tool_schemas_fit_strict_mode():
    assert TOOL_NAMES == {"list_stores", "find_products", "product_stock", "branch_overview",
                          "slow_movers", "running_out", "transfer_proposals"}
    for tool in TOOLS:
        schema = tool["input_schema"]
        assert schema["additionalProperties"] is False
        assert set(schema["required"]) == set(schema["properties"])
