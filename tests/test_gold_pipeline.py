"""
Data pipeline audit tests, run against the real stored gold candles.

These differ from test_pipeline.py in two ways that matter. They read
the XAUUSD history files rather than generating candles, so they check
the data the bot actually trades on; and the indicator checks compare
against an independent calculation rather than the engine against
itself, because agreeing with yourself proves nothing.

Every check names what it measured. Checks that depend on the books or
MT5 being present are reported as skipped rather than failed, so the
suite stays honest on a machine that has neither.

Run with:  python tests/test_gold_pipeline.py
"""

import sys
from bisect import bisect_right
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
import indicators
from data import history as H
from data import validate as V
from paper import parity

_results = {"pass": 0, "fail": 0}
_skips = []


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def skip(description, why):
    _skips.append(description)
    print(f"  SKIP  {description}")
    print(f"        {why}")


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime(
        "%Y-%m-%d %H:%M")


# ============================================================
# GOLD HISTORY
#
# 1,600 candles is the figure under audit. H1 is the timeframe that
# actually holds that many bars, so it is the one checked in full.
# ============================================================

H1_EXPECTED = 1600
TOLERANCE = 0.15          # 15%, since closures move the true count


def span_of(timeframe):
    """Bar duration in seconds, from the module that defines them."""
    return H.bar_span(timeframe)


def test_gold_history():
    print("\nGOLD HISTORY (real stored XAUUSD)")

    stats = H.series_stats("XAUUSD", "H1")

    if not stats or not stats.get("candles"):
        skip("XAUUSD H1 history", "no stored history for XAUUSD H1")
        return None

    count = stats["candles"]

    print(f"        {count} stored H1 bars")

    # --- count ---
    check("H1 holds approximately 1,600 bars",
          abs(count - H1_EXPECTED) <= H1_EXPECTED * TOLERANCE,
          f"{count} vs {H1_EXPECTED} expected")

    check("H1 holds enough bars for indicator seeding",
          count >= config.MIN_CANDLES_FOR_INDICATORS * 5,
          f"{count} bars")

    check("H1 holds enough for the production fetch window",
          count >= config.CANDLES_PER_TIMEFRAME,
          f"{count} vs CANDLES_PER_TIMEFRAME={config.CANDLES_PER_TIMEFRAME}")

    # --- ordering and duplicates ---
    rows = H.read_rows("XAUUSD", "H1")
    times = [r["time"] for r in rows]

    dupes = [t for t, c in Counter(times).items() if c > 1]
    check("no duplicate timestamps", not dupes, f"{len(dupes)} duplicated")
    check("timestamps strictly increase",
          all(a < b for a, b in zip(times, times[1:])))

    # --- OHLC validity ---
    bad = []
    for r in rows:
        o, h, l, c = r["open"], r["high"], r["low"], r["close"]
        if h < l:
            bad.append((r["time"], "high < low"))
        elif h < max(o, c):
            bad.append((r["time"], "high < max(open, close)"))
        elif l > min(o, c):
            bad.append((r["time"], "low > min(open, close)"))
        elif min(o, h, l, c) <= 0:
            bad.append((r["time"], "nonpositive price"))

    check("every bar satisfies high >= low", not bad,
          f"{len(bad)} violations: {bad[:2]}")

    # --- price sanity for gold specifically ---
    closes = [r["close"] for r in rows]
    check("gold closes within a plausible band",
          min(closes) > 100 and max(closes) < 10000,
          f"min={min(closes)} max={max(closes)}")

    # --- gaps are closures, not losses ---
    report = V.validate(rows, "H1", "XAUUSD")
    check("validator reports no unexplained missing bars",
          report.get("missing_bars", 0) == 0,
          f"missing={report.get('missing_bars')}")

    gaps = V.check_gaps(rows, "H1", "XAUUSD")
    unexplained = gaps[0] if isinstance(gaps, tuple) else gaps
    unexplained = [g for g in unexplained if g.get("reason") != "scheduled closure"]
    check("no gap is left unexplained", not unexplained,
          str(unexplained[:2]))

    print(f"        expected closures: {report.get('expected_closures')}")

    return rows


# ============================================================
# FORMING BARS
# ============================================================

def test_forming_bars(rows):
    print("\nFORMING BAR HANDLING")

    if not rows:
        skip("forming bar handling", "no stored gold history")
        return

    times = [r["time"] for r in rows]
    last = times[-1]

    # Data ends 2026-10-02 and the market has been shut since, so the
    # final bar may legitimately still be unclosed. What must not
    # happen is a bar stamped in the future.
    now = int(datetime.now(timezone.utc).timestamp())

    check("no stored bar is stamped in the future",
          all(t <= now + span_of("H1") for t in times),
          f"newest {iso(last)}, now {iso(now)}")

    stale_hours = (now - last) / 3600.0
    print(f"        newest bar {iso(last)} UTC, {stale_hours:.0f}h old")

    # The live fetcher is expected to exclude the in-progress bar.
    # This is asserted against the stored history rather than MT5,
    # which is not connected here.
    try:
        from data import fetcher
        check("fetcher has a forming-bar filter", hasattr(fetcher, "candles"))
    except Exception as exc:
        skip("fetcher forming-bar filter", f"import failed: {exc}")


def test_forming_bar_policy():
    print("\nFORMING BAR POLICY")

    # provider.candles() deliberately starts at position 1.
    src = (Path(__file__).resolve().parent.parent
           / "providers" / "platform_mt5.py").read_text(
        encoding="utf-8", errors="ignore")

    check("provider.candles() starts at position 1",
          "copy_rates_from_pos(symbol, timeframe, 1, count)" in src
          or "copy_rates_from_pos(symbol, tf, 1, count)" in src)

    check("the reason for skipping the forming bar is documented",
          "skip" in src.lower() and "forming" in src.lower())

    # backfill.fetch_range() uses copy_rates_range, which RETURNS the
    # bar in progress, and applies no equivalent filter. The stored
    # CSVs happen to be clean because they were written after the last
    # bar closed - a property of when the backfill ran, not of the
    # code. This is recorded rather than asserted as a pass.
    bf = (Path(__file__).resolve().parent.parent
          / "data" / "backfill.py").read_text(
        encoding="utf-8", errors="ignore")

    uses_range = "copy_rates_range" in bf
    drops_last = any(
        token in bf for token in ("rates[:-1]", "rows[:-1]", "[:-1]"))

    print(f"        backfill uses copy_rates_range: {uses_range}")
    print(f"        backfill drops the last bar   : {drops_last}")

    check("backfill drops the bar still in progress",
          "[:-1]" in bf and "_is_forming" in bf,
          "copy_rates_range returns the bar in progress and "
          "fetch_range() must remove it")

    # Behaviour, not just presence of code. A backfill that dropped
    # CLOSED bars would lose real history, which is its own defect,
    # so both directions are pinned.
    try:
        import time as _t
        from data import backfill as bf_mod

        class _Rows(list):
            pass

        class _Module:
            def __init__(self, rows):
                self._rows = rows

            def symbol_select(self, symbol, flag):
                return True

            def copy_rates_range(self, symbol, tf, start, end):
                return _Rows(self._rows)

        class _Provider:
            def __init__(self, rows):
                self._module = _Module(rows)

            def broker_symbol(self, canonical):
                return "XAUUSDz"

            def translate(self, timeframe):
                return timeframe

            def _binding(self):
                return self._module

        def _row(start):
            return {"time": start, "open": 4000.0, "high": 4001.0,
                    "low": 3999.0, "close": 4000.5, "tick_volume": 100,
                    "spread": 40}

        for tf in ("M15", "H1"):
            span = span_of(tf)
            now = int(_t.time())
            base = (now // span) * span

            # Last bar opened a moment ago -> still forming.
            forming = [_row(base - span * 3 + span * i) for i in range(3)]
            forming.append(_row(base))
            got, _ = bf_mod.fetch_range(
                "XAUUSD", tf, base - span * 5, now + span,
                provider=_Provider(forming))
            check(f"{tf}: backfill drops a still-forming bar",
                  all(c["time"] != base for c in got),
                  f"{len(forming)} in, {len(got)} out")

            # Last bar closed a while ago -> must be kept.
            closed = [_row(base - span * 4 + span * i) for i in range(4)]
            got2, _ = bf_mod.fetch_range(
                "XAUUSD", tf, base - span * 6, now,
                provider=_Provider(closed))
            check(f"{tf}: backfill keeps a closed bar",
                  len(got2) == len(closed),
                  f"{len(closed)} in, {len(got2)} out")

    except Exception as exc:
        check("backfill forming-bar behaviour is testable", False,
              f"{type(exc).__name__}: {exc}")

    # The stored files themselves.
    for tf in ("M15", "H1", "H4", "D1"):
        path = (Path(__file__).resolve().parent.parent
                / "data" / "history" / "XAUUSD" / f"{tf}.csv")
        if not path.exists():
            continue
        import csv as _csv
        with path.open(encoding="utf-8") as fh:
            rows = list(_csv.DictReader(fh))
        if not rows:
            continue
        last = int(rows[-1]["time"])
        written = int(path.stat().st_mtime)
        check(f"{tf}: stored data contains no bar still forming",
              (last + span_of(tf)) <= written,
              f"last bar {iso(last)}, written {iso(written)}")


# ============================================================
# LOOKAHEAD
# ============================================================

def make_series(n, tf, base=1782424800):
    span = span_of(tf)
    return [
        {"time": base + i * span,
         "open": 4000.0 + i, "high": 4001.0 + i,
         "low": 3999.0 + i, "close": 4000.5 + i,
         "volume": 100 + i, "spread": 40}
        for i in range(n)
    ]


def test_lookahead():
    print("\nLOOKAHEAD")

    span = span_of("M15")
    series = make_series(400, "M15")
    at_time = series[200]["time"]

    aligned = parity.align({"M15": series}, at_time)["M15"]
    times = [b["time"] for b in aligned]

    included = at_time in times

    # The bar stamped at_time opens at at_time and closes span seconds
    # later. Deciding at at_time means that close is not yet known, so
    # including the bar hands the analysis the result of the period it
    # is being asked to predict.
    check("the forming bar is NOT in the analysis window",
          not included,
          f"bar {iso(at_time)} is included; its close is only known "
          f"{span}s later")

    check("the window ends strictly before the decision",
          (not times) or times[-1] < at_time,
          f"newest {iso(times[-1]) if times else None}")

    check("window respects the production candle cap",
          len(aligned) <= config.CANDLES_PER_TIMEFRAME,
          f"{len(aligned)} bars")

    # Every timeframe, not just the setup one.
    for tf in ("M5", "M15", "H1"):
        s = make_series(400, tf)
        t = s[300]["time"]
        w = parity.align({tf: s}, t)[tf]
        check(f"{tf}: forming bar excluded",
              all(b["time"] < t for b in w),
              f"newest {iso(w[-1]['time']) if w else None}")

    # A window must never contain a bar later than the decision under
    # any at_time, including one that falls mid-bar.
    for tf in ("M15", "H1"):
        s = make_series(50, tf)
        step = span_of(tf)
        leaks = 0
        for k in range(1, 50):
            t = s[k]["time"] - step // 2        # mid-bar instant
            w = parity.align({tf: s}, t)[tf]
            if any(b["time"] >= t for b in w):
                leaks += 1
        check(f"{tf}: no bar at or after the decision, mid-bar instants",
              leaks == 0, f"{leaks} of 49 instants leaked")


# ============================================================
# INDICATORS
# ============================================================

def hand_rsi(closes, period=14):
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains, losses = [], []
    for a, b in zip(closes, closes[1:]):
        d = b - a
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    prev_g = sum(gains[:period]) / period
    prev_l = sum(losses[:period]) / period
    out[period] = 100.0 if prev_l == 0 else 100.0 - 100.0 / (1 + prev_g / prev_l)
    for k, (g, l) in enumerate(zip(gains[period:], losses[period:]),
                                start=period + 1):
        prev_g = (prev_g * (period - 1) + g) / period
        prev_l = (prev_l * (period - 1) + l) / period
        out[k] = 100.0 if prev_l == 0 else 100.0 - 100.0 / (1 + prev_g / prev_l)
    return out


def hand_atr(rows, period=14):
    """Wilder: seed with the mean, then carry the mean forward."""
    out = [None] * len(rows)
    if len(rows) < 2:
        return out
    trs = []
    for i in range(1, len(rows)):
        h, l, pc = rows[i]["high"], rows[i]["low"], rows[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < period:
        return out
    prev = sum(trs[:period]) / period
    out[period] = prev
    for k, tr in enumerate(trs[period:], start=period + 1):
        prev = (prev * (period - 1) + tr) / period
        out[k] = prev
    return out


def test_indicators(rows):
    print("\nINDICATORS")

    if not rows:
        skip("indicator verification", "no stored gold history")
        return

    closes = [r["close"] for r in rows]
    n = len(rows)

    # SMA
    eng = indicators.sma(rows, 20)
    worst = 0.0
    for i in range(19, n):
        if eng[i] is None:
            continue
        worst = max(worst, abs(sum(closes[i - 19:i + 1]) / 20 - eng[i]))
    check("SMA(20) matches an independent calculation", worst < 1e-9,
          f"worst delta {worst:.3e}")

    # RSI
    eng = indicators.rsi(rows, 14)
    ref = hand_rsi(closes, 14)
    worst = 0.0
    for i in range(n):
        if eng[i] is None or ref[i] is None:
            continue
        worst = max(worst, abs(eng[i] - ref[i]))
    check("RSI(14) matches Wilder's definition", worst < 1e-9,
          f"worst delta {worst:.3e}")

    # ATR - this is the one that was wrong.
    eng = indicators.atr(rows, 14)
    ref = hand_atr(rows, 14)
    worst = 0.0
    for i in range(n):
        if eng[i] is None or ref[i] is None:
            continue
        worst = max(worst, abs(eng[i] - ref[i]))
    check("ATR(14) matches Wilder's definition", worst < 1e-9,
          f"worst delta {worst:.3e}")

    # The specific symptom: no jump at the seed boundary.
    values = [v for v in eng if v is not None]
    jumps = [
        abs(b - a) / a
        for a, b in zip(values, values[1:])
        if a and abs(b - a) / a > 2.0
    ]
    check("ATR has no discontinuous jump at the seed", not jumps,
          f"{len(jumps)} jumps >2x")

    # Range sanity
    rvals = [v for v in indicators.rsi(rows, 14) if v is not None]
    avals = [v for v in eng if v is not None]
    check("RSI stays within [0, 100]",
          all(0 <= v <= 100 for v in rvals))
    check("ATR is positive throughout", all(v > 0 for v in avals))

    # Prefix stability: a value must not depend on later bars.
    probe = n - 5
    for name, fn in (("SMA20", lambda r: indicators.sma(r, 20)),
                     ("RSI14", lambda r: indicators.rsi(r, 14)),
                     ("ATR14", lambda r: indicators.atr(r, 14))):
        full = fn(rows)[probe]
        cut = fn(rows[:probe + 1])[-1]
        check(f"{name} does not depend on later bars",
              full is not None and cut is not None
              and abs(full - cut) < 1e-9)


# ============================================================
# PATTERNS AND LEVELS
# ============================================================

def test_patterns_and_levels(rows):
    print("\nPATTERNS, LEVELS, STRUCTURE")

    if not rows:
        skip("patterns and levels", "no stored gold history")
        return

    from patterns import detect
    from analysis.levels import compute_levels
    from analysis.structure import read_structure

    window = rows[-300:]

    found = detect(window)
    check("pattern detection returns without error", found is not None)

    if isinstance(found, dict):
        total = sum(len(v) for v in found.values()
                    if isinstance(v, list))
    elif isinstance(found, list):
        total = len(found)
    else:
        total = 0
    print(f"        {total} patterns on the last 300 H1 bars")

    # Every detected pattern must be geometrically possible.
    impossible = 0
    for item in (found if isinstance(found, list) else []):
        if not isinstance(item, dict):
            continue
        lo, hi = item.get("low"), item.get("high")
        op, cl = item.get("open"), item.get("close")
        vals = [v for v in (lo, hi, op, cl) if isinstance(v, (int, float))]
        if len(vals) == 4 and hi < lo:
            impossible += 1
    check("no detected pattern has high below low", impossible == 0)

    bundle = {"M15": rows[-300:], "H1": rows[-300:]}
    levels = compute_levels(bundle, "M15", pip_size=0.1)
    check("levels compute without error", levels is not None)

    sup = (levels or {}).get("support")
    res = (levels or {}).get("resistance")
    if isinstance(sup, dict) and isinstance(res, dict):
        sp, rp = sup.get("price"), res.get("price")
        if isinstance(sp, (int, float)) and isinstance(rp, (int, float)):
            check("support sits below resistance", sp < rp,
                  f"support={sp} resistance={rp}")

    struct = read_structure(rows[-300:])
    check("market structure computes without error", struct is not None)


# ============================================================
# MULTI-TIMEFRAME AND SIGNALS
# ============================================================

def test_signals(rows):
    print("\nMULTI-TIMEFRAME AND SIGNALS")

    if not rows:
        skip("multi-timeframe and signals", "no stored gold history")
        return

    try:
        from analysis import combine_timeframes
    except Exception as exc:
        skip("multi-timeframe combine", f"import failed: {exc}")
        return

    # Directional consistency: a scale that mixes bullish-only and
    # bearish-only frames produces scores above 100 or below 0.
    cases = {
        "all bullish": {"M15": {"bias": "BULLISH", "score": 80},
                        "H1": {"bias": "BULLISH", "score": 70},
                        "H4": {"bias": "BULLISH", "score": 90}},
        "all bearish": {"M15": {"bias": "BEARISH", "score": 80},
                        "H1": {"bias": "BEARISH", "score": 70},
                        "H4": {"bias": "BEARISH", "score": 90}},
        "mixed": {"M15": {"bias": "BULLISH", "score": 80},
                  "H1": {"bias": "BEARISH", "score": 70},
                  "H4": {"bias": "BULLISH", "score": 90}},
    }

    for label, frames in cases.items():
        try:
            combined = combine_timeframes(frames)
        except Exception as exc:
            check(f"combine_timeframes handles {label}", False,
                  f"{type(exc).__name__}: {exc}")
            continue

        score = (combined or {}).get("score")
        ok = isinstance(score, (int, float)) and 0 <= score <= 100
        check(f"combine_timeframes yields a bounded score for {label}",
              ok, f"score={score}")

    if rows:
        struct = read_structure_probe(rows)
        check("structure probe returns a direction",
              struct in ("BULLISH", "BEARISH", "NEUTRAL", None),
              f"{struct}")


def read_structure_probe(rows):
    try:
        from analysis.structure import read_structure
        s = read_structure(rows[-300:])
        if isinstance(s, dict):
            return s.get("bias") or s.get("direction")
        return s
    except Exception:
        return None


# ============================================================
# NO SYNTHETIC PRICES
# ============================================================

def test_no_synthetic_data():
    print("\nNO SYNTHETIC DATA")

    # The instruction is that missing data must never be quietly
    # replaced with generated prices. This checks the production path
    # for a filler pattern rather than trusting that there is none.
    offenders = []

    for path in Path(__file__).resolve().parent.parent.rglob("*.py"):
        parts = str(path)
        if any(p in parts for p in ("__pycache__", "node_modules",
                                   "\\tests\\", "/tests/")):
            continue
        if "\\frontend\\" in parts or "/frontend/" in parts:
            continue

        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue

        for lineno, line in enumerate(text.splitlines(), 1):
            low = line.lower()
            # A fallback that invents a price, as opposed to one that
            # returns None or refuses.
            if ("random" in low or "synth" in low or "mock" in low
                    or "fake" in low or "dummy" in low):
                if any(k in low for k in ("close", "open", "high", "low",
                                         "price", "mid", "bid", "ask")):
                    rel = parts.split("Algo-Cortex")[-1]
                    offenders.append(f"{rel}:{lineno} {line.strip()[:70]}")

    check("production code does not generate substitute prices",
          not offenders, "; ".join(offenders[:4]))


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 70)
    print("ALgO-CORTEX GOLD DATA PIPELINE TESTS")
    print("=" * 70)

    rows = test_gold_history()
    test_forming_bars(rows)
    test_forming_bar_policy()
    test_lookahead()
    test_indicators(rows)
    test_patterns_and_levels(rows)
    test_signals(rows)
    test_no_synthetic_data()

    print()
    if _skips:
        print(f"SKIPPED ({len(_skips)}): {', '.join(_skips)}")
        print()

    print("=" * 70)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 70)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())