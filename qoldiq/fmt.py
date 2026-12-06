"""Uzbek text for Telegram: numbers, transfer cards, reports, and parsing quantity edits."""
from __future__ import annotations

import math
import re
from html import escape as _escape

from .engine import Line, Route

MAX_LINES = 20  # lines shown and sent per transfer; the rest come back in the next run


def escape(text: str) -> str:
    """Telegram HTML needs only <, > and & escaped; apostrophes stay readable (Mirzo Ulug'bek)."""
    return _escape(text, quote=False)


def num(x: float) -> str:
    """1234567 -> '1 234 567', 1.25 -> '1,3' (Uzbek decimal comma)."""
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}".replace(",", " ")
    return f"{x:,.1f}".replace(",", " ").replace(".", ",")


def som(x: float) -> str:
    return f"{num(round(x))} so'm"


def mln(x: float) -> str:
    """Short money form for headlines: 9 400 000 -> '9,4 mln so'm'."""
    if x >= 1_000_000:
        return f"{num(round(x / 1_000_000, 1))} mln so'm"
    return som(x)


def pace(rate: float) -> str:
    """Sales speed in words: 'kuniga ~1,4 dona' or, for slow goods, 'oyiga ~3 dona'."""
    if rate >= 1:
        return f"kuniga ~{num(round(rate, 1))} dona"
    return f"oyiga ~{num(max(1, round(rate * 30)))} dona"


def _target_reason(line: Line, target: str) -> str:
    if line.target_stock <= 0:
        return f"{target}: tugagan, {pace(line.target_rate)} sotiladi"
    days = line.target_stock / line.target_rate if line.target_rate else math.inf
    return f"{target}: {num(round(line.target_stock))} dona qolgan, {num(math.floor(days))} kunga yetadi ({pace(line.target_rate)} sotiladi)"


def _source_reason(line: Line, source: str, window_long: int) -> str:
    if line.source_rate == 0:
        sat = f", {line.source_stock_days} kundan beri turibdi" if line.source_stock_days is not None else ""
        return f"{source}: {window_long} kunda sotilmagan{sat}"
    days = line.source_stock / line.source_rate
    return f"{source}: {num(round(line.source_stock))} dona, {num(math.floor(days))} kunlik zaxira"


def route_text(route: Route, window_long: int, status: str = "") -> str:
    lines = [l for l in route.lines[:MAX_LINES] if l.qty > 0]
    src, dst = escape(route.source_name), escape(route.target_name)
    qty = sum(l.qty for l in lines)
    value = sum(l.value for l in lines)
    out = [f"<b>{src} → {dst}</b>", f"{num(qty)} dona · {som(value)}lik tovar", ""]
    for i, line in enumerate(route.lines[:MAX_LINES], 1):
        if line.qty <= 0:
            out.append(f"<s>{i}. {escape(line.product_name)}</s> — olib tashlandi")
            continue
        out.append(f"{i}. <b>{escape(line.product_name)}</b> — {num(line.qty)} dona")
        out.append(f"    {escape(_target_reason(line, route.target_name))}")
        out.append(f"    {escape(_source_reason(line, route.source_name, window_long))}")
    if status:
        out += ["", status]
    return "\n".join(out)


def run_header(routes: list[Route], taken_at_text: str) -> str:
    if not routes:
        return f"Bugun ko'chirish kerak bo'lgan tovar topilmadi (ma'lumot: {taken_at_text})."
    qty = sum(sum(l.qty for l in r.lines[:MAX_LINES]) for r in routes)
    value = sum(sum(l.value for l in r.lines[:MAX_LINES]) for r in routes)
    return (
        f"<b>Bugungi ko'chirish takliflari</b> (ma'lumot: {taken_at_text})\n"
        f"{len(routes)} ta yo'nalish, {num(qty)} dona, {mln(value)}lik tovar.\n"
        "Har birini tasdiqlang, sonini o'zgartiring yoki rad eting."
    )


def weekly_text(s: dict) -> str:
    sent = s["routes_total"]
    lines = [
        f"<b>Haftalik hisobot</b> ({s['since']} – {s['until']})",
        "",
        f"Takliflar: {sent} ta yo'nalish — {s['approved']} tasdiqlandi, {s['rejected']} rad etildi, "
        f"{s['expired']} eskirdi, {s['pending']} kutilmoqda.",
    ]
    if sent:
        decided = s["approved"] + s["rejected"]
        share = f"{round(100 * s['approved'] / decided)}%" if decided else "—"
        lines.append(f"Tasdiqlanish ulushi: {share}; qo'lda tahrirlangan: {s['edited']} ta.")
    lines.append(f"Tasdiqlangan ko'chirishlar: {num(s['approved_qty'])} dona, {som(s['approved_value'])}lik tovar.")
    lines += [
        "",
        f"Savollar: {s['questions']} ta, 👍 {s['thumbs_up']} / 👎 {s['thumbs_down']}, "
        f"o'rtacha javob vaqti {num(round(s['avg_latency_s'], 1))} s, xato: {s['errors']}.",
    ]
    return "\n".join(lines)


_EDIT = re.compile(r"(\d+)\s*=\s*(\d+)")


def parse_edit(text: str) -> dict[int, int] | None:
    """'1=4 3=0' -> {1: 4, 3: 0}. None when the text holds no such pair."""
    pairs = _EDIT.findall(text)
    if not pairs:
        return None
    return {int(i): int(q) for i, q in pairs}
