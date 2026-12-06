from collections import defaultdict

from conftest import make_snapshot
from qoldiq import engine
from qoldiq.engine import Params

P = Params()


def test_daily_rate_takes_the_faster_window():
    assert engine.daily_rate(60, 0, 60, 14) == 1.0
    assert engine.daily_rate(60, 28, 60, 14) == 2.0  # selling faster lately
    assert engine.daily_rate(0, 0, 60, 14) == 0.0


def test_dead_stock_goes_to_the_branch_that_ran_out():
    snap = make_snapshot(
        ["A", "B"], {"x": 50_000},
        [("x", "A", 10, 0, 0, 60),   # nothing sold in 60 days, sitting 60 days: dead
         ("x", "B", 0, 30, 7, None)],  # sells 0.5 a day, shelf empty
    )
    routes = engine.propose(snap, P)
    assert len(routes) == 1
    route = routes[0]
    assert (route.source_id, route.target_id) == ("A", "B")
    line = route.lines[0]
    # B needs 21 days of sales: ceil(21 * 0.5) = 11; A has 10.
    assert line.qty == 10
    assert line.max_qty == 10
    assert line.value == 500_000


def test_fresh_arrival_with_no_sales_is_not_dead():
    snap = make_snapshot(["A", "B"], {"x": 50_000},
                         [("x", "A", 10, 0, 0, 12), ("x", "B", 0, 30, 7, None)])
    assert engine.propose(snap, P) == []


def test_unknown_days_on_shelf_is_not_dead():
    snap = make_snapshot(["A", "B"], {"x": 50_000},
                         [("x", "A", 10, 0, 0, None), ("x", "B", 0, 30, 7, None)])
    assert engine.propose(snap, P) == []


def test_sending_branch_keeps_a_month_of_its_own_sales():
    snap = make_snapshot(
        ["A", "B"], {"x": 10_000},
        [("x", "A", 100, 60, 14, 20),  # 1 a day, 100 days of stock: keeps 30, can give 70
         ("x", "B", 4, 120, 28, 5)],  # 2 a day, 2 days left: needs 42 - 4 = 38
    )
    line = engine.propose(snap, P)[0].lines[0]
    assert line.qty == 38
    assert line.max_qty == 70  # can be raised by hand up to what A can spare


def test_branch_with_enough_stock_gets_nothing():
    snap = make_snapshot(["A", "B"], {"x": 10_000},
                         [("x", "A", 100, 60, 14, 20), ("x", "B", 20, 120, 28, 5)])  # B: 10 days left
    assert engine.propose(snap, P) == []


def test_small_cheap_lines_are_dropped_but_expensive_ones_kept():
    def one_unit(product: str, cost: float):
        # A has 1 dead unit; B sells 0.1 a day with an empty shelf and needs ceil(2.1) = 3.
        return make_snapshot(["A", "B"], {product: cost},
                             [(product, "A", 1, 0, 0, 90), (product, "B", 0, 6, 1, None)])

    cheap, pram = one_unit("cheap", 20_000), one_unit("pram", 2_900_000)
    assert engine.propose(cheap, P) == []
    assert engine.propose(pram, P)[0].lines[0].qty == 1


def test_the_branch_that_runs_out_first_is_served_first():
    snap = make_snapshot(
        ["A", "B", "C"], {"x": 50_000},
        [("x", "A", 5, 0, 0, 80),       # 5 dead units
         ("x", "B", 3, 60, 14, 10),     # 3 days left
         ("x", "C", 0, 60, 14, None)],  # empty: goes first
    )
    routes = {r.target_id: r for r in engine.propose(snap, P)}
    assert routes["C"].lines[0].qty == 5  # needs 21, gets all 5
    assert "B" not in routes


def test_lines_are_grouped_into_routes_sorted_by_value():
    snap = make_snapshot(
        ["A", "B", "C"], {"x": 50_000, "y": 900_000},
        [("x", "A", 10, 0, 0, 60), ("x", "B", 0, 30, 7, None),
         ("y", "A", 3, 0, 0, 60), ("y", "C", 0, 6, 2, None)],
    )
    routes = engine.propose(snap, P)
    assert [(r.source_id, r.target_id) for r in routes] == [("A", "C"), ("A", "B")]  # 2.7 mln before 0.5 mln


def test_demo_proposals_never_overdraw_a_source_or_overfill_a_target(demo_snapshot):
    pos = engine.positions(demo_snapshot)
    given, received = defaultdict(int), defaultdict(int)
    routes = engine.propose(demo_snapshot, P)
    assert 3 <= len(routes) <= 15
    for r in routes:
        assert r.source_id != r.target_id
        for line in r.lines:
            assert line.qty >= 1
            given[(line.product_id, r.source_id)] += line.qty
            received[(line.product_id, r.target_id)] += line.qty
    for key, qty in given.items():
        assert qty <= engine.surplus_qty(pos[key], P)
    for key, qty in received.items():
        assert qty <= engine.need_qty(pos[key], P)


def test_demo_is_deterministic(demo_snapshot):
    first = [(r.source_name, r.target_name, [(l.product_name, l.qty) for l in r.lines])
             for r in engine.propose(demo_snapshot, P)]
    again = [(r.source_name, r.target_name, [(l.product_name, l.qty) for l in r.lines])
             for r in engine.propose(demo_snapshot, P)]
    assert first == again


def test_dead_stock_nobody_needs_is_reported_not_moved(demo_snapshot):
    dead = engine.slow_movers(demo_snapshot, P)
    moved = {(l.product_id, r.source_id) for r in engine.propose(demo_snapshot, P) for l in r.lines}
    names = {demo_snapshot.products[ps.product_id].name for ps in dead}
    assert "Velosiped 3 g'ildirakli" in names  # winter: no branch sells bicycles
    assert any((ps.product_id, ps.store_id) not in moved for ps in dead)


def test_branch_summary_adds_up(demo_snapshot):
    sid = next(s.id for s in demo_snapshot.stores.values() if s.name == "Sergeli")
    summary = engine.branch_summary(demo_snapshot, sid, P)
    assert summary["store"] == "Sergeli"
    assert summary["dead_stock_value_som"] <= summary["stock_value_som"]
    assert summary["running_out_items"] == len(engine.running_out(demo_snapshot, P, sid))


def test_without_drops_recently_approved_lines():
    snap = make_snapshot(
        ["A", "B", "C"], {"x": 50_000, "y": 900_000},
        [("x", "A", 10, 0, 0, 60), ("x", "B", 0, 30, 7, None),
         ("y", "A", 3, 0, 0, 60), ("y", "C", 0, 6, 2, None)],
    )
    routes = engine.propose(snap, P)
    assert [(r.target_id, [l.product_id for l in r.lines]) for r in routes] == [("C", ["y"]), ("B", ["x"])]
    left = engine.without(routes, {("y", "C")})  # y to C was approved yesterday
    assert [(r.target_id, [l.product_id for l in r.lines]) for r in left] == [("B", ["x"])]
    assert engine.without(routes, set()) == routes
