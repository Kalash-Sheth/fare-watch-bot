# Fare Watch: Mumbai ⇄ New York, business class

A free, fully automated fare tracker built for Vinay. Every 30 minutes it searches Google Flights for **round trips in business class for 2 adults** from **Mumbai (BOM)** to **New York JFK or Newark (EWR)**:

- every departure date from **1 March to 31 July 2027**
- returning **18, 19 or 20 days** later
- **non-stop or 1 stop** only, in both directions

It saves every price to Supabase, compares each trip with its own price history to spot real deals, and shows everything on a live dashboard.

Cost: ₹0. It runs on GitHub Actions (free for public repos) and the Supabase free tier, uses the open-source [`flights`](https://github.com/punitarani/fli) library to read Google Flights, and serves the dashboard free on GitHub Pages.

Deals are saved to the `fare_deals` table with `notified = false`, ready for the Telegram alerts planned next.

## How it works

```
GitHub Actions (every 30 min)
  └─ main.py
       1. fares.py   459 searches: 153 departure dates × 3 trip lengths (~1.5 min)
                     keeps the cheapest verified trip per dates × airport × airline (~3,000 fares)
       2. store.py   reads each trip's previous price and 14-day median from Supabase
       3. deals.py   decides which trips are deals
       4. store.py   saves fares, new deals and a run log

docs/index.html  (dashboard)  ──reads live──▶  Supabase dashboard_data() / fare_trend()
```

All prices are the **round-trip total for both travellers**, in INR. The dashboard also shows the price per person.

**What counts as a deal** (each number can be changed with an environment variable):

| Level | Rule | Setting |
|---|---|---|
| ★ Exceptional deal | ≥ 30% below the trip's usual price, **or** at or below ₹5,00,000 for 2 | `EXCEPTIONAL_PCT`, `TARGET_INR` |
| ● Good deal | ≥ 15% below the trip's usual price | `DEAL_PCT` |
| ▼ Price drop | fell ≥ ₹30,000 **and** ≥ 7% since the previous check | `DROP_MIN_INR`, `DROP_MIN_PCT` |

- **Usual price** is the median of that exact trip's daily lowest price (same dates, airport and airline) over the last 14 days. It's only used once there are at least 3 days of history, so in the first days only price drops and the target price can trigger a deal.
- **No repeats:** once a trip is recorded as a deal, it's recorded again only if it gets ₹10,000 cheaper still (`REPEAT_STEP_INR`). If its price climbs 20% or more back above that (`DEAL_RESET_PCT`), it starts fresh.
- **Fares that count:** priced in INR, every outbound flight in business, at most 1 stop, no self-transfer, outbound journey no longer than 30 hours. Google's stop filter also caps the return at 1 stop.

## The dashboard

`docs/index.html` is one page that reads live from the database and refreshes every 5 minutes. Every section and number has an ⓘ tooltip explaining it in plain words.

- **Best trip right now:** total and per-person price, the dates, the airline, and a Book button
- **Quick stats:** cheapest to JFK, cheapest to Newark, the typical price, and how many deals there are right now
- **Bot status** in one line; click it for the last 24 hours of checks and the run log
- **Filters:** airport, month, trip length (18 / 19 / 20 days), and non-stop only
- **Calendar:** every departure date colour-coded by price. Hover for prices by trip length; click for every airline that day, with price history.
- **Best trip on each airline:** dates, price, and a bar for comparing at a glance
- **Prices over time**, **Deals**, and a searchable table of **all tracked fares**
- Light and dark mode, and a phone layout

**Book** links open Google Flights with the dates, 2 adults and business class already filled in; then pick the airline there. The page uses the **publishable** key, which can only call the two read-only dashboard functions. Never put the secret key in `docs/`.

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
     - Secrets: `SUPABASE_URL`, `SUPABASE_SECRET_KEY`. Put them in an environment named `fare_bot` (Settings → Environments), which the workflow uses.
   - **Settings → Pages:** set Branch `main`, folder `/docs`. The dashboard goes live at `https://YOUR_NAME.github.io/fare-watch-bot/`. Share that link with Vinay.
   - **Actions → Fare watch → Run workflow** starts the first check.

The bot runs as soon as the secrets are in place. To pause it, add the repository variable `WATCH_ENABLED` = `no` (Settings → Secrets and variables → Actions → **Variables** tab). After July 2027, disable the workflow.

**Changing the trip** (optional GitHub Variables, or `.env` locally): `ADULTS`, `RETURN_GAPS` (e.g. `14,15,16`), `MAX_STOPS` (`0` = non-stop only), `TARGET_INR`, `DEAL_PCT`, `DROP_MIN_INR`. If you change `ADULTS` or `RETURN_GAPS`, also update `travellers` / `tripDays` in `docs/config.js`.

### Run locally
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m unittest -v                   # offline tests
python main.py --dry-run --searches 6   # 6 live searches, saves nothing
python main.py                          # one full check, saved to Supabase
cd docs && python3 -m http.server 8000  # dashboard at http://localhost:8000
```

## Files

| File | Purpose |
|---|---|
| `main.py` | One full check (`--dry-run`, `--searches N`) |
| `fares.py` | Round-trip Google Flights search and verification |
| `deals.py` | Deal rules |
| `store.py` | Supabase reads and writes |
| `config.py` | All settings and their defaults |
| `schema.sql` | Tables, bot functions and read-only dashboard functions |
| `docs/index.html`, `docs/config.js` | The dashboard |
| `history_template.csv` | Format for importing older prices into `fare_daily` (optional) |
| `tests/test_bot.py` | Offline tests |
| `.github/workflows/fare-watch.yml` | 30-minute schedule (plus tests on every push) |

## Limits to know

- **Unofficial data source.** The `flights` library reads public Google Flights pages, so Google can change them or block requests. If more than half the searches fail, the run is marked failed and GitHub emails you. After 8 failures in a row the bot stops early. The library version is pinned because the bot uses one of its internal functions to read only the first results page.
- **What's verified.** Each search reads Google's first results page, which shows the round-trip total next to each outbound flight. The outbound flights are checked to be business class with at most 1 stop. The return flight is chosen on Google Flights when booking, and Google's stop filter covers both directions.
- **Unreliable networks.** Uploads go out in small batches and retry network errors, because some VPNs and security tools break large HTTPS uploads. GitHub runs use larger batches.
- **GitHub timing.** Scheduled runs can start 5–15 minutes late, and GitHub occasionally skips one. The dashboard's bot status shows any gaps.
- **Always re-check before paying.** Fares change within minutes.
