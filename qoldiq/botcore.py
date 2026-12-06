"""The Telegram side's texts, buttons, limits and edit rules, shared by bot.py (aiogram) and
make_app.py (the Make version), so both behave and read the same. Plain Python, no Telegram library."""
from __future__ import annotations

from . import fmt
from .engine import Line

MAX_ROUTES = 15  # transfer cards per run; the rest come back in the next run
APPROVED_HOLD_DAYS = 3  # an approved transfer is not proposed again for this long (the draft may not be posted yet)

HELP = (
    "Men filiallar orasida tovar ko'chirishni taklif qiladigan yordamchiman.\n\n"
    "Har kuni ertalab qaysi tovarni qaysi filialdan qaysi filialga ko'chirish kerakligini yuboraman — "
    "tasdiqlasangiz, MoySklad'da ko'chirish hujjati qoralama holida yaratiladi.\n\n"
    "/takliflar — takliflarni hozir olish\n"
    "/hisobot — haftalik hisobot\n"
    "/bekor — sonni o'zgartirishni bekor qilish\n\n"
    "Savolni oddiy yozing, masalan: «Sergelida nima sotilmay yotibdi?» yoki «Kombinezon 74 qaysi filialda bor?»"
)

COMMANDS = [
    ("takliflar", "Ko'chirish takliflari"),
    ("hisobot", "Haftalik hisobot"),
    ("bekor", "Tahrirni bekor qilish"),
    ("help", "Yordam"),
]

STATUS_TEXT = {
    "approving": "Bu taklif hozir tasdiqlanmoqda.",
    "approved": "Bu taklif allaqachon tasdiqlangan.",
    "rejected": "Bu taklif rad etilgan.",
    "expired": "Bu taklif eskirgan. /takliflar bilan yangisini oling.",
}

NOT_FOUND = "Taklif topilmadi."
NO_ACCESS = "Ruxsat yo'q."
ALL_ZERO = "Hamma qatorlar 0 ta. Rad eting yoki sonlarni o'zgartiring."
CREATING = "Hujjat yaratilmoqda…"
REJECTED = "Rad etildi."
THANKS = "Rahmat!"
CANCELLED = "Bekor qilindi."
UNKNOWN_COMMAND = "Bunday buyruq yo'q. /help"
EDIT_PROMPT = ("Yangi sonlarni qator raqami bilan yozing, masalan: <code>1=4 3=0</code>\n"
               "0 — qatorni olib tashlash. Bekor qilish: /bekor")
EDIT_UNCLEAR = "Tushunmadim. Masalan: <code>1=4 3=0</code>. Bekor qilish: /bekor"
EDIT_DONE = "Yangilandi. Endi kartadagi tugma bilan tasdiqlang."
EDITED_STATUS = "✏️ Sonlar o'zgartirildi."


def deny_text(chat_id: int) -> str:
    return (f"Bu bot faqat ruxsat berilgan xodimlar uchun.\nChat ID: <code>{chat_id}</code> "
            "— uni administratorga yuboring.")


def move_comment(route_id: int, by: str) -> str:
    return f"Qoldiq agenti taklifi #{route_id}. Tasdiqladi: {by}"


def approved_status(by: str, move_name: str, move_link: str | None) -> str:
    doc = (f'<a href="{fmt.escape(move_link)}">MoySklad: ko\'chirish №{fmt.escape(move_name)}</a> (qoralama)'
           if move_link else f"Hujjat: {fmt.escape(move_name)} (demo rejim)")
    return f"✅ Tasdiqladi: {fmt.escape(by)}. {doc}"


def rejected_status(by: str) -> str:
    return f"❌ Rad etdi: {fmt.escape(by)}"


def move_failed(error: str) -> str:
    return f"Hujjat yaratilmadi: {fmt.escape(error)[:500]}\nKeyinroq qayta tasdiqlab ko'ring."


def data_failed(error: str) -> str:
    return f"Ma'lumotni olishda xatolik: {fmt.escape(error)[:500]}"


def full_name(user: dict) -> str:
    """Telegram user object -> 'First Last', like aiogram's User.full_name."""
    first = user.get("first_name") or ""
    last = user.get("last_name") or ""
    return f"{first} {last}".strip() if last else first


def route_keyboard(route_id: int) -> dict:
    """Inline keyboard of a transfer card, in Bot API form."""
    return {"inline_keyboard": [
        [{"text": "✅ Tasdiqlash", "callback_data": f"ok:{route_id}"},
         {"text": "❌ Rad etish", "callback_data": f"no:{route_id}"}],
        [{"text": "✏️ Sonini o'zgartirish", "callback_data": f"ed:{route_id}"}],
    ]}


def feedback_keyboard(qa_id: int) -> dict:
    return {"inline_keyboard": [[
        {"text": "👍 Foydali", "callback_data": f"fb:{qa_id}:1"},
        {"text": "👎 Foydasiz", "callback_data": f"fb:{qa_id}:-1"},
    ]]}


def check_edit(text: str, lines: list[Line]) -> tuple[str | None, dict[int, int], list[str]]:
    """A reply like '1=4 3=0' checked against a card's lines.

    Returns (error text or None, {line number: quantity}, notes). A quantity above what the
    sending store can spare is lowered to that, with a note.
    """
    changes = fmt.parse_edit(text or "")
    if changes is None:
        return EDIT_UNCLEAR, {}, []
    bad = [n for n in changes if n < 1 or n > len(lines)]
    if bad:
        return f"Bunday qator yo'q: {', '.join(map(str, bad))}. Qatorlar: 1–{len(lines)}.", {}, []
    notes = []
    for n, qty in list(changes.items()):
        cap = lines[n - 1].max_qty
        if qty > cap:
            changes[n] = cap
            notes.append(f"{n}-qator: {fmt.num(cap)} donadan ko'p yuborib bo'lmaydi, {fmt.num(cap)} qo'yildi.")
    return None, changes, notes
