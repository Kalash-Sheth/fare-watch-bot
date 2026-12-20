"""Deal detection. Pure functions, no network access."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import config
from fares import Quote


@dataclass
class History:
    """What Supabase knows about one trip (dates, airport, airline) before this check."""
    prev_price: int | None = None
    prev_seen: datetime | None = None
    last_deal_price: int | None = None   # price when this trip was last recorded as a deal
    median: float | None = None          # median of this trip's daily lowest prices
    samples: int = 0                     # how many days that median is based on


@dataclass
class Deal:
    quote: Quote
    level: str                  # "EXCEPTIONAL DEAL", "GOOD DEAL" or "PRICE DROP"
    reasons: list[str]
    prev_price: int | None
    typical: int | None
    typical_label: str
    reference: int | None       # price the savings are measured against
    savings: int


def typical_price(h: History) -> tuple[int | None, str]:
    """This exact trip's median price, once it has MIN_MEDIAN_SAMPLES days of history.

    Only the trip's own history counts: comparing with other dates would flag dates that are
    always cheaper, which is not a price drop.
    """
    if h.median and h.samples >= config.MIN_MEDIAN_SAMPLES:
        return round(h.median), f"{config.MEDIAN_WINDOW_DAYS}-day median for these dates"
    return None, ""


def evaluate(q: Quote, h: History, now: datetime) -> Deal | None:
    """Return a Deal when the fare is a significant drop, below typical, or exceptional."""
    prev = h.prev_price
    if prev and h.prev_seen and now - h.prev_seen > timedelta(hours=config.PREV_MAX_AGE_HOURS):
        prev = None  # too old to call a drop
    typical, typical_label = typical_price(h)

    reasons, level, refs = [], None, []
    if typical and q.price <= typical * (1 - config.EXCEPTIONAL_PCT / 100):
        level = "EXCEPTIONAL DEAL"
        reasons.append(f"{pct(typical - q.price, typical)} below the {typical_label}")
        refs.append(typical)
    elif typical and q.price <= typical * (1 - config.DEAL_PCT / 100):
        level = "GOOD DEAL"
        reasons.append(f"{pct(typical - q.price, typical)} below the {typical_label}")
        refs.append(typical)
    if q.price <= config.TARGET_INR:
        level = "EXCEPTIONAL DEAL"
        reasons.append(f"at or under your target of {inr(config.TARGET_INR)}")
    if prev and prev - q.price >= max(config.DROP_MIN_INR, prev * config.DROP_MIN_PCT / 100):
        level = level or "PRICE DROP"
        reasons.append(f"fell {inr(prev - q.price)} since the last check")
        refs.append(prev)
    if not level:
        return None

    reference = max(refs) if refs else max([p for p in (prev, typical) if p] or [0]) or None
    savings = max((reference or q.price) - q.price, 0)
    return Deal(q, level, reasons, prev, typical, typical_label, reference, savings)


def is_new(deal: Deal, h: History) -> bool:
    """A deal is new unless this trip was already recorded and hasn't fallen REPEAT_STEP_INR more."""
    return not h.last_deal_price or deal.quote.price <= h.last_deal_price - config.REPEAT_STEP_INR


def next_deal_price(price: int, h: History, is_deal: bool, recorded: bool) -> int | None:
    """What to remember as this trip's last deal price after this check.

    The memory is sticky, so a fare bouncing up and down is not recorded again at every dip.
    It is cleared only when the price climbs DEAL_RESET_PCT above the recorded deal.
    """
    if recorded:
        return price
    last = h.last_deal_price
    if last and not is_deal and price >= last * (1 + config.DEAL_RESET_PCT / 100):
        return None
    return last


def inr(amount: float) -> str:
    """Indian digit grouping: 223490 -> ₹2,23,490."""
    digits = str(int(round(amount)))
    if len(digits) > 3:
        head, tail = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        digits = ",".join(([head] if head else []) + groups + [tail])
    return "₹" + digits


def pct(part: float, whole: float) -> str:
    return f"{100 * part / whole:.0f}%"


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
