# Fare Watch: Mumbai ⇄ New York, business class

An automated fare tracker built for Vinay. It reads **real Google Flights prices** (through [Serpent API](https://apiserpent.com)) for **round trips in business class for 2 adults** from **Mumbai (BOM)** to **New York JFK or Newark (EWR)**:

- every departure date from **1 March to 31 July 2027**
- returning **20 days** later
- **non-stop or 1 stop**

It saves every price to Supabase, compares each trip with its own price history to spot real deals, and shows everything on a live dashboard. New deals are saved to `fare_deals` with `notified = false`, ready for Telegram alerts.

**Why an API:** Google Flights only shows results to home internet connections; it sends cloud servers (GitHub, Supabase, AWS…) a blank page. Serpent fetches Google Flights for us.

## Cost

Serpent bills per call (about **$0.60 per 1,000** at a normal balance; failed calls are free). One call = one departure date × one New York airport. A **spending cap** keeps the bill fixed: `DAILY_CALL_LIMIT` (default **1,300 calls a day ≈ ₹2,000 a month**) is shared across the day's 48 runs, and the dates checked longest ago are always searched first.

| `DAILY_CALL_LIMIT` | `DESTINATIONS` | Every date refreshed | ≈ per month |
|---|---|---|---|
| 1300 (default) | JFK,EWR | every ~5.5 h | ₹2,000 |
| 1300 | JFK | every ~2.8 h | ₹2,000 |
| 2450 | JFK | every 1.5 h | ₹3,750 |
| 4900 | JFK,EWR | every 1.5 h | ₹7,500 |

GitHub Actions (public repo), Supabase (free tier) and GitHub Pages cost nothing.

## How it works

```
Supabase pg_cron (every 30 min) ──starts──▶ GitHub Actions "Fare watch"
  └─ main.py
       1. store.py    reads previous prices, 14-day medians, date checks and today's API calls
       2. fares.py    picks the date pairs checked longest ago (as many as the cap allows) and
                      searches each on Serpent (serpent.py), once per airport; keeps the cheapest
                      trip per dates × airport × airline
       3. deals.py    decides which trips are deals
       4. store.py    saves fares, new deals, which dates were checked, and a run log

docs/index.html  (dashboard)  ──reads live──▶  Supabase dashboard_data() / fare_trend()
```

All prices are the **round-trip total for both travellers**, in INR (India point of sale). The dashboard also shows the price per person.

**What counts as a deal** (each number can be changed with an environment variable):

| Level | Rule | Setting |
|---|---|---|
| ★ Exceptional deal | ≥ 30% below the trip's usual price, **or** at or below ₹5,00,000 for 2 | `EXCEPTIONAL_PCT`, `TARGET_INR` |
| ● Good deal | ≥ 15% below the trip's usual price | `DEAL_PCT` |
| ▼ Price drop | fell ≥ ₹30,000 **and** ≥ 7% since the previous check | `DROP_MIN_INR`, `DROP_MIN_PCT` |

- **Usual price** is the median of that exact trip's daily lowest price (same dates, airport and airline) over the last 14 days, once there are at least 3 days of history.
- **No repeats:** a trip already recorded as a deal is recorded again only if it gets ₹10,000 cheaper still (`REPEAT_STEP_INR`), unless its price first climbs 20% back above it (`DEAL_RESET_PCT`).
- **Fares that count:** business class and at most 1 stop (Google's own filters), outbound journey no longer than 30 hours, rows with a price only.

## The dashboard

`docs/index.html` is one page that reads live from the database and refreshes every 5 minutes. Every section and number has an ⓘ explanation.

- **Best trip right now:** total and per-person price, dates, airline, outbound flights, and a Book button
- **Quick stats:** cheapest to JFK, cheapest to Newark, typical price, deals right now
- **Bot status** in one line; expand it for the last 24 hours of runs and the run log
- **Filters:** airport, month and non-stop only
- **Calendar:** every departure date coloured by price; tap or click for every airline that day, with price history
- **Best trip on each airline**, **Prices over time**, **Deals**, and a searchable list of **all tracked fares**
- Light and dark mode; phones (including foldables), tablets and desktops

**Book** opens Google Flights with the dates, 2 adults and business class filled in; pick the airline there. The page uses the **publishable** key, which can only call the two read-only dashboard functions. Never put a secret key in `docs/`.

## Setup

1. **Supabase.** Run all of `schema.sql` in **SQL Editor**. Run it again after every update of this file; it is safe to re-run.
2. **Serpent.** Create an account at [apiserpent.com](https://apiserpent.com) and add credit (about $30 a month at the default cap).
3. **GitHub** (public repository; unlimited free Actions minutes):
   - **Settings → Environments → `fare_bot` → Environment secrets:** `SUPABASE_URL`, `SUPABASE_SECRET_KEY` (`sb_secret_…`) and `SERPENT_API_KEY`.
   - Optional **variables:** `DAILY_CALL_LIMIT`, `DESTINATIONS` (e.g. `JFK`), `WATCH_ENABLED` = `no` to pause.
   - **Settings → Pages:** branch `main`, folder `/docs`. The dashboard is at `https://YOUR_NAME.github.io/fare-watch-bot/`.
4. **Schedule.** GitHub's own timer is unreliable, so Supabase starts the workflow every 30 minutes with `pg_cron` and a GitHub token limited to "Actions: Read and write" on this repo (stored in Supabase Vault). GitHub's timer stays as a backup.
5. `docs/config.js`: `supabaseUrl` and `publishableKey` (`sb_publishable_…`).

The first run with Serpent clears any prices from an earlier fare source once, so different sources are never compared. After July 2027, disable the workflow and the Supabase cron job.

**Changing the trip** (GitHub variables or `.env`): `ADULTS`, `RETURN_GAPS`, `MAX_STOPS` (`0` = non-stop only), `TARGET_INR`, `DEAL_PCT`, `DROP_MIN_INR`. If you change `ADULTS` or `RETURN_GAPS`, also update `travellers` / `tripDays` in `docs/config.js`.

### Run locally
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                    # fill in the keys
python -m unittest -v                   # offline tests, no API calls
python main.py --dry-run --searches 1   # 1 date pair = 2 Serpent calls, saves nothing
python main.py                          # one run, saved to Supabase
cd docs && python3 -m http.server 8000  # dashboard at http://localhost:8000
```

## Files

| File | Purpose |
|---|---|
| `main.py` | One run (`--dry-run`, `--searches N`), with the spending cap |
| `serpent.py` | Serpent API client (Google Flights prices) |
| `fares.py` | Which date pairs to search, and checking each result |
| `deals.py` | Deal rules |
| `store.py` | Supabase reads and writes |
| `config.py` | All settings and their defaults |
| `schema.sql` | Tables, bot functions and read-only dashboard functions |
| `docs/index.html`, `docs/config.js` | The dashboard |
| `tests/test_bot.py` | Offline tests |
| `.github/workflows/fare-watch.yml` | The run (plus tests on every push) |

## Limits to know

- **Outbound flights only.** Serpent's first call per date gives each outbound itinerary with the round-trip price; the return flight is chosen on Google Flights when booking.
- **Missing prices.** Serpent warns that some rows come without a price, "more often in some markets, for example India"; those rows are skipped.
- **Failures.** A wrong key or empty balance stops the run immediately, with the reason on the GitHub run page. If more than half the searches fail, the run is marked failed and GitHub emails you; failed dates are retried first next run.
- **Always re-check before paying.** Fares change within minutes.
