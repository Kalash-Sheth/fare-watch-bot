"""Offline tests: no Google or Supabase traffic.  Run: python -m unittest -v"""
import json
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx

import config
import deals
import fares
import main
import matrix
import store
from deals import History
from fares import Quote

NOW = datetime(2027, 1, 10, 6, 0, tzinfo=timezone.utc)


def quote(price, airline="Emirates", out="2027-04-15", back="2027-05-05", dest="JFK"):
    return Quote(out, back, dest, airline, price, "EK509 + EK203", 1, 1195, "EK204 + EK506", 1, 1045,
                 "https://www.google.com/travel/flights?tfs=X")


def solution(price, carriers=("Emirates",), out="2027-04-15", back="2027-05-05", dest="JFK",
             out_flights=("EK501", "EK201"), back_flights=("EK204", "EK506"), cabins=None, duration=1170):
    """A minimal ITA Matrix solution, shaped like the real API response."""
    def sl(orig, dst, day, flights, minutes, cab):
        return {"origin": {"code": orig}, "destination": {"code": dst}, "departure": f"{day}T04:25+05:30",
                "flights": list(flights), "cabins": cab or ["BUSINESS"] * len(flights), "duration": minutes}
    cab_out, cab_back = cabins or (None, None)
    return {"id": "x", "displayTotal": f"INR{price}", "itinerary": {
        "carriers": [{"code": c[:2].upper(), "shortName": c} for c in carriers],
        "slices": [sl("BOM", dest, out, out_flights, duration, cab_out),
                   sl(dest, "BOM", back, back_flights, 1045, cab_back)]}}


class DealRules(unittest.TestCase):
    def test_indian_number_format(self):
        self.assertEqual(deals.inr(637490), "₹6,37,490")
        self.assertEqual(deals.inr(1500000), "₹15,00,000")
        self.assertEqual(deals.inr(999), "₹999")

    def test_no_history_no_deal_above_target(self):
        self.assertIsNone(deals.evaluate(quote(640000), History(), NOW))

    def test_target_price_is_exceptional(self):
        self.assertEqual(deals.evaluate(quote(490000), History(), NOW).level, "EXCEPTIONAL DEAL")

    def test_significant_drop_since_last_check(self):
        h = History(prev_price=700000, prev_seen=NOW - timedelta(minutes=30))
        d = deals.evaluate(quote(640000), h, NOW)
        self.assertEqual((d.level, d.prev_price, d.savings), ("PRICE DROP", 700000, 60000))

    def test_small_or_stale_drop_ignored(self):
        recent = NOW - timedelta(minutes=30)
        self.assertIsNone(deals.evaluate(quote(680000), History(700000, recent), NOW))  # 20k, < 7%
        stale = History(prev_price=900000, prev_seen=NOW - timedelta(days=3))
        self.assertIsNone(deals.evaluate(quote(640000), stale, NOW))

    def test_median_good_and_exceptional(self):
        h = History(median=800000, samples=5)
        self.assertEqual(deals.evaluate(quote(670000), h, NOW).level, "GOOD DEAL")
        self.assertEqual(deals.evaluate(quote(550000), h, NOW).level, "EXCEPTIONAL DEAL")
        self.assertIsNone(deals.evaluate(quote(730000), h, NOW))

    def test_no_median_deal_until_three_days_of_history(self):
        self.assertIsNone(deals.evaluate(quote(600000), History(median=800000, samples=2), NOW))
        self.assertEqual(deals.evaluate(quote(600000), History(median=800000, samples=3), NOW).level, "GOOD DEAL")

    def test_bouncing_fare_is_not_recorded_again(self):
        flagged = History(last_deal_price=576000)
        # back up a little: still remembered, so the next dip to 576k is not "new"
        self.assertEqual(deals.next_deal_price(637000, flagged, is_deal=False, recorded=False), 576000)
        dip = deals.evaluate(quote(576000), History(prev_price=637000, prev_seen=NOW, last_deal_price=576000), NOW)
        self.assertFalse(deals.is_new(dip, flagged))
        # a 20%+ climb resets the memory, so a later drop counts again
        self.assertIsNone(deals.next_deal_price(700000, flagged, is_deal=False, recorded=False))
        self.assertEqual(deals.next_deal_price(560000, flagged, is_deal=True, recorded=True), 560000)

    def test_repeat_only_after_further_drop(self):
        d = deals.evaluate(quote(650000), History(median=800000, samples=5), NOW)
        self.assertFalse(deals.is_new(d, History(last_deal_price=650000)))
        self.assertFalse(deals.is_new(d, History(last_deal_price=655000)))
        self.assertTrue(deals.is_new(d, History(last_deal_price=660000)))
        self.assertTrue(deals.is_new(d, History()))


class Search(unittest.TestCase):
    OUT, BACK = "2027-04-15", "2027-05-05"

    def q(self, **kw):
        return fares.to_quote(solution(800000, **kw), self.OUT, self.BACK, "link")

    def test_clean_business_round_trip_kept(self):
        q = self.q()
        self.assertEqual((q.price, q.airline, q.dest, q.flights, q.ret_flights, q.stops, q.ret_stops),
                         (800000, "Emirates", "JFK", "EK501 + EK201", "EK204 + EK506", 1, 1))
        self.assertEqual(self.q(out_flights=("AI119",), back_flights=("AI116",)).stops, 0)  # non-stop

    def test_rejected_trips(self):
        self.assertIsNone(self.q(out_flights=("EK1", "EK2", "EK3")))                      # 2 stops out
        self.assertIsNone(self.q(back_flights=("EK1", "EK2", "EK3")))                     # 2 stops back
        self.assertIsNone(self.q(cabins=(["BUSINESS", "COACH"], None)))                   # economy leg
        self.assertIsNone(self.q(out="2027-04-16"))                                       # wrong date
        self.assertIsNone(self.q(dest="LGA"))                                             # other airport
        self.assertIsNone(self.q(duration=40 * 60))                                       # too long
        self.assertIsNone(fares.to_quote({"displayTotal": "USD1"}, self.OUT, self.BACK, "l"))

    def test_mixed_carriers_named_together(self):
        self.assertEqual(self.q(carriers=("British Airways", "Lufthansa")).airline, "British Airways + Lufthansa")

    def test_cheapest_per_airline_kept(self):
        rows = [solution(900000), solution(815574), solution(1100000, carriers=("Etihad",)),
                solution(700000, carriers=("Etihad",), cabins=(["BUSINESS", "COACH"], None))]
        with patch("matrix.search_round_trip", return_value=rows), patch("fares.search_link", return_value="L"):
            got = {q.airline: q.price for q in fares.search_pair(self.OUT, self.BACK)}
        self.assertEqual(got, {"Emirates": 815574, "Etihad": 1100000})  # mixed-cabin Etihad dropped

    def test_price_parsing(self):
        self.assertEqual(matrix.price_inr("INR815574"), 815574)
        self.assertIsNone(matrix.price_inr("USD100"))

    def test_round_trip_link(self):
        self.assertIn("google.com/travel/flights?tfs=", fares.search_link(self.OUT, self.BACK))

    def test_pairs_and_rotation(self):
        pairs = fares.travel_pairs(datetime(2026, 12, 20).date())
        self.assertEqual(len(pairs), 153)  # one 20-day trip per departure date
        self.assertEqual((pairs[0], pairs[-1]), (("2027-03-01", "2027-03-21"), ("2027-07-31", "2027-08-20")))
        self.assertEqual(fares.travel_pairs(datetime(2027, 8, 1).date()), [])
        checked = {p: f"2026-12-20T0{i % 9}:00" for i, p in enumerate(pairs[:150])}
        picked = fares.pick_pairs(pairs, checked, 5)
        self.assertEqual(picked[:3], pairs[150:153])  # never-checked pairs first
        self.assertEqual(len(picked), 5)
        # three runs of 52 cover all 153 pairs
        seen, checked = set(), {}
        for run in range(3):
            for p in fares.pick_pairs(pairs, checked, 52):
                seen.add(p); checked[p] = f"2026-12-20T1{run}:00"
        self.assertEqual(len(seen), 153)

    def test_sweep_gives_up_when_connection_is_down(self):
        calls = []

        def down(out, back):
            calls.append(out)
            raise ConnectionError("offline")

        pairs = fares.travel_pairs(datetime(2026, 12, 20).date())
        with patch("fares.search_pair", side_effect=down), patch("fares.config.SEARCH_WORKERS", 1):
            quotes, failed = fares.sweep(pairs)
        self.assertEqual((quotes, len(failed)), ([], len(pairs)))
        self.assertEqual(len(calls), fares.GIVE_UP_AFTER)  # the rest were skipped, not attempted
        self.assertEqual(fares.last_errors, ["ConnectionError: offline"])


def serp(price, airlines=("Emirates",), out="2027-04-15", dest="JFK", flights=("EK 509", "EK 203"), stops=None):
    """A minimal Serpent (Google Flights) itinerary, shaped like the documented response."""
    segs, hubs = [], ["DXB"] * (len(flights) - 1)
    points = ["BOM", *hubs, dest]
    for i, fn in enumerate(flights):
        segs.append({"airline": airlines[0], "flight_number": fn, "departure_airport": {"id": points[i]},
                     "arrival_airport": {"id": points[i + 1]}, "departure_time": f"{out}T04:25", "duration": 600})
    return {"price": price, "airlines": list(airlines), "segments": segs, "total_duration": 1195,
            "stops": len(flights) - 1 if stops is None else stops}


class SerpentSource(unittest.TestCase):
    def test_quote_from_google_flights_row(self):
        q = fares.serpent_quote(serp(750084), "2027-04-15", "JFK", "2027-05-05", "L")
        self.assertEqual((q.price, q.airline, q.flights, q.stops, q.dest, q.ret_flights),
                         (750084, "Emirates", "EK509 + EK203", 1, "JFK", None))

    def test_rows_skipped(self):
        bad = [serp(None), serp(600000, flights=("MS1", "MS2", "MS3")), serp(600000, out="2027-04-16"),
               serp(600000, dest="LGA")]
        for row in bad:
            self.assertIsNone(fares.serpent_quote(row, "2027-04-15", "JFK", "2027-05-05", "L"))

    def test_one_call_per_airport_and_cheapest_per_airline(self):
        def fake(key, origin, dest, out, back, **kw):
            return [serp(800000, dest=dest), serp(750084, dest=dest), serp(600554, ("EgyptAir",), dest=dest)]
        before = fares.api_calls
        with patch("serpent.search_round_trip", side_effect=fake), patch("fares.search_link", return_value="L"), \
             patch("fares.config.SOURCE", "serpent"), patch("fares.config.DESTINATIONS", ("JFK", "EWR")):
            got = {(q.dest, q.airline): q.price for q in fares.search_pair("2027-04-15", "2027-05-05")}
        self.assertEqual(fares.api_calls - before, 2)
        self.assertEqual(got[("JFK", "Emirates")], 750084)
        self.assertEqual(got[("EWR", "EgyptAir")], 600554)

    def test_bad_key_stops_the_run(self):
        import serpent
        calls = []

        def refuse(*a, **kw):
            calls.append(1)
            raise serpent.SerpentAuthError("HTTP 401")
        pairs = fares.travel_pairs(datetime(2026, 12, 20).date())[:20]
        with patch("fares.search_pair", side_effect=refuse), patch("fares.config.SEARCH_WORKERS", 1):
            quotes, failed = fares.sweep(pairs)
        self.assertEqual((len(calls), len(failed)), (1, 20))  # stopped after the first refusal
        self.assertIn("API key", fares.last_errors[0])

    def test_daily_spending_cap(self):
        seen = {}

        def sweep(pairs):
            seen["n"] = len(pairs)
            return [], []
        with patch("main.config.SOURCE", "serpent"), patch("main.config.DAILY_CALL_LIMIT", 1300), \
             patch("main.config.RUNS_PER_DAY", 48), patch("main.config.DESTINATIONS", ("JFK", "EWR")), \
             patch("fares.sweep", side_effect=sweep), patch("store.save"):
            with patch("store.load_history", return_value=store.HistoryBook({"calls_today": 0, "last_source": "serpent"})):
                main.run()
            self.assertEqual(seen["n"], 14)  # ceil(1300/48)=28 calls -> 14 date pairs x 2 airports
            seen.clear()
            with patch("store.load_history", return_value=store.HistoryBook({"calls_today": 1300, "last_source": "serpent"})):
                self.assertEqual(main.run(), 0)
            self.assertNotIn("n", seen)  # cap reached: no searches at all

    def test_source_switch_clears_old_prices(self):
        with patch("main.config.SOURCE", "serpent"), patch("fares.sweep", return_value=([], [])), \
             patch("store.save"), patch("store.reset_fares") as reset, \
             patch("store.load_history", return_value=store.HistoryBook({"last_source": "matrix"})):
            main.run()
        reset.assert_called_once()


class Storage(unittest.TestCase):
    def test_history_is_keyed_by_both_dates(self):
        book = store.HistoryBook({"latest": [
            {"depart_date": "2027-04-15", "return_date": "2027-05-05", "dest": "JFK", "airline": "Emirates",
             "price": 700000, "last_seen": "2027-01-10T05:30:00+00:00", "last_deal_price": None}],
            "exact": [], "month": []})
        self.assertEqual(book.get(quote(1)).prev_price, 700000)
        self.assertIsNone(book.get(quote(1, back="2027-05-04")).prev_price)  # other trip length

    def test_supabase_post_retries_network_errors(self):
        ok = httpx.Response(200, json={}, request=httpx.Request("POST", "https://x/rpc"))
        client = unittest.mock.Mock()
        client.post.side_effect = [httpx.ReadError("ssl"), ok]
        with patch("store.time.sleep"):
            self.assertIs(store._post(client, "/rpc/save_fares", json={}), ok)
        self.assertEqual(client.post.call_count, 2)

    def test_uploads_are_split_into_small_batches(self):
        rows = [dict(n=i, link="x" * 400) for i in range(100)]
        parts = store.batches(rows, 8000)
        self.assertEqual(sum(parts, []), rows)  # nothing lost, order kept
        self.assertTrue(all(len(json.dumps(p)) <= 8000 for p in parts))
        self.assertGreater(len(parts), 5)
        self.assertEqual(store.batches([], 8000), [])


class FullRun(unittest.TestCase):
    """Two runs: the first records a new deal, the second does not repeat it."""

    def test_new_deal_then_quiet(self):
        db = {"latest": []}

        def load():
            return store.HistoryBook({"latest": db["latest"], "exact": [{
                "depart_date": "2027-04-15", "return_date": "2027-05-05", "dest": "JFK",
                "airline": "Emirates", "median": 800000, "samples": 6}], "month": []})

        def save(quotes, deal_state, new_deals, run, checked=()):
            db["state"] = deal_state
            db["latest"] = [dict(depart_date=q.depart_date, return_date=q.return_date, dest=q.dest,
                                 airline=q.airline, price=q.price, last_seen=NOW.isoformat(),
                                 last_deal_price=deal_state[store.trip_key(q)][1]) for q in quotes]
            db["new"], db["run"] = new_deals, run

        found = [quote(650000), quote(780000, "Qatar Airways")]
        with patch("fares.sweep", return_value=(found, [])), \
             patch("store.load_history", side_effect=load), patch("store.save", side_effect=save):
            self.assertEqual(main.run(), 0)
            self.assertEqual([d.quote.airline for d in db["new"]], ["Emirates"])
            self.assertEqual(db["run"]["new_deals"], 1)
            self.assertEqual(db["latest"][0]["last_deal_price"], 650000)
            self.assertIsNone(db["latest"][1]["last_deal_price"])
            emirates, qatar = (store.trip_key(q) for q in found)
            self.assertEqual((db["state"][emirates][0], db["state"][qatar][0]), (True, False))  # is_deal
            self.assertEqual(main.run(), 0)
            self.assertEqual((db["run"]["deals"], db["run"]["new_deals"]), (1, 0))  # not repeated

    def test_mostly_failed_sweep_exits_non_zero(self):
        with patch("fares.sweep", return_value=([], [("2027-03-01", "2027-03-21")])), \
             patch("store.load_history", return_value=store.HistoryBook()), \
             patch("store.save") as save:
            self.assertEqual(main.run(), 1)
            save.assert_called_once()  # the failed run is still logged


if __name__ == "__main__":
    unittest.main()
