"""Google Sheets journal of approved transfers, for people who track stock in a spreadsheet.

Optional: without GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SHEET_ID nothing is written.
Share the sheet with the service account's e-mail as an editor.
"""
from __future__ import annotations

import logging
from datetime import datetime

from .engine import Route

log = logging.getLogger(__name__)

HEADER = ["Sana", "Hujjat", "Qayerdan", "Qayerga", "Tovar", "Artikul", "Soni", "Tannarx, so'm", "Summa, so'm", "Tasdiqladi"]
WORKSHEET = "Ko'chirishlar"


def journal_rows(route: Route, move_name: str, approved_by: str, when: datetime | None = None) -> list[list]:
    when = when or datetime.now()
    return [
        [when.strftime("%Y-%m-%d %H:%M"), move_name, route.source_name, route.target_name, line.product_name,
         line.article, line.qty, round(line.unit_cost), round(line.value), approved_by]
        for line in route.lines if line.qty > 0
    ]


class SheetsJournal:
    def __init__(self, service_account_file: str, sheet_id: str):
        import gspread  # imported here so the rest of the project runs without Google libraries

        book = gspread.service_account(filename=service_account_file).open_by_key(sheet_id)
        try:
            self.ws = book.worksheet(WORKSHEET)
        except gspread.WorksheetNotFound:
            self.ws = book.add_worksheet(WORKSHEET, rows=1000, cols=len(HEADER))
        if not self.ws.row_values(1):
            self.ws.append_row(HEADER)

    def append(self, rows: list[list]) -> None:
        if rows:
            self.ws.append_rows(rows, value_input_option="USER_ENTERED")


def make_journal(service_account_file: str, sheet_id: str) -> SheetsJournal | None:
    if not (service_account_file and sheet_id):
        return None
    try:
        return SheetsJournal(service_account_file, sheet_id)
    except Exception:  # a broken sheet must not stop the bot; approvals still go to MoySklad
        log.exception("Google Sheets journal is off")
        return None
