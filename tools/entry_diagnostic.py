"""
ENTRY DIAGNOSTIC - why is MFE only +0.40R?
=========================================

The exit study measured average MFE of +0.40R against MAE of -0.73R.
That is a bad asymmetry and it is a question about the ENTRY, not
about the exit, because no exit rule can rescue a position that never
runs.

This walks real gold history through the PRODUCTION signal path
(paper.parity), records every trade that would have been taken, and
breaks the outcome down by:

    direction      BUY vs SELL
    timeframe      the timeframe that carried the signal
    regime         trending vs ranging
    session        Asia / London / New York
    score band     does a higher score buy a better trade?
    entry filter   which gate let it through

IMPORTANT, and the reason this is a diagnostic and not a search:

    Every cut below is REPORTED, not used to pick anything. A slice
    with 3 trades that looks profitable is noise, and the script says
    so on every row by printing the sample size next to the number.
    Nothing here selects a strategy, and a slice that looks good is
    exactly what you would expect to find by accident when you slice
    a small sample eight different ways.

    The one thing this CAN establish is whether anything is
    associated with a better outcome at a sample size worth reading.

    python tools/entry_diagnostic.py
"""

import datetime
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(ROOT))

import config

import paper.parity as parity
from providers import resolver


# ============================================================
# DATA
# ============================================================

def load(canonical, count=1500):
    """Every timeframe the production scan uses, aligned by time."""
    series = {}

    for timeframe in config.SCAN_TIMEFRAMES:
        rows = resolver.candles(canonical, timeframe, count=count)

        if rows:
            series[timeframe] = rows

    return series


# ============================================================
# THE WALK
# ============================================================

def session_of(stamp):
    """UTC hour bucket. Gold's own session, not a generic one."""
    hour = datetime.datetime.fromtimestamp(
        stamp, datetime.timezone.utc).hour

    if 7 <= hour < 12:
        return "asia_london"

    if 12 <= hour < 16:
        return "london_ny"

    if 16 <= hour < 21:
        return "new_york"

    return "off_hours"


def score_band(score):
    if score < 25:
        return "00-25"

    if score < 40:
        return "25-40"

    if score < 55:
        return "40-55"

    if score < 70:
        return "55-70"

    return "70+"


def walk(series, canonical, setup_tf=None):
    """
    Step the base timeframe bar by bar, taking whatever production
    would have taken at that moment.
    """
    if setup_tf is None:
        setup_tf = config.TF_ROLES.get("setup", "M15")

    base = series.get(setup_tf) or []

    if not base:
        return []

    bars = []

    for bar in base:
        if bar["time"] < BASE_WARMUP_TIME(series, setup_tf):
            continue

        bars.append(bar)

    records = []

    for bar in bars:
        # The price the decision would have used: this bar's close.
        quote = {
            "mid": bar["close"],
            "bid": bar["close"] - (bar.get("spread") or 40) * 0.001 / 2,
            "ask": bar["close"] + (bar.get("spread") or 40) * 0.001 / 2,
            "spread_points": bar.get("spread"),
            "spread_trustworthy": True,
            "spread_fault": None,
            "point": 0.001,
            "digits": 3,
        }

        analysis = parity.build_analysis(
            series, bar["time"], canonical, quote=quote
        )

        # The bias is NOT forced here. This is a diagnostic of the
        # real signal path, and forcing a direction to get past the
        # gates would measure a market nobody trades. Where the
        # entry_location gate refuses is itself a finding.
        verdict = parity.decide(
            analysis, canonical, score_threshold=0, quote=quote,
            # The decision is ABOUT this bar, not about today.
            when=datetime.datetime.fromtimestamp(
                bar["time"], datetime.timezone.utc),
        )

        records.append({
            "time": bar["time"],
            "decision": verdict["decision"],
            "direction": verdict["direction"],
            "score": verdict["score"],
            "bias": verdict["bias"],
            "agreement": verdict["agreement"],
            "regime": verdict["regime"],
            "reasons": verdict["reasons"],
            "entry": verdict["entry"],
            "stop": verdict["stop_loss"],
            "take": verdict["take_profit"],
            "lots": verdict["lots"],
            "atr": verdict["atr"],
            "filters": (verdict.get("filters") or {}).get("pass"),
            "entry_location_ok": (
                verdict.get("entry_location") or {}).get("ok"),
            "session": session_of(bar["time"]),
        })

    return records


def BASE_WARMUP_TIME(series, setup_tf):
    """The first bar with enough history on every timeframe."""
    need = config.MIN_CANDLES_FOR_INDICATORS

    latest = 0

    for timeframe, rows in series.items():
        if len(rows) >= need:
            latest = max(latest, rows[need - 1]["time"])

    return latest


# ============================================================
# OUTCOMES
# ============================================================

def outcomes(records, series, canonical, lookforward=40):
    """
    Walk each accepted entry forward to see what it would have done.

    Stops at whichever comes first: the stop, the target, or
    lookforward bars later. MFE and MAE are measured against the stop
    distance, so they are comparable across trades of different size.
    """
    spec = config.INSTRUMENTS.get(canonical) or {}
    pip = float(spec.get("pip") or 0.0001)
    spread = float(spec.get("spread_pips") or 0.5)
    half = spread * pip / 2.0

    setup_tf = config.TF_ROLES.get("setup", "M15")
    base = series.get(setup_tf) or []

    index_by_time = {b["time"]: i for i, b in enumerate(base)}

    rows = []

    for record in records:
        if record["decision"] != "SIGNAL" or not record["entry"]:
            continue

        i = index_by_time.get(record["time"])

        if i is None:
            continue

        risk = abs(record["entry"] - record["stop"])

        if risk <= 0:
            continue

        long_t = record["direction"] == "BUY"

        mfe = 0.0
        mae = 0.0
        result = None
        exit_price = None

        for forward in base[i + 1:i + 1 + lookforward]:
            hi, lo = forward["high"], forward["low"]

            if long_t:
                up = (hi - record["entry"]) / risk
                down = (lo - record["entry"]) / risk
            else:
                up = (record["entry"] - lo) / risk
                down = (record["entry"] - hi) / risk

            mfe = max(mfe, up)
            mae = min(mae, down)

            hit_stop = (lo <= record["stop"]) if long_t else (
                hi >= record["stop"])

            hit_target = (hi >= record["take"]) if long_t else (
                lo <= record["take"])

            if hit_stop:
                result = "STOP"
                exit_price = record["stop"]

                break

            if hit_target:
                result = "TARGET"
                exit_price = record["take"]

                break

        if result is None:
            result = "OPEN"
            exit_price = base[min(i + lookforward, len(base) - 1)]["close"]

        r = 0.0

        if exit_price is not None:
            move = (
                (exit_price - record["entry"]) if long_t
                else (record["entry"] - exit_price)
            )

            # Pay the exit side of the spread.
            move -= half * 2

            r = move / risk

        rows.append({
            **record,
            "mfe": round(mfe, 3),
            "mae": round(mae, 3),
            "r": round(r, 3),
            "result": result,
            "score_band": score_band(record["score"]),
            "horizon_bars": min(lookforward, len(base) - i - 1),
        })

    return rows


# ============================================================
# REPORTING
# ============================================================

def bucket(rows, key):
    groups = {}

    for row in rows:
        groups.setdefault(row.get(key), []).append(row)

    return groups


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
        "hit_target": sum(1 for r in rows if r["result"] == "TARGET"),
        "hit_stop": sum(1 for r in rows if r["result"] == "STOP"),
        "unresolved": sum(1 for r in rows if r["result"] == "OPEN"),
    }


def report(rows, title, key, minimum=8):
    print()
    print(f"  {title}")
    print(f"  {'value':<18} {'n':>4} {'expR':>8} {'win%':>7} "
          f"{'MFE':>7} {'MAE':>7} {'TGT':>5} {'STOP':>5}")

    for value, group in sorted(bucket(rows, key).items(),
                               key=lambda kv: str(kv[0])):
        s = summarise(group)

        if s is None:
            continue

        flag = ""

        if s["n"] < minimum:
            flag = "  <- too few to read"

        print(f"  {str(value):<18} {s['n']:>4} "
              f"{s['expectancy_r']:>+8.3f} {s['win_rate']:>7.1f} "
              f"{s['avg_mfe']:>+7.3f} {s['avg_mae']:>+7.3f} "
              f"{s['hit_target']:>5} {s['hit_stop']:>5}{flag}")


def main():
    canonical = "XAUUSD"

    print()
    print("=" * 78)
    print("  ENTRY DIAGNOSTIC - XAUUSD, production signal path")
    print("=" * 78)

    series = load(canonical)

    if not series:
        print("  No history available.")
        return 1

    print()
    print("  DATA")
    for timeframe, rows in sorted(series.items()):
        print(f"    {timeframe:<5} {len(rows):>5} bars  "
              f"{datetime.datetime.fromtimestamp(rows[0]['time'], datetime.timezone.utc):%Y-%m-%d}"
              f" -> {datetime.datetime.fromtimestamp(rows[-1]['time'], datetime.timezone.utc):%Y-%m-%d}")

    setup_tf = config.TF_ROLES.get("setup", "M15")

    base = series[setup_tf]

    print()
    print("  WALKING the production path bar by bar "
          f"(threshold forced to 0 so every gate is visible)...")

    records = walk(series, canonical)

    if not records:
        print("  Nothing to report.")
        return 1

    # ---- the funnel ------------------------------------------
    print()
    print("  FUNNEL")
    total = len(records)

    accepted = sum(1 for r in records if r["decision"] == "SIGNAL")

    print(f"    bars evaluated              : {total}")
    print(f"    passed every gate           : {accepted}")

    counts = {}

    for record in records:
        if record["decision"] == "SIGNAL":
            continue

        reason = (record["reasons"] or ["?"])[0][:46]

        counts[reason] = counts.get(reason, 0) + 1

    print()
    print("    most common first refusal:")
    for reason, count in sorted(counts.items(), key=lambda kv: -kv[1])[:8]:
        print(f"      {count:>5}  {reason}")

    rows = outcomes(records, series, canonical)

    print()
    print(f"  OUTCOMES for the {len(rows)} accepted entries "
          "(40-bar horizon, spread charged)")

    if not rows:
        print("  None produced a measurable outcome.")
        return 1

    overall = summarise(rows)

    print(f"    expectancy : {overall['expectancy_r']:+.3f} R")
    print(f"    win rate   : {overall['win_rate']:.1f}%")
    print(f"    avg MFE    : {overall['avg_mfe']:+.3f} R")
    print(f"    avg MAE    : {overall['avg_mae']:+.3f} R")
    print(f"    hit target : {overall['hit_target']}")
    print(f"    hit stop   : {overall['hit_stop']}")
    print(f"    unresolved : {overall['unresolved']}")

    # ---- the breakdowns --------------------------------------
    print()
    print("=" * 78)
    print("  BREAKDOWNS - reported, not used to select anything")
    print("=" * 78)

    report(rows, "BY DIRECTION", "direction")
    report(rows, "BY SCORE BAND", "score_band")
    report(rows, "BY REGIME", "regime")
    report(rows, "BY SESSION (UTC)", "session")
    report(rows, "BY AGREEMENT", "agreement")
    report(rows, "BY OUTCOME TYPE", "result")

    # ---- MFE / MAE distribution ------------------------------
    print()
    print("=" * 78)
    print("  THE ASYMMETRY - how far trades went in our favour")
    print("=" * 78)

    print()
    print("  MFE distribution - did the trade ever run?")
    print(f"  {'MFE band':<16} {'n':>4} {'share':>8}")

    bands = [
        ("never moved", lambda m: m <= 0.0),
        ("< 0.25R", lambda m: 0.0 < m < 0.25),
        ("0.25-0.5R", lambda m: 0.25 <= m < 0.5),
        ("0.5-1.0R", lambda m: 0.5 <= m < 1.0),
        ("1.0R+", lambda m: m >= 1.0),
    ]

    for label, test in bands:
        count = sum(1 for r in rows if test(r["mfe"]))

        print(f"  {label:<16} {count:>4} "
              f"{100.0 * count / len(rows):>7.1f}%")

    print()
    print("  MAE distribution - how close did it come to the stop?")
    print(f"  {'MAE band':<16} {'n':>4} {'share':>8}")

    mae_bands = [
        (">-0.25R", lambda m: m > -0.25),
        ("-0.25 to -0.5R", lambda m: -0.5 <= m <= -0.25),
        ("-0.5 to -1.0R", lambda m: -1.0 <= m < -0.5),
        ("hit the stop", lambda m: m <= -1.0),
    ]

    for label, test in mae_bands:
        count = sum(1 for r in rows if test(r["mae"]))

        print(f"  {label:<16} {count:>4} "
              f"{100.0 * count / len(rows):>7.1f}%")

    # ---- save -----------------------------------------------
    out = ROOT / "reports" / "entry_diagnostic.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({
        "generated": datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
        "canonical": canonical,
        "bars_evaluated": total,
        "accepted": accepted,
        "outcomes": len(rows),
        "overall": overall,
        "mfe_bands": {
            label: sum(1 for r in rows if test(r["mfe"]))
            for label, test in bands
        },
        "mae_bands": {
            label: sum(1 for r in rows if test(r["mae"]))
            for label, test in mae_bands
        },
        "by_direction": {
            str(k): summarise(v) for k, v in bucket(rows, "direction").items()
        },
        "by_score_band": {
            str(k): summarise(v)
            for k, v in bucket(rows, "score_band").items()
        },
        "by_regime": {
            str(k): summarise(v) for k, v in bucket(rows, "regime").items()
        },
        "by_session": {
            str(k): summarise(v) for k, v in bucket(rows, "session").items()
        },
    }, indent=2), encoding="utf-8")

    print()
    print(f"  written: {out}")
    print()
    print("  Nothing selected. No threshold changed. No exit changed.")
    print("=" * 78)


if __name__ == "__main__":
    main()