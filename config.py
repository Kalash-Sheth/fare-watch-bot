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
DESTINATIONS = ("JFK", "EWR")
# Departure window. Each departure date is searched with every return gap below.
TRAVEL_START = date.fromisoformat(os.getenv("TRAVEL_START") or "2027-03-01")
TRAVEL_END = date.fromisoformat(os.getenv("TRAVEL_END") or "2027-07-31")
# Round trip: return this many days after departure (comma list allowed, e.g. "18,19,20").
RETURN_GAPS = [int(x) for x in (os.getenv("RETURN_GAPS") or "20").split(",") if x.strip()]
ADULTS = _int("ADULTS", 2)
# 0 = non-stop only, 1 = non-stop or one stop (applies to both directions).
MAX_STOPS = _int("MAX_STOPS", 1)
TIMEZONE = "Asia/Kolkata"

# --- Search (ITA Matrix, ~30 s per search) ------------------------------------
# Date pairs searched per run, oldest-checked first. 52 of 153 pairs per 30-minute run
# refreshes every pair about every 1.5 hours.
SEARCHES_PER_RUN = _int("SEARCHES_PER_RUN", 52)
# Searches running at the same time (kept low to be polite to ITA Matrix).
SEARCH_WORKERS = _int("SEARCH_WORKERS", 4)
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
