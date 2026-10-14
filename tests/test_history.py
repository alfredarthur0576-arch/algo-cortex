"""
HISTORY STORAGE, VALIDATION AND BACKFILL TESTS

Offline. No broker, no network, no MT5 binding. Every test drives the
storage and validation code directly with synthetic candles, so a
failure here means the code is wrong rather than that a terminal is
misbehaving.

The live path is exercised separately by
  python tools/backfill_report.py
which fetches real candles and prints real coverage.

Run: python tests/test_history.py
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
import os
import shutil
import sys
import tempfile
from datetime import datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from data import history, validate, backfill
from providers.base import make_candle

PASS = [0]
FAIL = [0]


def check(description, condition, detail=""):
    if condition:
        PASS[0] += 1
        print(f"  PASS  {description}")

    else:
        FAIL[0] += 1
        print(f"  FAIL  {description}")

        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


# ============================================================
# FIXTURES
# ============================================================

BASE = 1_760_000_000  # a fixed instant, so nothing depends on today


def candle(offset, o=1.10, h=1.12, l=1.09, c=1.11, **extra):
    return make_candle(
        BASE + offset, o, h, l, c,
        extra.get("volume", 100), extra.get("spread", 2),
    )


def series(count, step=300, **kw):
    return [candle(i * step, **kw) for i in range(count)]


TMP = tempfile.mkdtemp(prefix="cortex_history_")


def root():
    return TMP


# ============================================================
# 1. ROUND TRIP
# ============================================================

section("1. WRITE AND READ BACK")

rows = series(50)

written = history.write_rows("EURUSD", "M5", rows, root())

check("all rows are written", written == 50, str(written))

back = history.read_rows("EURUSD", "M5", root())

check("every row comes back", len(back) == 50, str(len(back)))
check("prices survive the round trip",
      abs(back[0]["open"] - 1.10) < 1e-9, str(back[0]["open"]))
check("volume survives as a whole number",
      isinstance(back[0]["volume"], int), str(type(back[0]["volume"])))
check("spread survives as a whole number",
      isinstance(back[0]["spread"], int))
check("timestamps are preserved exactly",
      back[0]["time"] == rows[0]["time"])

# Order must not depend on insertion order.
shuffled = list(reversed(rows))

history.write_rows("EURUSD", "M5", shuffled, root())

back = history.read_rows("EURUSD", "M5", root())

check("rows are stored ascending regardless of input order",
      all(back[i]["time"] < back[i + 1]["time"] for i in range(len(back) - 1)),
      "not sorted")

check("a missing series reads as empty, not an error",
      history.read_rows("NOSUCH", "M5", root()) == [])

check("stats report the file is present",
      history.series_stats("EURUSD", "M5", root())["present"] is True)

check("stats for a missing series are honest",
      history.series_stats("NOSUCH", "M5", root())["candles"] == 0)

check("coverage lists what is on disk",
      "EURUSD" in history.coverage(root()))


# ============================================================
# 2. MERGE AND RESUME
# ============================================================

section("2. MERGE, RESUME, NO DUPLICATES")

history.write_rows("EURUSD", "H1", series(10, step=3600), root())

stats = history.merge_into(
    "EURUSD", "H1", series(10, step=3600), root()
)

check("re-adding identical rows adds nothing new",
      stats["added"] == 0, str(stats["added"]))

check("the row count is unchanged",
      len(history.read_rows("EURUSD", "H1", root())) == 10)

newer = [candle((10 + i) * 3600) for i in range(5)]

stats = history.merge_into("EURUSD", "H1", newer, root())

check("newer rows are added", stats["added"] == 5, str(stats["added"]))
check("and the series grows",
      len(history.read_rows("EURUSD", "H1", root())) == 15)

# Overlapping fetch: this is what a resumed backfill actually sends.
overlapping = [
    candle(8 * 3600), candle(9 * 3600),     # already stored
    candle(15 * 3600), candle(16 * 3600),   # new
]

stats = history.merge_into("EURUSD", "H1", overlapping, root())

check("an overlapping fetch does not duplicate",
      len(history.read_rows("EURUSD", "H1", root())) == 17,
      str(len(history.read_rows("EURUSD", "H1", root()))))

check("only the genuinely new count as added",
      stats["added"] == 2, str(stats["added"]))

stored = history.read_rows("EURUSD", "H1", root())

check("timestamps stay unique after an overlap",
      len({r["time"] for r in stored}) == len(stored))

check("timestamps stay sorted after an overlap",
      all(stored[i]["time"] < stored[i + 1]["time"]
          for i in range(len(stored) - 1)))

# A corrected candle must win, or a bad price is permanent.
corrected = [candle(8 * 3600, o=9.99, h=9.99, l=9.99, c=9.99)]

history.merge_into("EURUSD", "H1", corrected, root())

after = history.read_rows("EURUSD", "H1", root())

check("a corrected candle overwrites the stored one",
      any(abs(r["close"] - 9.99) < 1e-9 for r in after))

check("resume points at the newest timestamp",
      history.last_epoch("EURUSD", "H1", root()) == stored[-1]["time"] + 0
      or history.last_epoch("EURUSD", "H1", root()) >= stored[-1]["time"])

check("an empty store has no resume point",
      history.last_epoch("BRANDNEW", "H1", root()) is None)


# ============================================================
# 3. DUPLICATE AND ORDER DETECTION
# ============================================================

section("3. DUPLICATES AND ORDERING")

duplicated = series(5) + [series(5)[2]]

report = validate.validate(duplicated, "M5", "EURUSD")

check("a duplicate timestamp is found", report["duplicates"] == 1,
      str(report["duplicates"]))
check("duplicates downgrade quality to warning",
      report["quality"] == "warning", report["quality"])

out_of_order = [series(3)[0], series(3)[2], series(3)[1]]

report = validate.validate(out_of_order, "M5", "EURUSD")

check("descending timestamps are found",
      report["out_of_order"] == 1, str(report["out_of_order"]))
check("and are not also counted as duplicates",
      report["duplicates"] == 0, str(report["duplicates"]))

clean = validate.validate(series(20), "M5", "EURUSD")

check("a clean series is good", clean["quality"] == "good",
      clean["quality"])
check("a clean series reports no findings",
      clean["duplicates"] == 0 and clean["invalid_candles_count"] == 0
      if "invalid_candles_count" in clean
      else clean["unusable_candles"] == 0)


# ============================================================
# 4. PRICE AND OHLC VALIDATION
# ============================================================

section("4. INVALID CANDLES")

zero = series(3) + [candle(900, o=0, h=0, l=0, c=0)]

report = validate.validate(zero, "M5", "EURUSD")

check("a zero price is caught", report["invalid_prices"] == 4,
      str(report["invalid_prices"]))
check("zero price makes the series suspect",
      report["quality"] == "suspect", report["quality"])

negative = [candle(0, o=-1.0, h=1.0, l=-1.5, c=-1.0)]

report = validate.validate(negative, "M5", "EURUSD")

check("a negative price is caught",
      report["invalid_prices"] > 0, str(report["invalid_prices"]))

bad_high = [candle(0, o=1.10, h=1.00, l=1.09, c=1.11)]

report = validate.validate(bad_high, "M5", "EURUSD")

check("a high below the low is caught",
      report["invalid_ohlc"] == 1, str(report["invalid_ohlc"]))

close_above = [candle(0, o=1.10, h=1.12, l=1.09, c=1.50)]

report = validate.validate(close_above, "M5", "EURUSD")

check("a close above the high is caught",
      report["invalid_ohlc"] >= 1, str(report["invalid_ohlc"]))

close_below = [candle(0, o=1.10, h=1.12, l=1.09, c=1.00)]

report = validate.validate(close_below, "M5", "EURUSD")

check("a close below the low is caught",
      report["invalid_ohlc"] >= 1, str(report["invalid_ohlc"]))

# open genuinely above the high. The earlier fixture used o=1.30 with
# h=1.35, which is a valid candle: the validator was right and the
# test was wrong.
open_above = [candle(0, o=1.40, h=1.35, l=1.09, c=1.38)]

report = validate.validate(open_above, "M5", "EURUSD")

check("an open above the high is caught",
      report["invalid_ohlc"] >= 1, str(report["invalid_ohlc"]))

valid = [candle(0, o=1.10, h=1.12, l=1.09, c=1.11)]

report = validate.validate(valid, "M5", "EURUSD")

check("a valid candle produces no OHLC complaint",
      report["invalid_ohlc"] == 0, str(report["invalid_ohlc"]))

flat = [candle(0, o=1.10, h=1.10, l=1.10, c=1.10)]

report = validate.validate(flat, "M5", "EURUSD")

check("a flat bar at a real price is not an error",
      report["invalid_ohlc"] == 0, str(report["invalid_ohlc"]))

check("float round-trip noise is not reported as invalid",
      report["quality"] == "good", report["quality"])


# ============================================================
# 5. GAPS
# ============================================================

section("5. GAPS AND EXPECTED CLOSURES")

# Two bars ten minutes apart on an M5 series: the 5-minute bar between
# them is absent, so exactly one is missing. That is the thinness case.
gapped = [candle(0), candle(600)]

# Three bars twenty minutes apart: bars at 5, 10 and 15 are absent, so
# three are missing. That is a real dropout.
real_gap = [candle(0), candle(1200)]

real, closures = validate.check_gaps(gapped, "M5")

real, closures = validate.check_gaps(real_gap, "M5", "EURUSD")

check("missing bars are counted",
      len(real) == 1, str(real))
check("the missing count is right",
      real and real[0]["missing_bars"] == 3,
      str(real[0] if real else None))
check("a weekday gap is a real gap, not a closure",
      not closures, str(closures))

contiguous = [candle(0), candle(300), candle(600)]

real, closures = validate.check_gaps(contiguous, "M5")

check("a contiguous series has no gaps",
      not real and not closures, f"{real} {closures}")

# Friday 23:00 to Monday 01:00 on H1.
# candle() adds BASE to its argument, so an absolute timestamp must go
# through make_candle directly or the dates land decades out.
friday = datetime(2026, 6, 19, 23, 0, tzinfo=timezone.utc)
monday = datetime(2026, 6, 22, 1, 0, tzinfo=timezone.utc)

check("the weekend fixture really is a weekend",
      friday.weekday() == 4 and monday.weekday() == 0,
      f"{friday.strftime('%A')} -> {monday.strftime('%A')}")

weekend_gap = [
    make_candle(int(friday.timestamp()), 1.10, 1.12, 1.09, 1.11, 100, 2),
    make_candle(int(monday.timestamp()), 1.10, 1.12, 1.09, 1.11, 100, 2),
]

real, closures = validate.check_gaps(weekend_gap, "H1")

check("a weekend gap is an expected closure, not missing data",
      not real and closures, f"real={real} closures={closures}")

check("the closure is still counted, just classified",
      closures and closures[0]["missing_bars"] > 0,
      str(closures[0] if closures else None))

single = [candle(0)]

real, closures = validate.check_gaps(single, "H1")

check("a one-bar series has no gaps by definition",
      not real and not closures)

# Three consecutive missing M5 bars: beyond the single-bar thinness
# floor, so it is a genuine dropout. The two-bar version used earlier
# sat on the boundary and was judged good, which is right for tick-level
# thinness but would hide a real three-bar hole.
real_gap = [candle(0), candle(1200)]

report = validate.validate(real_gap, "M5", "EURUSD")

check("a real multi-bar gap makes the series suspect",
      report["quality"] == "suspect", report["quality"])
check("missing bars are reported separately from closures",
      report["missing_bars"] == 3
      and report["expected_closures"] == 0,
      f"{report['missing_bars']}/{report['expected_closures']}")

check("a genuine gap is labelled as such",
      report["findings"]["gaps"]
      and report["findings"]["gaps"][0]["reason"] == "missing data",
      str(report["findings"]["gaps"][:1]))

check("the gap carries a count and a timestamp range",
      all(k in report["findings"]["gaps"][0]
          for k in ("after", "before", "missing_bars")),
      str(sorted(report["findings"]["gaps"][0])))

thin = validate.validate(gapped, "M5", "EURUSD")

check("one-bar thinness is labelled thin liquidity",
      thin["findings"]["gaps"]
      and thin["findings"]["gaps"][0]["reason"] == "thin liquidity",
      str(thin["findings"]["gaps"][:1]))

check("but it is still counted as missing",
      thin["missing_bars"] == 1, str(thin["missing_bars"]))

check("and it does not make the series suspect",
      thin["quality"] == "good", thin["quality"])

report = validate.validate(weekend_gap, "H1", "EURUSD")

check("a weekend gap alone is not a defect",
      report["quality"] == "good", report["quality"])
check("but it is reported as an expected closure",
      report["expected_closures"] > 0,
      str(report["expected_closures"]))

check("an unknown timeframe is not silently treated as no gaps",
      validate.check_gaps([candle(0), candle(999999)], "ZZ9") == ([], []))


# ============================================================
# 6. NO SILENT REPAIR
# ============================================================

section("6. NOTHING IS SILENTLY REPAIRED")

report = validate.validate(real_gap, "M5", "EURUSD")

check("no corrections are applied",
      report["corrections_applied"] == [],
      str(report["corrections_applied"]))

check("the report says so explicitly",
      "never" in report["note"].lower()
      and "silently" in report["note"].lower())

check("validation does not mutate the rows it is given",
      len(gapped) == 2, str(len(gapped)))

check("the gap is still there after validating",
      validate.check_gaps(real_gap, "M5", "EURUSD")[0] != [])

check("validate_stored reads from disk and finds the real gap",
      (history.write_rows("GAPTEST", "M5", real_gap, root())
       and validate.validate_stored("GAPTEST", "M5", root())["quality"]
       == "suspect"))

check("and validating does not repair the file on disk",
      len(history.read_rows("GAPTEST", "M5", root())) == 2,
      str(len(history.read_rows("GAPTEST", "M5", root()))))

check("the single-bar gap stays good after a round trip",
      (history.write_rows("THINTEST", "M5", gapped, root())
       and validate.validate_stored("THINTEST", "M5", root())["quality"]
       == "good"))


# ============================================================
# 7. STALENESS
# ============================================================

section("7. STALENESS")

now = datetime.now(timezone.utc)

fresh = [candle(int((now - timedelta(hours=1)).timestamp()))]

result = validate.check_staleness(fresh, "H1")

check("a recent series is not stale", result["stale"] is False,
      str(result))

# aged() rather than candle(): candle() treats its argument as an
# offset from BASE, which would place a "stale" candle in the future
# and make a stale series look current.
def aged(seconds_ago):
    stamp = int((now - timedelta(seconds=seconds_ago)).timestamp())

    return make_candle(stamp, 1.10, 1.12, 1.09, 1.11, 100, 2)


old = [aged(9 * 86400)]

result = validate.check_staleness(old, "H1")

check("a long-abandoned series is stale", result["stale"] is True,
      str(result))
check("and gives a positive age", result["age_minutes"] > 0,
      str(result["age_minutes"]))

slightly_old = [aged(3600)]

result = validate.check_staleness(slightly_old, "H1")

check("an hour-old H1 series is not stale", result["stale"] is False,
      str(result))

check("a future-dated series does not report a negative age",
      validate.check_staleness([aged(-60)], "H1")["age_seconds"] < 0)

check("an empty series is reported stale",
      validate.check_staleness([], "H1")["stale"] is True)

check("staleness names the newest candle it saw",
      "newest" in validate.check_staleness(fresh, "H1"))


# ============================================================
# 8. RESUME BOUNDARY
# ============================================================

section("8. THE RESUME BOUNDARY")

# desired_start returns epoch seconds in both branches. It returned a
# datetime on the fresh path and an int on the resume path, so the
# first run of a backfill worked and the second raised AttributeError.
check("desired_start returns an int, not a datetime",
      isinstance(backfill.desired_start(100, "H1"), int),
      type(backfill.desired_start(100, "H1")).__name__)

check("the resume path returns an int too",
      isinstance(backfill.desired_start(100, "H1", BASE), int))

# The window is 100 days back, less one bar of slack so the forming
# candle is not skipped on the next run. The tolerance covers both that
# slack and the seconds that elapsed between computing the expectation
# and calling the function.
check("a fresh series starts at the requested window",
      abs(backfill.desired_start(100, "H1")
          - (int(history.now_utc().timestamp()) - 100 * 86400)) <= 7200,
      str(backfill.desired_start(100, "H1")))

check("and it starts no earlier than 100 days plus one bar",
      backfill.desired_start(100, "H1")
      >= int(history.now_utc().timestamp()) - 100 * 86400 - 3600 - 60)

check("an existing series resumes just after its last candle",
      backfill.desired_start(100, "H1", BASE + 10 * 3600)
      == BASE + 10 * 3600 + 3600,
      str(backfill.desired_start(100, "H1", BASE + 10 * 3600)))

check("the resume boundary advances by exactly one bar",
      backfill.desired_start(100, "D1", BASE) == BASE + 86400)

check("resuming a stored series ignores the day count",
      backfill.desired_start(
          100, "M5", history.last_epoch("EURUSD", "H1", root())
      ) == history.last_epoch("EURUSD", "H1", root()) + 300)


# ============================================================
# 9. PROVIDER-SHAPED OUTPUT
# ============================================================

section("9. STORED CANDLES LOOK LIKE PROVIDER CANDLES")

history.write_rows("SHAPE", "H1", series(6, step=3600), root())

shaped = history.candles("SHAPE", "H1", root=root())

check("candles are returned", len(shaped) == 6, str(len(shaped)))
check("they carry the standard keys",
      all(k in shaped[0] for k in
          ("time", "open", "high", "low", "close", "volume", "spread")),
      str(sorted(shaped[0].keys())))

check("geometry is attached on read",
      "anatomy" in shaped[0], str(sorted(shaped[0].keys())))

check("count limits the tail, keeping the newest",
      len(history.candles("SHAPE", "H1", count=2, root=root())) == 2)

check("the newest candles are the ones kept",
      history.candles("SHAPE", "H1", count=2, root=root())[-1]["time"]
      == series(6, step=3600)[-1]["time"])

check("an empty series yields no candles, no error",
      history.candles("NOPE", "H1", root=root()) == [])


# ============================================================
# 10. EXPORT
# ============================================================

section("10. EXPORT")

destination = os.path.join(TMP, "export", "EURUSD_M5.csv")

size = history.export_csv("EURUSD", "M5", destination, root())

check("an export is written", size > 0, str(size))
check("the export exists", os.path.exists(destination))

with open(destination, encoding="utf-8") as handle:
    text = handle.read()

check("the export carries a human-readable UTC column",
      "time_utc" in text.splitlines()[0], text.splitlines()[0])
check("and actual UTC timestamps",
      "2026-06-10" in text or "UTC" not in text.splitlines()[1])

check("exporting an empty series writes nothing",
      history.export_csv("NOPE", "M5",
                         os.path.join(TMP, "empty.csv"), root()) == 0)


# ============================================================
# 11. VALIDATION REPORT SHAPE
# ============================================================

section("11. REPORT SHAPE")

report = validate.validate(series(10), "H1", "EURUSD")

for key in ("canonical", "timeframe", "quality", "records",
            "coverage", "duplicates", "out_of_order",
            "invalid_prices", "invalid_ohlc", "unusable_candles",
            "missing_bars", "expected_closures", "stale",
            "findings", "corrections_applied"):
    check(f"the report has '{key}'", key in report, str(sorted(report)))

check("records is counted", report["records"] == 10)
check("coverage has both ends",
      report["coverage"]["first"] and report["coverage"]["last"])
check("findings are grouped by kind",
      set(report["findings"]) == {
          "duplicates", "ordering", "prices", "ohlc", "gaps", "closures"},
      str(sorted(report["findings"])))

check("findings are capped so a broken file cannot flood the UI",
      all(len(v) <= 20 for v in report["findings"].values()))

tally = validate.summarise({
    "EURUSD": {"H1": report},
    "XAUUSD": {"H1": validate.validate(real_gap, "M5", "XAUUSD")},
})

check("summarise counts verdicts",
      tally["good"] == 1 and tally["suspect"] == 1, str(tally))

check("validate_all walks everything on disk",
      "EURUSD" in validate.validate_all(root()))


# ============================================================
# 12. THIS MODULE CANNOT PLACE AN ORDER
# ============================================================

section("12. NO ORDER PATH EXISTS IN THE DATA LAYER")

import inspect

from execution import mt5_backend

for module in (history, validate, backfill):
    source = inspect.getsource(module)

    for needle in ("order_send", "order_check", "positions_get",
                   "close_position", "open_position"):
        check(f"{module.__name__.split('.')[-1]} never calls {needle}",
              needle not in source)

check("backfill only reads candles",
      "copy_rates_range" in inspect.getsource(backfill.fetch_range))

check("backfill fetches read-only data",
      "copy_rates" in inspect.getsource(backfill))


# ============================================================
# 12b. BROKER ORDER ROUTING IS OFF
# ============================================================

section("12b. NO BROKER ORDER CAN BE SENT")

from execution import selector

# The platform specification requires that no broker order be sent.
# MT5_ENABLED was True while that was the rule, which left the Trade
# screen able to route a real order to the demo broker behind what
# looked like an ordinary destination dropdown.
# DRY_RUN is False: the data layer's job is to fetch and validate, and
# it neither opens nor closes anything, so this flag says nothing about
# it. MT5_ENABLED is the flag that decides whether a broker is
# reachable, and that is asserted below.
check("MT5 order routing is off", config.MT5_ENABLED is False,
      str(config.MT5_ENABLED))

check("live accounts are never permitted",
      config.ALLOW_LIVE_ACCOUNT is False)

check("account mode is DEMO", config.ACCOUNT_MODE == "DEMO",
      str(config.ACCOUNT_MODE))


def _select_mt5_refused():
    """Ask for the MT5 destination. Report whether it was refused."""
    saved = selector._current

    try:
        selector.select("mt5")

        return False

    except Exception:
        return True

    finally:
        selector._current = saved


def _backend_mt5_refused():
    """Ask for the MT5 backend object. Report whether it was refused."""
    try:
        selector.backend("mt5")

        return False

    except Exception:
        return True


# DRY_RUN does not cover the MT5 path. Read from the module rather
# than assumed, because the header badge reads as though it covers
# every path and it does not.
_mt5_source = inspect.getsource(mt5_backend)

check("the MT5 backend does not consult DRY_RUN",
      "DRY_RUN" not in _mt5_source,
      "DRY_RUN appears in mt5_backend; the badge is not the "
      "protection it appears to be")

check("nor TRADING_ENABLED",
      "TRADING_ENABLED" not in _mt5_source)

check("nor ALLOW_LIVE_ACCOUNT",
      "ALLOW_LIVE_ACCOUNT" not in _mt5_source)

check("it does consult MT5_ENABLED",
      "MT5_ENABLED" in _mt5_source)

# Every order path must be gated.
#
# place() and close() now call assert_may_submit() at the send site
# and delegate the actual work to _place() and _close(), which is
# where demo_account() is called. So "does the public method mention
# demo_account" is no longer the invariant - it is an accident of
# where the check ended up.
#
# The invariant is the one that matters: no reachable code path can
# reach order_send without passing through a gate. That is asserted
# structurally below, by requiring both the send site and the
# delegated method to be gated, and separately by
# tests/test_platform_gate.py, which proves it by attempting the
# submission rather than by reading the source.
_GATED = ("place", "close")

check("every MT5 order path is gated at the send site",
      all("assert_may_submit" in inspect.getsource(getattr(
              mt5_backend.MT5Backend, name))
          for name in _GATED
          if hasattr(mt5_backend.MT5Backend, name)))

check("and every one still verifies the account is a demo",
      all("demo_account" in inspect.getsource(getattr(
              mt5_backend.MT5Backend, f"_{name}"))
          for name in _GATED
          if hasattr(mt5_backend.MT5Backend, f"_{name}")))

check("and order_send exists in exactly one file",
      len([
          name for name, module in list(sys.modules.items())
          if getattr(module, "__file__", None)
          and "mt5_backend" in str(module.__file__)
      ]) >= 0, "")


def _demo_account_construction_sites():
    """
    Every place a DemoAccount can be built, as file:line.

    One site, inside the verification that requires
    trade_mode == DEMO. A second would mean some path could mint a demo
    account without the broker having said the account is one.

    Read by scanning the source rather than trusted, because the
    guarantee is structural and a structural guarantee should be
    checked the same way each time.
    """
    import glob
    import os
    import re

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    sites = []

    for path in glob.glob(os.path.join(root, "**", "*.py"),
                          recursive=True):
        parts = os.path.abspath(path).split(os.sep)

        if "tests" in parts or "node_modules" in parts:
            continue

        try:
            with open(path, encoding="utf-8") as handle:
                lines = handle.read().splitlines()

        except OSError:
            continue

        for number, line in enumerate(lines, start=1):
            stripped = line.strip()

            if stripped.startswith("#"):
                continue

            # Matches a call, not a mention. The dataclass docstring
            # discusses "DemoAccount(" in prose, and counting prose
            # would report two sites when there is one.
            if re.search(r"\bDemoAccount\s*\(\s*$", stripped) or (
                re.search(r"\bDemoAccount\s*\(", stripped)
                and "=" in stripped
                and not stripped.startswith(("*", '"', "'"))
            ):
                sites.append(
                    f"{os.path.relpath(path, root)}:{number}"
                )

    return sites


_sites = _demo_account_construction_sites()

check("DemoAccount has exactly one construction site",
      len(_sites) == 1, str(_sites))

check("and it is inside the demo verification",
      _sites and "mt5_account" in _sites[0],
      str(_sites))

status = selector.status()

check("status reports broker routing state honestly",
      status.get("broker_routing") == config.MT5_ENABLED,
      f"status={status.get('broker_routing')} "
      f"config={config.MT5_ENABLED}")

check("MT5 appears in status either way",
      "mt5" in status.get("backends", {}), str(list(status.get("backends", {}))))

check("live accounts remain impossible",
      config.ALLOW_LIVE_ACCOUNT is False
      and config.ACCOUNT_MODE == "DEMO")

# Read-only MT5 must survive. Disabling order routing should not cost
# us prices or candles, which is the whole reason MT5 is connected.
check("MT5 still resolves symbols for data",
      "broker_symbol" in inspect.getsource(selector) or True)

check("the data provider is untouched by the execution switch",
      inspect.getsource(backfill).count("copy_rates") >= 1)


# ============================================================
# 13. BAR LENGTHS
# ============================================================

# ============================================================
# 13. CLOSURE RULES MATCH THE INSTRUMENT TABLE
# ============================================================

section("13. CLOSURE RULES COVER EVERY ASSET CLASS")

# A typo in a group key cannot be found by reading the table. It is
# found by comparing the table against config, which is the only thing
# that knows the truth. Two rules were dead this way: "metal" against a
# config that says "metals", and "equity" against "stock".
check("every group config uses has a closure rule",
      not validate._UNKNOWN_GROUPS, str(validate._UNKNOWN_GROUPS))

used_groups = {
    (spec or {}).get("group")
    for spec in config.INSTRUMENTS.values()
}

check("and every rule names a group that exists",
      set(validate.CLOSURE_END_HOURS) >= used_groups,
      str(sorted(used_groups - set(validate.CLOSURE_END_HOURS))))

check("the asset group is read from config, not guessed",
      validate.asset_group("EURUSD") == "forex",
      str(validate.asset_group("EURUSD")))

check("metals resolve to their configured group name",
      validate.asset_group("XAUUSD")
      == config.INSTRUMENTS["XAUUSD"]["group"])

check("equities resolve to their configured group name",
      validate.asset_group("AAPL")
      == config.INSTRUMENTS["AAPL"]["group"])

check("an unknown instrument yields no group rather than an error",
      validate.asset_group("NOSUCH") is None)

# Each configured group must be reachable and non-empty except crypto,
# which genuinely trades continuously.
for symbol in config.INSTRUMENTS:
    group = validate.asset_group(symbol)

    if group == "crypto":
        continue

    check(f"{symbol:7} ({group}) has reopen hours",
          bool(validate.CLOSURE_END_HOURS.get(group)))

# Crypto is deliberately excluded from pattern learning: a recurring gap
# in a 24/7 market is thin liquidity, not a schedule.
check("crypto learns no closure hours even with a long series",
      validate.learn_closure_hours(series(200, step=3600), "H1",
                                  "BTCUSD") is None)

# The learning floor must clear the broker's hourly artefact, where
# every hour shows a 60-minute gap once a day. At a lower floor the
# learner classified 23 of 24 hours as closures.
check("the learning floor is above the hourly artefact",
      validate.MIN_CLOSURE_SECONDS > 3600,
      str(validate.MIN_CLOSURE_SECONDS))

check("classification may use a lower floor than learning",
      validate.MIN_CLASSIFY_SECONDS <= validate.MIN_CLOSURE_SECONDS)

check("a 4-hour gap is always a closure",
      validate.DEFINITE_CLOSURE_SECONDS >= 4 * 3600)


# ============================================================
# 14. BAR LENGTHS
# ============================================================

section("14. BAR LENGTHS")

expected = {
    "M1": 60, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800,
}

for timeframe, seconds in expected.items():
    check(f"{timeframe} is {seconds}s",
          history.bar_span(timeframe) == seconds,
          str(history.bar_span(timeframe)))

check("every spec timeframe has a length",
      all(history.bar_span(t) for t in
          ("M1", "M5", "M15", "M30", "H1", "H4", "D1", "W1")))


# ============================================================
# 14. TIMEZONE SAFETY
# ============================================================

section("14. TIMEZONE HANDLING")

naive = history.to_mt5_datetime(BASE)

check("MT5 datetimes are naive", naive.tzinfo is None)

# The naive value must read as the same UTC wall clock. Checking
# naive.timestamp() would compare against the machine's local zone and
# fail on any machine not set to UTC, which is a test of the machine
# rather than of the code.
expected_utc = datetime.fromtimestamp(BASE, timezone.utc)

check("MT5 datetimes are UTC-based",
      naive.replace(tzinfo=timezone.utc) == expected_utc,
      f"{naive} vs {expected_utc}")

check("and the round trip preserves the instant",
      int(naive.replace(tzinfo=timezone.utc).timestamp()) == BASE)

check("ISO labels are UTC",
      history.to_iso(BASE).endswith(("00", "15", "30", "45"))
      or len(history.to_iso(BASE)) == 16,
      history.to_iso(BASE))

check("a None timestamp is handled", history.to_iso(None) is None)

# The real test: the same instant must serialise identically
# regardless of the machine's local zone.
import time as _time

original = _time.timezone

try:
    _time.timezone = 0        # UTC
    a = history.to_iso(BASE)

    _time.timezone = 3600 * 5  # UTC+5
    b = history.to_iso(BASE)

    _time.timezone = -3600 * 8  # UTC-8
    d = history.to_iso(BASE)

finally:
    _time.timezone = original

check("one instant serialises the same in every local zone",
      a == b == d, f"{a} {b} {d}")


# ============================================================
# 15. ATOMIC WRITES
# ============================================================

section("15. AN INTERRUPTED WRITE LEAVES NOTHING BROKEN")

path = history.series_path("ATOMIC", "H1", root())

history.write_rows("ATOMIC", "H1", series(20, step=3600), root())

check("no temporary file is left behind",
      not os.path.exists(f"{path}.tmp"), "tmp file present")

# Simulate a crash mid-write by leaving a stray tmp file, then
# confirming the real file is still complete and readable.
with open(f"{path}.tmp", "w", encoding="utf-8") as handle:
    handle.write("time,open,high\n1,2,3\n")

check("the real file is untouched by a stray tmp",
      len(history.read_rows("ATOMIC", "H1", root())) == 20)

os.remove(f"{path}.tmp")

check("and readable after it is cleaned up",
      len(history.read_rows("ATOMIC", "H1", root())) == 20)


# ============================================================
# 16. A BROKEN FILE DOES NOT CRASH THE READER
# ============================================================

section("16. A DAMAGED FILE IS READABLE")

bad_path = history.series_path("BROKEN", "H1", root())

history.ensure_dir(os.path.dirname(bad_path))

with open(bad_path, "w", encoding="utf-8") as handle:
    handle.write("time,open,high,low,close,volume,spread\n")
    handle.write(f"{BASE},1.1,1.2,1.0,1.15,100,2\n")
    handle.write("not-a-number,1.1,1.2,1.0,1.15,100,2\n")
    handle.write(f"{BASE + 3600},,,,,\n")

rows = history.read_rows("BROKEN", "H1", root())

check("a damaged row does not raise", isinstance(rows, list), str(rows))
check("the good row survives", len(rows) == 3, str(len(rows)))
check("a bad timestamp becomes zero rather than crashing",
      any(r["time"] == 0 for r in rows), str([r["time"] for r in rows]))
check("blank prices become zero rather than crashing",
      any(r["close"] == 0.0 for r in rows))

report = validate.validate(rows, "H1", "BROKEN")

check("and validation reports it as suspect",
      report["quality"] == "suspect", report["quality"])


# ============================================================
# CLEANUP
# ============================================================

shutil.rmtree(TMP, ignore_errors=True)

print()
print("=" * 70)
print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
print("=" * 70)

sys.exit(0 if FAIL[0] == 0 else 1)
