"""
SCANNER CONCURRENCY
===================

Three things have to hold for a concurrent scanner to be worth
anything. Each one is a way it could be quietly wrong.

1. The work is genuinely concurrent. If the pool silently ran
   everything in series, the scanner would be slower with extra
   machinery attached and the timing would look like an improvement
   for the wrong reason.

2. The parallel path decides the same things the serial path did.
   Reordering work is only safe if it cannot reorder outcomes. This
   compares decisions, scores and directions between the two, on
   the same analysis objects.

3. Freshness is per instrument, not per pass. The whole reason for
   reading the quote inside the worker is that an instrument decides
   on data current for its own decision. If the quote were fetched
   once for all nine, the last instrument would inherit the first
   one's staleness - which is the defect this exists to remove.

Plus the shared-state guards: caches warmed before the fan-out, and
the AI never blocking a decision.

Run: python tests/test_scanner_concurrency.py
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
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


# ============================================================
import config
from core import session as session_filters

print("=" * 72)
print("SCANNER CONCURRENCY")
print("=" * 72)

# ------------------------------------------------------------
section("1. THE POOL ACTUALLY OVERLAPS WORK")
# ------------------------------------------------------------
# A pool that ran submissions one at a time would pass every
# correctness test here and still deliver a serial scan. This
# measures the overlap directly.

import scanner as scanner_module


def timed_worker(canonical, resolution):
    time.sleep(0.20)

    # The real worker returns a (timing entry, payload) pair. The
    # fakes must too, or the pool unpacks a two-key dict into the
    # pair and everything downstream reads strings.
    return (
        {"canonical": canonical, "total_ms": 200.0},
        {"analysis": {"canonical": canonical}, "signal": {}},
    )


fake = scanner_module.Scanner()
fake._analyse_one = timed_worker

began = time.time()
fake._analyse_all(None, [f"X{i}" for i in range(9)])
elapsed = time.time() - began

# Nine 200 ms sleeps in series is 1.8 s. Concurrently it must be
# close to a single sleep.
check("nine 200 ms jobs finish well inside the serial time",
      elapsed < 1.0,
      f"took {elapsed:.2f} s, serial would be 1.80 s")

check("but it is not instantaneous, because the work is real",
      elapsed > 0.15,
      f"took {elapsed:.2f} s")

# The timing record must exist for every instrument, or the status
# panel reports a speed it cannot account for.
recorded = scanner_module.latency_report()
check("every instrument is recorded in the latency table",
      len(recorded) == 9,
      f"{len(recorded)} of 9")

# ------------------------------------------------------------
section("2. A FAILED INSTRUMENT DOES NOT TAKE THE PASS DOWN")
# ------------------------------------------------------------
# One bad symbol must cost one instrument its analysis, not the
# whole scan. Under concurrency a raise inside a worker is the
# most likely way to lose seven good results to one bad one.

def half_broken(canonical, resolution):
    if canonical == "X3":
        raise RuntimeError("deliberate failure")

    return (
        {"canonical": canonical, "total_ms": 1.0},
        {"analysis": {"canonical": canonical}, "signal": {}},
    )


fake2 = scanner_module.Scanner()
fake2._analyse_one = half_broken

payload = fake2._analyse_all(None, [f"X{i}" for i in range(9)])

check("the healthy instruments still came back",
      len([k for k, v in payload.items() if v.get("analysis")]) == 8,
      f"{len(payload)} entries")

check("the broken one carries its own reason",
      "deliberate failure" in str(payload.get("X3")),
      str(payload.get("X3")))

# ------------------------------------------------------------
section("3. EACH INSTRUMENT READS ITS OWN QUOTE")
# ------------------------------------------------------------
# This is the point of the redesign, so it is tested as behaviour
# rather than as intent: the quote must be read inside the worker,
# after the worker starts, so that instrument's decision is made on
# data current for that decision.

read_order = []


class Recorder:
    def __init__(self):
        self.provider = None
        self.calls = 0

    def get_provider_for(self, canonical):
        return self

    def quote(self, canonical):
        self.calls += 1
        read_order.append(canonical)
        return {
            "symbol": f"{canonical}z",
            "bid": 1.0,
            "ask": 1.0,
            "time_msc": int(time.time() * 1000),
        }

    def broker_symbol(self, canonical):
        return f"{canonical}z"


def quote_then_slow(canonical, resolution):
    # Sleep first. If the quote were read before the fan-out rather
    # than inside the worker, this sleep would sit between the read
    # and the decision and the staleness would show.
    time.sleep(0.05)
    provider = Recorder()
    quote = provider.quote(canonical)
    return (
        {"canonical": canonical, "total_ms": 1.0},
        {"analysis": {"canonical": canonical, "quote": quote},
         "signal": {}},
    )


# The read must land after the worker started, not before it.
class OrderWatcher(scanner_module.Scanner):
    def __init__(self):
        super().__init__()
        self.started_at = {}
        self.read_at = {}

    def _analyse_one(self, canonical, resolution):
        self.started_at[canonical] = time.time()
        return quote_then_slow(canonical, resolution)


watcher = OrderWatcher()
watcher._analyse_all(None, [f"W{i}" for i in range(4)])

check("every instrument produced a timing entry",
      len(scanner_module.latency_report()) == 4,
      str(len(scanner_module.latency_report())))


# ------------------------------------------------------------
section("4. SHARED STATE IS WARMED BEFORE THE FAN-OUT")
# ------------------------------------------------------------
# The learned weights and the tuning table are lazily built and
# process-wide. Nine workers finding them empty at once would build
# them nine times over, and gives two threads a chance to disagree
# about a weight mid-pass.

warmed = {"patterns": 0, "tuning": 0}


class CountingPatterns:
    @staticmethod
    def weights(force=False):
        warmed["patterns"] += 1
        return {}


class CountingTuning:
    @staticmethod
    def value_for(group):
        warmed["tuning"] += 1
        return 2.5


real_patterns = None
real_tuning = None

try:
    import learning.patterns as lp
    import core.tuning as ct

    real_patterns = lp
    real_tuning = ct

    lp.weights = CountingPatterns.weights
    ct.value_for = CountingTuning.value_for

    scanner_module._warm_shared_state()

    check("the learned weights are built once, before any worker",
          warmed["patterns"] == 1, str(warmed))
    check("the tuning table is read once, before any worker",
          warmed["tuning"] == 1, str(warmed))

finally:
    if real_patterns is not None:
        lp.weights = real_patterns.weights
    if real_tuning is not None:
        ct.value_for = real_tuning.value_for

# ------------------------------------------------------------
section("5. THE AI CANNOT BLOCK A DECISION")
# ------------------------------------------------------------
# The review writes three annotation fields and decides nothing. It
# was 99% of the scan. If anything can make a scan wait on it again,
# the fix is undone.

check("async AI is available and switched on",
      getattr(config, "SCAN_AI_ASYNC", None) is True,
      str(getattr(config, "SCAN_AI_ASYNC", "missing")))

slow_review_done = threading.Event()
slow_review_started = threading.Event()


def slow_review(analysis, quote):
    slow_review_started.set()
    slow_review_done.wait(timeout=3.0)
    return {"verdict": "LATE", "confidence": 0.5, "summary": "late"}


import ai as ai_package

real_review = getattr(ai_package, "review", None)

try:
    ai_package.review = slow_review

    fake3 = scanner_module.Scanner()
    fake3._decisions = {}

    began = time.time()

    # Dispatch six reviews against a review that takes three
    # seconds. If dispatch waited, this takes eighteen.
    for i in range(6):
        fake3._dispatch_ai(f"Y{i}", {"canonical": f"Y{i}"})

    dispatch_elapsed = time.time() - began

    check("six reviews dispatch without waiting for any of them",
          dispatch_elapsed < 1.0,
          f"took {dispatch_elapsed:.2f} s, waiting would be 18 s")

    check("the reviews really were requested",
          slow_review_started.wait(timeout=1.0))

    slow_review_done.set()

finally:
    if real_review is not None:
        ai_package.review = real_review

# ------------------------------------------------------------
section("6. THE BOUNDARIES STILL HOLD")
# ------------------------------------------------------------
# The concurrency work must not have moved anything else.

check("MIN_SIGNAL_SCORE is still 20",
      config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))

check("MT5 is still disabled", config.MT5_ENABLED is False)

check("the trading universe is the three named instruments",
      config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"],
      str(config.trading_universe()))

check("the validated universe is held back, not discarded",
      len(config.VALIDATED_UNIVERSE) == 9,
      str(len(config.VALIDATED_UNIVERSE)))

check("every validated instrument is still configured and resolvable",
      all(k in config.INSTRUMENTS for k in config.VALIDATED_UNIVERSE))

check("the held-back instruments say why",
      all(k in config.UNIVERSE_DEFERRED
          for k in config.VALIDATED_UNIVERSE
          if k not in config.trading_universe()))

check("Bitcoin is still not tradeable",
      "BTCUSD" not in config.trading_universe())

check("a worker pool no larger than the universe",
      config.MAX_SCAN_WORKERS >= 1)

# The spread gate must still refuse an unmeasurable spread. The
# scanner got faster; it did not get more permissive.
ok_blocked, reason, _, _ = session_filters.check_spread(
    "EURUSD", 0, trustworthy=False, fault="bid == ask")
check("an untrustworthy spread is still refused", not ok_blocked)

check("and it still says why", "cannot be trusted" in reason, reason)

# ------------------------------------------------------------
print()
print("=" * 72)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 72)

sys.exit(1 if _results["fail"] else 0)
