"""Builds data/demo.json: a fictional 5-branch children's goods chain with 53 SKUs.

The data tells the story the agent is built for. Part of the range was bought centrally and
split equally between branches, although each branch sells differently: young families in
Sergeli buy small sizes, diapers and formula; Mirzo Ulug'bek buys big sizes and strollers;
the small Yakkasaroy branch sells little. After a few weeks some branches have run out while
others hold stock that does not move. The rest of the range was ordered per branch and is
balanced, so the agent has to find the real cases among normal ones.

Deterministic: the same seed gives the same file. Run: python scripts/make_demo.py
"""
from __future__ import annotations

import json
import math
import random
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "demo.json"
GENERATED_AT = "2026-12-05T08:30:00"
WINDOW_LONG, WINDOW_SHORT = 60, 14
NS = uuid.UUID("6f1c1a52-0f7e-4c55-9a51-1b2c3d4e5f60")

STORES = ["Chilonzor", "Yunusobod", "Sergeli", "Mirzo Ulug'bek", "Yakkasaroy"]

# How well each category sells in each branch, relative to the others.
PROFILE = {
    "Chilonzor":      {"kiyim": 1.3, "poyabzal": 1.2, "oyinchoq": 1.0, "gigiyena": 1.5, "oziq": 1.4, "katta": 0.9, "aksessuar": 1.2},
    "Yunusobod":      {"kiyim": 1.1, "poyabzal": 1.0, "oyinchoq": 1.4, "gigiyena": 1.0, "oziq": 0.9, "katta": 1.2, "aksessuar": 1.0},
    "Sergeli":        {"kiyim": 1.0, "poyabzal": 0.9, "oyinchoq": 0.5, "gigiyena": 1.6, "oziq": 1.5, "katta": 0.4, "aksessuar": 1.1},
    "Mirzo Ulug'bek": {"kiyim": 1.2, "poyabzal": 1.1, "oyinchoq": 1.2, "gigiyena": 0.8, "oziq": 0.8, "katta": 1.6, "aksessuar": 0.9},
    "Yakkasaroy":     {"kiyim": 0.5, "poyabzal": 0.6, "oyinchoq": 0.9, "gigiyena": 0.5, "oziq": 0.5, "katta": 0.6, "aksessuar": 0.6},
}
# Small sizes sell better in Sergeli, big sizes in Mirzo Ulug'bek.
SIZE_SKEW = {"Sergeli": -0.7, "Mirzo Ulug'bek": 0.6}
CATEGORY_NAMES = {
    "kiyim": "Kiyim", "poyabzal": "Poyabzal", "oyinchoq": "O'yinchoqlar", "gigiyena": "Gigiyena",
    "oziq": "Bolalar ovqati", "katta": "Aravacha va mebel", "aksessuar": "Aksessuarlar",
}

# (name, article prefix, category, cost in so'm, sizes or None, chain sales per day per size,
#  split equally?, days since that delivery, units each branch got (None = 45 days of chain sales))
RANGE = [
    ("Kombinezon qishki", "KZQ", "kiyim", 185_000, [68, 74, 80, 86], [0.8, 1.4, 1.3, 0.9], True, 34, None),
    ("Bodi paxta, 3 dona", "BDP", "kiyim", 69_000, [56, 62, 68, 74], [0.9, 1.1, 1.0, 0.8], False, 0, None),
    ("Kurtka demisezon", "KRD", "kiyim", 240_000, [98, 104, 110, 116], [0.15, 0.2, 0.2, 0.15], True, 75, 4),
    ("Pijama flanel", "PJF", "kiyim", 78_000, [92, 98, 104], [0.5, 0.6, 0.5], False, 0, None),
    ("Shapka trikotaj", "SHT", "kiyim", 45_000, [46, 48, 50], [0.6, 0.7, 0.5], False, 0, None),
    ("Botinka qishki", "BTQ", "poyabzal", 210_000, [22, 24, 26, 28], [0.5, 0.8, 0.8, 0.6], True, 38, None),
    ("Krossovka yengil", "KRY", "poyabzal", 155_000, [25, 27, 29], [0.25, 0.3, 0.25], False, 0, None),
    ("Konstruktor, 500 detal", "KNS-500", "oyinchoq", 165_000, None, [0.9], True, 41, None),
    ("Radio boshqariladigan mashina", "RBM-01", "oyinchoq", 290_000, None, [0.6], True, 47, None),
    ("Qo'g'irchoq uyi", "QUY-02", "oyinchoq", 420_000, None, [0.25], True, 82, 3),
    ("Yumshoq ayiq, 60 sm", "AYQ-60", "oyinchoq", 95_000, None, [0.8], False, 0, None),
    ("Rivojlantiruvchi gilamcha", "RGL-01", "oyinchoq", 260_000, None, [0.3], False, 0, None),
    ("Pazl, 1000 bo'lak", "PZL-1000", "oyinchoq", 70_000, None, [0.5], False, 0, None),
    ("Temir yo'l to'plami", "TYT-03", "oyinchoq", 350_000, None, [0.3], True, 66, 3),
    ("Taglik 4 (7-14 kg), 52 dona", "TGL-4", "gigiyena", 118_000, None, [4.0], True, 19, None),
    ("Taglik 3 (5-9 kg), 60 dona", "TGL-3", "gigiyena", 112_000, None, [3.0], False, 0, None),
    ("Taglik-trusik 5 (12-17 kg), 40 dona", "TGT-5", "gigiyena", 125_000, None, [2.5], False, 0, None),
    ("Nam salfetka, 72 dona", "NSF-72", "gigiyena", 14_000, None, [8.0], False, 0, None),
    ("Bolalar shampuni, 300 ml", "SHM-300", "gigiyena", 32_000, None, [1.2], False, 0, None),
    ("Bolalar kremi, 100 ml", "KRM-100", "gigiyena", 27_000, None, [1.5], False, 0, None),
    ("Quruq sut aralashmasi 1 (0-6 oy), 800 g", "QSA-1", "oziq", 165_000, None, [2.0], True, 22, None),
    ("Quruq sut aralashmasi 2 (6-12 oy), 800 g", "QSA-2", "oziq", 158_000, None, [2.2], False, 0, None),
    ("Bo'tqa grechka, 200 g", "BTG-200", "oziq", 29_000, None, [2.5], False, 0, None),
    ("Meva pyuresi olma, 90 g", "MPO-90", "oziq", 9_500, None, [6.0], False, 0, None),
    ("Aravacha 3 in 1", "ARV-31", "katta", 2_900_000, None, [0.2], True, 70, 4),
    ("Aravacha yengil (sayr uchun)", "ARV-SY", "katta", 1_350_000, None, [0.15], False, 0, None),
    ("Avtokreslo 0-13 kg", "AVK-013", "katta", 1_100_000, None, [0.2], True, 58, 4),
    ("Bolalar karavoti", "KRV-01", "katta", 1_600_000, None, [0.08], False, 0, None),
    ("Ovqatlantirish stulchasi", "OVS-01", "katta", 780_000, None, [0.15], False, 0, None),
    ("Yurgizgich", "YRG-01", "katta", 450_000, None, [0.2], False, 0, None),
    ("Velosiped 3 g'ildirakli", "VLS-3", "katta", 690_000, None, [0.03], True, 96, 3),
    ("Termos bolalar, 350 ml", "TRM-350", "aksessuar", 85_000, None, [0.4], False, 0, None),
    ("Butilka, 250 ml", "BTL-250", "aksessuar", 48_000, None, [1.0], False, 0, None),
    ("So'rg'ich, 2 dona", "SRG-2", "aksessuar", 35_000, None, [1.2], False, 0, None),
    ("Bolalar vannasi", "VNN-01", "aksessuar", 140_000, None, [0.3], False, 0, None),
]
# Goods a branch does not sell at all (wrong season, wrong neighbourhood).
NEVER_SELLS = {
    ("Qo'g'irchoq uyi", "Sergeli"),
    ("Temir yo'l to'plami", "Sergeli"),
    ("Kurtka demisezon 116", "Yakkasaroy"),
    ("Kurtka demisezon 98", "Mirzo Ulug'bek"),
    ("Velosiped 3 g'ildirakli", "Yakkasaroy"),
    ("Velosiped 3 g'ildirakli", "Sergeli"),
    ("Botinka qishki 28", "Yakkasaroy"),
}


def sid(name: str) -> str:
    return str(uuid.uuid5(NS, "store/" + name))


def pid(name: str) -> str:
    return str(uuid.uuid5(NS, "product/" + name))


def poisson(rng: random.Random, lam: float) -> int:
    if lam <= 0:
        return 0
    if lam > 30:
        return max(0, round(rng.gauss(lam, math.sqrt(lam))))
    limit, k, p = math.exp(-lam), 0, 1.0
    while True:
        p *= rng.random()
        if p <= limit:
            return k
        k += 1


def weights(category: str, size_index: int, sizes: int, title: str, rng: random.Random) -> dict[str, float]:
    """Share of the chain's sales that each branch makes for one SKU."""
    raw = {}
    for store in STORES:
        w = PROFILE[store][category] * rng.uniform(0.85, 1.15)
        if sizes > 1:
            w *= max(0.1, 1 + SIZE_SKEW.get(store, 0) * (2 * size_index / (sizes - 1) - 1))
        if (title, store) in NEVER_SELLS:
            w = 0.0
        raw[store] = w
    total = sum(raw.values())
    return {s: w / total for s, w in raw.items()}


def build() -> dict:
    rng = random.Random(20261205)
    stores = [{"id": sid(s), "name": s} for s in STORES]
    products, positions = [], []

    for name, prefix, category, cost, sizes, chain_rates, equal, age, alloc_each in RANGE:
        for i, chain_rate in enumerate(chain_rates):
            size = sizes[i] if sizes else None
            title = f"{name} {size}" if size else name
            article = f"{prefix}-{size}" if size else prefix
            products.append({"id": pid(title), "name": title, "article": article,
                             "category": CATEGORY_NAMES[category], "unit_cost": cost})
            w = weights(category, i, len(chain_rates), title, rng)
            each = alloc_each or max(1, round(chain_rate * 45 / len(STORES) * rng.uniform(0.9, 1.1)))

            for store in STORES:
                rate = chain_rate * w[store]
                if equal:
                    # One delivery `age` days ago, the same quantity to every branch.
                    days_age = max(1, age + rng.randint(-2, 2))
                    sold_since = poisson(rng, rate * days_age)
                    stock = max(0, each - sold_since)
                    sold_since = each - stock
                    days_out = days_age - (sold_since / rate if rate else days_age)  # days with an empty shelf
                    days_out = max(0.0, days_out) if stock == 0 else 0.0
                    before = max(0, WINDOW_LONG - days_age)  # earlier stock sold before the delivery
                    sold_long = sold_since + poisson(rng, rate * before)
                    sold_short = poisson(rng, rate * max(0.0, WINDOW_SHORT - days_out))
                    sold_short = min(sold_short, sold_long)
                    stock_days = days_age if stock > 0 else None
                else:
                    # Ordered per branch: 18-40 days of its own sales on the shelf.
                    sold_long = poisson(rng, rate * WINDOW_LONG)
                    sold_short = min(sold_long, poisson(rng, rate * WINDOW_SHORT))
                    seen = max(sold_long / WINDOW_LONG, sold_short / WINDOW_SHORT, rate)
                    stock = max(1, round(seen * rng.uniform(18, 40)))
                    stock_days = rng.randint(6, 40)
                if stock or sold_long:
                    positions.append({
                        "product_id": pid(title), "store_id": sid(store), "stock": stock,
                        "stock_days": stock_days, "sold_long": sold_long, "sold_short": sold_short,
                    })

    return {
        "note": "Fictional data for the demo mode. Not a real company's figures.",
        "generated_at": GENERATED_AT,
        "window_long": WINDOW_LONG,
        "window_short": WINDOW_SHORT,
        "stores": stores,
        "products": products,
        "positions": positions,
    }


def main() -> None:
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{OUT}: {len(data['stores'])} stores, {len(data['products'])} products, {len(data['positions'])} positions")


if __name__ == "__main__":
    main()
