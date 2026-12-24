"""Mumbai -> New York (JFK/EWR) business-class fare watch.

Round trips, business class, 2 adults, 20-day trips, non-stop or 1 stop (see config.py).
Fares come from Google Flights via Serpent API. Each run searches the date pairs checked
longest ago, as many as the daily spending cap (DAILY_CALL_LIMIT) allows.

    python main.py                          one run: search, detect deals, save to Supabase
    python main.py --dry-run                search and print deals; nothing saved
    python main.py --dry-run --searches 3   quick test with only 3 searches
"""
import argparse
import logging
import os
import sys
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import config
import deals
import fares
import store

log = logging.getLogger("fare-watch")
LEVEL_ORDER = {"EXCEPTIONAL DEAL": 0, "GOOD DEAL": 1, "PRICE DROP": 2}


def run(dry_run: bool = False, max_searches: int | None = None) -> int:
    now = datetime.now(timezone.utc)
    all_pairs = fares.travel_pairs(now.astimezone(ZoneInfo(config.TIMEZONE)).date())
    if not all_pairs:
        print("Travel window is over. Disable the GitHub workflow.")
        return 0

    if not config.SERPENT_API_KEY:
        log.error("SERPENT_API_KEY is not set. Add it as a GitHub secret (environment fare_bot) or in .env.")
        if os.getenv("GITHUB_ACTIONS"):
            print("::error title=Missing key::SERPENT_API_KEY is not set in the fare_bot environment.")
        return 1

    if dry_run and not config.SUPABASE_URL:
        history = store.HistoryBook()
        print("Dry run without Supabase: no price history, so only TARGET_INR deals can show.")
    else:
        history = store.load_history()
    print(f"Fare source: {config.SOURCE}")

    # Prices from different sources must not be compared (it would look like drops or rises),
    # so switching source starts the price history afresh.
    if not dry_run and history.last_source and history.last_source != config.SOURCE:
        print(f"Fare source changed from {history.last_source} to {config.SOURCE}: clearing old prices.")
        store.reset_fares()
        history = store.HistoryBook({"calls_today": history.calls_today})

    # Spending cap: share the daily allowance of paid calls across the day's runs.
    per_run = -(-config.DAILY_CALL_LIMIT // config.RUNS_PER_DAY)  # ceiling
    left_today = config.DAILY_CALL_LIMIT - history.calls_today
    limit = min(max_searches or config.SEARCHES_PER_RUN,
                max(0, min(per_run, left_today)) // len(config.DESTINATIONS))
    if limit == 0:
        print(f"Daily cap reached ({history.calls_today} of {config.DAILY_CALL_LIMIT} calls today). Skipping.")
        return 0
    pairs = fares.pick_pairs(all_pairs, history.checked, limit)

    started = time.time()
    quotes, failed = fares.sweep(pairs)
    seconds = round(time.time() - started)
    print(f"Ran {len(pairs)} of {len(all_pairs)} round-trip searches in {seconds}s: "
          f"{len(quotes)} airline fares, {len(failed)} searches failed.")

    found: list[tuple[deals.Deal, deals.History]] = []
    for q in quotes:
        h = history.get(q)
        deal = deals.evaluate(q, h, now)
        if deal:
            found.append((deal, h))
    found.sort(key=lambda x: (LEVEL_ORDER[x[0].level], -x[0].savings, x[0].quote.price))
    new_deals = [d for d, h in found if deals.is_new(d, h)]

    # For every trip: is it a deal right now, and which deal price to remember
    # (so the same deal is not recorded again every 30 minutes).
    deal_keys = {store.trip_key(d.quote) for d, _ in found}
    new_keys = {store.trip_key(d.quote) for d in new_deals}
    deal_state = {}
    for q in quotes:
        key = store.trip_key(q)
        deal_state[key] = (key in deal_keys, deals.next_deal_price(
            q.price, history.get(q), is_deal=key in deal_keys, recorded=key in new_keys))

    note = None
    if failed:
        note = f"{len(failed)} searches failed. First errors: " + " | ".join(fares.last_errors or ["unknown"])
        if os.getenv("GITHUB_ACTIONS"):
            print(f"::warning title=Searches failed::{note[:900]}")
    summary = dict(seconds=seconds, searches=len(pairs), searches_failed=len(failed),
                   fares_found=len(quotes), deals=len(found), new_deals=len(new_deals), note=note,
                   source=config.SOURCE, api_calls=fares.api_calls)
    print(summary)
    for d in new_deals[:10]:
        q = d.quote
        print(f"  {d.level}: {q.depart_date}→{q.return_date} {q.dest} {q.airline} {deals.inr(q.price)} "
              f"(save {deals.inr(d.savings)}) - {'; '.join(d.reasons)}")
    _github_summary(summary, found)
    if not dry_run:
        checked = [p for p in pairs if p not in set(failed)]  # failed pairs are retried first next run
        store.save(quotes, deal_state, new_deals, summary, checked=checked)

    if not quotes or len(failed) > len(pairs) / 2:
        log.error("Most searches failed. Google may be blocking or the page format changed.")
        return 1
    return 0


def _github_summary(summary: dict, found: list) -> None:
    path = os.getenv("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = ["## Fare watch run", "", *(f"- {k}: {v}" for k, v in summary.items() if v is not None)]
    if found:
        lines += ["", "| Level | Out | Back | Airport | Airline | Price (total) | Savings |",
                  "|---|---|---|---|---|---|---|"]
        lines += [f"| {d.level} | {d.quote.depart_date} | {d.quote.return_date} | {d.quote.dest} | {d.quote.airline} | "
                  f"{deals.inr(d.quote.price)} | {deals.inr(d.savings)} |" for d, _ in found[:30]]
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="search only, save nothing")
    parser.add_argument("--searches", type=int, help="only run the first N date pairs (testing)")
    args = parser.parse_args()
    try:
        sys.exit(run(dry_run=args.dry_run, max_searches=args.searches))
    except Exception as exc:
        if os.getenv("GITHUB_ACTIONS"):
            # Show the reason on the run's summary page (error text only, never keys).
            message = f"{type(exc).__name__}: {exc}".replace("\n", " ")[:900]
            print(f"::error title=Fare check failed::{message}")
        raise
