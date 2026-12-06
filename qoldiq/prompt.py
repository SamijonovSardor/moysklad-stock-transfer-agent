"""What the agent is told and what it answers with, shared by both tool loops.

agent.py runs the loop with the `openai` client (the Telegram bot); agent_http.py runs the same
loop over plain HTTP (the Make version, where only `requests` is available).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .tools import TOOLS

OPENROUTER_URL = "https://openrouter.ai/api/v1"

SYSTEM = """You are the stock assistant of a chain of children's goods stores. Branch managers and \
warehouse staff ask you questions in Telegram about stock, sales, dead stock and transfers between stores.

Rules:
- Answer in the language of the question: usually Uzbek (Latin script), sometimes Uzbek Cyrillic or Russian.
- Every quantity, amount of money, number of days and date in your answer must come from a tool result in \
this conversation. Never estimate or round beyond what the tool returned. If the tools do not have the \
answer, say so plainly.
- If a store or product name is unclear, call list_stores or find_products. If it is still ambiguous, \
ask one short question.
- You cannot create, approve or change transfers. Transfer proposals arrive every morning with buttons, \
or on demand with the /takliflar command; that is where they are approved.
- Write for a phone screen: a few short sentences or a short list, plain text without Markdown, no tables. \
Money is in so'm; write thousands with spaces (1 250 000 so'm).
- Mention when the data was taken if the user asks about "now" or "today"."""

MAX_STEPS = 8
MAX_TOKENS = 4000  # reasoning tokens count towards this too

# The tools in Chat Completions format. Strict: arguments always match the schema.
FUNCTIONS = [
    {"type": "function",
     "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"], "strict": True}}
    for t in TOOLS
]

# What the user sees when something goes wrong.
NOT_CONFIGURED = "AI xizmati sozlanmagan. Administratorga xabar bering."
REFUSED = "Kechirasiz, bu savolga javob bera olmayman."
CUT_SHORT = "\n\n(Javob uzun bo'lib ketdi, savolni toraytiring.)"
TOO_MANY_STEPS = "Javob topish uchun juda ko'p qadam kerak bo'ldi. Savolni aniqroq yozing."
NO_CONNECTION = "AI xizmatiga ulanib bo'lmadi, birozdan keyin qayta urinib ko'ring."
RATE_LIMITED = "Hozir so'rovlar ko'p, bir daqiqadan keyin qayta urinib ko'ring."
NO_CREDITS = "AI xizmati hisobida mablag' tugagan. Administratorga xabar bering."
FAILED = "AI xizmatida xatolik yuz berdi, birozdan keyin qayta urinib ko'ring."
EMPTY = "Javob bo'sh qaytdi, savolni boshqacha yozib ko'ring."
OUT_OF_TIME = "Javob vaqtida tayyor bo'lmadi. Savolni qisqaroq yozing yoki birozdan keyin qayta urinib ko'ring."


@dataclass
class Reply:
    text: str
    tools_used: list[str] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    latency_ms: int = 0
    error: str | None = None
    model: str | None = None  # the model that actually answered (the fallback, if the main one failed)


def extra_body(effort: str, fallback_model: str) -> dict:
    """OpenRouter fields beyond the OpenAI format: reasoning effort and the fallback model."""
    body = {"reasoning": {"effort": effort}}
    if fallback_model:
        body["models"] = [fallback_model]  # tried if the main model fails
    return body
