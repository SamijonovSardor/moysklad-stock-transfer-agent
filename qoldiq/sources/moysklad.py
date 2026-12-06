"""MoySklad JSON API 1.2 source: reads stock and sales per store, writes transfer drafts.

Endpoints used (https://dev.moysklad.ru/doc/api/remap/1.2/):
  GET  /entity/store                     branches (склады)
  GET  /report/stock/all?filter=store=…  stock, days on store and cost per product/modification
  GET  /report/profit/byvariant          sold and returned quantity per product/modification,
                                         filtered by store and period
  GET  /entity/organization              legal entity a document belongs to
  GET  /entity/move?filter=externalCode  a transfer created earlier for the same proposal
  POST /entity/move                      transfer (Перемещение), created unposted: applicable=false

Sizes and colours kept as modifications are handled at modification level, so a transfer
names the exact size. Money in the API is in kopecks (1/100); this module returns so'm.

The HTTP client is anything with `request(method, url, params=, json=, headers=, timeout=)`
returning a response with status_code, headers, content, text and json(): httpx.Client in the
bot, requests.Session in the Make version. The per-store reports are fetched in parallel
(MoySklad allows 5 parallel requests per user), and an optional deadline stops waiting in time.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

from ..models import MoveResult, Product, Snapshot, Store

BASE_URL = "https://api.moysklad.ru/api/remap/1.2"
GOODS = {"product", "variant"}
PAGE = 1000
WORKERS = 4  # parallel report requests; MoySklad's limit is 5 per user


class MoySkladError(RuntimeError):
    pass


def clean_href(href: str) -> str:
    """Report rows carry hrefs like …/product/<id>?expand=supplier; the id is the href without the query."""
    parts = urlsplit(href)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def entity_type(href: str) -> str:
    """…/entity/variant/<id> -> 'variant'."""
    segments = urlsplit(href).path.rstrip("/").split("/")
    return segments[-2] if len(segments) >= 2 else ""


def meta(href: str, type_: str | None = None) -> dict:
    return {"meta": {"href": href, "type": type_ or entity_type(href), "mediaType": "application/json"}}


def add_stock(snap: Snapshot, sid: str, rows) -> None:
    """Rows of /report/stock/all for one store."""
    for row in rows:
        if row["meta"].get("type") not in GOODS:
            continue
        pid = clean_href(row["meta"]["href"])
        if pid not in snap.products:
            snap.products[pid] = Product(
                id=pid,
                name=row.get("name", ""),
                article=row.get("article") or row.get("code") or "",
                category=(row.get("folder") or {}).get("name", ""),
                unit_cost=(row.get("price") or 0) / 100,
            )
        snap.stock[(pid, sid)] = float(row.get("stock", 0))
        if row.get("stockDays") is not None:
            snap.stock_days[(pid, sid)] = int(row["stockDays"])


def add_sales(snap: Snapshot, target: dict, sid: str, rows) -> None:
    """Rows of /report/profit/byvariant for one store and one period, into sold_long or sold_short."""
    for row in rows:
        a = row.get("assortment", {})
        if a.get("meta", {}).get("type") not in GOODS:
            continue
        pid = clean_href(a["meta"]["href"])
        qty = float(row.get("sellQuantity", 0)) - float(row.get("returnQuantity", 0))
        if qty:
            target[(pid, sid)] = qty
        if pid not in snap.products:  # sold here but out of stock everywhere
            snap.products[pid] = Product(pid, a.get("name", ""), a.get("article") or a.get("code") or "",
                                         "", (row.get("sellCost") or 0) / 100)


def move_result(doc: dict) -> MoveResult:
    link = doc.get("meta", {}).get("uuidHref") or f"https://online.moysklad.ru/app/#move/edit?id={doc['id']}"
    return MoveResult(id=doc["id"], name=doc.get("name", doc["id"]), link=link)


class MoySkladSource:
    name = "moysklad"

    def __init__(self, token: str, window_long: int = 60, window_short: int = 14, org_id: str = "",
                 base_url: str = BASE_URL, transport=None, sleep=time.sleep, client=None,
                 workers: int = WORKERS, deadline: float | None = None, now=datetime.now,
                 clock=time.monotonic):
        """client: an HTTP client (see the module docstring); without one an httpx.Client is made.
        transport: an httpx transport for that client (tests). deadline: a clock() value after which
        no request is started. now: the local time used for report periods and the snapshot time."""
        self.window_long = window_long
        self.window_short = window_short
        self.org_id = org_id
        self.base_url = base_url.rstrip("/")
        self.workers = max(1, workers)
        self.deadline = deadline
        self._sleep = sleep
        self._now = now
        self._clock = clock
        self._headers = {
            "Authorization": f"Bearer {token}",
            "Accept-Encoding": "gzip",  # the API refuses requests without exactly this
            "Accept": "application/json;charset=utf-8",
        }
        if client is None:
            import httpx  # imported here: the Make version passes a requests.Session instead

            client = httpx.Client(timeout=60, transport=transport)
        self._http = client

    # --- HTTP -------------------------------------------------------------------------------

    def _remaining(self) -> float:
        return float("inf") if self.deadline is None else self.deadline - self._clock()

    def _request(self, method: str, path: str, params: dict | None = None, json=None):
        for attempt in range(6):
            remaining = self._remaining()
            if remaining <= 1:
                raise MoySkladError(f"MoySklad: time limit reached before {method} {path}")
            r = self._http.request(method, self.base_url + path, params=params, json=json,
                                   headers=self._headers, timeout=min(60.0, remaining))
            if (r.status_code == 429 or r.status_code >= 500) and attempt < 5:
                wait_ms = r.headers.get("X-Lognex-Retry-After") or r.headers.get("X-Lognex-Reset")
                wait = int(wait_ms) / 1000 if wait_ms and wait_ms.isdigit() else 2 ** attempt
                if wait >= self._remaining() - 1:
                    raise MoySkladError(f"MoySklad {r.status_code} {method} {path}: busy, no time left to retry")
                self._sleep(wait)
                continue
            if r.status_code >= 400:
                try:
                    errors = r.json().get("errors", [])
                    detail = "; ".join(e.get("error", "") for e in errors) or r.text[:300]
                except ValueError:
                    detail = r.text[:300]
                raise MoySkladError(f"MoySklad {r.status_code} {method} {path}: {detail}")
            return r.json() if r.content else None
        raise MoySkladError(f"MoySklad: {method} {path} failed after retries")

    def _rows(self, path: str, params: dict | None = None):
        offset = 0
        while True:
            data = self._request("GET", path, params={**(params or {}), "limit": PAGE, "offset": offset})
            rows = data.get("rows", [])
            yield from rows
            size = data.get("meta", {}).get("size", len(rows))
            offset += PAGE
            if not rows or offset >= size:
                break

    def _fetch_all(self, jobs: list[tuple[str, dict]]) -> list[list]:
        """All rows of every (path, params) job, in job order; several jobs at a time."""
        if self.workers == 1 or len(jobs) < 2:
            return [list(self._rows(path, params)) for path, params in jobs]
        with ThreadPoolExecutor(max_workers=min(self.workers, len(jobs))) as pool:
            futures = [pool.submit(lambda job: list(self._rows(*job)), job) for job in jobs]
            try:
                return [f.result() for f in futures]
            except BaseException:
                for f in futures:
                    f.cancel()
                raise

    # --- reading ----------------------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        now = self._now().replace(microsecond=0)
        stores = {
            clean_href(s["meta"]["href"]): Store(clean_href(s["meta"]["href"]), s["name"])
            for s in self._rows("/entity/store")
            if not s.get("archived")
        }
        snap = Snapshot(taken_at=now, window_long=self.window_long, window_short=self.window_short,
                        stores=stores, products={})

        jobs, sinks = [], []
        for sid in stores:
            jobs.append(("/report/stock/all", {"filter": f"store={sid};stockMode=positiveOnly", "groupBy": "variant"}))
            sinks.append((sid, None))
        for days, target in ((self.window_long, snap.sold_long), (self.window_short, snap.sold_short)):
            period = {
                "momentFrom": (now - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S"),
                "momentTo": now.strftime("%Y-%m-%d %H:%M:%S"),
            }
            for sid in stores:
                jobs.append(("/report/profit/byvariant", {**period, "filter": f"store={sid}"}))
                sinks.append((sid, target))

        # Rows are applied in job order, so the snapshot is the same however the requests interleave.
        for (sid, target), rows in zip(sinks, self._fetch_all(jobs)):
            if target is None:
                add_stock(snap, sid, rows)
            else:
                add_sales(snap, target, sid, rows)
        return snap

    # --- writing ----------------------------------------------------------------------------

    def _organization_href(self) -> str:
        if self.org_id:
            return f"{self.base_url}/entity/organization/{self.org_id}"
        rows = self._request("GET", "/entity/organization", params={"limit": 1}).get("rows", [])
        if not rows:
            raise MoySkladError("MoySklad: no organization (юрлицо) on the account")
        self.org_id = rows[0]["id"]
        return clean_href(rows[0]["meta"]["href"])

    def create_move(self, source_id: str, target_id: str, lines: list[tuple[str, int]], comment: str,
                    external_code: str = "") -> MoveResult:
        """external_code makes the call safe to repeat: if a transfer with that code exists, it is
        returned instead of creating a second one (e.g. after a run that was cut off midway)."""
        if external_code:
            found = self._request("GET", "/entity/move",
                                  params={"filter": f"externalCode={external_code}", "limit": 1}).get("rows", [])
            if found:
                return move_result(found[0])
        body = {
            "organization": meta(self._organization_href(), "organization"),
            "sourceStore": meta(source_id, "store"),
            "targetStore": meta(target_id, "store"),
            "applicable": False,  # a draft: the warehouse posts it after the goods actually move
            "description": comment,
            "positions": [{"quantity": qty, "assortment": meta(pid)} for pid, qty in lines if qty > 0],
        }
        if external_code:
            body["externalCode"] = external_code
        return move_result(self._request("POST", "/entity/move", json=body))
