"""Offline tests: no Google or Supabase traffic.  Run: python -m unittest -v"""
import json
import unittest
import unittest.mock
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from fli.models import Airline, Airport, FlightLeg, FlightResult, SeatType

import config
import deals
import fares
import main
import store
from deals import History
from fares import Quote

NOW = datetime(2027, 1, 10, 6, 0, tzinfo=timezone.utc)


def quote(price, airline="Emirates", out="2027-04-15", back="2027-05-04", dest="JFK"):
    return Quote(out, back, dest, airline, price, "EK509 + EK203", 1, 1195,
                 "https://www.google.com/travel/flights/search?tfs=X")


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
    def flight(self, cabin=SeatType.BUSINESS, airline=Airline.EK, day="2027-04-15", stops=1, **kw):
        dt = datetime.fromisoformat(day + "T04:00")
        if stops == 0:
            legs = [FlightLeg(airline=airline, flight_number="201", departure_airport=Airport.BOM,
                              arrival_airport=Airport.JFK, departure_datetime=dt,
                              arrival_datetime=dt + timedelta(hours=16), duration=960, cabin=cabin)]
        else:
            hubs = [Airport.DXB, Airport.DOH][: stops]
            points = [Airport.BOM, *hubs, Airport.JFK]
            legs = [FlightLeg(airline=airline, flight_number=str(500 + i), departure_airport=a,
                              arrival_airport=b, departure_datetime=dt + timedelta(hours=6 * i),
                              arrival_datetime=dt + timedelta(hours=6 * i + 4), duration=240, cabin=cabin)
                    for i, (a, b) in enumerate(zip(points, points[1:]))]
        return FlightResult(legs=legs, duration=1200, stops=stops, currency="INR",
                            primary_airline_name=airline.value, **kw)

    def test_business_filter(self):
        day = "2027-04-15"
        self.assertTrue(fares.is_verified_business(self.flight(price=640000), day))
        self.assertTrue(fares.is_verified_business(self.flight(stops=0, price=900000), day))
        self.assertFalse(fares.is_verified_business(self.flight(stops=2, price=500000), day))  # 2 stops
        self.assertFalse(fares.is_verified_business(self.flight(price=640000), "2027-04-16"))
        self.assertFalse(fares.is_verified_business(self.flight(), day))  # no price
        for bad in (SeatType.ECONOMY, SeatType.PREMIUM_ECONOMY, None):
            self.assertFalse(fares.is_verified_business(self.flight(bad, price=1), day))
        self.assertFalse(fares.is_verified_business(self.flight(price=640000, self_transfer=True), day))
        too_long = self.flight(price=600000)
        too_long.duration = 40 * 60
        self.assertFalse(fares.is_verified_business(too_long, day))

    def test_round_trip_query(self):
        f = fares._filters("2027-04-15", "2027-05-04")
        self.assertEqual(f.trip_type.name, "ROUND_TRIP")
        self.assertEqual(f.passenger_info.adults, config.ADULTS)
        self.assertEqual(f.stops.name, "ONE_STOP_OR_FEWER")
        self.assertEqual([s.travel_date for s in f.flight_segments], ["2027-04-15", "2027-05-04"])
        self.assertIn("google.com/travel/flights?tfs=", fares.search_link("2027-04-15", "2027-05-04"))

    def test_cheapest_per_airline_kept(self):
        rows = [self.flight(price=700000), self.flight(price=640000),
                self.flight(airline=Airline.QR, price=800000)]
        with patch("fli.search.SearchFlights._fetch_flights", return_value=rows):
            got = {q.airline: q for q in fares.search_pair("2027-04-15", "2027-05-04")}
        self.assertEqual(got["Emirates"].price, 640000)
        self.assertEqual(got["Emirates"].return_date, "2027-05-04")
        self.assertEqual(got["Qatar Airways"].flights, "QR500 + QR501")

    def test_pairs_cover_every_date_and_trip_length(self):
        pairs = fares.travel_pairs(datetime(2026, 12, 19).date())
        self.assertEqual(len(pairs), 153 * len(config.RETURN_GAPS))
        self.assertEqual(pairs[:3], [("2027-03-01", "2027-03-19"), ("2027-03-01", "2027-03-20"),
                                     ("2027-03-01", "2027-03-21")])
        self.assertEqual(pairs[-1], ("2027-07-31", "2027-08-20"))
        self.assertEqual(fares.travel_pairs(datetime(2027, 8, 1).date()), [])

    def test_sweep_gives_up_when_connection_is_down(self):
        calls = []

        def down(out, back):
            calls.append(out)
            raise ConnectionError("offline")

        pairs = fares.travel_pairs(datetime(2026, 12, 19).date())
        with patch("fares.search_pair", side_effect=down), patch("fares.config.SEARCH_WORKERS", 1):
            quotes, failed = fares.sweep(pairs)
        self.assertEqual((quotes, len(failed)), ([], len(pairs)))
        self.assertEqual(len(calls), fares.GIVE_UP_AFTER)  # the rest were skipped, not attempted


class Storage(unittest.TestCase):
    def test_history_is_keyed_by_both_dates(self):
        book = store.HistoryBook({"latest": [
            {"depart_date": "2027-04-15", "return_date": "2027-05-04", "dest": "JFK", "airline": "Emirates",
             "price": 700000, "last_seen": "2027-01-10T05:30:00+00:00", "last_deal_price": None}],
            "exact": [], "month": []})
        self.assertEqual(book.get(quote(1)).prev_price, 700000)
        self.assertIsNone(book.get(quote(1, back="2027-05-03")).prev_price)  # other trip length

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
                "depart_date": "2027-04-15", "return_date": "2027-05-04", "dest": "JFK",
                "airline": "Emirates", "median": 800000, "samples": 6}], "month": []})

        def save(quotes, deal_state, new_deals, run):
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
        with patch("fares.sweep", return_value=([], ["2027-03-01→2027-03-19"])), \
             patch("store.load_history", return_value=store.HistoryBook()), \
             patch("store.save") as save:
            self.assertEqual(main.run(), 1)
            save.assert_called_once()  # the failed run is still logged


if __name__ == "__main__":
    unittest.main()
