"""
Binance BTCUSDT long history - research store, separate source.

The broker terminal serves only a limited depth of history. For
research (Phase 4/6), Binance public klines give years of BTCUSDT
bars. This is a SEPARATE source writing to its own root
(data/history_binance/), never mixed into the broker store, and it
must be validated against broker data before any result is trusted
(validate_against_broker below). USDT vs USD basis and feed
differences are real; the overlap comparison measures them instead
of assuming zero.

Read-only. Public endpoints, no API key:
  GET https://api.binance.com/api/v3/klines

Usage:
    python -m data.binance_history                 # default ranges
    python -m data.binance_history --tf M15,H1
    python -m data.binance_history --validate
"""

import argparse
import json
import statistics
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import config
from data import history

ROOT = Path(str(config.DATA_DIR)) / "history_binance"

INTERVALS = {
    "M1": "1m",
    "M5": "5m",
    "M15": "15m",
    "H1": "1h",
    "H4": "4h",
    "D1": "1d",
}

# Default research ranges. M1/M5 are deliberately bounded (a decade
# of M1 is ~5M bars of CSV); the higher timeframes go to Binance's
# earliest available (from 2017-08 for BTCUSDT).
DEFAULT_RANGES = {
    "M1": ("days_ago", 365),
    "M5": ("days_ago", 730),
    "M15": ("date", "2019-01-01"),
    "H1": ("earliest", None),
    "H4": ("earliest", None),
    "D1": ("earliest", None),
}

_API = "https://api.binance.com/api/v3/klines"
_DELAY = 0.05


def _get_json(url):
    req = urllib.request.Request(
        url, headers={"User-Agent": "algo-cortex-research"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode())


def fetch_klines(symbol, interval, start_ms, end_ms):
    """All klines in [start_ms, end_ms], paged 1000 at a time."""
    rows = []
    cursor = int(start_ms)

    while cursor < end_ms:
        url = (
            f"{_API}?symbol={symbol}&interval={interval}"
            f"&startTime={cursor}&endTime={end_ms}&limit=1000"
        )
        batch = _get_json(url)

        if not batch:
            break

        for k in batch:
            rows.append({
                "time": int(k[0]) // 1000,
                "open": float(k[1]),
                "high": float(k[2]),
                "low": float(k[3]),
                "close": float(k[4]),
                "volume": int(float(k[5])),
                # Binance spot klines carry no bid/ask spread. Zero
                # here means "not this source's spread", and the
                # cost layer applies its own spread model. It must
                # never be read as free trading.
                "spread": 0,
            })

        nxt = int(batch[-1][0]) + 1
        if nxt <= cursor:
            break
        cursor = nxt
        time.sleep(_DELAY)

    return rows


def _start_ms(spec, now):
    kind, value = spec
    if kind == "earliest":
        return 0
    if kind == "days_ago":
        return int((now - value * 86400) * 1000)
    if kind == "date":
        dt = datetime.strptime(value, "%Y-%m-%d").replace(
            tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    raise ValueError(f"unknown range spec {spec!r}")


def pull(timeframes=None, symbol="BTCUSDT", now=None, root=None):
    """Pull the default ranges and store them under `root`."""
    now = int(now if now is not None else time.time())
    root = str(root or ROOT)
    timeframes = timeframes or list(DEFAULT_RANGES)

    results = {}

    for tf in timeframes:
        interval = INTERVALS[tf]
        start_ms = _start_ms(DEFAULT_RANGES[tf], now)
        rows = fetch_klines(symbol, interval, start_ms, now * 1000)

        # Merge with anything already stored (resumable top-ups).
        existing = history.read_rows("BTCUSD", tf, root=root)
        merged, _changed = history.merge(existing, rows)
        history.write_rows("BTCUSD", tf, merged, root=root)

        results[tf] = {
            "bars": len(merged),
            "first": merged[0]["time"] if merged else None,
            "last": merged[-1]["time"] if merged else None,
        }
        print(f"  {tf}: {len(merged)} bars "
              f"({results[tf]['first']} .. {results[tf]['last']})")

    return results


def validate_against_broker(canonical="BTCUSD", timeframe="M15",
                            binance_root=None):
    """
    Overlap comparison: Binance BTCUSDT vs broker BTCUSDz closes.

    Returns the count of common timestamps and the distribution of
    percentage differences. This is the number that decides whether
    Binance research history is usable for broker-relative work.
    """
    broker = {
        r["time"]: r for r in history.read_rows(canonical, timeframe)
    }
    binance = {
        r["time"]: r for r in history.read_rows(
            canonical, timeframe, root=str(binance_root or ROOT))
    }

    common = sorted(set(broker) & set(binance))
    diffs = []

    for stamp in common:
        b = float(binance[stamp]["close"])
        k = float(broker[stamp]["close"])
        if b > 0 and k > 0:
            diffs.append(abs(b - k) / k * 100.0)

    if not diffs:
        return {"common": 0}

    diffs.sort()
    return {
        "common": len(diffs),
        "median_abs_pct": round(statistics.median(diffs), 4),
        "p95_abs_pct": round(diffs[int(len(diffs) * 0.95) - 1], 4),
        "max_abs_pct": round(diffs[-1], 4),
        "within_0_1_pct_share": round(
            sum(1 for d in diffs if d <= 0.1) / len(diffs), 4),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Pull Binance BTCUSDT research history.")
    parser.add_argument("--tf", default=None,
                        help="comma list, e.g. M15,H1 (default: all)")
    parser.add_argument("--validate", action="store_true",
                        help="compare Binance vs broker overlap and exit")
    args = parser.parse_args(argv)

    if args.validate:
        report = validate_against_broker()
        print("Binance BTCUSDT vs broker BTCUSDz (M15 closes):")
        print(f"  {report}")
        return 0

    timeframes = (
        [t.strip() for t in args.tf.split(",")] if args.tf else None)
    pull(timeframes=timeframes)
    print("validation (M15 overlap):")
    print(f"  {validate_against_broker()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
