"""
Providers - Base Interface
==========================

Every data source implements this one contract, so nothing above this
layer knows where candles came from.

The contract
------------
    candles(canonical, timeframe, count)  ->  list of candle dicts
    quote(canonical)                      ->  live bid/ask
    instruments()                         ->  what this source can serve
    is_available()                        ->  can we reach it right now

A candle is always the same shape regardless of source:
    time, open, high, low, close, volume, spread

That normalisation is the whole point of this file. Binance returns
arrays of arrays, Yahoo returns a nested JSON blob with a different
time base, and MT5 returns structured numpy rows. Everything above
here sees one format.
"""

import time


# ============================================================
# TIMEFRAME TRANSLATION
# ============================================================

# Every provider spells timeframes differently.
BINANCE_INTERVALS = {
    "M1": "1m", "M2": "2m", "M3": "3m", "M4": "4m",
    "M5": "5m", "M15": "15m", "M30": "30m",
    "H1": "1h", "H2": "2h", "H4": "4h", "H6": "6h",
    "D1": "1d", "W1": "1w",
}

YAHOO_INTERVALS = {
    "M1": "1m", "M2": "2m", "M5": "5m", "M15": "15m",
    "M30": "30m", "M60": "1h", "H1": "1h", "H2": "2h",
    "H4": "4h", "D1": "1d", "W1": "1wk",
}

# Yahoo does not offer 3m, 4m, 6h, or 45m. Saying so explicitly
# lets the UI hide options rather than offering a request that fails.
YAHOO_UNSUPPORTED = {"M3", "M4", "M45", "H6"}

MT5_TIMEFRAMES = {
    "M1": 1, "M2": 2, "M3": 3, "M4": 4, "M5": 5, "M15": 15,
    "M30": 30, "M45": 45, "H1": 16385, "H2": 16386,
    "H4": 16388, "H6": 16390, "D1": 16408, "W1": 32769,
}


# ============================================================
# CANDLE CONSTRUCTION
# ============================================================

def make_candle(timestamp, open_p, high, low, close, volume=0, spread=0):
    """
    Build a normalised candle.

    Every provider funnels through here so a candle produced by
    Binance and one produced by MT5 are byte-for-byte the same shape.
    Without this, every consumer needs to know which source it is
    talking to.
    """
    return {
        "time": int(timestamp),
        "open": float(open_p),
        "high": float(high),
        "low": float(low),
        "close": float(close),
        "volume": float(volume),
        "spread": int(spread),
        "real_volume": 0,
    }


def geometry(candle):
    """
    Body, wick and range, attached to a candle.

    Computed once at fetch time rather than on every pattern check.
    """
    body = abs(candle["close"] - candle["open"])
    candle_range = candle["high"] - candle["low"]

    upper_wick = candle["high"] - max(candle["open"], candle["close"])
    lower_wick = min(candle["open"], candle["close"]) - candle["low"]

    def share(value):
        return (value / candle_range) if candle_range > 0 else 0.0

    candle["anatomy"] = {
        "body": body,
        "range": candle_range,
        "upper_wick": upper_wick,
        "lower_wick": lower_wick,
        "body_pct": share(body),
        "upper_wick_pct": share(upper_wick),
        "lower_wick_pct": share(lower_wick),
        "bullish": candle["close"] > candle["open"],
        "bearish": candle["close"] < candle["open"],
        "doji_body": (
            candle_range > 0 and body <= candle_range * 0.10
        ),
        "midpoint": (candle["open"] + candle["close"]) / 2,
    }

    return candle


def attach_geometry(candles):
    for candle in candles:
        geometry(candle)
    return candles


def forming_candle_from(last_closed, mid_price):
    """
    Interpolate the live bar from the last close and the current price.

    Without a tick feed there is no honest forming candle, so this is
    clearly labelled as an estimate in the UI rather than presented
    as if it were real.
    """
    if last_closed is None:
        return None

    close = mid_price or last_closed["close"]

    return geometry(make_candle(
        last_closed["time"],
        last_closed["close"],
        max(last_closed["close"], close),
        min(last_closed["close"], close),
        close,
        0,
    ))


# ============================================================
# BASE CLASS
# ============================================================

class DataProvider:
    """
    Base for every provider.

    Subclasses implement candles, quote, instruments and
    is_available. Everything else here is shared.
    """

    name = "base"
    label = "Base"
    supports_timeframes = ()
    requires_auth = False
    realtime = False

    def __init__(self):
        self.last_error = None
        self._cache = {}
        self._cache_ttl = 30

    # -------------------------------------------------------
    # CONTRACT
    # -------------------------------------------------------

    def is_available(self):
        """Can this provider be reached right now?"""
        raise NotImplementedError

    def instruments(self):
        """
        Canonical IDs this provider can serve.

        Returning the intersection rather than everything keeps the
        resolver from trying an instrument that cannot possibly
        resolve.
        """
        return []

    def candles(self, canonical, timeframe, count=300):
        raise NotImplementedError

    def quote(self, canonical):
        raise NotImplementedError

    # -------------------------------------------------------
    # TIMEFRAMES
    # -------------------------------------------------------

    def supports(self, timeframe):
        return timeframe in self.supports_timeframes

    def translate(self, timeframe):
        """
        Convert a canonical timeframe to this provider's spelling.
        Returns None when unsupported, so the caller can fail
        cleanly instead of requesting garbage.
        """
        return None

    def available_timeframes(self):
        return [
            tf for tf in (
                "M1", "M2", "M3", "M4", "M5", "M15", "M30", "M45",
                "H1", "H2", "H4", "H6", "D1", "W1",
            )
            if self.supports(tf)
        ]

    # -------------------------------------------------------
    # CACHE
    # -------------------------------------------------------

    def cached(self, key, producer, ttl=None):
        """
        Small time-based cache.

        The dashboard, the scanner, and the backtester all want the
        same candles in the same second. Without this, one page load
        triggers a dozen identical HTTP requests.
        """
        if ttl is None:
            ttl = self._cache_ttl

        entry = self._cache.get(key)

        if entry and (time.time() - entry["time"]) < ttl:
            return entry["value"]

        value = producer()

        self._cache[key] = {"time": time.time(), "value": value}

        return value

    def clear_cache(self):
        self._cache.clear()

    # -------------------------------------------------------
    # DIAGNOSTICS
    # -------------------------------------------------------

    def status(self):
        """What the Admin screen shows."""
        return {
            "name": self.name,
            "label": self.label,
            "available": False,
            "requires_auth": self.requires_auth,
            "realtime": self.realtime,
            "timeframes": self.available_timeframes(),
            "instruments": self.instruments(),
            "last_error": self.last_error,
        }


# ============================================================
# HTTP HELPER
# ============================================================

def http_json(url, timeout=15, headers=None, retries=2):
    """
    Minimal JSON GET with retries.

    Deliberately uses urllib rather than requests, so the project
    keeps a two-package dependency floor. The keyless public
    endpoints here occasionally rate-limit, so one retry earns its
    keep.
    """
    import json
    import time as _time
    import urllib.error
    import urllib.request

    last_error = None

    for attempt in range(retries + 1):
        try:
            request = urllib.request.Request(
                url, headers=headers or {
                    "User-Agent": "Mozilla/5.0 (compatible; AlgoCortex/1.0)",
                }
            )

            with urllib.request.urlopen(request, timeout=timeout) as response:
                return json.loads(response.read().decode("utf-8"))

        except urllib.error.HTTPError as error:
            # Rate limited or unavailable. Back off and retry once.
            last_error = f"HTTP {error.code}"
        except Exception as error:
            last_error = str(error)

        if attempt < retries:
            _time.sleep(0.6 * (attempt + 1))

    raise RuntimeError(f"Request failed: {last_error}")


def seconds_for(timeframe):
    """Length of one candle in seconds."""
    import config

    value = config.TIMEFRAMES.get(timeframe)
    return value


def to_timestamp(dt):
    return int(dt.timestamp())
