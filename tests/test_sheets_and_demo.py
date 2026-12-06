import json
from datetime import datetime

from qoldiq.engine import Line, Route
from qoldiq.sheets import HEADER, journal_rows, make_journal


def test_journal_rows_skip_removed_lines():
    route = Route("a", "Sergeli", "b", "Chilonzor", [
        Line("p1", "Avtokreslo 0-13 kg", "AVK-013", 2, 1_100_000, 2, 0, 0.07, 2, 0, 0, 56),
        Line("p2", "Temir yo'l to'plami", "TYT-03", 0, 350_000, 2, 0, 0.07, 3, 0, 0, 65),
    ])
    rows = journal_rows(route, "00042", "Ali", datetime(2026, 12, 5, 9, 30))
    assert rows == [["2026-12-05 09:30", "00042", "Sergeli", "Chilonzor", "Avtokreslo 0-13 kg", "AVK-013",
                     2, 1_100_000, 2_200_000, "Ali"]]
    assert len(rows[0]) == len(HEADER)


def test_sheets_are_optional():
    assert make_journal("", "") is None


def test_demo_transfers_are_saved_locally(demo_source):
    result = demo_source.create_move("s1", "s2", [("p1", 3)], "test")
    assert result.name == "DEMO-0001" and result.link is None
    saved = json.loads(demo_source.moves_path.read_text(encoding="utf-8"))
    assert saved[0]["applicable"] is False and saved[0]["positions"] == [{"product_id": "p1", "quantity": 3}]
    assert demo_source.create_move("s1", "s2", [("p1", 1)], "").name == "DEMO-0002"
