"""A small Telegram Bot API client over plain HTTP, for the Make version (no aiogram there)."""
from __future__ import annotations

import time

API = "https://api.telegram.org"


class TelegramError(RuntimeError):
    def __init__(self, method: str, code: int, description: str):
        super().__init__(f"Telegram {method}: {code} {description}")
        self.code = code
        self.description = description


class Telegram:
    def __init__(self, token: str, session, deadline: float | None = None, clock=time.monotonic,
                 sleep=time.sleep, api: str = API):
        """session: anything with post(url, json=, timeout=), e.g. requests.Session."""
        self.base = f"{api}/bot{token}/"
        self.session = session
        self.deadline = deadline
        self.clock = clock
        self.sleep = sleep

    def call(self, method: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        for _ in range(3):
            remaining = 30.0 if self.deadline is None else self.deadline - self.clock()
            if remaining <= 0.5:
                raise TelegramError(method, 0, "time limit reached")
            r = self.session.post(self.base + method, json=params, timeout=min(30.0, remaining))
            try:
                data = r.json()
            except ValueError:
                data = {"ok": False, "error_code": r.status_code, "description": (r.text or "")[:200]}
            if data.get("ok"):
                return data.get("result")
            wait = (data.get("parameters") or {}).get("retry_after")
            if data.get("error_code") == 429 and wait is not None and wait < remaining - 1:
                self.sleep(wait)  # flood control: Telegram says how long to wait
                continue
            raise TelegramError(method, data.get("error_code", r.status_code), data.get("description", ""))
        raise TelegramError(method, 429, "too many requests")

    def send(self, chat_id: int, text: str, keyboard: dict | None = None, html: bool = True) -> int:
        result = self.call("sendMessage", chat_id=chat_id, text=text, reply_markup=keyboard,
                           parse_mode="HTML" if html else None)
        return result["message_id"]

    def edit(self, chat_id: int, message_id: int, text: str, keyboard: dict | None = None) -> None:
        try:
            self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text,
                      parse_mode="HTML", reply_markup=keyboard)
        except TelegramError as e:
            if "not modified" not in e.description:
                raise

    def remove_keyboard(self, chat_id: int, message_id: int) -> None:
        self.call("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id)

    def answer_callback(self, callback_id: str, text: str = "", alert: bool = False) -> bool:
        """The toast under a tapped button. Never fatal: when an update waited in Make's queue,
        Telegram may refuse a late answer ("query is too old"), and the work must still be done."""
        try:
            self.call("answerCallbackQuery", callback_query_id=callback_id, text=text or None,
                      show_alert=alert or None)
            return True
        except TelegramError:
            return False

    def typing(self, chat_id: int) -> None:
        self.call("sendChatAction", chat_id=chat_id, action="typing")

    def set_commands(self, commands: list[tuple[str, str]]) -> None:
        self.call("setMyCommands", commands=[{"command": c, "description": d} for c, d in commands])
