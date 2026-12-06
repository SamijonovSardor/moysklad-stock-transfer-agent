from __future__ import annotations

from ..config import Settings
from .demo import DemoSource
from .moysklad import MoySkladSource


def make_source(settings: Settings):
    if settings.source == "moysklad":
        if not settings.moysklad_token:
            raise SystemExit("MOYSKLAD_TOKEN is not set (or use QOLDIQ_SOURCE=demo)")
        return MoySkladSource(settings.moysklad_token, settings.window_long, settings.window_short,
                              settings.moysklad_org_id)
    return DemoSource(settings.demo_path, settings.demo_moves_path)
