"""
Tick and spread logger - MiG's own spread history.

Records bid/ask/spread continuously while the app runs, per routed
symbol, so the spread gate in later phases can be calibrated from
measured data (spread by hour of day / weekday, percentiles) rather
than guessed constants.

Write rule: a row when the quote changes, and at least one snapshot
per second per symbol while connected. Files rotate daily by UTC
date and are gzip-compressed:

    data/ticks/<CANONICAL>/<YYYY-MM-DD>.csv.gz

A zero spread with bid == ask is logged as a data ANOMALY
(`anomaly=zero_spread`), never silently trusted: on this trial
server BTCUSDz publishes identical bid/ask, which is the feed
failing to report a book, not a free market. The assumed-spread
floor (config.BTCUSD_ASSUMED_SPREAD_FLOOR) is recorded alongside so
cost modelling can price BTC honestly; the live spread GATE still
refuses entries on an untrustworthy spread - this logger does not
bypass it.

Read-only with respect to the broker: quotes only.
"""

import csv
import gzip
import io
import os
import threading
import time
from datetime import datetime, timezone

import config

COLUMNS = [
    "ts_ms", "iso_utc", "canonical", "broker_symbol", "bid", "ask",
    "spread_price", "spread_points", "spread_trustworthy", "anomaly",
    "assumed_spread_price",
]


def _default_quote(canonical):
    from data import fetcher

    return fetcher.quote(canonical) or {}


def _assumed_spread_price(canonical, quote):
    """
    The honest cost spread for one quote.

    The quoted spread when it is trustworthy; the configured BTC
    floor when it is not (zero-spread trial feed). Used for logging
    and cost modelling only - never to talk the spread gate into
    passing an untrustworthy quote.
    """
    try:
        spread_price = float((quote or {}).get("ask") or 0) - float(
            (quote or {}).get("bid") or 0)
    except (TypeError, ValueError):
        spread_price = 0.0

    if (quote or {}).get("spread_trustworthy") is False:
        floor = float(
            getattr(config, "BTCUSD_ASSUMED_SPREAD_FLOOR", 0.0) or 0.0)

        if str(canonical).upper() == "BTCUSD" and floor > 0:
            return floor

        return spread_price

    return spread_price


def effective_spread_price(quote, canonical):
    """Public wrapper: the spread the cost layer should charge."""
    return _assumed_spread_price(canonical, quote)


class TickLogger:
    """Poll quotes and append them to daily gzip CSVs. Thread-safe."""

    def __init__(self, symbols=None, root=None, quote_fn=None,
                 poll_seconds=0.25, snapshot_seconds=1.0):
        self.symbols = list(symbols or self._default_symbols())
        self.root = root or os.path.join(
            str(config.DATA_DIR), "ticks")
        self.quote_fn = quote_fn or _default_quote
        self.poll_seconds = float(poll_seconds)
        self.snapshot_seconds = float(snapshot_seconds)

        self._stop = threading.Event()
        self._thread = None
        self._lock = threading.Lock()
        self._writers = {}          # (symbol, date) -> (handle, writer)
        self._last_written = {}     # symbol -> (bid, ask, written_at)
        self.rows_written = 0
        self.anomalies = 0
        self.last_error = None

    @staticmethod
    def _default_symbols():
        symbols = getattr(config, "MT5_ROUTE_SYMBOLS", None) or (
            config.MT5_ROUTE_SYMBOL,)
        return [str(s).upper() for s in symbols]

    # ---- file handling ------------------------------------------

    def _path_for(self, canonical, day):
        return os.path.join(
            self.root, canonical, f"{day}.csv.gz")

    def _writer_for(self, canonical, day):
        key = (canonical, day)
        existing = self._writers.get(key)
        if existing is not None:
            return existing

        path = self._path_for(canonical, day)
        os.makedirs(os.path.dirname(path), exist_ok=True)

        needs_header = (
            not os.path.exists(path) or os.path.getsize(path) == 0)

        handle = gzip.open(path, "at", newline="", encoding="utf-8",
                           compresslevel=6)
        writer = csv.writer(handle)

        if needs_header:
            writer.writerow(COLUMNS)

        entry = (handle, writer)
        self._writers[key] = entry
        return entry

    def flush(self):
        with self._lock:
            for handle, _writer in self._writers.values():
                try:
                    handle.flush()
                except Exception:
                    pass

    def close(self):
        with self._lock:
            for handle, _writer in self._writers.values():
                try:
                    handle.close()
                except Exception:
                    pass
            self._writers.clear()

    # ---- one quote -> one row ------------------------------------

    def record(self, canonical, quote, now=None):
        """
        Write one quote if it changed or the snapshot interval passed.

        Returns True when a row was written. Usable synchronously in
        tests with a fake quote_fn and explicit timestamps.
        """
        now = float(now if now is not None else time.time())
        quote = quote or {}

        try:
            bid = float(quote.get("bid") or 0)
            ask = float(quote.get("ask") or 0)
        except (TypeError, ValueError):
            return False

        if bid <= 0 or ask <= 0:
            return False

        last = self._last_written.get(canonical)
        changed = last is None or (last[0], last[1]) != (bid, ask)
        due = last is None or (now - last[2]) >= self.snapshot_seconds

        if not (changed or due):
            return False

        ts_ms = quote.get("time_msc") or int(now * 1000)
        try:
            ts_ms = int(ts_ms)
        except (TypeError, ValueError):
            ts_ms = int(now * 1000)

        stamp = datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc)
        anomaly = ""
        if bid == ask:
            anomaly = "zero_spread"

        try:
            spread_points = quote.get("spread_points")
            spread_points = (
                int(spread_points) if spread_points is not None else "")
        except (TypeError, ValueError):
            spread_points = ""

        row = {
            "ts_ms": ts_ms,
            "iso_utc": stamp.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
            "canonical": canonical,
            "broker_symbol": quote.get("symbol") or "",
            "bid": bid,
            "ask": ask,
            "spread_price": round(ask - bid, 10),
            "spread_points": spread_points,
            "spread_trustworthy": (
                0 if quote.get("spread_trustworthy") is False else 1),
            "anomaly": anomaly,
            "assumed_spread_price": _assumed_spread_price(
                canonical, quote),
        }

        day = stamp.strftime("%Y-%m-%d")

        with self._lock:
            _handle, writer = self._writer_for(canonical, day)
            writer.writerow([row[c] for c in COLUMNS])
            self.rows_written += 1
            if anomaly:
                self.anomalies += 1
            self._last_written[canonical] = (bid, ask, now)

        return True

    def poll_once(self, now=None):
        """One polling round over every symbol. Returns rows written."""
        written = 0
        for canonical in self.symbols:
            try:
                quote = self.quote_fn(canonical)
            except Exception as error:  # a dead feed must not kill the loop
                self.last_error = f"{canonical}: {error}"
                continue

            try:
                if self.record(canonical, quote, now=now):
                    written += 1
            except Exception as error:
                self.last_error = f"{canonical}: {error}"

        return written

    # ---- lifecycle ------------------------------------------------

    def _loop(self):
        last_flush = 0.0

        while not self._stop.is_set():
            self.poll_once()

            # Gzip buffers internally; without periodic flushes a
            # crash would lose minutes of rows and the files would
            # sit at 0 bytes while looking alive.
            now = time.time()
            if now - last_flush >= 5.0:
                self.flush()
                last_flush = now

            self._stop.wait(self.poll_seconds)

        self.flush()

    def start(self):
        if self._thread is not None and self._thread.is_alive():
            return False

        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="tick-logger", daemon=True)
        self._thread.start()
        return True

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)
            self._thread = None
        self.close()

    def status(self):
        return {
            "running": bool(
                self._thread is not None and self._thread.is_alive()),
            "symbols": list(self.symbols),
            "root": self.root,
            "rows_written": self.rows_written,
            "anomalies": self.anomalies,
            "last_error": self.last_error,
        }


_instance = None
_instance_lock = threading.Lock()


def start_background():
    """Start the singleton logger once. Returns True when started."""
    global _instance

    if not getattr(config, "TICK_LOGGER_ENABLED", True):
        return False

    with _instance_lock:
        if _instance is not None and _instance._thread is not None \
                and _instance._thread.is_alive():
            return False

        _instance = TickLogger(
            snapshot_seconds=float(
                getattr(config, "TICK_LOGGER_INTERVAL_SECONDS", 1.0)))
        return _instance.start()


def get_logger():
    return _instance


def stop_background():
    global _instance

    with _instance_lock:
        if _instance is not None:
            _instance.stop()
            _instance = None
