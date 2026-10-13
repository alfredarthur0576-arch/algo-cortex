"""
Provider - Yahoo Finance
========================

Keyless access to gold, silver, oil, FX, indices and stocks.

Caveats, stated plainly because they shape how this provider is
used:

1. It is an unofficial endpoint. Yahoo can change it without notice
   and it occasionally returns malformed data. Every response is
   validated before use rather than trusted.

2. Intraday history is limited. Roughly the last 60 days on 5m, and
   less on 2m. For backtesting, use daily or hourly data.

3. Quotes are delayed, typically about 15 minutes. Fine for
   analysis, not for anything requiring a live fill.

4. Timezone handling is fiddly. The timestamp is a Unix epoch, and
   the meta object carries the exchange timezone, which is used to
   decide session boundaries.
"""

import config
from providers.base import (
    DataProvider, YAHOO_INTERVALS, YAHOO_UNSUPPORTED,
    http_json, make_candle, attach_geometry,
)


HOSTS = [
    "https://query1.finance.yahoo.com",
    "https://query2.finance.yahoo.com",
]


class YahooProvider(DataProvider):
    name = "yahoo"
    label = "Yahoo Finance (delayed)"
    requires_auth = False
    realtime = False
    supports_timeframes = tuple(
        tf for tf in YAHOO_INTERVALS if tf not in YAHOO_UNSUPPORTED
    )

    # Everything except crypto, which Binance serves better.
    INSTRUMENTS = [
        "EURUSD", "USDJPY", "GBPUSD", "AUDUSD", "NZDUSD", "USDCAD",
        "XAUUSD", "XAGUSD", "USTEC", "AAPL", "GOOGL", "AMZN",
    ]

    # Intraday lookback limits, used to pick a sensible range.
    RANGE_FOR = {
        "M1": "5d", "M2": "1mo", "M5": "1mo", "M15": "1mo",
        "M30": "3mo", "M60": "6mo", "H1": "1y",
        "H2": "2y", "H4": "5y", "D1": "5y", "W1": "10y",
    }

    def __init__(self):
        super().__init__()
        self._host_index = 0
        self._cache_ttl = 60
        self._meta = {}

    # -------------------------------------------------------
    # SYMBOLS
    # -------------------------------------------------------

    def instruments(self):
        return list(self.INSTRUMENTS)

    # Explicit map. Yahoo's spellings are irregular in ways that
    # cannot be derived: FX pairs need the "=X" suffix, USD/JPY and
    # USD/CAD are inverted to a single letter, gold and silver are
    # futures, and the Nasdaq 100 is an index. Guessing these from
    # keywords produced a 404 on EURUSD, so they are stated here.
    SYMBOL_MAP = {
        "EURUSD": "EURUSD=X",
        "USDJPY": "JPY=X",
        "GBPUSD": "GBPUSD=X",
        "AUDUSD": "AUDUSD=X",
        "NZDUSD": "NZDUSD=X",
        "USDCAD": "CAD=X",
        "XAUUSD": "GC=F",
        "XAGUSD": "SI=F",
        "USTEC": "^NDX",
        "AAPL": "AAPL",
        "GOOGL": "GOOGL",
        "AMZN": "AMZN",
    }

    def broker_symbol(self, canonical):
        """
        Yahoo's own spelling for a canonical instrument.

        An explicit table rather than a keyword search, because
        Yahoo's naming is irregular and a wrong guess returns a
        silent 404 rather than an error.
        """
        return self.SYMBOL_MAP.get(canonical)

    # -------------------------------------------------------
    # AVAILABILITY
    # -------------------------------------------------------

    def is_available(self):
        try:
            self._request("/v8/finance/chart/AAPL?interval=1d&range=5d")
            return True
        except Exception as error:
            self.last_error = str(error)
            return False

    # -------------------------------------------------------
    # TIMEFRAMES
    # -------------------------------------------------------

    def translate(self, timeframe):
        return YAHOO_INTERVALS.get(timeframe)

    # -------------------------------------------------------
    # REQUEST
    # -------------------------------------------------------

    def _request(self, path):
        """
        Try each known host.

        Yahoo rate-limits by host, and the two hosts are separate
        buckets, so rotating through them is a cheap way to survive
        a burst of dashboard polls.
        """
        last_error = None

        for _ in range(len(HOSTS)):
            host = HOSTS[self._host_index % len(HOSTS)]
            self._host_index += 1

            try:
                return http_json(f"{host}{path}", timeout=15)
            except Exception as error:
                last_error = error

        raise last_error

    # -------------------------------------------------------
    # CANDLES
    # -------------------------------------------------------

    def candles(self, canonical, timeframe, count=300):
        symbol = self.broker_symbol(canonical)
        interval = self.translate(timeframe)

        if not symbol or not interval:
            self.last_error = f"{canonical} or {timeframe} unsupported here."
            return []

        if timeframe in YAHOO_UNSUPPORTED:
            self.last_error = f"Yahoo has no {timeframe} data."
            return []

        range_key = "1y" if timeframe in ("H1", "H2", "H4") else \
            self.RANGE_FOR.get(timeframe, "1mo")

        def fetch():
            try:
                data = self._request(
                    f"/v8/finance/chart/{symbol}"
                    f"?interval={interval}&range={range_key}"
                )
                return data
            except Exception as error:
                self.last_error = str(error)
                return None

        data = self.cached(
            (symbol, interval, range_key), fetch, ttl=60
        )

        if not data:
            return []

        chart = data.get("chart")

        if not chart or chart.get("error"):
            self.last_error = str((chart or {}).get("error"))
            return []

        results = chart.get("result")

        if not results:
            return []

        result = results[0]
        timestamps = result.get("timestamp") or []

        quote_sets = result.get("indicators", {}).get("quote") or []
        quote_data = quote_sets[0] if quote_sets else {}

        self._meta[canonical] = result.get("meta", {})

        return self._build(timestamps, quote_data, canonical, count)

    def _build(self, timestamps, quote_data, canonical, count):
        """
        Zip Yahoo's parallel arrays into candles.

        The arrays are index-aligned and contain nulls for gaps,
        which are skipped rather than turned into zero-price bars. A
        zero-price candle corrupts every indicator that touches it.
        """
        opens = quote_data.get("open") or []
        highs = quote_data.get("high") or []
        lows = quote_data.get("low") or []
        closes = quote_data.get("close") or []
        volumes = quote_data.get("volume") or []

        candles = []

        for i, timestamp in enumerate(timestamps):
            try:
                open_p = opens[i]
                high = highs[i]
                low = lows[i]
                close = closes[i]

                if None in (open_p, high, low, close):
                    continue

                candles.append(make_candle(
                    timestamp, open_p, high, low, close,
                    volumes[i] if i < len(volumes) and volumes[i] else 0,
                    0,
                ))
            except (IndexError, TypeError, ValueError):
                continue

        # Newest last, which is the order the rest of the engine wants.
        candles.sort(key=lambda c: c["time"])

        return attach_geometry(candles[-count:])

    # -------------------------------------------------------
    # QUOTE
    # -------------------------------------------------------

    def quote(self, canonical):
        symbol = self.broker_symbol(canonical)

        if not symbol:
            return None

        def fetch():
            try:
                data = self._request(
                    f"/v8/finance/chart/{symbol}?interval=1m&range=1d"
                )
                results = (data.get("chart") or {}).get("result")

                return results[0].get("meta") if results else None
            except Exception as error:
                self.last_error = str(error)
                return None

        meta = self.cached(symbol, fetch, ttl=45)

        if not meta:
            return None

        spec = config.INSTRUMENTS.get(canonical, {})
        digits = spec.get("digits", 2)

        mid = meta.get("regularMarketPrice")
        previous = meta.get("chartPreviousClose") or meta.get("previousClose")

        # Yahoo gives a single price rather than a book, so a bid/ask
        # is synthesised from the instrument's typical spread. This is
        # an estimate and is labelled as one everywhere it appears.
        spread_price = (
            spec.get("spread_pips", 1.0) * spec.get("pip", 0.0001)
        )

        return {
            "symbol": symbol,
            "bid": round(mid - (spread_price / 2), digits) if mid else None,
            "ask": round(mid + (spread_price / 2), digits) if mid else None,
            "mid": mid,
            "previous_close": previous,
            "spread_points": int(spec.get("spread_pips", 1.0)),
            "digits": digits,
            "time": meta.get("regularMarketTime"),
            "delayed": True,
        }

    # -------------------------------------------------------
    # METADATA
    # -------------------------------------------------------

    def meta(self, canonical):
        """Exchange timezone and currency, used for session maths."""
        return self._meta.get(canonical, {})

    # -------------------------------------------------------
    # DIAGNOSTICS
    # -------------------------------------------------------

    def status(self):
        base = super().status()

        base.update({
            "available": self.is_available(),
            "instruments": self.instruments(),
            "note": (
                "Delayed roughly 15 minutes. Intraday history is "
                "limited. No API key required."
            ),
            "unsupported_timeframes": sorted(YAHOO_UNSUPPORTED),
        })

        return base
