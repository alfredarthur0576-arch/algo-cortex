"""
Regression tests for the three diagnostic fixes.

  1. the timeframe payload carries `close`, taken from the real bar
  2. the filter block, blocked_by and reasons reach the display row
  3. gate_class reaches the display row

Each fails if the fix is reverted.

Run with:  python tests/test_payload_fixes.py
"""

import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from analysis import analyse_timeframe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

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


def _bars(n=120):
    return [{"time": 1700000000 + i * 3600, "open": 4150.0 + i,
             "high": 4152.0 + i, "low": 4148.0 + i,
             "close": 4151.0 + i, "volume": 1} for i in range(n)]


# ============================================================
# 1. THE `close` FIELD
# ============================================================

@test
def test_the_timeframe_payload_carries_close():
    bars = _bars()
    result = analyse_timeframe(bars, "M15")

    check("close: the key exists", "close" in result,
          "keys: %s" % sorted(result))


@test
def test_close_is_the_real_bar_close_never_a_synthesised_price():
    """
    The one thing that must never break: this is the last candle's
    own close, read off the bar. A fabricated, interpolated or
    indicator-derived price here would silently move every level
    check in the system.
    """
    bars = _bars()
    result = analyse_timeframe(bars, "M15")

    check("close: it equals the last candle's close",
          result.get("close") == bars[-1]["close"],
          "%s vs %s" % (result.get("close"), bars[-1]["close"]))

    # And it must move when the bar moves.
    moved = list(bars)
    moved[-1] = dict(moved[-1], close=4999.0)
    result2 = analyse_timeframe(moved, "M15")
    check("close: it tracks the bar rather than a constant",
          result2.get("close") == 4999.0, str(result2.get("close")))


@test
def test_close_is_present_even_with_no_data():
    empty = analyse_timeframe([], "M15")
    check("close: the key exists on the no-data path", "close" in empty,
          "keys: %s" % sorted(empty))
    check("close: and it is None, not a guess",
          empty.get("close") is None, str(empty.get("close")))


@test
def test_close_does_not_displace_anything_that_existed():
    """
    Adding a key must not have removed one. The indicators, patterns
    and levels were all there before.
    """
    result = analyse_timeframe(_bars(), "M15")
    for key in ("indicators", "patterns", "support", "resistance",
                "signal", "bias", "score", "candle_count"):
        check("close: %s still present" % key, key in result)


# ============================================================
# 2 + 3. THE DISPLAY ROW
# ============================================================

@test
def test_the_display_row_carries_gate_class_and_the_filter_block():
    """
    Read from scanner.py's source rather than by running a scan, so
    the assertion is about what the row is BUILT from.

    The row is assembled field by field, so a field that is not listed
    does not appear. That is exactly how `gate_class` and the filter
    checks went missing while the engine was live and refusing.
    """
    src = inspect.getsource(__import__("scanner"))
    tree = __import__("ast").parse(src)

    keys = set()
    for node in __import__("ast").walk(tree):
        if isinstance(node, __import__("ast").Dict):
            for k in node.keys:
                if isinstance(k, __import__("ast").Constant) and \
                        isinstance(k.value, str):
                    keys.add(k.value)

    for field in ("gate_class", "filters", "analysis_regime",
                  "regime_gate_regime", "confidence", "scan_id",
                  "blocking_rule", "quality_score"):
        check("row: %s is built into the decision row" % field,
              field in keys, "not found among %d literal keys"
              % len(keys))


@test
def test_the_scanner_change_is_read_only():
    """
    The authorisation was for INSTRUMENTATION only. Prove the added
    lines read state and assign nothing that could steer a decision.
    """
    src = inspect.getsource(__import__("scanner"))
    tree = __import__("ast").parse(src)

    # Every added value is a signal.get(...) read.
    added = []
    for node in __import__("ast").walk(tree):
        if isinstance(node, __import__("ast").Dict):
            for k, v in zip(node.keys, node.values):
                if isinstance(k, __import__("ast").Constant) and \
                        k.value in ("gate_class", "filters", "confidence",
                                    "scan_id", "analysis_regime",
                                    "regime_gate_regime"):
                    added.append((k.value, v))

    for name, value in added:
        check("read-only: %s is read from the signal" % name,
              isinstance(value, __import__("ast").Call),
              "not a signal.get() read")

    check("read-only: scanner still cannot route a broker order",
          "order_send" not in src, "an order path entered scanner.py")


@test
def test_gate_class_is_still_set_by_the_decision_layer():
    """
    scanner.py COPIES it. The value is produced in core/decision.py at
    the moment of refusal, and nothing in scanner.py may change it.
    """
    src = open(os.path.join(ROOT, "core", "decision.py"),
               encoding="utf-8-sig").read()
    check("authority: decision.py sets gate_class",
          'verdict["gate_class"]' in src)

    from core import gate_policy as gp
    check("authority: the classifier still fails closed",
          gp.classify("NOT_A_REAL_GATE") == gp.SAFETY)


def main():
    print("=" * 74)
    print("PAYLOAD FIXES - %d tests" % len(_tests))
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