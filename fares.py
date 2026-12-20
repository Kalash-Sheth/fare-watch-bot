"""Round-trip business-class fares from ITA Matrix (Google's fare engine), searched in rotation.

Google Flights does not answer cloud servers, but ITA Matrix does, so this runs on GitHub
Actions. One Matrix search (~30 s) prices every round trip for one (departure, return) pair,
with both directions' flights. Each run searches the pairs checked longest ago, so every pair
is refreshed every few runs. For each pair, airport and airline the cheapest verified trip is kept.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

import config
import matrix

log = logging.getLogger(__name__)
GIVE_UP_AFTER = 8  # consecutive failed searches before the rest of the run is skipped
last_errors: list[str] = []  # distinct error messages from the most recent sweep (for the run log)


@dataclass
class Quote:
    depart_date: str       # 2027-04-15
    return_date: str       # 2027-05-05
    dest: str              # JFK or EWR (where the outbound lands)
    airline: str           # "Emirates", or "British Airways + Lufthansa"
    price: int             # INR, round trip, total for all passengers
    flights: str           # outbound flights, "EK501 + EK201"
    stops: int             # outbound stops
    duration_min: int      # outbound minutes
    ret_flights: str       # return flights, "EK204 + EK506"
    ret_stops: int
    ret_duration_min: int
    link: str              # Google Flights results for exactly this trip (dates, adults, cabin)


Pair = tuple[str, str]


def travel_pairs(today: date) -> list[Pair]:
    """Every (departure, return) pair: each bookable departure date × each trip length."""
    first = max(today, config.TRAVEL_START)
    pairs = []
    for i in range((config.TRAVEL_END - first).days + 1):
        out = first + timedelta(days=i)
        for gap in config.RETURN_GAPS:
            pairs.append((out.isoformat(), (out + timedelta(days=gap)).isoformat()))
    return pairs


def pick_pairs(pairs: list[Pair], last_checked: dict[Pair, str], limit: int) -> list[Pair]:
    """The `limit` pairs checked longest ago (never-checked first, then by date)."""
    return sorted(pairs, key=lambda p: (last_checked.get(p, ""), p))[:limit]


def search_link(out: str, back: str) -> str:
    """Google Flights results page for this exact trip: dates, adults, business, stops, INR."""
    from fli.models import (Airport, FlightSearchFilters, FlightSegment, MaxStops, PassengerInfo,
                            SeatType, SortBy, TripType)
    from fli.search._tfs import build_tfs, page_url
    home = [[Airport[config.ORIGIN], 0]]
    ny = [[Airport[d], 0] for d in config.DESTINATIONS]
    filters = FlightSearchFilters(
        trip_type=TripType.ROUND_TRIP, seat_type=SeatType.BUSINESS,
        passenger_info=PassengerInfo(adults=config.ADULTS),
        stops=MaxStops.NON_STOP if config.MAX_STOPS == 0 else MaxStops.ONE_STOP_OR_FEWER,
        sort_by=SortBy.CHEAPEST,
        flight_segments=[FlightSegment(departure_airport=home, arrival_airport=ny, travel_date=out),
                         FlightSegment(departure_airport=ny, arrival_airport=home, travel_date=back)])
    return page_url(build_tfs(filters), currency="INR", language="en", country="IN")


def to_quote(solution: dict, out: str, back: str, link: str) -> Quote | None:
    """A Matrix solution as a Quote, or None if it isn't a clean business-class trip we want."""
    price = matrix.price_inr(solution.get("displayTotal", ""))
    itinerary = solution.get("itinerary") or {}
    slices = itinerary.get("slices") or []
    if not price or len(slices) != 2:
        return None
    go, ret = slices
    for s, day in ((go, out), (ret, back)):
        flights = s.get("flights") or []
        if (not flights or len(flights) - 1 > config.MAX_STOPS
                or any(c != "BUSINESS" for c in s.get("cabins") or ["?"])
                or str(s.get("departure", ""))[:10] != day):
            return None
    if config.MAX_DURATION_HOURS and go.get("duration", 0) > config.MAX_DURATION_HOURS * 60:
        return None
    if go["origin"]["code"] != config.ORIGIN or go["destination"]["code"] not in config.DESTINATIONS:
        return None
    names = list(dict.fromkeys(c.get("shortName") or c.get("code") for c in itinerary.get("carriers") or []))
    return Quote(
        depart_date=out, return_date=back, dest=go["destination"]["code"],
        airline=" + ".join(names) or "Unknown", price=price,
        flights=" + ".join(go["flights"]), stops=len(go["flights"]) - 1, duration_min=go.get("duration", 0),
        ret_flights=" + ".join(ret["flights"]), ret_stops=len(ret["flights"]) - 1,
        ret_duration_min=ret.get("duration", 0), link=link)


def search_pair(out: str, back: str) -> list[Quote]:
    """Cheapest verified round trip per (airport, airline) for one departure/return pair."""
    solutions = matrix.search_round_trip(
        config.ORIGIN, list(config.DESTINATIONS), out, back, adults=config.ADULTS,
        max_stops=config.MAX_STOPS)
    link = search_link(out, back)
    best: dict[tuple[str, str], Quote] = {}
    for s in solutions:
        q = to_quote(s, out, back, link)
        if q and ((q.dest, q.airline) not in best or q.price < best[(q.dest, q.airline)].price):
            best[(q.dest, q.airline)] = q
    return list(best.values())


def sweep(pairs: list[Pair]) -> tuple[list[Quote], list[Pair]]:
    """Search pairs in parallel. Returns (quotes, pairs that failed).

    If GIVE_UP_AFTER searches fail in a row, Matrix is down or refusing, so the remaining
    pairs are skipped instead of each waiting through its own timeout.
    """
    lock = threading.Lock()
    streak = {"fails": 0}

    def one(pair):
        with lock:
            if streak["fails"] >= GIVE_UP_AFTER:
                return pair, [], "skipped: too many failures in a row"
        try:
            quotes = search_pair(*pair)
            with lock:
                streak["fails"] = 0
            return pair, quotes, None
        except Exception as exc:  # one bad search must not stop the sweep
            with lock:
                streak["fails"] += 1
            return pair, [], f"{type(exc).__name__}: {exc}"

    quotes, failed, errors, skipped = [], [], [], 0
    with ThreadPoolExecutor(max_workers=config.SEARCH_WORKERS) as pool:
        for pair, pair_quotes, error in pool.map(one, pairs):
            if error:
                failed.append(pair)
                if error.startswith("skipped"):
                    skipped += 1
                else:
                    errors.append(error[:300])
                    log.warning("%s → %s failed: %s", pair[0], pair[1], error[:200])
            quotes.extend(pair_quotes)
    if skipped:
        log.error("Gave up after %d failures in a row; skipped %d searches.", GIVE_UP_AFTER, skipped)
    last_errors[:] = list(dict.fromkeys(errors))[:3]
    return quotes, failed
