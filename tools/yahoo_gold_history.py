"""
Yahoo GC=F daily gold history - research source, separate root.

Gold daily history back to 2000-08-30 from Yahoo's chart API
(GC=F front-month futures). The `range=max` form silently
downgrades to monthly bars for this symbol (verified 2026-12-12),
so the fetch uses explicit period1/period2 epochs with
interval=1d. Stored under data/history_yahoo/, never mixed into
the broker store. Futures-vs-spot basis is real: validate against
broker D1 overlap before trusting levels (see validate_overlap).

Usage:
    python tools/yahoo_gold_history.py
"""

import json
import os
import statistics
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from data import history

ROOT = Path(str(config.DATA_DIR)) / "history_yahoo"
HOSTS = ("query2.finance.yahoo.com", "query1.finance.yahoo.com")


def fetch_gc_daily(start_epoch=0, symbol="GC=F"):
    """All daily bars for `symbol` from start_epoch to now (nulls skipped)."""
    end = int(datetime.now(timezone.utc).timestamp()) + 86400
    import urllib.parse

    for host in HOSTS:
        url = (
            f"https://{host}/v8/finance/chart/"
            f"{urllib.parse.quote(symbol, safe='')}"
            f"?interval=1d&period1={int(start_epoch)}&period2={end}"
            f"&events=history"
        )
        req = urllib.request.Request(
            url, headers={"User-Agent": "Mozilla/5.0"})

        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                payload = json.loads(r.read().decode())
        except Exception:
            continue

        result = (payload.get("chart") or {}).get("result") or []
        if not result:
            continue

        stamps = result[0].get("timestamp") or []
        quote = (result[0].get("indicators") or {}).get("quote") or [{}]
        quote = quote[0]

        rows = []
        for i, stamp in enumerate(stamps):
            close = (quote.get("close") or [])[i] \
                if i < len(quote.get("close") or []) else None
            if close is None:
                continue

            def _v(key, default=0.0):
                seq = quote.get(key) or []
                val = seq[i] if i < len(seq) else None
                return float(val) if val is not None else default

            rows.append({
                "time": int(stamp),
                "open": _v("open"),
                "high": _v("high"),
                "low": _v("low"),
                "close": float(close),
                "volume": int(_v("volume", 0)),
                "spread": 0,
            })

        return rows

    raise RuntimeError("Yahoo chart fetch failed on all hosts")


def validate_overlap(yahoo_rows):
    """
    Yahoo GC=F closes vs broker XAUUSDz D1 closes, joined by UTC date.

    Yahoo daily stamps sit at the exchange-day boundary (04:00/05:00
    UTC, DST-shifted) while broker D1 bars stamp midnight UTC, so an
    exact-timestamp join matches nothing. Date-joining is the honest
    comparison for daily closes.
    """
    def _day(epoch):
        return datetime.fromtimestamp(epoch, tz=timezone.utc).date()

    broker = {_day(r["time"]): r for r in history.read_rows("XAUUSD", "D1")}
    diffs = []
    for row in yahoo_rows[:-1]:  # last Yahoo bar may be a partial day
        match = broker.get(_day(row["time"]))
        if match and float(match["close"]) > 0:
            diffs.append(abs(row["close"] - float(match["close"]))
                         / float(match["close"]) * 100.0)
    if not diffs:
        return {"common": 0}
    diffs.sort()
    return {
        "common": len(diffs),
        "median_abs_pct": round(statistics.median(diffs), 4),
        "p95_abs_pct": round(diffs[int(len(diffs) * 0.95) - 1], 4),
        "max_abs_pct": round(diffs[-1], 4),
    }


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(
        description="Pull Yahoo daily history into the research store.")
    parser.add_argument("--symbol", default="GC=F")
    parser.add_argument("--canonical", default="XAUUSD")
    args = parser.parse_args(argv)

    rows = fetch_gc_daily(symbol=args.symbol)
    root = str(ROOT)
    existing = history.read_rows(args.canonical, "D1", root=root)
    merged, _changed = history.merge(existing, rows)
    history.write_rows(args.canonical, "D1", merged, root=root)

    first = datetime.fromtimestamp(merged[0]["time"], tz=timezone.utc)
    last = datetime.fromtimestamp(merged[-1]["time"], tz=timezone.utc)
    print(f"{args.symbol} D1 bars: {len(merged)} "
          f"{first.date()} -> {last.date()} (canonical {args.canonical})")
    if args.canonical == "XAUUSD":
        print(f"overlap vs broker D1: {validate_overlap(merged)}")
    print(f"stored under {ROOT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
