"""Supabase access through its REST API (PostgREST). Needs SUPABASE_URL and SUPABASE_SECRET_KEY."""
import json
import time
from dataclasses import asdict

import httpx

import config
from deals import Deal, History, parse_time
from fares import Quote


class HistoryBook:
    """Previous prices and medians for every fare, as returned by the fare_context() SQL function."""

    def __init__(self, data: dict | None = None):
        data = data or {}
        self.last_source = data.get("last_source")      # fare source used by the previous run
        self.calls_today = int(data.get("calls_today") or 0)  # paid API calls so far today (IST)
        # When each (departure, return) pair was last searched successfully, for the rotation.
        self.checked = {(r["depart_date"], r["return_date"]): r["checked_at"] for r in data.get("checks", [])}
        self.latest = {(r["depart_date"], r["return_date"], r["dest"], r["airline"]): r for r in data.get("latest", [])}
        self.exact = {(r["depart_date"], r["return_date"], r["dest"], r["airline"]): r for r in data.get("exact", [])}

    def get(self, q: Quote) -> History:
        key = trip_key(q)
        latest, exact = self.latest.get(key, {}), self.exact.get(key, {})
        return History(
            prev_price=latest.get("price"),
            prev_seen=parse_time(latest.get("last_seen")),
            last_deal_price=latest.get("last_deal_price"),
            median=exact.get("median"), samples=exact.get("samples", 0))


def trip_key(q: Quote) -> tuple[str, str, str, str]:
    return (q.depart_date, q.return_date, q.dest, q.airline)


def _client() -> httpx.Client:
    if not config.SUPABASE_URL or not config.SUPABASE_KEY:
        raise RuntimeError("Set SUPABASE_URL and SUPABASE_SECRET_KEY (see README).")
    headers = {"apikey": config.SUPABASE_KEY, "Content-Type": "application/json"}
    if config.SUPABASE_KEY.startswith("eyJ"):  # legacy service_role JWT key
        headers["Authorization"] = f"Bearer {config.SUPABASE_KEY}"
    return httpx.Client(base_url=f"{config.SUPABASE_URL}/rest/v1", headers=headers, timeout=60)


def _post(c: httpx.Client, path: str, **kwargs) -> httpx.Response:
    """POST with up to 3 tries on network errors or a Supabase 5xx, then raise."""
    for attempt in range(3):
        try:
            r = c.post(path, **kwargs)
            if r.status_code < 500:
                break
        except httpx.TransportError:
            if attempt == 2:
                raise
        time.sleep(3 * (attempt + 1))
    if r.is_error:
        raise RuntimeError(f"Supabase {path} returned {r.status_code}: {r.text[:300]}")
    return r


def reset_fares() -> None:
    """Clear prices, history, deals and date checks (kept: the run log). Used when the source changes.

    Done with filtered DELETEs: Supabase refuses a DELETE without a WHERE clause.
    """
    with _client() as c:
        for table, match_all in (("fare_latest", "depart_date=not.is.null"), ("fare_daily", "depart_date=not.is.null"),
                                 ("fare_checks", "depart_date=not.is.null"), ("fare_deals", "id=not.is.null")):
            r = c.delete(f"/{table}?{match_all}", headers={"Prefer": "return=minimal"})
            if r.is_error:
                raise RuntimeError(f"Supabase could not clear {table}: {r.status_code} {r.text[:200]}")


def load_history() -> HistoryBook:
    with _client() as c:
        r = _post(c, "/rpc/fare_context", json={"window_days": config.MEDIAN_WINDOW_DAYS})
    return HistoryBook(r.json())


def save(quotes: list[Quote], deal_state: dict[tuple, tuple[bool, int | None]],
         new_deals: list[Deal], run: dict, checked: list[tuple[str, str]] = ()) -> None:
    """Write this run's fares (with deal status), new deals, searched pairs and a run log row.

    deal_state maps each trip to (is a deal right now, last recorded deal price).
    checked lists the (departure, return) pairs searched successfully in this run.
    """
    fares = []
    for q in quotes:
        is_deal, last_deal_price = deal_state.get(trip_key(q), (False, None))
        fares.append(dict(asdict(q), is_deal=is_deal, last_deal_price=last_deal_price))
    deal_rows = [dict(depart_date=d.quote.depart_date, return_date=d.quote.return_date,
                      dest=d.quote.dest, airline=d.quote.airline,
                      level=d.level, price=d.quote.price, prev_price=d.prev_price,
                      typical=d.typical, savings=d.savings, reasons="; ".join(d.reasons),
                      flights=d.quote.flights, ret_flights=d.quote.ret_flights, link=d.quote.link)
                 for d in new_deals]
    found = {}
    for q in quotes:
        found[(q.depart_date, q.return_date)] = found.get((q.depart_date, q.return_date), 0) + 1
    check_rows = [dict(depart_date=o, return_date=r, fares_found=found.get((o, r), 0)) for o, r in checked]
    minimal = {"Prefer": "return=minimal"}
    with _client() as c:
        for batch in batches(fares):
            _post(c, "/rpc/save_fares", json={"fares": batch})
        for batch in batches(deal_rows):
            _post(c, "/fare_deals", json=batch, headers=minimal)
        for batch in batches(check_rows):
            _post(c, "/rpc/mark_checked", json={"checks": batch})
        _post(c, "/fare_runs", json=run, headers=minimal)


def batches(rows: list[dict], max_bytes: int | None = None) -> list[list[dict]]:
    """Split rows into uploads of at most max_bytes of JSON each.

    Some networks (VPNs, security software) corrupt large HTTPS uploads, so the bot
    sends many small requests instead of one big one (raise UPLOAD_BATCH_BYTES where it is safe).
    """
    max_bytes = max_bytes or config.UPLOAD_BATCH_BYTES
    out, current, size = [], [], 0
    for row in rows:
        row_size = len(json.dumps(row, ensure_ascii=False).encode()) + 1
        if current and size + row_size > max_bytes:
            out.append(current)
            current, size = [], 0
        current.append(row)
        size += row_size
    if current:
        out.append(current)
    return out
