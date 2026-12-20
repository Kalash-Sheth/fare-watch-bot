"""Temporary test: does a real headless Chrome get Google Flights results on this machine?

Loads one round-trip search page, lets Google's own JavaScript run, and reports what it saw.
"""
import re
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, ".")
import fares  # noqa: E402

URL = fares.search_link("2027-04-15", "2027-05-04")


def note(msg: str) -> None:
    print(f"::warning title=browser::{msg[:950]}")


with sync_playwright() as p:
    browser = p.chromium.launch(args=["--disable-blink-features=AutomationControlled"])
    page = browser.new_page(locale="en-IN", timezone_id="Asia/Kolkata", viewport={"width": 1366, "height": 900},
                            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                       "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
    rpcs = []
    page.on("response", lambda r: rpcs.append((r.url.split("?")[0][-60:], r.status, len(r.body()) if "Shopping" in r.url else 0))
            if "rpc" in r.url or "Shopping" in r.url else None)
    page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    for _ in range(20):
        page.wait_for_timeout(1500)
        html = page.content()
        if "Kuwait Airways" in html or "Emirates" in html:
            break
    html = page.content()
    title = page.title()
    prices = re.findall(r"₹\s?[\d,]{6,}", page.inner_text("body"))
    note(f"title={title!r} airlines_seen={[a for a in ('Kuwait Airways', 'Emirates', 'Qatar Airways', 'Air India') if a in html]} "
         f"prices_seen={prices[:6]}")
    note(f"rpc calls: {[r for r in rpcs if 'Shopping' in r[0] or r[2]][:6]} total_rpc={len(rpcs)}")
    browser.close()
