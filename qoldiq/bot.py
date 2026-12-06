"""Telegram bot: morning transfer proposals with buttons, quantity edits, questions to the agent."""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ChatAction, ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import BotCommand, CallbackQuery, InlineKeyboardMarkup, Message

from . import botcore, engine, fmt
from .agent import Agent
from .botcore import APPROVED_HOLD_DAYS, MAX_ROUTES, STATUS_TEXT
from .config import Settings
from .engine import Params
from .fmt import escape
from .sheets import journal_rows, make_journal
from .sources import make_source
from .storage import Storage
from .tools import Toolbox

log = logging.getLogger(__name__)


@dataclass
class App:
    settings: Settings
    source: object
    toolbox: Toolbox
    storage: Storage
    agent: Agent
    journal: object | None
    pending_edit: dict[int, int] = field(default_factory=dict)  # chat_id -> route_id

    def allowed(self, chat_id: int) -> bool:
        return chat_id in self.settings.manager_chat_ids


def build_app(settings: Settings) -> App:
    source = make_source(settings)
    toolbox = Toolbox(source.snapshot, Params(), settings.snapshot_ttl_s)
    return App(
        settings=settings,
        source=source,
        toolbox=toolbox,
        storage=Storage(settings.db_path),
        agent=Agent(toolbox, settings.model, settings.fallback_model, settings.effort, settings.openrouter_api_key),
        journal=make_journal(settings.google_service_account_file, settings.google_sheet_id),
    )


def route_keyboard(route_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup.model_validate(botcore.route_keyboard(route_id))


def feedback_keyboard(qa_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup.model_validate(botcore.feedback_keyboard(qa_id))


def _tz(name: str):
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # Windows without tzdata: Tashkent is UTC+5 all year
        return timezone(timedelta(hours=5))


async def send_proposals(app: App, bot: Bot, chat_ids) -> int:
    snap = await asyncio.to_thread(app.toolbox.snapshot, True)
    routes = engine.propose(snap, app.toolbox.params)
    routes = engine.without(routes, app.storage.recently_approved(APPROVED_HOLD_DAYS))[:MAX_ROUTES]
    ids = app.storage.save_run(app.source.name, snap.taken_at, snap.window_long, routes, fmt.MAX_LINES)
    header = fmt.run_header(routes, snap.taken_at.strftime("%d.%m.%Y %H:%M"))
    for chat_id in chat_ids:
        await bot.send_message(chat_id, header)
        for rid in ids:
            rec = app.storage.get_route(rid)
            msg = await bot.send_message(chat_id, fmt.route_text(rec.route, rec.window_long),
                                         reply_markup=route_keyboard(rid))
            app.storage.remember_message(rid, chat_id, msg.message_id)
    return len(ids)


async def refresh_cards(app: App, bot: Bot, route_id: int, status: str = "", buttons: bool = False) -> None:
    rec = app.storage.get_route(route_id)
    text = fmt.route_text(rec.route, rec.window_long, status)
    for chat_id, message_id in app.storage.messages(route_id):
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id,
                                        reply_markup=route_keyboard(route_id) if buttons else None)
        except Exception:  # message deleted or unchanged
            log.debug("could not edit card %s in %s", route_id, chat_id, exc_info=True)


def build_router(app: App) -> Router:
    router = Router()

    async def deny(message: Message) -> bool:
        if app.allowed(message.chat.id):
            return False
        await message.answer(botcore.deny_text(message.chat.id))
        return True

    @router.message(CommandStart())
    @router.message(Command("help"))
    async def start(message: Message):
        if await deny(message):
            return
        await message.answer(escape(botcore.HELP))

    @router.message(Command("takliflar"))
    async def proposals(message: Message, bot: Bot):
        if await deny(message):
            return
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        try:
            await send_proposals(app, bot, [message.chat.id])
        except Exception as e:
            log.exception("proposals failed")
            await message.answer(botcore.data_failed(str(e)))

    @router.message(Command("hisobot"))
    async def report(message: Message):
        if await deny(message):
            return
        await message.answer(fmt.weekly_text(app.storage.weekly_stats()))

    @router.message(Command("bekor"))
    async def cancel(message: Message):
        if await deny(message):
            return
        app.pending_edit.pop(message.chat.id, None)
        await message.answer(botcore.CANCELLED)

    async def check_pending(cb: CallbackQuery, route_id: int):
        rec = app.storage.get_route(route_id)
        if rec is None:
            await cb.answer(botcore.NOT_FOUND, show_alert=True)
            return None
        if rec.status != "pending":
            await cb.answer(STATUS_TEXT.get(rec.status, rec.status), show_alert=True)
            return None
        return rec

    @router.callback_query(F.data.startswith("ok:"))
    async def approve(cb: CallbackQuery, bot: Bot):
        if not app.allowed(cb.message.chat.id):
            return await cb.answer(botcore.NO_ACCESS, show_alert=True)
        route_id = int(cb.data[3:])
        rec = await check_pending(cb, route_id)
        if rec is None:
            return
        lines = [(l.product_id, l.qty) for l in rec.route.lines if l.qty > 0]
        if not lines:
            return await cb.answer(botcore.ALL_ZERO, show_alert=True)
        if not app.storage.claim(route_id):
            return await cb.answer(STATUS_TEXT["approving"], show_alert=True)
        await cb.answer(botcore.CREATING)
        by = cb.from_user.full_name
        comment = botcore.move_comment(route_id, by)
        try:
            move = await asyncio.to_thread(app.source.create_move, rec.route.source_id, rec.route.target_id, lines, comment)
        except Exception as e:
            app.storage.release(route_id)
            log.exception("create_move failed")
            await cb.message.answer(botcore.move_failed(str(e)))
            return
        app.storage.approve(route_id, by, move)
        if app.journal is not None:
            try:
                await asyncio.to_thread(app.journal.append, journal_rows(rec.route, move.name, by))
            except Exception:
                log.exception("Google Sheets append failed")
        await refresh_cards(app, bot, route_id, botcore.approved_status(by, move.name, move.link))

    @router.callback_query(F.data.startswith("no:"))
    async def reject(cb: CallbackQuery, bot: Bot):
        if not app.allowed(cb.message.chat.id):
            return await cb.answer(botcore.NO_ACCESS, show_alert=True)
        route_id = int(cb.data[3:])
        if await check_pending(cb, route_id) is None:
            return
        by = cb.from_user.full_name
        if app.storage.reject(route_id, by):
            await cb.answer(botcore.REJECTED)
            await refresh_cards(app, bot, route_id, botcore.rejected_status(by))

    @router.callback_query(F.data.startswith("ed:"))
    async def edit(cb: CallbackQuery):
        if not app.allowed(cb.message.chat.id):
            return await cb.answer(botcore.NO_ACCESS, show_alert=True)
        route_id = int(cb.data[3:])
        if await check_pending(cb, route_id) is None:
            return
        app.pending_edit[cb.message.chat.id] = route_id
        await cb.answer()
        await cb.message.answer(botcore.EDIT_PROMPT)

    @router.callback_query(F.data.startswith("fb:"))
    async def feedback(cb: CallbackQuery):
        _, qa_id, value = cb.data.split(":")
        app.storage.set_feedback(int(qa_id), int(value))
        await cb.answer(botcore.THANKS)
        try:
            await cb.message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass

    async def apply_edit(message: Message, bot: Bot, route_id: int):
        if fmt.parse_edit(message.text or "") is None:
            await message.answer(botcore.EDIT_UNCLEAR)
            return
        rec = app.storage.get_route(route_id)
        if rec is None or rec.status != "pending":
            app.pending_edit.pop(message.chat.id, None)
            await message.answer(STATUS_TEXT.get(rec.status if rec else "", botcore.NOT_FOUND))
            return
        error, changes, notes = botcore.check_edit(message.text or "", rec.route.lines)
        if error:
            await message.answer(error)
            return
        app.storage.set_quantities(route_id, changes)
        app.pending_edit.pop(message.chat.id, None)
        await refresh_cards(app, bot, route_id, botcore.EDITED_STATUS, buttons=True)
        await message.answer("\n".join(notes + [botcore.EDIT_DONE]))

    @router.message(F.text)
    async def question(message: Message, bot: Bot):
        if await deny(message):
            return
        if message.chat.id in app.pending_edit:
            return await apply_edit(message, bot, app.pending_edit[message.chat.id])
        if message.text.startswith("/"):
            return await message.answer(botcore.UNKNOWN_COMMAND)
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
        reply = await app.agent.answer(message.chat.id, message.text)
        qa_id = app.storage.log_qa(message.chat.id, message.text, reply.text, reply.tools_used, reply.latency_ms,
                                   reply.input_tokens, reply.output_tokens, reply.error)
        await message.answer(reply.text[:4000], parse_mode=None, reply_markup=feedback_keyboard(qa_id))

    return router


async def daily_loop(app: App, bot: Bot) -> None:
    tz = _tz(app.settings.timezone)
    hh, mm = (int(x) for x in app.settings.daily_time.split(":"))
    while True:
        now = datetime.now(tz)
        nxt = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now:
            nxt += timedelta(days=1)
        await asyncio.sleep((nxt - now).total_seconds())
        try:
            await send_proposals(app, bot, sorted(app.settings.manager_chat_ids))
            if nxt.weekday() == 0:  # Monday: last week's quality report
                text = fmt.weekly_text(app.storage.weekly_stats())
                for chat_id in sorted(app.settings.manager_chat_ids):
                    await bot.send_message(chat_id, text)
        except Exception:
            log.exception("scheduled run failed")


async def run_bot(settings: Settings) -> None:
    if not settings.telegram_token:
        raise SystemExit("TELEGRAM_BOT_TOKEN is not set")
    app = build_app(settings)
    bot = Bot(settings.telegram_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(build_router(app))

    async def on_startup(bot: Bot):
        await bot.set_my_commands([BotCommand(command=c, description=d) for c, d in botcore.COMMANDS])
        dp["daily_task"] = asyncio.create_task(daily_loop(app, bot))  # keep a reference so it is not collected
        log.info("bot started: source=%s, managers=%s, daily at %s", app.source.name,
                 sorted(settings.manager_chat_ids), settings.daily_time)

    dp.startup.register(on_startup)
    await dp.start_polling(bot)
