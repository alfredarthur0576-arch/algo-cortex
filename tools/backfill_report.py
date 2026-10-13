"""
Report on what historical data is cached, and how far back the
connected terminal will actually go.

Read-only. Fetches a small probe from each instrument to establish
real coverage, and prints what is on disk beside it.

Two numbers matter here and they are not the same:

  what we asked for   what the terminal offers
  what is on disk      what we asked for

The first is the gap the platform intends to cover. The second is what
exists. Only the third is usable, so it is the one printed in full.

Usage:
    python tools/backfill_report.py
    python tools/backfill_report.py --days 100
    python tools/backfill_report.py --probe
"""

import os
import sys
from datetime import timedelta

sys.path.insert(
    0, os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

import config
from data import backfill, history, validate


LINE = "-" * 74


def probe_coverage(canonical, timeframe, days, chunk_days=30):
    """
    Ask the provider what it has, without writing anything.

    Uses the same fetch path as the backfill so the number reported
    here is the number a backfill would actually achieve.
    """
    start = int(
        (history.now_utc() - timedelta(days=days)).timestamp()
    )
    end = int(history.now_utc().timestamp())

    rows, errors = backfill.fetch_chunked(
        canonical, timeframe, start, end, None, chunk_days
    )

    if not rows:
        return {
            "candles": 0,
            "first": None,
            "last": None,
            "reason": (
                errors[0] if errors
                else "the provider returned nothing for this window"
            ),
        }

    stamps = sorted(r["time"] for r in rows)

    return {
        "candles": len(stamps),
        "first": history.to_iso(stamps[0]),
        "last": history.to_iso(stamps[-1]),
        "span_days": round((stamps[-1] - stamps[0]) / 86400, 1),
    }


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])

    days = 100
    do_probe = "--probe" in argv

    for argument in argv:
        if argument.startswith("--days"):
            try:
                days = int(argument.split("=", 1)[-1])
            except (IndexError, ValueError):
                days = 100

    print("=" * 74)
    print("HISTORICAL DATA REPORT")
    print("=" * 74)
    print(f"  requested window   {days} days")
    print(f"  stored under       {history.ROOT}")
    print()

    # ---- What is on disk ----
    stored = history.coverage()

    print("ON DISK")
    print(LINE)

    if not stored:
        print("  nothing cached yet. Run: python -m data.backfill")

    else:
        total = 0

        for canonical in sorted(stored):
            for timeframe in sorted(stored[canonical]):
                stats = stored[canonical][timeframe]

                total += stats["candles"]

                size_mb = stats["bytes"] / 1_048_576

                print(
                    f"  {canonical:8} {timeframe:4}"
                    f" {stats['candles']:>7} candles"
                    f"  {stats['first']} -> {stats['last']}"
                    f"  {size_mb:>6.2f} MB"
                )

        print(LINE)
        print(f"  {'':8} {'':4} {total:>7} candles total")
        print()

    # ---- What the provider could give ----
    if do_probe:
        print(f"PROVIDER CAPABILITY  (probe, {days}-day window)")
        print(LINE)

        instruments = config.enabled_instruments()
        timeframes = ["M5", "M15", "H4", "D1"]

        for canonical in instruments:
            for timeframe in timeframes:
                result = probe_coverage(canonical, timeframe, days)

                if result["candles"]:
                    print(
                        f"  {canonical:8} {timeframe:4}"
                        f" {result['candles']:>7}"
                        f"  {result['first']} -> {result['last']}"
                        f"  ({result['span_days']}d)"
                    )

                else:
                    print(
                        f"  {canonical:8} {timeframe:4}"
                        f" {'0':>7}  UNAVAILABLE"
                        f"  {result['reason'][:44]}"
                    )

        print()

    # ---- Quality ----
    if stored:
        print("DATA QUALITY")
        print(LINE)

        report = validate.validate_all()

        suspect = []

        for canonical in sorted(report):
            for timeframe in sorted(report[canonical]):
                result = report[canonical][timeframe]

                grade = result["quality"]

                if grade != "good":
                    suspect.append((canonical, timeframe, result))

        if not suspect:
            print("  every stored series passed all checks")

        else:
            for canonical, timeframe, result in suspect[:25]:
                print(
                    f"  {canonical:8} {timeframe:4} {result['quality']:8}"
                    f" dup={result['duplicates']}"
                    f" bad={result['unusable_candles']}"
                    f" missing={result['missing_bars']}"
                    f" (closures {result['expected_closures']})"
                )

        tally = validate.summarise(report)

        print()
        print(f"  {tally}")

    print()
    print("Note: expected weekend closures are counted and classified,")
    print("      never repaired. Nothing here is inferred or filled in.")
    print()

    return 0


if __name__ == "__main__":
    sys.exit(main())