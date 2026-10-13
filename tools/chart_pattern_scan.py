"""
Run chart pattern detection against live market data.

Real candles for the instruments that make the formations the reference
deck describes — gold and Bitcoin both trade double bottoms and head
and shoulders constantly, and neither is a pair whose moves a candle
engine can explain.

Reports what was found, what was considered and refused, and why.

Run: python tools/chart_pattern_scan.py [CANONICAL ...]
"""

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from charts import detect, find_pivots
from data import fetcher
from providers import resolver

DEFAULT = ["XAUUSD", "BTCUSD"]


def say(*parts):
    print(*parts, flush=True)


def show(canonical, candles):
    say()
    say("=" * 76)
    say(canonical)
    say("=" * 76)

    pivots = find_pivots(
        candles, prominence_atr=config.PIVOT_PROMINENCE_ATR
    )

    prices = [c["close"] for c in candles]

    say("  candles      %d" % len(candles))
    say("  range        %.4f .. %.4f" % (min(prices), max(prices)))
    say("  ATR          %.5f" % pivots["atr"] if pivots["atr"] else
        "  ATR          none")
    say("  pivots       %d high, %d low" % (
        len(pivots["highs"]), len(pivots["lows"])
    ))

    result = detect(candles)

    if not result["formations"]:
        say()
        say("  NO FORMATION FOUND.")
        say()
        say("  Rejections (what was considered and refused):")

        for reason in result["rejected"][:6]:
            say("    - %s" % reason)

        if not result["rejected"]:
            say("    (none — not enough pivots to build a formation)")

        return

    for formation in result["formations"]:
        quality = formation["quality"]

        say()
        say("  %s   %s" % (
            formation["name"], formation["direction"]
        ))
        say("    quality       %.1f  (%s)" % (
            quality["score"],
            "confirmed" if quality["confirmed"] else "not confirmed",
        ))
        say("    components    %s" % quality["components"])

        if quality["missing"]:
            say("    not measured  %s" % ", ".join(quality["missing"]))

        say("    weakest       %s" % quality["weakest_component"])
        say("    neckline      %.5f" % formation["neckline"])
        say("    extreme       %.5f" % formation["extreme"])
        say("    height        %.5f  (%.2f ATR)" % (
            formation["height"], formation["height_atr"]
        ))
        say("    projected     %.5f" % formation["projected_target"])
        say("    formation     %d bars" % formation["formation_bars"])

        breakout = formation["breakout"]
        say("    breakout      %s" % (
            "CONFIRMED"
            if breakout.get("confirmed") else "not yet"
        ))
        say("                  %s" % breakout.get("note"))

        if formation.get("head"):
            say("    head          %.5f at bar %d" % (
                formation["head"]["price"], formation["head"]["index"]
            ))
            say("    head excess   %.1f%%" % (
                formation["head_excess"] * 100
            ))

        for label in ("peaks", "shoulders"):
            for point in formation.get(label) or []:
                say("    %-13s %.5f at bar %d" % (
                    label[:-1], point["price"], point["index"]
                ))

    if result["rejected"]:
        say()
        say("  Also considered and refused:")
        for reason in result["rejected"][:3]:
            say("    - %s" % reason)


def main():
    targets = sys.argv[1:] or DEFAULT

    say("Resolving providers...")

    try:
        resolver.resolve()
    except Exception as error:
        say("  resolver failed: %s" % error)

    say()
    say("=" * 76)
    say("CHART PATTERN SCAN")
    say("=" * 76)
    say("  timeframes     %s" % ", ".join(config.SCAN_TIMEFRAMES))
    say("  threshold      %.2f ATR prominence" %
        config.PIVOT_PROMINENCE_ATR)
    say("  reject floor   %.0f quality" %
        config.CHART_PATTERN_MIN_QUALITY)
    say("  confirm at     %.0f quality" %
        config.CHART_PATTERN_CONFIRM_QUALITY)
    say()
    say("  Detection only. Nothing here places a trade and the signal")
    say("  threshold is untouched.")

    for canonical in targets:
        try:
            bundle = fetcher.full_instrument(
                canonical, config.SCAN_TIMEFRAMES
            )

        except Exception as error:
            say()
            say("=" * 76)
            say("%s  FETCH FAILED: %s" % (canonical, error))
            say("=" * 76)
            continue

        if bundle.get("error"):
            say()
            say("=" * 76)
            say("%s  ERROR: %s" % (canonical, bundle["error"]))
            say("=" * 76)
            continue

        say()
        say("fetched %s as %s via %s" % (
            canonical,
            bundle.get("broker_symbol"),
            bundle.get("provider_label") or bundle.get("provider"),
        ))

        for timeframe in config.SCAN_TIMEFRAMES:
            candles = (bundle["candles"] or {}).get(timeframe) or []

            if len(candles) < 25:
                continue

            show("%s %s" % (canonical, timeframe), candles)

    return 0


if __name__ == "__main__":
    sys.exit(main())