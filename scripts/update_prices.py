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
        if q:
            card["close"] = q["price"]
            card["changePct"] = q["changePct"]
            if q["date"]:
                card["closeDate"] = q["date"]
                if latest_date is None or q["date"] > latest_date:
                    latest_date = q["date"]
            updated += 1
        else:
            failed.append(card["symbol"])
        time.sleep(0.35)
    quotes = []
    for name, sym in INDICES:
        try:
            q = fetch(sym)
        except Exception:
            q = None
        quotes.append({"name": name, "price": q["price"] if q else None,
                       "changePct": q["changePct"] if q else None,
                       "date": q["date"] if q else None})
        time.sleep(0.35)
    data["quotes"] = quotes
    now = datetime.now(timezone(timedelta(hours=8)))
    data.setdefault("meta", {})["updatedAt"] = now.isoformat(timespec="seconds")
    if latest_date:
        data["meta"]["priceDate"] = latest_date
    DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"updated {updated} cards; failed: {', '.join(failed) or 'none'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
