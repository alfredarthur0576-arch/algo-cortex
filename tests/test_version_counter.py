"""
THE VERSION 1 COUNTER must equal the current-version figure.

The dashboard showed "13/50" while the current-version count was 4.
`counted` was `len(sample(closed))`, and `sample()` accepts PRE_EXPLORER
trades as well as current ones - so the headline number included trades
opened by an earlier gate chain. Two different figures under one label,
with the larger one being the one on screen.

The headline is now `current_version_trades()`:
STANDARD + origin=bot + the current version tag. Older-version trades
are reported alongside as a separate count, never deleted.

The test that can fail uses a trade tagged with a version nobody
mentioned. If the counter ever widens again, it starts counting that
one too and this fails.

ISOLATION. config.DATA_DIR and ALGOCORTEX_AUDIT_DIR point at a temp
directory. Touches nothing real.

Run with:  python tests/test_version_counter.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

from paper import metrics
from paper.broker import STRATEGY_VERSION

_tests = []
_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def bot(ticket, profile="STANDARD", version=STRATEGY_VERSION):
    row = {"ticket": ticket, "profile": profile, "origin": "bot"}
    if version:
        row["version"] = version
    return row


# ============================================================
# 1. THE HEADLINE IS THE CURRENT VERSION
# ============================================================

@test
def test_the_headline_excludes_earlier_version_trades():
    closed = [
        bot(1), bot(2), bot(3), bot(4),                       # current
        bot(5, "PRE_EXPLORER", "pre-v1.1-gates"),             # earlier
        bot(6, "PRE_EXPLORER", "pre-v1.1-gates"),             # earlier
    ]
    current = metrics.current_version_trades(closed)
    every = metrics.sample(closed)

    check("headline: current version counts 4", len(current) == 4,
          str(len(current)))
    check("headline: all-versions would count 6", len(every) == 6,
          str(len(every)))
    check("headline: the two DIFFER, which is the whole point",
          len(current) != len(every))
    check("headline: PRE_EXPLORER is NOT in the headline",
          all(metrics.version_of(p) == STRATEGY_VERSION for p in current))


@test
def test_earlier_trades_are_reported_not_deleted():
    closed = [bot(1), bot(5, "PRE_EXPLORER", "pre-v1.1-gates")]
    breakdown = metrics.version_breakdown(closed)

    check("kept: the ledger still has both", len(closed) == 2)
    check("kept: the earlier one is named",
          "pre-v1.1-gates" in breakdown["older"], str(breakdown["older"]))
    check("kept: and counted separately",
          breakdown["older_total"] == 1, str(breakdown["older_total"]))
    check("kept: current is 1",
          breakdown["current"] == 1, str(breakdown["current"]))


@test
def test_a_version_nobody_mentioned_does_not_widen_the_counter():
    """
    The test that can fail.

    An unknown version is not the current version, so it must not be
    counted. If the counter ever falls back to `sample()`, this starts
    counting it and fails.
    """
    weird = "v99-experiment-nobody-declared"
    closed = [bot(1), bot(2, "STANDARD", weird)]
    current = metrics.current_version_trades(closed)

    check("unknown-version: only 1 of 2 is current", len(current) == 1,
          str(len(current)))
    check("unknown-version: and it is the declared one",
          metrics.version_of(current[0]) == STRATEGY_VERSION)
    check("unknown-version: the odd one is reported as earlier",
          metrics.version_breakdown(closed)["older_total"] == 1)


# ============================================================
# 2. THE WALL STILL HOLDS
# ============================================================

@test
def test_explorer_and_manual_still_do_not_count():
    closed = [
        bot(1), bot(2),
        bot(3, "EXPLORER", STRATEGY_VERSION),
        bot(4, "EXPERIMENT", STRATEGY_VERSION),
        {"ticket": 5, "profile": "STANDARD", "origin": "manual",
         "version": STRATEGY_VERSION},
    ]
    check("wall: only 2 of 5 count",
          len(metrics.current_version_trades(closed)) == 2,
          str(len(metrics.current_version_trades(closed))))
    check("wall: and sample() agrees",
          len(metrics.sample(closed)) == 2, str(len(metrics.sample(closed))))
    check("wall: 3 are held out with reasons",
          len(metrics.excluded(closed)) == 3,
          str(len(metrics.excluded(closed))))


@test
def test_untagged_history_is_legacy_and_does_not_count_as_current():
    """
    Untagged trades are LEGACY, so they are reported as earlier-version
    rather than inflating the headline. They were counted before the
    version tag existed; saying so is more honest than calling them
    current.
    """
    closed = [{"ticket": 1}, {"ticket": 2}]
    check("legacy: not counted as current",
          len(metrics.current_version_trades(closed)) == 0,
          str(len(metrics.current_version_trades(closed))))
    check("legacy: reported as legacy-untagged",
          metrics.LEGACY_VERSION in metrics.version_breakdown(
              closed)["older"])


def main():
    print("=" * 74)
    print("VERSION 1 COUNTER - %d tests" % len(_tests))
    print("=" * 74)
    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())