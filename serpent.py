"""Client for Serpent API's Google Flights endpoint (https://apiserpent.com/google-flights-api).

Serpent reads Google Flights for us through its own network, so the bot gets real Google
Flights prices from GitHub's servers (Google refuses cloud servers that ask directly).
One call = one origin, one destination airport, one pair of dates; the response lists every
outbound itinerary with its price. Billing is per call (~$0.60 per 1,000 at a normal balance);
calls that fail are not charged.
"""
import time

import httpx

URL = "https://apiserpent.com/api/google/flights"


class SerpentError(RuntimeError):
    pass


class SerpentAuthError(SerpentError):
    """Bad key or no credit left: no point trying more searches this run."""


def search_round_trip(api_key: str, origin: str, destination: str, out: str, back: str, *,
                      adults: int, max_stops: int = 1, currency: str = "INR", country: str = "in",
                      timeout: float = 90, retries: int = 3) -> list[dict]:
    """Outbound itineraries for this round trip (each with 'price', 'airlines', 'segments'...)."""
    params = {
        "departure_id": origin, "arrival_id": destination,
        "outbound_date": out, "return_date": back,
        "travel_class": "business", "adults": adults,
        "stops": "nonstop" if max_stops == 0 else "one_stop",
        "currency": currency, "country": country, "language": "en",
    }
    for attempt in range(retries):
        try:
            r = httpx.get(URL, params=params, headers={"X-API-Key": api_key}, timeout=timeout)
        except httpx.TransportError as exc:
            if attempt == retries - 1:
                raise SerpentError(f"network error: {exc}") from exc
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code in (401, 402, 403):
            raise SerpentAuthError(f"HTTP {r.status_code}: {r.text[:200]}")
        if r.status_code == 429 or r.status_code >= 500:  # rate limit or their outage: wait and retry
            if attempt == retries - 1:
                raise SerpentError(f"HTTP {r.status_code}: {r.text[:200]}")
            wait = 15 * (attempt + 1)
            if r.status_code == 429:  # Serpent says how long to wait ("retryAfter": 60)
                try:
                    wait = max(wait, int(r.json().get("retryAfter") or 60))
                except (ValueError, AttributeError):
                    wait = max(wait, 60)
            time.sleep(wait)
            continue
        if r.is_error:
            raise SerpentError(f"HTTP {r.status_code}: {r.text[:300]}")
        data = r.json()
        if data.get("success") is False:
            raise SerpentError(f"search failed: {str(data)[:300]}")
        return data.get("flights") or []
    raise SerpentError("no response")
