"""
Binance BTC futures extras: funding, open interest, depth.

Public futures endpoints (no key), polled on an interval and stored
as JSONL under data/btc_extras/<YYYY-MM-DD>.jsonl:

  - premiumIndex: mark price, last funding rate, next funding time
  - openInterest: total open contracts (base BTC)
  - depth (top 20/side): best bid/ask and order-book imbalance

These are FILTER inputs for later phases (Phase 4 order-flow style
filters), collected now so the history exists when a backtest asks
whether they have value. Nothing here trades or gates today.

Usage:
    python -m data.binance_extras --once
"""

import argparse
import json
import os
import threading
import time
from datetime import datetime, timezone

import config

_FAPI = "https://fapi.binance.com"
SYMBOL = "BTCUSDT"


def _get_json(path):
    import urllib.request

    req = urllib.request.Request(
        _FAPI + path, headers={"User-Agent": "algo-cortex-research"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode())


def fetch_snapshot(symbol=SYMBOL):
    """One snapshot dict, or raises on any endpoint failure."""
    premium = _get_json(f"/fapi/v1/premiumIndex?symbol={symbol}")
    oi = _get_json(f"/fapi/v1/openInterest?symbol={symbol}")
    depth = _get_json(f"/fapi/v1/depth?symbol={symbol}&limit=20")

    bid_vol = sum(float(q) for _p, q in depth.get("bids") or [])
    ask_vol = sum(float(q) for _p, q in depth.get("asks") or [])
    total = bid_vol + ask_vol

    return {
        "ts_ms": int(time.time() * 1000),
        "symbol": symbol,
        "mark_price": float(premium.get("markPrice") or 0),
        "index_price": float(premium.get("indexPrice") or 0),
        "funding_rate": float(premium.get("lastFundingRate") or 0),
        "next_funding_time": int(premium.get("nextFundingTime") or 0),
        "open_interest_btc": float(oi.get("openInterest") or 0),
        "best_bid": float((depth.get("bids") or [[0]])[0][0]),
        "best_ask": float((depth.get("asks") or [[0]])[0][0]),
        "depth_bid_vol": bid_vol,
        "depth_ask_vol": ask_vol,
        "depth_imbalance": (
            round((bid_vol - ask_vol) / total, 6) if total > 0 else 0.0),
    }


def append_snapshot(snapshot, root=None):
    root = root or os.path.join(str(config.DATA_DIR), "btc_extras")
    os.makedirs(root, exist_ok=True)

    stamp = datetime.fromtimestamp(
        snapshot["ts_ms"] / 1000.0, tz=timezone.utc)
    path = os.path.join(root, stamp.strftime("%Y-%m-%d") + ".jsonl")

    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(snapshot) + "\n")

    return path


def poll_once(root=None):
    return append_snapshot(fetch_snapshot(), root=root)


class _Poller:
    def __init__(self, interval=300):
        self.interval = float(interval)
        self._stop = threading.Event()
        self._thread = None
        self.errors = 0
        self.last_error = None

    def _loop(self):
        while not self._stop.is_set():
            try:
                poll_once()
            except Exception as error:
                self.errors += 1
                self.last_error = str(error)
            self._stop.wait(self.interval)

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="btc-extras", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None


_instance = None


def start_background():
    global _instance

    if not getattr(config, "BINANCE_EXTRAS_ENABLED", True):
        return False
    if _instance is not None and _instance._thread is not None \
            and _instance._thread.is_alive():
        return False

    _instance = _Poller(interval=float(
        getattr(config, "BINANCE_EXTRAS_INTERVAL_SECONDS", 300)))
    return _instance.start()


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Poll Binance BTC futures extras once.")
    parser.parse_args(argv)
    path = poll_once()
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
