"""Minimal client for ITA Matrix (matrix.itasoftware.com), Google's airfare search engine.

Google Flights refuses cloud servers, but ITA Matrix answers them, so the bot can run on
GitHub Actions. One request returns priced round trips with both directions' flights.

The request format follows the open-source itamx project (MIT licence,
https://github.com/YogevKr/itamx), trimmed to what this bot needs and updated for
Matrix's current API (it no longer accepts the "internalUser" field).
"""
import json
import os
import re
import secrets

import httpx

BATCH_URL = "https://content-alkalimatrix-pa.googleapis.com/batch"
ORIGIN = "https://matrix.itasoftware.com"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/143.0.0.0 Safari/537.36")
# Matrix's public web key: every visitor's browser receives it; it is not a secret.
_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{35}")
_FALLBACK_KEY = "AIza" + "SyBH1mte6BdKzvf0c2mYprkyvfHCRWmfX7g"
_key_cache: str | None = None


class MatrixError(RuntimeError):
    pass


def api_key() -> str:
    """ITA_MATRIX_KEY env var, else the key on Matrix's home page, else the known public key."""
    global _key_cache
    if _key_cache:
        return _key_cache
    key = os.getenv("ITA_MATRIX_KEY", "").strip()
    if not _KEY_RE.fullmatch(key):
        key = ""
        try:
            found = _KEY_RE.search(httpx.get(ORIGIN + "/", timeout=10).text)
            key = found.group(0) if found else ""
        except httpx.HTTPError:
            pass
    _key_cache = key or _FALLBACK_KEY
    return _key_cache


def _slice(origins: list[str], destinations: list[str], day: str) -> dict:
    return {"origins": origins, "destinations": destinations, "date": day,
            "dateModifier": {"minus": 0, "plus": 0}, "isArrivalDate": False,
            "filter": {"warnings": {"values": []}}, "selected": False}


def search_round_trip(origin: str, destinations: list[str], out: str, back: str, *,
                      adults: int, cabin: str = "BUSINESS", max_stops: int = 1,
                      currency: str = "INR", sales_city: str = "BOM",
                      page_size: int = 100, timeout: float = 120) -> list[dict]:
    """Priced round trips (Matrix 'solutions'), in Matrix's default order."""
    body = {
        "summarizers": ["solutionList", "currencyNotice"],
        "inputs": {
            "filter": {}, "page": {"current": 1, "size": page_size},
            "pax": {"adults": adults},
            "slices": [_slice([origin], destinations, out), _slice(destinations, [origin], back)],
            "firstDayOfWeek": "SUNDAY", "sliceIndex": 0, "sorts": "default",
            "cabin": cabin, "maxLegsRelativeToMin": max_stops,
            "changeOfAirport": True, "checkAvailability": True,
            "currency": currency, "salesCity": sales_city,
        },
        "summarizerSet": "wholeTrip",
        "name": "specificDatesSlice",
    }
    boundary = f"batch{secrets.randbelow(10 ** 19)}"
    envelope = "\r\n".join([
        f"--{boundary}",
        "Content-Type: application/http",
        "Content-Transfer-Encoding: binary",
        f"Content-ID: <{boundary}+gapiRequest@googleapis.com>",
        "",
        f"POST /v1/search?key={api_key()}&alt=json",
        "x-alkali-application-key: applications/matrix",
        "x-alkali-auth-apps-namespace: alkali_v2",
        "x-alkali-auth-entities-namespace: alkali_v2",
        "X-Requested-With: XMLHttpRequest",
        "Content-Type: application/json",
        "",
        json.dumps(body, separators=(",", ":")),
        f"--{boundary}--",
        "",
    ]).encode()
    r = httpx.post(
        f"{BATCH_URL}?%24ct=multipart%2Fmixed%3B%20boundary%3D{boundary}", content=envelope,
        timeout=timeout,
        headers={"Content-Type": "text/plain; charset=UTF-8", "User-Agent": USER_AGENT,
                 "Origin": ORIGIN, "Referer": ORIGIN + "/", "Accept": "*/*",
                 "Accept-Language": "en-US,en;q=0.9"})
    r.raise_for_status()
    text = r.text
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise MatrixError(f"no JSON in Matrix response: {text[:200]!r}")
    data = json.loads(text[start:end + 1])
    if "error" in data:
        raise MatrixError(f"Matrix error: {str(data['error'])[:300]}")
    return (data.get("solutionList") or {}).get("solutions") or []


def price_inr(display_total: str) -> int | None:
    """'INR815574' -> 815574."""
    m = re.fullmatch(r"INR([\d.]+)", display_total or "")
    return round(float(m.group(1))) if m else None
