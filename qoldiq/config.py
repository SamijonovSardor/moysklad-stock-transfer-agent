"""Settings from environment variables (and a .env file next to the project)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


def _ids(raw: str) -> set[int]:
    return {int(x) for x in raw.replace(" ", "").split(",") if x}


@dataclass
class Settings:
    source: str  # "moysklad" or "demo"
    moysklad_token: str = ""
    moysklad_org_id: str = ""
    demo_path: Path = ROOT / "data" / "demo.json"
    demo_moves_path: Path = ROOT / "data" / "demo_moves.json"
    db_path: Path = ROOT / "data" / "qoldiq.db"
    window_long: int = 60
    window_short: int = 14
    snapshot_ttl_s: int = 900
    telegram_token: str = ""
    manager_chat_ids: set[int] = field(default_factory=set)
    daily_time: str = "09:00"
    timezone: str = "Asia/Tashkent"
    openrouter_api_key: str = ""
    model: str = "openai/gpt-6-luna"
    fallback_model: str = "deepseek/deepseek-v4.1-flash-1017"  # empty = no fallback
    effort: str = "low"
    google_service_account_file: str = ""
    google_sheet_id: str = ""

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv(ROOT / ".env")

        def env(name: str, default: str) -> str:
            """An empty line in .env (NAME=) means 'use the default', like a missing one."""
            return (os.environ.get(name) or "").strip() or default

        token = env("MOYSKLAD_TOKEN", "")
        return cls(
            source=env("QOLDIQ_SOURCE", "moysklad" if token else "demo").lower(),
            moysklad_token=token,
            moysklad_org_id=env("MOYSKLAD_ORG_ID", ""),
            db_path=Path(env("QOLDIQ_DB", str(ROOT / "data" / "qoldiq.db"))),
            window_long=int(env("QOLDIQ_WINDOW_LONG", "60")),
            window_short=int(env("QOLDIQ_WINDOW_SHORT", "14")),
            telegram_token=env("TELEGRAM_BOT_TOKEN", ""),
            manager_chat_ids=_ids(env("MANAGER_CHAT_IDS", "")),
            daily_time=env("DAILY_TIME", "09:00"),
            timezone=env("TIMEZONE", "Asia/Tashkent"),
            openrouter_api_key=env("OPENROUTER_API_KEY", ""),
            model=env("QOLDIQ_MODEL", "openai/gpt-6-luna"),
            # Here an empty value is meaningful: QOLDIQ_FALLBACK_MODEL= turns the fallback off.
            fallback_model=os.environ.get("QOLDIQ_FALLBACK_MODEL", "deepseek/deepseek-v4.1-flash-1017").strip(),
            effort=env("QOLDIQ_EFFORT", "low"),
            google_service_account_file=env("GOOGLE_SERVICE_ACCOUNT_FILE", ""),
            google_sheet_id=env("GOOGLE_SHEET_ID", ""),
        )
