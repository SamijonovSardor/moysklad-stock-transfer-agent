from qoldiq import fmt
from qoldiq.engine import Line, Route


def line(name="Kombinezon qishki 74", qty=5, **kw):
    base = dict(product_id="p", product_name=name, article="KZQ-74", qty=qty, unit_cost=185_000, max_qty=9,
                target_stock=0, target_rate=0.3, source_stock=9, source_rate=0.1, source_sold_long=6,
                source_stock_days=34)
    return Line(**{**base, **kw})


def test_numbers():
    assert fmt.num(1_234_567) == "1 234 567"
    assert fmt.num(1.26) == "1,3"
    assert fmt.som(925_000.4) == "925 000 so'm"
    assert fmt.mln(19_400_000) == "19,4 mln so'm"
    assert fmt.mln(480_000) == "480 000 so'm"


def test_pace_reads_naturally_for_slow_and_fast_goods():
    assert fmt.pace(1.4) == "kuniga ~1,4 dona"
    assert fmt.pace(0.3) == "oyiga ~9 dona"
    assert fmt.pace(0.01) == "oyiga ~1 dona"


def test_parse_edit():
    assert fmt.parse_edit("1=4 3=0") == {1: 4, 3: 0}
    assert fmt.parse_edit("1 = 4, 2=10") == {1: 4, 2: 10}
    assert fmt.parse_edit("bilmadim") is None


def test_route_card_text():
    route = Route("a", "Yakkasaroy", "b", "Mirzo Ulug'bek <test>", [
        line(),
        line("Kurtka demisezon 110", qty=0, source_rate=0, source_stock_days=76),
    ])
    text = fmt.route_text(route, 60, status="✅ Tasdiqladi")
    assert "Mirzo Ulug'bek &lt;test&gt;" in text  # apostrophe stays readable, HTML is escaped
    assert "5 dona · 925 000 so'mlik tovar" in text
    assert "tugagan, oyiga ~9 dona sotiladi" in text
    assert "Yakkasaroy: 9 dona, 90 kunlik zaxira" in text
    assert "<s>2. Kurtka demisezon 110</s> — olib tashlandi" in text
    assert text.endswith("✅ Tasdiqladi")


def test_dead_source_reason_mentions_days_on_shelf():
    route = Route("a", "Sergeli", "b", "Chilonzor", [line(source_rate=0, source_stock_days=84, target_stock=2)])
    text = fmt.route_text(route, 60)
    assert "Sergeli: 60 kunda sotilmagan, 84 kundan beri turibdi" in text
    assert "Chilonzor: 2 dona qolgan, 6 kunga yetadi" in text


def test_header_and_empty_day():
    route = Route("a", "A", "b", "B", [line()])
    assert "1 ta yo'nalish, 5 dona, 925 000 so'mlik tovar" in fmt.run_header([route], "05.12.2026 09:00")
    assert "topilmadi" in fmt.run_header([], "05.12.2026 09:00")


def test_weekly_text():
    stats = {"since": "28.11", "until": "05.12", "routes_total": 10, "approved": 6, "rejected": 2, "expired": 1,
             "pending": 1, "edited": 3, "approved_qty": 48, "approved_value": 12_500_000, "questions": 14,
             "thumbs_up": 9, "thumbs_down": 2, "avg_latency_s": 6.24, "errors": 0}
    text = fmt.weekly_text(stats)
    assert "6 tasdiqlandi, 2 rad etildi" in text
    assert "Tasdiqlanish ulushi: 75%" in text
    assert "12 500 000 so'm" in text
    assert "👍 9 / 👎 2" in text
