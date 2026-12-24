"""Round-trip business-class fares from Google Flights via Serpent API, searched in rotation.

Each run searches the date pairs checked longest ago, as many as the spending cap allows.
One Serpent call = one date pair x one arrival airport, and returns every outbound itinerary
with its round-trip price (return flights are chosen on Google Flights when booking).
For each date pair, airport and airline only the cheapest trip is kept.
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

import config
import serpent

log = logging.getLogger(__name__)
GIVE_UP_AFTER = 8  # consecutive failed searches before the rest of the run is skipped
last_errors: list[str] = []  # distinct error messages from the most recent sweep (for the run log)
api_calls = 0                # paid API calls made in this process (Serpent)
_calls_lock = threading.Lock()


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
    ret_flights: str | None  # return flights (not available from Serpent's first call; kept for the schema)
    ret_stops: int | None
    ret_duration_min: int | None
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


def serpent_quote(flight: dict, out: str, dest: str, back: str, link: str) -> Quote | None:
    """A Serpent (Google Flights) itinerary as a Quote, or None if it isn't one we want.

    Serpent's price is the round-trip fare for all passengers as the per-person fare times the
    number of adults (checked against Google Flights: 2 x the 1-adult price, exactly). When only
    one seat is left at that fare, Google's real price for 2 seats is a little higher.
    Rows without a price (Serpent: "more often in India") are skipped. Business class and the
    stop limit are applied by Google's own filters.
    """
    price, segs = flight.get("price"), flight.get("segments") or []
    if not price or not segs:
        return None
    stops = flight.get("stops", len(segs) - 1)
    if stops > config.MAX_STOPS or len(segs) - 1 > config.MAX_STOPS:
        return None
    if (segs[0].get("departure_airport") or {}).get("id") != config.ORIGIN \
            or (segs[-1].get("arrival_airport") or {}).get("id") != dest \
            or str(segs[0].get("departure_time", ""))[:10] != out:
        return None
    minutes = flight.get("total_duration") or sum(s.get("duration") or 0 for s in segs)
    if config.MAX_DURATION_HOURS and minutes > config.MAX_DURATION_HOURS * 60:
        return None
    names = list(dict.fromkeys(flight.get("airlines") or [s.get("airline") for s in segs if s.get("airline")]))
    return Quote(
        depart_date=out, return_date=back, dest=dest, airline=" + ".join(names) or "Unknown",
        price=round(float(price)), flights=" + ".join(str(s.get("flight_number", "")).replace(" ", "") for s in segs),
        stops=stops, duration_min=minutes, ret_flights=None, ret_stops=None, ret_duration_min=None, link=link)


def _search_serpent(out: str, back: str, link: str) -> list[Quote]:
    global api_calls
    quotes = []
    for dest in config.DESTINATIONS:  # Serpent takes one arrival airport per call
        with _calls_lock:
            api_calls += 1
        flights = serpent.search_round_trip(config.SERPENT_API_KEY, config.ORIGIN, dest, out, back,
                                            adults=config.ADULTS, max_stops=config.MAX_STOPS)
        quotes += [q for f in flights if (q := serpent_quote(f, out, dest, back, link))]
    return quotes


def search_pair(out: str, back: str) -> list[Quote]:
    """Cheapest verified round trip per (airport, airline) for one departure/return pair."""
    best: dict[tuple[str, str], Quote] = {}
    for q in _search_serpent(out, back, search_link(out, back)):
        if (q.dest, q.airline) not in best or q.price < best[(q.dest, q.airline)].price:
            best[(q.dest, q.airline)] = q
    return list(best.values())


def sweep(pairs: list[Pair]) -> tuple[list[Quote], list[Pair]]:
    """Search pairs in parallel. Returns (quotes, pairs that failed).

    If GIVE_UP_AFTER searches fail in a row, Serpent is down or refusing, so the remaining
    pairs are skipped instead of each waiting through its own retries. A bad key or empty
    balance stops the run at once.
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
        except serpent.SerpentAuthError as exc:  # bad key or no credit: stop the whole run
            with lock:
                streak["fails"] = GIVE_UP_AFTER
            return pair, [], f"SerpentAuthError (check the API key and credit): {exc}"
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
