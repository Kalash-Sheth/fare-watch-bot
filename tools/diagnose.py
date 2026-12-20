"""Temporary diagnostic: what does Google Flights return to this machine?

Prints one GitHub annotation per finding, so the result is readable on the run page.
No keys or personal data are involved: it fetches public search pages only.
"""
import json
import re
import sys
import warnings

import httpx

warnings.filterwarnings("ignore")
sys.path.insert(0, ".")


def note(msg: str) -> None:
    print(f"::warning title=diagnose::{msg[:950]}")


try:
    trace = httpx.get("https://www.cloudflare.com/cdn-cgi/trace", timeout=10).text
    loc = dict(line.split("=", 1) for line in trace.splitlines() if "=" in line)
    note(f"runner location: country={loc.get('loc')} colo={loc.get('colo')}")
except Exception as exc:  # noqa: BLE001
    note(f"location lookup failed: {exc}")

import fares  # noqa: E402
from fli.search._tfs import build_tfs, extract_payload, page_url  # noqa: E402
from fli.search.client import get_client  # noqa: E402

client = get_client()
for label, country, currency in (("IN/INR", "IN", "INR"), ("US/USD", "US", "USD")):
    url = page_url(build_tfs(fares._filters("2027-04-15", "2027-05-04")), currency=currency, language="en", country=country)
    try:
        r = client.get(url, impersonate="chrome", allow_redirects=True)
        html = r.text
        title = re.search(r"<title>(.*?)</title>", html, re.S)
        payload = extract_payload(html)
        shape = "none"
        if isinstance(payload, list):
            shape = f"len={len(payload)} types={[type(x).__name__ for x in payload[:8]]}"
        snippet = json.dumps(payload)[:300] if payload is not None else ""
        note(f"{label}: HTTP {r.status_code} final_url={str(r.url)[:90]} bytes={len(html)} "
             f"title={(title.group(1).strip() if title else '')[:60]!r} ds1 {shape} :: {snippet}")
    except Exception as exc:  # noqa: BLE001
        note(f"{label}: request failed {type(exc).__name__}: {exc}")

try:
    quotes = fares.search_pair("2027-04-15", "2027-05-04")
    note(f"round-trip search_pair: {len(quotes)} fares")
except Exception as exc:  # noqa: BLE001
    note(f"round-trip search_pair failed: {type(exc).__name__}: {str(exc)[:300]}")

try:
    from fli.models import (Airport, FlightSearchFilters, FlightSegment, PassengerInfo, SeatType,
                            SortBy, TripType)
    from fli.search import SearchFlights
    f = FlightSearchFilters(trip_type=TripType.ONE_WAY, seat_type=SeatType.BUSINESS,
                            passenger_info=PassengerInfo(adults=1), sort_by=SortBy.CHEAPEST,
                            flight_segments=[FlightSegment(departure_airport=[[Airport.BOM, 0]],
                                                           arrival_airport=[[Airport.JFK, 0]], travel_date="2027-04-15")])
    rows = SearchFlights().search(f, currency="INR", country="IN", language="en") or []
    note(f"one-way 1 adult search: {len(rows)} flights")
except Exception as exc:  # noqa: BLE001
    note(f"one-way search failed: {type(exc).__name__}: {str(exc)[:300]}")
