#!/usr/bin/env python3
"""Update close prices in data.json from public Yahoo Finance chart data.

Only price fields are touched (cards[].close/changePct/closeDate, quotes,
meta.priceDate/updatedAt). Episodes/cards/overview content is maintained
externally. Symbols that fail keep their previous values.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data.json"
INDICES = [("加權", "^TWII"), ("S&P 500", "^GSPC"), ("Nasdaq", "^IXIC"),
           ("費半", "^SOX"), ("道瓊", "^DJI")]


def fetch(symbol):
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           f"{urllib.request.quote(symbol)}?range=5d&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as r:
        j = json.load(r)
    result = (j.get("chart") or {}).get("result") or []
    if not result:
        return None
    meta = result[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    closes = [c for c in ((result[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or [] if c is not None]
    prev = closes[-2] if len(closes) >= 2 else meta.get("previousClose")
    ts = meta.get("regularMarketTime")
    if price is None:
        return None
    date = None
    if ts:
        date = datetime.fromtimestamp(ts, timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    return {
        "price": price,
        "changePct": round((price / prev - 1) * 100, 4) if prev else None,
        "date": date,
    }


def yahoo_symbol(card):
    sym = card["symbol"]
    if card.get("market") == "tw":
        return sym + ".TW"
    return sym


def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    updated, failed = 0, []
    latest_date = data.get("meta", {}).get("priceDate")
    for card in data.get("cards", []):
        try:
            q = fetch(yahoo_symbol(card))
        except Exception:
            q = None
        previous_date = card.get("closeDate")
        if q and q.get("date") and (not previous_date or q["date"] >= previous_date):
            card["close"] = q["price"]
            card["changePct"] = q["changePct"]
            card["closeDate"] = q["date"]
            latest_date = max(latest_date or q["date"], q["date"])
            updated += 1
        else:
            failed.append(card["symbol"])
        time.sleep(0.35)

    previous_quotes = {
        quote.get("name"): quote for quote in data.get("quotes", [])
        if quote.get("name")
    }
    quotes = []
    quote_updates = 0
    for name, sym in INDICES:
        try:
            q = fetch(sym)
        except Exception:
            q = None
        previous = previous_quotes.get(name, {"name": name, "price": None, "changePct": None, "date": None})
        previous_date = previous.get("date")
        if q and q.get("date") and (not previous_date or q["date"] >= previous_date):
            quotes.append({"name": name, "price": q["price"], "changePct": q["changePct"], "date": q["date"]})
            latest_date = max(latest_date or q["date"], q["date"])
            quote_updates += 1
        else:
            quotes.append(previous)
        time.sleep(0.35)

    if updated + quote_updates == 0:
        print(f"no fresh prices; keeping previous data. failed: {', '.join(failed) or 'all indices'}")
        return 1

    data["quotes"] = quotes
    now = datetime.now(timezone(timedelta(hours=8)))
    meta = data.setdefault("meta", {})
    meta["pricesUpdatedAt"] = now.isoformat(timespec="seconds")
    if latest_date:
        meta["priceDate"] = latest_date
    temp = DATA.with_suffix(".json.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    temp.replace(DATA)
    print(f"updated {updated} cards and {quote_updates} indices; failed: {', '.join(failed) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
