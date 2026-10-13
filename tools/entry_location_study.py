"""
ENTRY_LOCATION_ATR DIAGNOSTIC - read only
=========================================

Does the entry-location gate reject valid opportunities, are the
levels too dense, or is there not enough evidence to say?

READ-ONLY. This changes no setting, bypasses nothing in production,
and opens no position. Every tolerance below is passed as an ARGUMENT
to entry_location.check(); config.ENTRY_LOCATION_ATR is read but never
written, and the production gate still runs at its own tolerance
throughout.

What it does
------------

For every M15 bar in the validated history:

  1. Build the analysis the production path builds (paper.parity).
  2. Apply every production gate, in production order, INCLUDING the
     entry-location gate at its REAL tolerance - which is what
     "would production trade this" means.
  3. Then, separately, re-run ONLY the entry-location gate at a
     diagnostic tolerance, on setups every OTHER gate already
     accepted.

The separation is the whole point. Candidates admitted by a looser
tolerance are HYPOTHETICAL. They are what the gate would let through,
not what it does let through, and every table below labels them that
way.

No lookahead: the analysis is built from bars at or before the
decision time (paper.parity.align enforces it, and tests/test_parity
covers it).

Costs: the broker-measured spread is charged on entry and exit.

    python tools/entry_location_study.py
"""

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

import config

import paper.parity as parity

from data import history
from risk import entry as entry_location


CANONICAL = "XAUUSD"
SETUP_TF = config.TF_ROLES.get("setup", "M15")

# Diagnostic tolerances. Each is a documented value, not a search.
#
#   0.50   production. Chosen so an entry at a level is excluded.
#   0.35   one step tighter.
#   0.25   half of production.
#   0.15   the value proposed for discussion.
#   0.10   tight - should admit very little, and that is the point:
#          a setting that admits almost nothing tells us whether the
#          gate is doing work or is simply an on/off switch.
#   0.00   off. A reference, not a proposal - it is what the gate
#          looks like when it is not there.
DIAGNOSTIC_TOLERANCES = (0.50, 0.35, 0.25, 0.15, 0.10, 0.00)


# ============================================================
# DATA
# ============================================================

def load():
    """
    The deepest VALIDATED window available.

    The stored series is checked rather than trusted: data/validate
    classifies it. It reports quality "good" with zero real gaps and
    zero duplicates across 6504 bars, which is deeper than anything
    MT5 will serve on demand (5000 bars) and about twice as long as
    the previous diagnostic's three weeks.
    """
    series = {}

    for timeframe in config.SCAN_TIMEFRAMES:
        rows = history.candles(CANONICAL, timeframe)

        if rows:
            series[timeframe] = rows

    return series


def warmup_end(series):
    """First time every timeframe has enough history to analyse."""
    need = config.MIN_CANDLES_FOR_INDICATORS

    latest = 0

    for rows in series.values():
        if len(rows) >= need:
            latest = max(latest, rows[need - 1]["time"])

    return latest


def iso(stamp):
    return datetime.datetime.fromtimestamp(
        stamp, datetime.timezone.utc).strftime("%Y-%m-%d %H:%M")


# ============================================================
# THE WALK
# ============================================================

def eligible_setups(series, bars, start_time):
    """
    Every setup that passed every gate EXCEPT entry location.

    Production's own entry-location verdict is recorded alongside,
    untouched, so the hypothetical set can always be compared against
    what the bot would really have done.
    """
    base = series.get(SETUP_TF) or []

    specs = config.INSTRUMENTS.get(CANONICAL) or {}
    pip = float(specs.get("pip") or 0.1)

    eligible = []

    for bar in base:
        if bar["time"] < start_time:
            continue

        if bar["time"] not in bars:
            continue

        spread = bar.get("spread") or 40

        quote = {
            "mid": bar["close"],
            "bid": bar["close"] - spread * 0.001 / 2,
            "ask": bar["close"] + spread * 0.001 / 2,
            "spread_points": spread,
            "spread_trustworthy": True,
            "spread_fault": None,
            "point": 0.001,
            "digits": 3,
        }

        analysis = parity.build_analysis(
            series, bar["time"], CANONICAL, quote=quote
        )

        verdict = parity.decide(
            analysis, CANONICAL, score_threshold=config.MIN_SIGNAL_SCORE,
            quote=quote,
            when=datetime.datetime.fromtimestamp(
                bar["time"], datetime.timezone.utc),
        )

        reasons = " ".join(verdict["reasons"])

        # Did it fail on something OTHER than entry location?
        blocked_by_location = "Entry location" in reasons

        if verdict["decision"] != "SIGNAL" and not blocked_by_location:
            continue

        if verdict["direction"] is None:
            continue

        location = verdict.get("entry_location") or {}

        # Distance from entry to the nearest relevant level, in ATR.
        # Taken from the gate's own answer rather than recomputed, so
        # the diagnostic cannot disagree with the thing it measures.
        distance = None
        reason = location.get("reason") or ""

        if "which is" in reason:
            try:
                distance = float(
                    reason.split("which is")[1].split("ATR")[0].strip()
                )
            except (ValueError, IndexError):
                distance = None

        eligible.append({
            "time": bar["time"],
            "close": bar["close"],
            "direction": verdict["direction"],
            "score": verdict["score"],
            "regime": verdict["regime"],
            "analysis": analysis,
            "quote": quote,
            "production_ok": bool(location.get("ok")),
            "production_reason": reason,
            "distance_atr": distance,
            "atr": verdict.get("atr"),
            "stop": verdict.get("stop_loss"),
            "take": verdict.get("take_profit"),
            "entry": verdict.get("entry"),
            "lots": verdict.get("lots"),
            "pip": pip,
        })

    return eligible


def per_tolerance(eligible, tolerance):
    """
    What each diagnostic tolerance would admit.

    entry_location.check() is called with an explicit tolerance. The
    production default is never mutated.
    """
    admitted = []
    refused = []

    for item in eligible:
        verdict = entry_location.check(
            item["analysis"], item["direction"], mid=item["close"],
            tolerance=tolerance,
        )

        if verdict.get("ok"):
            admitted.append({**item, "location": verdict})
        else:
            refused.append({**item, "location": verdict})

    return admitted, refused


# ============================================================
# OUTCOMES - hypothetical only
# ============================================================

def score_candidate(item, base, index_by_time, horizon=40):
    """
    What a HYPOTHETICAL trade would have done.

    Stop and target come from production's OWN planner
    (risk_sizing.build_trade_plan), so a candidate is scored on the
    same arithmetic a real one would use. Costs are charged. This is
    not a trade and is never reported as one.

    THE PLAN IS BUILT HERE, AND THAT IS THE FIX FOR A BUG IN THIS
    TOOL. An earlier version scored only candidates production had
    already planned - items whose decision came back SIGNAL - and
    skipped the rest because they carried no entry or stop. Since
    production refuses the extra candidates at its own tolerance,
    those are exactly the ones a looser tolerance would admit. So
    every tolerance row scored the same 262 real candidates and
    printed an identical expectancy, while the admitted count beside
    it went 262 / 446 / 716 / 1333 / 1831. Two columns of one table
    describing different populations.
    """
    entry = item.get("entry")
    stop = item.get("stop")
    take = item.get("take")

    if not entry or not stop or not take:
        from risk import sizing as risk_sizing

        levels = item["analysis"].get("key_levels") or {}

        plan = risk_sizing.build_trade_plan(
            canonical=CANONICAL,
            instrument=CANONICAL,
            direction=item["direction"],
            entry=item["close"],
            support=(levels.get("support") or {}).get("price"),
            resistance=(levels.get("resistance") or {}).get("price"),
            atr=item["atr"],
            balance=10000.0,
        )

        if not plan.get("ok"):
            return None

        entry = plan["entry"]
        stop = plan["stop_loss"]
        take = plan["take_profit"]

    risk = abs(entry - stop)

    if risk <= 0:
        return None

    i = index_by_time.get(item["time"])

    if i is None:
        return None

    pip = item["pip"]
    spread = float(
        config.INSTRUMENTS[CANONICAL].get("spread_pips") or 0.5)
    half = spread * pip / 2.0

    long_t = item["direction"] == "BUY"

    mfe = 0.0
    mae = 0.0
    result = None
    exit_price = None
    bars_held = 0

    for forward in base[i + 1:i + 1 + horizon]:
        bars_held += 1

        hi, lo = forward["high"], forward["low"]

        up = (hi - entry) / risk if long_t else (entry - lo) / risk
        down = (lo - entry) / risk if long_t else (entry - hi) / risk

        mfe = max(mfe, up)
        mae = min(mae, down)

        hit_stop = (lo <= stop) if long_t else (hi >= stop)
        hit_take = (hi >= take) if long_t else (lo <= take)

        if hit_stop:
            result, exit_price = "STOP", stop
            break

        if hit_take:
            result, exit_price = "TARGET", take
            break

    if result is None:
        result = "OPEN"
        exit_price = base[
            min(i + horizon, len(base) - 1)]["close"]

    move = (
        (exit_price - entry) if long_t else (entry - exit_price)
    )

    # Pay the exit side of the spread.
    move -= half * 2

    return {
        **item,
        "mfe": round(mfe, 3),
        "mae": round(mae, 3),
        "r": round(move / risk, 3),
        "result": result,
        "bars_held": bars_held,
    }


def summarise(rows):
    if not rows:
        return None

    rs = [r["r"] for r in rows]

    wins = [r for r in rs if r > 0]

    return {
        "n": len(rs),
        "expectancy_r": round(sum(rs) / len(rs), 3),
        "win_rate": round(100.0 * len(wins) / len(rs), 1),
        "avg_mfe": round(sum(r["mfe"] for r in rows) / len(rows), 3),
        "avg_mae": round(sum(r["mae"] for r in rows) / len(rows), 3),
        "target": sum(1 for r in rows if r["result"] == "TARGET"),
        "stop": sum(1 for r in rows if r["result"] == "STOP"),
        "open": sum(1 for r in rows if r["result"] == "OPEN"),
    }


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 78)
    print("  ENTRY_LOCATION_ATR DIAGNOSTIC - READ ONLY")
    print("=" * 78)
    print()
    print(f"  config.ENTRY_LOCATION_ATR is {config.ENTRY_LOCATION_ATR}")
    print("  and is NOT modified. Every tolerance below is an argument")
    print("  passed to entry_location.check().")

    series = load()

    if not series:
        print("  No stored history.")
        return 1

    base = series.get(SETUP_TF) or []

    print()
    print("  DATA (validated, not assumed)")
    for timeframe, rows in sorted(series.items()):
        print(f"    {timeframe:<5} {len(rows):>6} bars  "
              f"{iso(rows[0]['time'])} -> {iso(rows[-1]['time'])}")

    from data import validate

    report = validate.validate(base, SETUP_TF, CANONICAL)

    print()
    print(f"    validate() quality : {report.get('quality')}")
    print(f"    real gaps          : {len(report.get('real_gaps') or [])}")
    print(f"    duplicates         : {len(report.get('duplicates') or [])}")

    start = warmup_end(series)

    index_by_time = {b["time"]: i for i, b in enumerate(base)}

    eligible = eligible_setups(series, index_by_time, start)

    print()
    print("  FUNNEL")
    print(f"    bars analysed (after warmup) : "
          f"{sum(1 for b in base if b['time'] >= start)}")
    print(f"    passed every OTHER gate      : {len(eligible)}")
    print(f"    of those, entry-location OK  : "
          f"{sum(1 for e in eligible if e['production_ok'])}")

    production_taken = sum(1 for e in eligible if e["production_ok"])

    print()
    print("  PRODUCTION WOULD ACTUALLY TRADE:")
    print(f"    {production_taken} trades")

    if not eligible:
        print()
        print("  No eligible setups at all. Nothing to compare.")
        return 1

    # ---- the distance distribution --------------------------
    distances = [e["distance_atr"] for e in eligible
                 if e["distance_atr"] is not None]

    print()
    print("  DISTANCE FROM ENTRY TO THE BLOCKING LEVEL (ATR)")
    print("  Recorded from the gate's own answer, not recomputed.")

    if distances:
        distances.sort()

        def pct(p):
            return distances[min(len(distances) - 1,
                                 int(len(distances) * p / 100))]

        print(f"    n        : {len(distances)}")
        print(f"    min      : {distances[0]:.2f}")
        print(f"    p25      : {pct(25):.2f}")
        print(f"    median   : {pct(50):.2f}")
        print(f"    p75      : {pct(75):.2f}")
        print(f"    p95      : {pct(95):.2f}")
        print(f"    max      : {distances[-1]:.2f}")
        print()
        print("    share at or inside each tolerance:")
        for tolerance in DIAGNOSTIC_TOLERANCES:
            inside = sum(1 for d in distances if d <= tolerance)

            print(f"      <= {tolerance:.2f} ATR : {inside:>5} of "
                  f"{len(distances)}  ({100.0 * inside / len(distances):>5.1f}%)")

    # ---- per tolerance ---------------------------------------
    print()
    print("=" * 78)
    print("  WHAT EACH TOLERANCE WOULD ADMIT")
    print("=" * 78)
    print("  HYPOTHETICAL. Every other gate still applies.")

    results = {}

    for tolerance in DIAGNOSTIC_TOLERANCES:
        admitted, refused = per_tolerance(eligible, tolerance)

        scored = [
            r for r in (
                score_candidate(item, base, index_by_time)
                for item in admitted
            ) if r is not None
        ]

        s = summarise(scored)

        results[tolerance] = {
            "admitted": len(admitted),
            "refused": len(refused),
            "stats": s,
        }

        label = (
            "PRODUCTION" if tolerance == config.ENTRY_LOCATION_ATR
            else ("gate off" if tolerance == 0.0 else "diagnostic")
        )

        if s:
            print()
            print(f"  tolerance {tolerance:.2f} ATR  [{label}]")
            print(f"    admitted (hypothetical) : {len(admitted)}")
            print(f"    refused by location     : {len(refused)}")
            print(f"    expectancy              : {s['expectancy_r']:+.3f} R")
            print(f"    win rate                : {s['win_rate']:.1f}%")
            print(f"    avg MFE / MAE           : "
                  f"{s['avg_mfe']:+.3f} / {s['avg_mae']:+.3f} R")
            print(f"    hit target / stop       : "
                  f"{s['target']} / {s['stop']}  "
                  f"(unresolved {s['open']})")
        else:
            print()
            print(f"  tolerance {tolerance:.2f} ATR  [{label}]")
            print(f"    admitted (hypothetical) : {len(admitted)}")
            print(f"    refused by location     : {len(refused)}")
            print(f"    NO CANDIDATES - nothing to score")

    # ---- rejection reasons -----------------------------------
    print()
    print("=" * 78)
    print("  WHY CANDIDATES WERE REFUSED AT 0.15 ATR")
    print("=" * 78)

    _, refused_015 = per_tolerance(eligible, 0.15)

    counts = {}

    for item in refused_015:
        reason = (item["location"].get("reason") or "?")[:70]

        counts[reason] = counts.get(reason, 0) + 1

    for reason, count in sorted(counts.items(), key=lambda kv: -kv[1])[:8]:
        print(f"  {count:>5}  {reason}")

    # ---- level density ---------------------------------------
    print()
    print("=" * 78)
    print("  ARE THE LEVELS TOO DENSE?")
    print("=" * 78)

    brackets = []

    for item in eligible:
        levels = item["analysis"].get("key_levels") or {}

        support = (levels.get("support") or {}).get("price")
        resistance = (levels.get("resistance") or {}).get("price")

        atr = item["atr"]

        if support and resistance and support < resistance and atr:
            brackets.append((resistance - support) / atr)

    if brackets:
        brackets.sort()

        print()
        print("  Support-to-resistance width, in ATR, on eligible setups:")
        print(f"    n      : {len(brackets)}")
        print(f"    min    : {brackets[0]:.2f} ATR")
        print(f"    median : {brackets[len(brackets) // 2]:.2f} ATR")
        print(f"    p95    : {brackets[int(len(brackets) * 0.95)]:.2f} ATR")
        print(f"    max    : {brackets[-1]:.2f} ATR")
        print()
        print("  A bracket NARROWER than 2x the tolerance means there is no")
        print("  price in the middle that is further than the tolerance")
        print("  from BOTH edges - so the gate can never pass.")
    else:
        print()
        print("  Could not measure a bracket.")

    # ---- save ------------------------------------------------
    out = ROOT / "reports" / "entry_location_study.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({
        "generated": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "canonical": CANONICAL,
        "production_tolerance": config.ENTRY_LOCATION_ATR,
        "bars": len(base),
        "span": [iso(base[0]["time"]), iso(base[-1]["time"])],
        "validation_quality": report.get("quality"),
        "eligible_excluding_location": len(eligible),
        "production_would_trade": production_taken,
        "distance_atr": {
            "n": len(distances),
            "median": (distances[len(distances) // 2]
                       if distances else None),
            "p95": (distances[int(len(distances) * 0.95)]
                    if distances else None),
        },
        "tolerances": {
            str(k): v for k, v in results.items()
        },
        "bracket_atr": {
            "n": len(brackets),
            "median": (brackets[len(brackets) // 2]
                       if brackets else None),
        },
    }, indent=2), encoding="utf-8")

    print()
    print(f"  written: {out}")
    print()
    print("  No setting was changed. No order was placed.")
    print("=" * 78)


if __name__ == "__main__":
    main()