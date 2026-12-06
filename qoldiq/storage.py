"""SQLite log of every proposal, decision and question: the agent's work record and quality data."""
from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .engine import Line, Route
from .models import MoveResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    source TEXT NOT NULL,
    taken_at TEXT NOT NULL,
    window_long INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS routes (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES runs(id),
    source_id TEXT NOT NULL, source_name TEXT NOT NULL,
    target_id TEXT NOT NULL, target_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | approving | approved | rejected | expired
    edited INTEGER NOT NULL DEFAULT 0,
    decided_at TEXT, decided_by TEXT,
    move_id TEXT, move_name TEXT, move_link TEXT
);
CREATE TABLE IF NOT EXISTS lines (
    id INTEGER PRIMARY KEY,
    route_id INTEGER NOT NULL REFERENCES routes(id),
    line_no INTEGER NOT NULL,
    qty INTEGER NOT NULL,
    proposed_qty INTEGER NOT NULL,
    data TEXT NOT NULL                         -- the engine Line as JSON
);
CREATE TABLE IF NOT EXISTS route_messages (
    route_id INTEGER NOT NULL REFERENCES routes(id),
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY (route_id, chat_id)
);
CREATE TABLE IF NOT EXISTS qa (
    id INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    chat_id INTEGER NOT NULL,
    question TEXT NOT NULL,
    answer TEXT,
    tools TEXT,
    latency_ms INTEGER,
    input_tokens INTEGER,
    output_tokens INTEGER,
    error TEXT,
    feedback INTEGER                           -- 1 = useful, -1 = not useful
);
"""


@dataclass
class RouteRecord:
    id: int
    status: str
    edited: bool
    decided_by: str | None
    move_name: str | None
    move_link: str | None
    window_long: int
    route: Route


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


class Storage:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # --- proposals --------------------------------------------------------------------------

    def save_run(self, source: str, taken_at: datetime, window_long: int, routes: list[Route],
                 max_lines: int) -> list[int]:
        """Store a new run. Older proposals still waiting become 'expired': stock has changed."""
        with self.db:
            self.db.execute("UPDATE routes SET status='expired' WHERE status='pending'")
            run_id = self.db.execute(
                "INSERT INTO runs (created_at, source, taken_at, window_long) VALUES (?,?,?,?)",
                (_now(), source, taken_at.isoformat(timespec="seconds"), window_long),
            ).lastrowid
            ids = []
            for r in routes:
                rid = self.db.execute(
                    "INSERT INTO routes (run_id, source_id, source_name, target_id, target_name) VALUES (?,?,?,?,?)",
                    (run_id, r.source_id, r.source_name, r.target_id, r.target_name),
                ).lastrowid
                for no, line in enumerate(r.lines[:max_lines], 1):
                    self.db.execute(
                        "INSERT INTO lines (route_id, line_no, qty, proposed_qty, data) VALUES (?,?,?,?,?)",
                        (rid, no, line.qty, line.qty, json.dumps(asdict(line), ensure_ascii=False)),
                    )
                ids.append(rid)
        return ids

    def get_route(self, route_id: int) -> RouteRecord | None:
        row = self.db.execute(
            "SELECT routes.*, runs.window_long FROM routes JOIN runs ON runs.id = routes.run_id WHERE routes.id=?",
            (route_id,),
        ).fetchone()
        if not row:
            return None
        lines = []
        for lr in self.db.execute("SELECT qty, data FROM lines WHERE route_id=? ORDER BY line_no", (route_id,)):
            line = Line(**json.loads(lr["data"]))
            line.qty = lr["qty"]
            lines.append(line)
        route = Route(row["source_id"], row["source_name"], row["target_id"], row["target_name"], lines)
        return RouteRecord(row["id"], row["status"], bool(row["edited"]), row["decided_by"],
                           row["move_name"], row["move_link"], row["window_long"], route)

    def set_quantities(self, route_id: int, changes: dict[int, int]) -> None:
        with self.db:
            for line_no, qty in changes.items():
                self.db.execute("UPDATE lines SET qty=? WHERE route_id=? AND line_no=?", (qty, route_id, line_no))
            self.db.execute("UPDATE routes SET edited=1 WHERE id=?", (route_id,))

    def claim(self, route_id: int) -> bool:
        """pending -> approving, atomically, so a double tap cannot create two documents."""
        with self.db:
            cur = self.db.execute("UPDATE routes SET status='approving' WHERE id=? AND status='pending'", (route_id,))
        return cur.rowcount == 1

    def release(self, route_id: int) -> None:
        with self.db:
            self.db.execute("UPDATE routes SET status='pending' WHERE id=? AND status='approving'", (route_id,))

    def approve(self, route_id: int, by: str, move: MoveResult) -> None:
        with self.db:
            self.db.execute(
                "UPDATE routes SET status='approved', decided_at=?, decided_by=?, move_id=?, move_name=?, move_link=? "
                "WHERE id=? AND status='approving'",
                (_now(), by, move.id, move.name, move.link, route_id),
            )

    def reject(self, route_id: int, by: str) -> bool:
        with self.db:
            cur = self.db.execute(
                "UPDATE routes SET status='rejected', decided_at=?, decided_by=? WHERE id=? AND status='pending'",
                (_now(), by, route_id),
            )
        return cur.rowcount == 1

    def recently_approved(self, days: int = 3) -> set[tuple[str, str]]:
        """(product_id, target store) of transfers approved in the last `days` days."""
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self.db.execute(
            "SELECT lines.data, routes.target_id FROM lines JOIN routes ON routes.id = lines.route_id "
            "WHERE routes.status='approved' AND routes.decided_at >= ? AND lines.qty > 0", (since,),
        )
        return {(json.loads(r["data"])["product_id"], r["target_id"]) for r in rows}

    def remember_message(self, route_id: int, chat_id: int, message_id: int) -> None:
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO route_messages VALUES (?,?,?)", (route_id, chat_id, message_id))

    def messages(self, route_id: int) -> list[tuple[int, int]]:
        """(chat_id, message_id) of every Telegram card showing this proposal."""
        return [(r["chat_id"], r["message_id"])
                for r in self.db.execute("SELECT chat_id, message_id FROM route_messages WHERE route_id=?", (route_id,))]

    # --- questions --------------------------------------------------------------------------

    def log_qa(self, chat_id: int, question: str, answer: str | None, tools: list[str], latency_ms: int,
               input_tokens: int, output_tokens: int, error: str | None = None) -> int:
        with self.db:
            return self.db.execute(
                "INSERT INTO qa (created_at, chat_id, question, answer, tools, latency_ms, input_tokens, output_tokens, error) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (_now(), chat_id, question, answer, json.dumps(tools), latency_ms, input_tokens, output_tokens, error),
            ).lastrowid

    def set_feedback(self, qa_id: int, value: int) -> None:
        with self.db:
            self.db.execute("UPDATE qa SET feedback=? WHERE id=?", (value, qa_id))

    # --- quality report ---------------------------------------------------------------------

    def weekly_stats(self, until: datetime | None = None, days: int = 7) -> dict:
        until = until or datetime.now()
        since = until - timedelta(days=days)
        rng = (since.isoformat(timespec="seconds"), until.isoformat(timespec="seconds"))
        routes = self.db.execute(
            "SELECT routes.id, routes.status, routes.edited FROM routes JOIN runs ON runs.id = routes.run_id "
            "WHERE runs.created_at BETWEEN ? AND ?", rng,
        ).fetchall()
        count = {s: 0 for s in ("approved", "rejected", "expired", "pending")}
        approved_ids = []
        for r in routes:
            status = "pending" if r["status"] == "approving" else r["status"]
            count[status] += 1
            if status == "approved":
                approved_ids.append(r["id"])
        qty = value = 0.0
        if approved_ids:
            marks = ",".join("?" * len(approved_ids))
            for lr in self.db.execute(f"SELECT qty, data FROM lines WHERE route_id IN ({marks})", approved_ids):
                qty += lr["qty"]
                value += lr["qty"] * json.loads(lr["data"])["unit_cost"]
        qa = self.db.execute(
            "SELECT COUNT(*) n, SUM(feedback = 1) up, SUM(feedback = -1) down, AVG(latency_ms) lat, "
            "SUM(error IS NOT NULL) err FROM qa WHERE created_at BETWEEN ? AND ?", rng,
        ).fetchone()
        return {
            "since": since.strftime("%d.%m"),
            "until": until.strftime("%d.%m"),
            "routes_total": len(routes),
            **count,
            "edited": sum(1 for r in routes if r["edited"]),
            "approved_qty": qty,
            "approved_value": value,
            "questions": qa["n"] or 0,
            "thumbs_up": qa["up"] or 0,
            "thumbs_down": qa["down"] or 0,
            "avg_latency_s": (qa["lat"] or 0) / 1000,
            "errors": qa["err"] or 0,
        }
