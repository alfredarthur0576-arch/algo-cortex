"""
History backfill: fetch candles from a provider and cache them on
disk.

Read-only. This module calls copy_rates_range() and writes CSV. It
has no path to an order function and adding one would be the fastest
way to lose that property.

Usage:

    python -m data.backfill --days 100
    python -m data.backfill --symbols EURUSD,XAUUSD --tf H4,D1
    python -m data.backfill --days 100 --validate

Resumable. A second run asks only for candles newer than what is
already on disk, so an interrupted run costs nothing to repeat.
"""

import argparse
import sys
import time
from datetime import timedelta

import config
from data import history, validate


# ============================================================
# FETCHING
# ============================================================

def fetch_range(canonical, timeframe, start, end, provider=None,
                retries=3):
    """
    Fetch one series for one window, as raw candle dicts.

    Returns (rows, error). An empty list with no error means the
    provider genuinely had nothing for that window, which is different
    from a failure and must not be confused with one.

    `start` and `end` are epoch seconds.
    """
    from providers import resolver

    if provider is None:
        # get_provider_for() picks per-instrument and prefers MT5 when
        # it is connected. A single global provider would silently
        # route gold to a source that has no gold.
        provider = resolver.get_provider_for(canonical)

    if provider is None:
        return [], "No data provider is available."

    tf = provider.translate(timeframe)

    if tf is None:
        return [], f"{timeframe} is not supported by the provider."

    symbol = provider.broker_symbol(canonical)

    if not symbol:
        return (
            [], "SYMBOL NOT AVAILABLE: no broker symbol matches "
                 f"{canonical}."
        )

    binding = getattr(provider, "_binding", None)
    module = binding() if callable(binding) else None

    def _is_forming(row):
        """
        Is this the bar the terminal is still building?

        Decided by clock rather than by position: a bar is forming
        while now falls inside the span it covers. Using "last row"
        alone would drop a real bar whenever the range happened to
        end on a closed one, losing history for no reason.

        Takes the canonical timeframe string. `tf` here is the
        provider's integer constant, and history.bar_span() only
        understands the strings - passing the integer yields a span
        of 0, which made this check silently return False and left
        the bug in place while appearing to work.
        """
        if row is None:
            return False

        span = history.bar_span(timeframe)

        if not span:
            # An unknown span means the bar cannot be judged. Say so
            # rather than quietly storing it as if it were closed.
            print(f"  [backfill] {timeframe}: unknown bar span, "
                  f"keeping last bar unverified")

            return False

        try:
            start = int(row["time"])
        except (KeyError, TypeError, ValueError):
            return False

        return start <= int(time.time()) < start + span

    if module is None:
        # Not an MT5-shaped provider. Fall back to its own interface,
        # which takes a count rather than a window.
        rows = provider.candles(canonical, timeframe, count=5000)

        return (rows or []), None

    module.symbol_select(symbol, True)

    last_error = None

    for attempt in range(retries):
        try:
            rates = module.copy_rates_range(
                symbol, tf,
                history.to_mt5_datetime(start),
                history.to_mt5_datetime(end),
            )

            if rates is None or len(rates) == 0:
                return [], None

            from providers.base import make_candle

            # Drop the bar still in progress.
            #
            # copy_rates_range returns the current bar as its last
            # element, with a high, low and close that are still
            # moving. provider.candles() avoids it by starting at
            # position 1; the range call has no equivalent, so the
            # last row has to be removed here.
            #
            # A stored mid-formation bar is not detectable by
            # inspection: its OHLC is internally consistent exactly
            # like a finished one, so it would sit in the history file
            # looking valid until some later comparison noticed. The
            # bars already stored were written after their own spans
            # elapsed, so nothing in the CSVs is affected - but the
            # code allowed it.
            if _is_forming(rates[-1]):
                rates = rates[:-1]

            return [
                make_candle(
                    row["time"], row["open"], row["high"],
                    row["low"], row["close"],
                    row["tick_volume"], row["spread"],
                )
                for row in rates
            ], None

        except Exception as error:  # noqa: BLE001
            last_error = str(error)

            # Retrying immediately against a busy terminal just
            # repeats the failure. Back off, but only a little: a
            # backfill that takes an hour to notice a dead feed is
            # worse than a slow one.
            time.sleep(0.5 * (attempt + 1))

    return [], last_error


def fetch_chunked(canonical, timeframe, start, end, provider=None,
                  chunk_days=30):
    """
    Fetch a long window as several smaller requests.

    The terminal refuses a very large range outright rather than
    truncating it, returning nothing. Chunking turns a silent total
    failure into a series of requests that succeed, and makes an
    interrupted run resumable at chunk granularity.
    """
    # Epoch seconds in, epoch seconds out. datetimes are constructed
    # only at the provider boundary, where a naive UTC value is
    # required, so there is no timezone to get wrong in here.
    rows = []
    cursor = int(start)
    finish = int(end)
    chunk_seconds = int(chunk_days) * 86400

    errors = []

    while cursor < finish:
        chunk_end = min(cursor + chunk_seconds, finish)

        chunk, error = fetch_range(
            canonical, timeframe, cursor, chunk_end, provider,
        )

        if error:
            errors.append(error)

        rows.extend(chunk or [])

        cursor = chunk_end

    return rows, errors


# ============================================================
# WINDOW
# ============================================================

def desired_start(days, timeframe, existing_last=None):
    """
    The epoch second this fetch should start from.

    When something is already on disk, the interesting boundary is the
    last candle held, not the requested window. That is what makes a
    re-run cheap and lets a series grow past any single request limit.

    Returns an int in both branches. Returning a datetime from one path
    and an int from the other produced a caller-side AttributeError
    that only appeared on the resume path, so the second run of a
    backfill was the thing that broke.
    """
    span = history.bar_span(timeframe) or 60

    if existing_last is not None:
        return int(existing_last) + span

    # One bar of slack: the newest candle in a range fetch is the
    # forming one, and a window that starts after it leaves a
    # one-bar hole on the next run.
    end = int(history.now_utc().timestamp())

    return end - (days * 86400) - span


# ============================================================
# ONE SERIES
# ============================================================

def backfill_series(canonical, timeframe, days=100, provider=None,
                    chunk_days=30, validate_after=True,
                    root=None, start_epoch=None):
    """
    Fetch and store one series. Returns a result dict.

    `status` is one of:

      fetched     new candles were written
      extended    existing history was extended forward
      empty       the provider had no data for this window
      error       the fetch failed
      unchanged   already current, nothing newer available
    """
    existing_last = history.last_epoch(canonical, timeframe, root)

    if start_epoch is not None:
        # Explicit deep pull: fetch the whole window from start_epoch
        # regardless of what is already on disk. merge_into dedupes
        # by timestamp, so overlapping the existing series is safe.
        # desired_start() can only resume FORWARD from the newest
        # stored bar, which made deepening an existing series
        # impossible - this is the path the deep-history pulls use.
        start_epoch = int(start_epoch)
    else:
        start_epoch = desired_start(days, timeframe, existing_last)
    end_epoch = int(history.now_utc().timestamp())

    if existing_last is not None and start_epoch >= end_epoch:
        return {
            "canonical": canonical,
            "timeframe": timeframe,
            "status": "unchanged",
            "added": 0,
            **history.series_stats(canonical, timeframe, root),
        }

    rows, errors = fetch_chunked(
        canonical, timeframe,
        start_epoch, end_epoch,
        provider, chunk_days,
    )

    if errors and not rows:
        return {
            "canonical": canonical,
            "timeframe": timeframe,
            "status": "error",
            "error": errors[0],
            "added": 0,
            **history.series_stats(canonical, timeframe, root),
        }

    if not rows:
        return {
            "canonical": canonical,
            "timeframe": timeframe,
            "status": "empty",
            "added": 0,
            "note": (
                "The provider returned nothing for this window. "
                "Nothing was written and no substitute data was "
                "invented."
            ),
            **history.series_stats(canonical, timeframe, root),
        }

    stats = history.merge_into(
        canonical, timeframe, rows, root
    )

    report = None

    if validate_after:
        report = validate.validate_stored(
            canonical, timeframe, root
        )

        validate.log_findings(report)

    return {
        "canonical": canonical,
        "timeframe": timeframe,
        "status": "fetched" if existing_last is None else "extended",
        "added": stats["added"],
        "requested_from": history.to_iso(start_epoch),
        "requested_to": history.to_iso(end_epoch),
        "fetched_rows": len(rows),
        "errors": errors,
        "quality": report["quality"] if report else None,
        "validation": report,
        **history.series_stats(canonical, timeframe, root),
    }


# ============================================================
# MANY
# ============================================================

def backfill(instruments=None, timeframes=None, days=100,
             provider=None, chunk_days=30, validate_after=True,
             root=None, progress=None, start_epoch=None):
    """
    Backfill a set of instruments across a set of timeframes.

    Never aborts the whole run on one failure. A single missing
    symbol is a result to report, not a reason to abandon fourteen
    instruments' worth of work.
    """
    if instruments is None:
        instruments = config.enabled_instruments()

    if timeframes is None:
        timeframes = list(config.SCAN_TIMEFRAMES)

    results = []

    for canonical in instruments:
        for timeframe in timeframes:
            result = backfill_series(
                canonical, timeframe, days, provider,
                chunk_days, validate_after, root,
                start_epoch=start_epoch,
            )

            results.append(result)

            if progress:
                progress(result)

    return results


def summarise(results):
    """Headline counts for a backfill run."""
    tally = {}

    for result in results:
        status = result.get("status", "unknown")
        tally[status] = tally.get(status, 0) + 1

    candles = sum(r.get("added", 0) for r in results)

    quality = {}

    for result in results:
        grade = result.get("quality")

        if grade:
            quality[grade] = quality.get(grade, 0) + 1

    return {
        "series": len(results),
        "candles_added": candles,
        "by_status": tally,
        "by_quality": quality,
    }


# ============================================================
# CLI
# ============================================================

def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Download historical candles and cache them on disk. "
            "Read-only with respect to the broker."
        )
    )

    parser.add_argument(
        "--days", type=int, default=100,
        help="How far back to fetch (default 100)",
    )
    parser.add_argument(
        "--symbols", default="",
        help="Comma-separated instruments (default: all enabled)",
    )
    parser.add_argument(
        "--tf", default="",
        help="Comma-separated timeframes (default: config scan set)",
    )
    parser.add_argument(
        "--chunk-days", type=int, default=30,
        help="Days per request (default 30)",
    )
    parser.add_argument(
        "--no-validate", action="store_true",
        help="Skip validation after each series",
    )
    parser.add_argument(
        "--quiet", action="store_true",
        help="Only print the summary",
    )
    parser.add_argument(
        "--from-date", default="",
        help="Deep pull from this UTC date (YYYY-MM-DD) instead of "
             "resuming forward from what is on disk",
    )

    args = parser.parse_args(argv)

    instruments = (
        [s.strip() for s in args.symbols.split(",") if s.strip()]
        or None
    )

    timeframes = (
        [t.strip().upper() for t in args.tf.split(",") if t.strip()]
        or None
    )

    print("=" * 70)
    print("HISTORY BACKFILL  (read-only, no orders)")
    print("=" * 70)
    print(f"  days        {args.days}")
    print(f"  instruments {len(instruments or config.enabled_instruments())}")
    print(f"  timeframes  {timeframes or config.SCAN_TIMEFRAMES}")
    print()

    def report(result):
        if args.quiet:
            return

        mark = {
            "fetched": "+", "extended": "~", "unchanged": "=",
            "empty": ".", "error": "!",
        }.get(result.get("status"), "?")

        line = (
            f"  {mark} {result['canonical']:8} {result['timeframe']:4}"
            f" {result.get('added', 0):>7} new"
        )

        if result.get("quality"):
            line += f"  {result['quality']}"

        if result.get("status") == "empty":
            line += "  (no data offered)"

        if result.get("status") == "error":
            line += f"  {result.get('error', '')[:40]}"

        print(line, flush=True)

    started = time.time()

    start_epoch = None

    if args.from_date:
        from datetime import datetime, timezone

        start_epoch = int(datetime.strptime(
            args.from_date, "%Y-%m-%d"
        ).replace(tzinfo=timezone.utc).timestamp())
        print(f"  deep pull from {args.from_date} "
              f"(epoch {start_epoch})")

    results = backfill(
        instruments, timeframes, args.days,
        chunk_days=args.chunk_days,
        validate_after=not args.no_validate,
        progress=report,
        start_epoch=start_epoch,
    )

    summary = summarise(results)

    history.write_coverage()

    print()
    print("-" * 70)
    print(f"  series fetched   {summary['candles_added']:,}")
    print(f"  elapsed          {time.time() - started:.0f}s")
    print(f"  by status        {summary['by_status']}")
    print(f"  data quality     {summary['by_quality']}")
    print(f"  stored under     {history.ROOT}")
    print("-" * 70)

    return 0


if __name__ == "__main__":
    sys.exit(main())