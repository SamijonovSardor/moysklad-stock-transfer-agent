from datetime import datetime, timedelta

import pytest

from qoldiq.engine import Line, Route
from qoldiq.models import MoveResult
from qoldiq.storage import Storage

TAKEN = datetime(2026, 12, 5, 9, 0)


def route(source="Sergeli", target="Chilonzor"):
    lines = [Line(f"p{i}", f"Tovar {i}", f"A{i}", qty, cost, qty + 2, 0, 0.5, 10, 0, 0, 60)
             for i, (qty, cost) in enumerate([(4, 100_000), (2, 1_000_000)], 1)]
    return Route(source.lower(), source, target.lower(), target, lines)


@pytest.fixture
def db():
    return Storage(":memory:")


def test_round_trip_and_edit(db):
    [rid] = db.save_run("demo", TAKEN, 60, [route()], max_lines=20)
    rec = db.get_route(rid)
    assert rec.status == "pending" and rec.window_long == 60
    assert [l.qty for l in rec.route.lines] == [4, 2]
    db.set_quantities(rid, {1: 3, 2: 0})
    rec = db.get_route(rid)
    assert rec.edited and [l.qty for l in rec.route.lines] == [3, 0]
    assert rec.route.lines[0].max_qty == 6  # the engine's data survives


def test_double_tap_cannot_approve_twice(db):
    [rid] = db.save_run("demo", TAKEN, 60, [route()], 20)
    assert db.claim(rid) is True
    assert db.claim(rid) is False
    db.approve(rid, "Ali", MoveResult("m1", "00012", "https://example/m1"))
    rec = db.get_route(rid)
    assert (rec.status, rec.decided_by, rec.move_name) == ("approved", "Ali", "00012")
    assert db.reject(rid, "Vali") is False


def test_failed_approval_can_be_retried(db):
    [rid] = db.save_run("demo", TAKEN, 60, [route()], 20)
    assert db.claim(rid)
    db.release(rid)
    assert db.get_route(rid).status == "pending"
    assert db.claim(rid)


def test_new_run_expires_undecided_proposals(db):
    old, done = db.save_run("demo", TAKEN, 60, [route(), route("Yakkasaroy")], 20)
    assert db.reject(done, "Ali")
    db.save_run("demo", TAKEN + timedelta(days=1), 60, [route()], 20)
    assert db.get_route(old).status == "expired"
    assert db.get_route(done).status == "rejected"
    assert db.claim(old) is False


def test_max_lines_is_respected(db):
    [rid] = db.save_run("demo", TAKEN, 60, [route()], max_lines=1)
    assert len(db.get_route(rid).route.lines) == 1


def test_card_messages(db):
    [rid] = db.save_run("demo", TAKEN, 60, [route()], 20)
    db.remember_message(rid, 111, 5)
    db.remember_message(rid, 222, 7)
    db.remember_message(rid, 111, 9)  # card sent again to the same chat
    assert sorted(db.messages(rid)) == [(111, 9), (222, 7)]


def test_weekly_stats(db):
    a, b, c = db.save_run("demo", TAKEN, 60, [route(), route("Yakkasaroy"), route("Yunusobod")], 20)
    db.set_quantities(a, {1: 3})
    db.claim(a)
    db.approve(a, "Ali", MoveResult("m1", "00012"))
    db.reject(b, "Ali")
    q1 = db.log_qa(1, "savol", "javob", ["product_stock"], 4000, 1000, 200)
    db.log_qa(1, "savol 2", None, [], 8000, 0, 0, error="connection")
    db.set_feedback(q1, 1)

    s = db.weekly_stats(until=datetime.now() + timedelta(minutes=1))
    assert (s["routes_total"], s["approved"], s["rejected"], s["pending"], s["edited"]) == (3, 1, 1, 1, 1)
    assert s["approved_qty"] == 5  # 3 + 2
    assert s["approved_value"] == 3 * 100_000 + 2 * 1_000_000
    assert (s["questions"], s["thumbs_up"], s["thumbs_down"], s["errors"]) == (2, 1, 0, 1)
    assert s["avg_latency_s"] == 6.0


def test_recently_approved_lines_are_not_proposed_again(db):
    a, b = db.save_run("demo", TAKEN, 60, [route(), route("Yakkasaroy", "Sergeli")], 20)
    db.set_quantities(a, {2: 0})  # line 2 removed before approval
    db.claim(a)
    db.approve(a, "Ali", MoveResult("m1", "00012"))
    assert db.recently_approved(3) == {("p1", "chilonzor")}
    with db.db:
        db.db.execute("UPDATE routes SET decided_at='2020-01-01T00:00:00'")
    assert db.recently_approved(3) == set()
