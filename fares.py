"""Fetch round-trip business-class fares from Google Flights via the open-source `flights` (fli) library.

One search per (departure date, return date) pair covers both New York airports and every airline.
Google's first results page already shows the round-trip total for all passengers next to each
outbound itinerary, so one page fetch per pair is enough. For each pair, airport and airline only the
cheapest verified itinerary is kept.
"""
import logging
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta

import config

warnings.filterwarnings("ignore", category=FutureWarning, module="fli")
log = logging.getLogger(__name__)
GIVE_UP_AFTER = 8  # consecutive failed searches before the rest of the sweep is skipped
last_errors: list[str] = []  # distinct error messages from the most recent sweep (for the run log)


@dataclass
class Quote:
    depart_date: str       # 2027-04-15
    return_date: str       # 2027-05-04
    dest: str              # JFK or EWR (outbound arrival)
    airline: str           # "Emirates", or "Air India + United" for mixed carriers
    price: int             # INR, round trip, total for all passengers
    flights: str           # outbound flights, "EK509 + EK203"
    stops: int             # outbound stops (Google's filter also caps the return at MAX_STOPS)
    duration_min: int      # outbound door-to-door minutes
    link: str              # Google Flights results for exactly this round trip


def travel_pairs(today: date) -> list[tuple[str, str]]:
    """Every (departure, return) pair: each bookable departure date × each trip length."""
    first = max(today, config.TRAVEL_START)
    pairs = []
    for i in range((config.TRAVEL_END - first).days + 1):
        out = first + timedelta(days=i)
        for gap in config.RETURN_GAPS:
            pairs.append((out.isoformat(), (out + timedelta(days=gap)).isoformat()))
    return pairs


def _filters(out: str, back: str):
    from fli.models import (Airport, FlightSearchFilters, FlightSegment, MaxStops, PassengerInfo,
                            SeatType, SortBy, TripType)
    home = [[Airport[config.ORIGIN], 0]]
    ny = [[Airport[d], 0] for d in config.DESTINATIONS]
    return FlightSearchFilters(
        trip_type=TripType.ROUND_TRIP,
        seat_type=SeatType.BUSINESS,
        passenger_info=PassengerInfo(adults=config.ADULTS),
        stops=MaxStops.NON_STOP if config.MAX_STOPS == 0 else MaxStops.ONE_STOP_OR_FEWER,
        sort_by=SortBy.CHEAPEST,
        flight_segments=[
            FlightSegment(departure_airport=home, arrival_airport=ny, travel_date=out),
            FlightSegment(departure_airport=ny, arrival_airport=home, travel_date=back)])


def search_link(out: str, back: str) -> str:
    """Google Flights results page for this exact trip: dates, 2 adults, business, stops, INR."""
    from fli.search._tfs import build_tfs, page_url
    return page_url(build_tfs(_filters(out, back)), currency="INR", language="en", country="IN")


def is_verified_business(flight, day: str) -> bool:
    """Priced INR itinerary, every outbound leg in business, within the stop and time limits."""
    from fli.models import SeatType
    legs = flight.legs or []
    max_minutes = config.MAX_DURATION_HOURS * 60 or float("inf")
    return bool(
        legs and flight.price and flight.price > 0 and flight.currency == "INR"
        and flight.stops <= config.MAX_STOPS and len(legs) <= config.MAX_STOPS + 1
        and flight.duration <= max_minutes
        and not flight.mixed_cabin and not flight.self_transfer
        and legs[0].departure_airport.name == config.ORIGIN
        and legs[0].departure_datetime.date().isoformat() == day
        and legs[-1].arrival_airport.name in config.DESTINATIONS
        and all(leg.cabin == SeatType.BUSINESS for leg in legs))


def airline_label(flight) -> str:
    names = list(dict.fromkeys(leg.airline.value for leg in flight.legs))
    if len(names) == 1 and flight.primary_airline_name:
        return flight.primary_airline_name
    return " + ".join(names)


def search_pair(out: str, back: str) -> list[Quote]:
    """Cheapest verified round trip per (airport, airline) for one departure/return pair."""
    from fli.search import SearchFlights

    # The first results page lists outbound flights with the round-trip total for all
    # passengers. Fetching only that page (instead of also expanding every return flight)
    # keeps a full sweep at one request per date pair. Pinned to flights==0.11.1.
    rows = SearchFlights()._fetch_flights(
        _filters(out, back), currency="INR", language="en", country="IN", capture_session=False) or []
    best = {}
    for f in rows:
        if not is_verified_business(f, out):
            continue
        key = (f.legs[-1].arrival_airport.name, airline_label(f))
        if key not in best or f.price < best[key].price:
            best[key] = f
    link = search_link(out, back)
    return [Quote(depart_date=out, return_date=back, dest=dest, airline=airline, price=round(f.price),
                  flights=" + ".join(f"{leg.airline.name.lstrip('_')}{leg.flight_number}" for leg in f.legs),
                  stops=f.stops, duration_min=f.duration, link=link)
            for (dest, airline), f in best.items()]


def sweep(pairs: list[tuple[str, str]]) -> tuple[list[Quote], list[str]]:
    """Search every pair in parallel. Returns (quotes, "out→back" pairs that failed).

    If GIVE_UP_AFTER searches fail in a row, the connection is down or Google is refusing,
    so the remaining pairs are skipped instead of each waiting through its own retries.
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
                failed.append(f"{pair[0]}→{pair[1]}")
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
