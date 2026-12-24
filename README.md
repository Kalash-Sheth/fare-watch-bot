# Fare Watch: Mumbai ⇄ New York, business class

A free, fully automated fare tracker built for Vinay. It searches **ITA Matrix** (Google's airfare engine) for **round trips in business class for 2 adults** from **Mumbai (BOM)** to **New York JFK or Newark (EWR)**:

- every departure date from **1 March to 31 July 2027**
- returning **20 days** later
- **non-stop or 1 stop** only, in both directions

It saves every price to Supabase, compares each trip with its own price history to spot real deals, and shows everything on a live dashboard.

Cost: ₹0. It runs on GitHub Actions (free for public repos) and the Supabase free tier, and serves the dashboard free on GitHub Pages. **Why ITA Matrix and not Google Flights:** Google Flights only shows results to home internet connections; it sends cloud servers (GitHub, Supabase, AWS…) a blank page. ITA Matrix answers cloud servers normally.

Deals are saved to the `fare_deals` table with `notified = false`, ready for the Telegram alerts planned next.

## Fare sources

| Source | When it's used | Prices | Cost |
|---|---|---|---|
| **Serpent API** (Google Flights) | when the `SERPENT_API_KEY` secret is set | real Google Flights prices, every airline Google shows; return flights are chosen on Google Flights | ~$0.60 per 1,000 calls; one call per date per airport |
| **ITA Matrix** (Google's fare engine) | when no key is set | can differ from Google Flights and misses some airlines; includes return flight numbers | free |

**Spending cap:** `DAILY_CALL_LIMIT` (default **1,300 calls a day ≈ ₹2,000 a month**) is shared across the day's 48 runs, and the dates checked longest ago are always searched first. What a budget buys for all 153 dates:

| `DAILY_CALL_LIMIT` | `DESTINATIONS` | Every date refreshed | ≈ per month |
|---|---|---|---|
| 1300 (default) | JFK,EWR | every ~5.5 h | ₹2,000 |
| 1300 | JFK | every ~2.8 h | ₹2,000 |
| 2450 | JFK | every 1.5 h | ₹3,750 |
| 4900 | JFK,EWR | every 1.5 h | ₹7,500 |

When the source changes, the bot clears the old prices once (prices from different sources must not be compared), keeping the run log.

## How it works

```
GitHub Actions (every 30 min)
  └─ main.py
       1. fares.py   picks the date pairs checked longest ago (of 153), as many as the
                     spending cap allows, and searches them on Serpent (serpent.py) or
                     ITA Matrix (matrix.py); keeps the cheapest trip per dates × airport × airline
       2. store.py   reads each trip's previous price and 14-day median from Supabase
       3. deals.py   decides which trips are deals
       4. store.py   saves fares, new deals and a run log

docs/index.html  (dashboard)  ──reads live──▶  Supabase dashboard_data() / fare_trend()
```

Each departure date is therefore re-checked about **every 1.5 hours** (`SEARCHES_PER_RUN`). All prices are the **round-trip total for both travellers**, in INR. The dashboard also shows the price per person.

**What counts as a deal** (each number can be changed with an environment variable):

| Level | Rule | Setting |
|---|---|---|
| ★ Exceptional deal | ≥ 30% below the trip's usual price, **or** at or below ₹5,00,000 for 2 | `EXCEPTIONAL_PCT`, `TARGET_INR` |
| ● Good deal | ≥ 15% below the trip's usual price | `DEAL_PCT` |
| ▼ Price drop | fell ≥ ₹30,000 **and** ≥ 7% since the previous check | `DROP_MIN_INR`, `DROP_MIN_PCT` |

- **Usual price** is the median of that exact trip's daily lowest price (same dates, airport and airline) over the last 14 days. It's only used once there are at least 3 days of history, so in the first days only price drops and the target price can trigger a deal.
- **No repeats:** once a trip is recorded as a deal, it's recorded again only if it gets ₹10,000 cheaper still (`REPEAT_STEP_INR`). If its price climbs 20% or more back above that (`DEAL_RESET_PCT`), it starts fresh.
- **Fares that count:** priced in INR (Mumbai point of sale), **every flight in both directions in business**, at most 1 stop each way, outbound journey no longer than 30 hours. Both the outbound and the return flight numbers are saved.

## The dashboard

`docs/index.html` is one page that reads live from the database and refreshes every 5 minutes. Every section and number has an ⓘ tooltip explaining it in plain words.

- **Best trip right now:** total and per-person price, the dates, the airline, and a Book button
- **Quick stats:** cheapest to JFK, cheapest to Newark, the typical price, and how many deals there are right now
- **Bot status** in one line; click it for the last 24 hours of checks and the run log
- **Filters:** airport, month and non-stop only
- **Calendar:** every departure date colour-coded by price; tap or click for every airline that day (outbound and return flights), with price history.
- **Best trip on each airline:** dates, price, and a bar for comparing at a glance
- **Prices over time**, **Deals**, and a searchable table of **all tracked fares**
- Light and dark mode, and a phone layout

**Book** links open Google Flights with the dates, 2 adults and business class already filled in; then pick the airline there (ITA Matrix itself cannot book). Google Flights' price can differ slightly from ITA Matrix's. The page uses the **publishable** key, which can only call the two read-only dashboard functions. Never put the secret key in `docs/`.

## Setup

1. **Supabase.** Run all of `schema.sql` in **SQL Editor**. Run it again after every update of this file; it's safe to re-run.
2. **Keys.**
   - `.env` (local) and GitHub Secrets: `SUPABASE_URL`, `SUPABASE_SECRET_KEY` (`sb_secret_…`)
   - `docs/config.js`: `supabaseUrl`, `publishableKey` (`sb_publishable_…`)
3. **GitHub.** Make a **public** repository. Public repos get unlimited free Actions minutes; the secret key stays safe in encrypted Secrets. Then:
   ```bash
   git init -b main && git add . && git commit -m "Fare watch bot and dashboard"
   git remote add origin https://github.com/YOUR_NAME/fare-watch-bot.git
   git push -u origin main
   ```
   - **Settings → Secrets and variables → Actions:**
     - Secrets: `SUPABASE_URL`, `SUPABASE_SECRET_KEY`, and optionally `SERPENT_API_KEY` (from [apiserpent.com](https://apiserpent.com)). Put them in the environment named `fare_bot` (Settings → Environments), which the workflow uses.
     - Optional variables: `DAILY_CALL_LIMIT`, `DESTINATIONS`, `FARE_SOURCE` (`auto`, `serpent` or `matrix`).
   - **Settings → Pages:** set Branch `main`, folder `/docs`. The dashboard goes live at `https://YOUR_NAME.github.io/fare-watch-bot/`. Share that link with Vinay.
   - **Actions → Fare watch → Run workflow** starts the first check.

The bot runs as soon as the secrets are in place. To pause it, add the repository variable `WATCH_ENABLED` = `no` (Settings → Secrets and variables → Actions → **Variables** tab). After July 2027, disable the workflow.

**Changing the trip** (optional GitHub Variables, or `.env` locally): `ADULTS`, `RETURN_GAPS` (e.g. `20`, or `18,19,20` for several lengths, which means more pairs and slower refresh), `SEARCHES_PER_RUN`, `MAX_STOPS` (`0` = non-stop only), `TARGET_INR`, `DEAL_PCT`, `DROP_MIN_INR`. If you change `ADULTS` or `RETURN_GAPS`, also update `travellers` / `tripDays` in `docs/config.js`.

### Run locally
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m unittest -v                   # offline tests
python main.py --dry-run --searches 3   # 3 live searches, saves nothing
python main.py                          # one run (52 searches), saved to Supabase
cd docs && python3 -m http.server 8000  # dashboard at http://localhost:8000
```

## Files

| File | Purpose |
|---|---|
| `main.py` | One run (`--dry-run`, `--searches N`) |
| `fares.py` | Which date pairs to search, and verifying each result |
| `serpent.py` | Serpent API client (Google Flights prices) |
| `matrix.py` | Small ITA Matrix client (request format from the MIT-licensed [itamx](https://github.com/YogevKr/itamx)) |
| `deals.py` | Deal rules |
| `store.py` | Supabase reads and writes |
| `config.py` | All settings and their defaults |
| `schema.sql` | Tables, bot functions and read-only dashboard functions |
| `docs/index.html`, `docs/config.js` | The dashboard |
| `history_template.csv` | Format for importing older prices into `fare_daily` (optional) |
| `tests/test_bot.py` | Offline tests |
| `.github/workflows/fare-watch.yml` | 30-minute schedule (plus tests on every push) |

## Limits to know

- **Unofficial data source.** ITA Matrix's search API is public but undocumented, so Google can change it (it already dropped one request field in 2026, which `matrix.py` accounts for). If more than half the searches fail, the run is marked failed, the reason appears on the GitHub run page and in `fare_runs.note`, and GitHub emails you. After 8 failures in a row the bot stops early. Failed date pairs are retried first in the next run.
- **Coverage.** ITA Matrix prices most airlines but not every one (Kuwait Airways, for example, did not appear in tests), and its prices can differ a little from Google Flights. The `flights` library is still used, only to build the Google Flights "Book" links.
- **Unreliable networks.** Uploads go out in small batches and retry network errors, because some VPNs and security tools break large HTTPS uploads. GitHub runs use larger batches.
- **GitHub timing.** Scheduled runs can start 5–15 minutes late, and GitHub occasionally skips one. The dashboard's bot status shows any gaps.
- **Always re-check before paying.** Fares change within minutes.
