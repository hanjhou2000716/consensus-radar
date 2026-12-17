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
    last_error = None
    for attempt, host in enumerate(("query1", "query2", "query1")):
        url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/"
               f"{urllib.request.quote(symbol)}?range=3mo&interval=1d")
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                j = json.load(r)
        except Exception as e:  # retry with backoff on transient failures
            last_error = e
            time.sleep(1.5 * (attempt + 1))
            continue
        result = (j.get("chart") or {}).get("result") or []
        if not result:
            return None  # unknown/delisted symbol: caller tries next candidate
        meta = result[0].get("meta") or {}
        price = meta.get("regularMarketPrice")
        closes = [c for c in ((result[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or [] if c is not None]
        prev = closes[-2] if len(closes) >= 2 else meta.get("previousClose")
        ts = meta.get("regularMarketTime")
        if price is None:
            return None
        date = None
        if ts:
            offset = meta.get("gmtoffset")
            tz = timezone(timedelta(seconds=offset)) if offset is not None else timezone(timedelta(hours=8))
            date = datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d")
        offset = meta.get("gmtoffset")
        tz = timezone(timedelta(seconds=offset)) if offset is not None else timezone(timedelta(hours=8))
        raw_closes = ((result[0].get("indicators") or {}).get("quote") or [{}])[0].get("close") or []
        history = [[datetime.fromtimestamp(t, tz).strftime("%Y-%m-%d"), round(c, 4)]
                   for t, c in zip(result[0].get("timestamp") or [], raw_closes) if c is not None]
        return {
            "price": price,
            "changePct": round((price / prev - 1) * 100, 4) if prev else None,
            "date": date,
            "history": history,
        }
    raise last_error if last_error else RuntimeError(f"fetch failed: {symbol}")


def fetch_candidates(candidates):
    """Try each Yahoo symbol candidate; return first usable quote."""
    for sym in candidates:
        try:
            q = fetch(sym)
        except Exception:
            q = None
        if q and q.get("date"):
            return q
    return None


def yahoo_candidates(card):
    sym = card["symbol"]
    if sym.startswith("^"):
        return [sym]  # indices (^TWII etc.) take no exchange suffix
    if card.get("market") == "tw":
        return [sym + ".TW", sym + ".TWO"]  # listed, then OTC (上櫃)
    return [sym.replace(".", "-")]  # e.g. BRK.B -> BRK-B on Yahoo


def main():
    data = json.loads(DATA.read_text(encoding="utf-8"))
    updated, failed = 0, []
    latest_date = data.get("meta", {}).get("priceDate")
    for card in data.get("cards", []):
        q = fetch_candidates(yahoo_candidates(card))
        previous_date = card.get("closeDate")
        if q and q.get("date") and (not previous_date or q["date"] >= previous_date):
            card["close"] = q["price"]
            card["changePct"] = q["changePct"]
            card["closeDate"] = q["date"]
            if q.get("history"):
                card["priceHistory"] = q["history"]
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
        q = fetch_candidates([sym])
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
