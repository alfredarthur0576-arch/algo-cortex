"""
Provider integration tests against the live keyless APIs.

These hit the network on purpose. A provider that silently returns
empty data is worse than one that raises, because an empty list
looks exactly like a market with no history and the bot just sits
there doing nothing.

Run with:  python tests/test_providers.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from providers.binance import BinanceProvider
from providers.yahoo import YahooProvider


_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def valid_candle(c):
    """A candle the rest of the engine can actually consume."""
    return (
        c["high"] >= max(c["open"], c["close"])
        and c["low"] <= min(c["open"], c["close"])
        and c["high"] >= c["low"]
        and c["close"] > 0
    )


# ============================================================
# BINANCE
# ============================================================

def test_binance():
    print("\nBINANCE (crypto, real-time, no key)")

    provider = BinanceProvider()

    check("provider reports available", provider.is_available(),
          str(provider.last_error))

    check("serves BTC and ETH",
          set(provider.instruments()) == {"BTCUSD", "ETHUSD"})

    for canonical in ("BTCUSD", "ETHUSD"):
        candles = provider.candles(canonical, "M15", 100)

        check(f"{canonical} M15 returned candles", len(candles) > 50,
              f"got {len(candles)}")

        if not candles:
            continue

        check(f"{canonical} candles are chronologically ordered",
              candles[0]["time"] < candles[-1]["time"])

        check(f"{canonical} geometry is attached",
              "anatomy" in candles[-1])

        bad = [c for c in candles[-50:] if not valid_candle(c)]

        check(f"{canonical} candles are geometrically valid",
              not bad, f"{len(bad)} malformed")

        last = candles[-1]

        check(f"{canonical} close is positive", last["close"] > 0,
              str(last["close"]))
        check(f"{canonical} body is computed",
              last["anatomy"]["body"] >= 0)

    quote = provider.quote("BTCUSD")

    check("BTC quote returned", quote is not None)
    check("BTC quote has a bid and ask", quote and quote["bid"] and quote["ask"])
    check("BTC ask is above bid", quote and quote["ask"] > quote["bid"],
          str(quote))

    # Timeframe coverage.
    for tf in ("M1", "M5", "M15", "H1", "H4", "D1"):
        check(f"Binance supports {tf}", provider.supports(tf))


# ============================================================
# YAHOO
# ============================================================

def test_yahoo():
    print("\nYAHOO (gold, FX, indices, stocks, delayed)")

    provider = YahooProvider()

    check("provider reports available", provider.is_available(),
          str(provider.last_error))

    check("serves 12 instruments", len(provider.instruments()) == 12,
          str(len(provider.instruments())))

    # Symbol mapping is where provider bugs hide. Yahoo's naming is
    # irregular and a wrong guess is a silent 404, not an error, so
    # every mapping is asserted explicitly.
    expected = {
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

    for canonical, symbol in expected.items():
        actual = provider.broker_symbol(canonical)
        check(f"{canonical} maps to {symbol}", actual == symbol,
              f"got {actual}")

    check("every configured non-crypto instrument has a mapping",
          all(
              provider.broker_symbol(k) is not None
              for k in provider.instruments()
          ))

    # Candles across every asset class.
    for canonical in ("XAUUSD", "EURUSD", "USTEC", "AAPL"):
        candles = provider.candles(canonical, "M15", 100)

        check(f"{canonical} M15 returned candles", len(candles) > 20,
              f"got {len(candles)}")

        if not candles:
            continue

        bad = [c for c in candles[-50:] if not valid_candle(c)]

        check(f"{canonical} candles are geometrically valid",
              not bad, f"{len(bad)} malformed")

        check(f"{canonical} candles are ordered",
              candles[0]["time"] < candles[-1]["time"])

    # Stocks trade far fewer intraday bars than FX, which is what
    # forces the per-group session handling. Compared over a day
    # of data rather than a fixed bar count, because asking for 500
    # bars simply returns 500 of each when history allows.
    fx = provider.candles("EURUSD", "M15", 5000)
    stock = provider.candles("AAPL", "M15", 5000)

    def bars_per_day(rows):
        if not rows:
            return 0

        span = rows[-1]["time"] - rows[0]["time"]

        if span <= 0:
            return 0

        return len(rows) / (span / 86400.0)

    check("both FX and stocks returned history",
          len(fx) > 0 and len(stock) > 0,
          f"fx={len(fx)} stock={len(stock)}")

    if fx and stock:
        check("FX trades more bars per day than US stocks",
              bars_per_day(fx) > bars_per_day(stock),
              f"fx={bars_per_day(fx):.0f}/day stock={bars_per_day(stock):.0f}/day")

    quote = provider.quote("XAUUSD")

    check("gold quote returned", quote is not None)
    check("gold quote has a price", quote and quote["mid"] > 0)
    check("gold quote is flagged delayed", quote and quote.get("delayed") is True)

    # Unsupported timeframes must fail cleanly, not raise.
    for tf in ("M3", "M4", "H6"):
        result = provider.candles("EURUSD", tf, 10)
        check(f"unsupported {tf} returns empty rather than raising",
              result == [])


# ============================================================
# INDICATORS RUN ON REAL DATA
# ============================================================

def test_analysis_on_live_data():
    print("\nANALYSIS ON LIVE DATA")

    from indicators import snapshot
    from patterns import detect
    from analysis.structure import read_structure

    gold = YahooProvider().candles("XAUUSD", "H1", 300)
    btc = BinanceProvider().candles("BTCUSD", "M15", 300)

    for name, candles in (("gold H1", gold), ("btc M15", btc)):
        if len(candles) < 50:
            check(f"{name} has enough history", False,
                  f"only {len(candles)} candles")
            continue

        snap = snapshot(candles)

        check(f"{name} RSI is in range",
              snap["rsi"]["value"] is not None
              and 0 <= snap["rsi"]["value"] <= 100,
              str(snap["rsi"]))
        check(f"{name} ATR is positive", snap["atr"]["value"] > 0)
        check(f"{name} MA trend resolved",
              snap["sma"]["trend"] in ("BULLISH", "BEARISH", "NEUTRAL", "MIXED"))
        check(f"{name} ADX resolved", snap["adx"]["adx"] is not None)

        analysis = detect(candles)

        check(f"{name} scores are bounded",
              0 <= analysis["bullish_score"] <= 100
              and 0 <= analysis["bearish_score"] <= 100,
              f"bull={analysis['bullish_score']} bear={analysis['bearish_score']}")

        found = analysis["patterns"]

        check(f"{name} pattern detection ran without error",
              isinstance(found, list))

        # Every pattern must carry a valid bias and a sane score.
        bad = [
            p for p in found
            if p["bias"] not in ("BULLISH", "BEARISH", "NEUTRAL")
            or not 0 <= p["confidence"] <= 100
        ]

        check(f"{name} every pattern is well formed", not bad,
              str(bad[:2]))

        if found:
            top = found[0]
            print(f"        {name}: top pattern {top['name']} "
                  f"({top['bias']}, confidence {top['confidence']})")

        structure = read_structure(candles)

        check(f"{name} structure resolved",
              structure["available"] and structure["trend"] != "UNDEFINED",
              structure["trend"])


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 66)
    print("ALgO-CORTEX PROVIDER TESTS (live network)")
    print("=" * 66)

    test_binance()
    test_yahoo()
    test_analysis_on_live_data()

    print()
    print("=" * 66)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 66)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
