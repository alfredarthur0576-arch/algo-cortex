"""
Provider - Binance
==================

Crypto from the public REST API. No key, no account, no signup.

Real-time, and the history goes back years. This is the best free
source available for crypto and the reference implementation of the
provider interface.

Endpoints used:
    /api/v3/klines        candles
    /api/v3/ticker/price  last price
    /api/v3/exchangeInfo  symbol list

Rate limits are generous on the public endpoint: 1200 weight per
minute, and a klines request costs 2.
"""

import config
from providers.base import (
    DataProvider, BINANCE_INTERVALS, http_json,
    make_candle, attach_geometry, geometry,
)


BASE = "https://api.binance.com/api/v3"


class BinanceProvider(DataProvider):
    name = "binance"
    label = "Binance (public)"
    requires_auth = False
    realtime = True
    supports_timeframes = tuple(BINANCE_INTERVALS.keys())

    # Only these two. Binance does not list equities or commodities.
    INSTRUMENTS = ["BTCUSD", "ETHUSD"]

    def __init__(self):
        super().__init__()
        self._symbols = None
        self._cache_ttl = 20

    # -------------------------------------------------------
    # SYMBOLS
    # -------------------------------------------------------

    def instruments(self):
        return list(self.INSTRUMENTS)

    def broker_symbol(self, canonical):
        """
        Binance always uses a quote currency, and the pair the user
        asked for does not specify one. USDT is used because it is
        the deepest book on this venue, and the resulting price
        tracks the USD market closely.
        """
        if canonical == "BTCUSD":
            return "BTCUSDT"

        if canonical == "ETHUSD":
            return "ETHUSDT"

        return None

    def exchange_symbols(self):
        """
        The live symbol list, so resolution stays honest if Binance
        delists or renames something.
        """
        if self._symbols is not None:
            return self._symbols

        try:
            data = http_json(f"{BASE}/exchangeInfo?permissions=SPOT")
            self._symbols = {
                entry["symbol"]: entry
                for entry in data.get("symbols", [])
                if entry.get("status") == "TRADING"
            }
        except Exception as error:
            self.last_error = str(error)
            self._symbols = {}

        return self._symbols

    # -------------------------------------------------------
    # AVAILABILITY
    # -------------------------------------------------------

    def is_available(self):
        try:
            data = http_json(f"{BASE}/ticker/price?symbol=BTCUSDT", timeout=10)
            return "price" in data
        except Exception as error:
            self.last_error = str(error)
            return False

    # -------------------------------------------------------
    # TIMEFRAMES
    # -------------------------------------------------------

    def translate(self, timeframe):
        return BINANCE_INTERVALS.get(timeframe)

    # -------------------------------------------------------
    # CANDLES
    # -------------------------------------------------------

    def candles(self, canonical, timeframe, count=300):
        symbol = self.broker_symbol(canonical)
        interval = self.translate(timeframe)

        if not symbol or not interval:
            self.last_error = f"{canonical} or {timeframe} unsupported here."
            return []

        limit = min(count, 1000)

        def fetch():
            try:
                return http_json(
                    f"{BASE}/klines?symbol={symbol}"
                    f"&interval={interval}&limit={limit}"
                )
            except Exception as error:
                self.last_error = str(error)
                return []

        raw = self.cached(
            (symbol, interval, limit), fetch, ttl=20
        )

        if not raw:
            return []

        # Binance returns arrays: [openTime, open, high, low, close,
        # volume, closeTime, ...]. The first element is milliseconds.
        candles = []

        for row in raw:
            try:
                candles.append(make_candle(
                    row[0] / 1000,
                    row[1], row[2], row[3], row[4],
                    row[5], 0,
                ))
            except (IndexError, ValueError, TypeError):
                continue

        return attach_geometry(candles)

    # -------------------------------------------------------
    # QUOTE
    # -------------------------------------------------------

    def quote(self, canonical):
        symbol = self.broker_symbol(canonical)

        if not symbol:
            return None

        def fetch():
            try:
                book = http_json(f"{BASE}/ticker/bookTicker?symbol={symbol}")
                return {
                    "bid": float(book["bidPrice"]),
                    "ask": float(book["askPrice"]),
                }
            except Exception as error:
                self.last_error = str(error)
                return None

        book = self.cached(symbol, fetch, ttl=10)

        if not book:
            return None

        spec = config.INSTRUMENTS.get(canonical, {})

        mid = (book["bid"] + book["ask"]) / 2
        spread_points = int(
            ((book["ask"] - book["bid"]) / spec.get("pip", 0.01))
            if spec.get("pip") else 0
        )

        return {
            "symbol": symbol,
            "bid": book["bid"],
            "ask": book["ask"],
            "mid": mid,
            "spread_points": spread_points,
            "digits": spec.get("digits", 2),
            "time": None,
        }

    # -------------------------------------------------------
    # DIAGNOSTICS
    # -------------------------------------------------------

    def status(self):
        base = super().status()

        base.update({
            "available": self.is_available(),
            "instruments": self.instruments(),
            "note": "Crypto only. No API key required.",
        })

        return base
