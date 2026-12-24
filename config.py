"""All settings in one place. Every value can be overridden with an environment variable."""
import os
from datetime import date

from dotenv import load_dotenv

load_dotenv()  # reads a local .env file when present; GitHub Actions uses secrets instead


def _int(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    return int(value) if value else default


def _float(name: str, default: float) -> float:
    value = os.getenv(name, "").strip()
    return float(value) if value else default


# --- Trip ---------------------------------------------------------------------
ORIGIN = "BOM"
DESTINATIONS = tuple(x.strip().upper() for x in (os.getenv("DESTINATIONS") or "JFK,EWR").split(",") if x.strip())
# Departure window. Each departure date is searched with every return gap below.
TRAVEL_START = date.fromisoformat(os.getenv("TRAVEL_START") or "2027-03-01")
TRAVEL_END = date.fromisoformat(os.getenv("TRAVEL_END") or "2027-07-31")
# Round trip: return this many days after departure (comma list allowed, e.g. "18,19,20").
RETURN_GAPS = [int(x) for x in (os.getenv("RETURN_GAPS") or "20").split(",") if x.strip()]
ADULTS = _int("ADULTS", 2)
# 0 = non-stop only, 1 = non-stop or one stop (applies to both directions).
MAX_STOPS = _int("MAX_STOPS", 1)
TIMEZONE = "Asia/Kolkata"

# --- Fare source ----------------------------------------------------------------
# serpent = Google Flights via Serpent API (paid, needs SERPENT_API_KEY); matrix = ITA Matrix (free).
# auto (default) uses Serpent when a key is set, otherwise ITA Matrix.
SERPENT_API_KEY = os.getenv("SERPENT_API_KEY", "").strip()
_choice = (os.getenv("FARE_SOURCE") or "auto").strip().lower()
SOURCE = _choice if _choice in ("serpent", "matrix") else ("serpent" if SERPENT_API_KEY else "matrix")

# --- How much to search -------------------------------------------------------
# Date pairs searched per run, oldest-checked first. With runs every 30 minutes, 52 of the
# 153 pairs per run refreshes every pair about every 1.5 hours.
SEARCHES_PER_RUN = _int("SEARCHES_PER_RUN", 52)
RUNS_PER_DAY = _int("RUNS_PER_DAY", 48)
# Spending cap for the paid source: Serpent calls per day (one call = one date pair x one
# airport). At $0.60 per 1,000 calls:
#   1,300/day = ~Rs 2,000/month: both airports, every date about every 5.5 h (default)
#   1,300/day with DESTINATIONS=JFK: every date about every 2.8 h
#   4,900/day = ~Rs 7,500/month: both airports, every date every 1.5 h
# The bot always refreshes the dates checked longest ago first.
DAILY_CALL_LIMIT = _int("DAILY_CALL_LIMIT", 1300)
# Searches running at the same time.
SEARCH_WORKERS = _int("SEARCH_WORKERS", 3 if SOURCE == "serpent" else 4)
# Ignore outbound journeys longer than this door-to-door (0 = keep everything).
MAX_DURATION_HOURS = _int("MAX_DURATION_HOURS", 30)

# --- Deal detection (all prices in INR: round trip, total for all ADULTS) ----
# "Significant drop": the fare fell this much since the previous check.
DROP_MIN_INR = _int("DROP_MIN_INR", 30000)
DROP_MIN_PCT = _float("DROP_MIN_PCT", 7)
# "Below typical": the fare is this far under the median of recent daily lows.
DEAL_PCT = _float("DEAL_PCT", 15)
# "Exceptional": far under the median, or under a fixed price you would book on sight.
EXCEPTIONAL_PCT = _float("EXCEPTIONAL_PCT", 30)
TARGET_INR = _int("TARGET_INR", 500000)  # ₹5 lakh for 2 = ₹2.5 lakh per person
# Median uses daily lowest prices from the last N days.
MEDIAN_WINDOW_DAYS = _int("MEDIAN_WINDOW_DAYS", 14)
MIN_MEDIAN_SAMPLES = _int("MIN_MEDIAN_SAMPLES", 3)
# A previous price older than this is too stale to call a "drop".
PREV_MAX_AGE_HOURS = _int("PREV_MAX_AGE_HOURS", 36)
# Once a trip is recorded as a deal, record it again only if it falls by this much more...
REPEAT_STEP_INR = _int("REPEAT_STEP_INR", 10000)
# ...unless its price first climbs back this % above the recorded deal (then it starts fresh).
DEAL_RESET_PCT = _float("DEAL_RESET_PCT", 20)

# --- Database ----------------------------------------------------------------
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SECRET_KEY", "")
# Largest single upload to Supabase. Small batches survive networks that break big uploads.
UPLOAD_BATCH_BYTES = _int("UPLOAD_BATCH_BYTES", 8000)
