"""
OVERVIEW PERFORMANCE - the headline reads the closed book, not the
polluted outcomes event log.

THE DEFECT
----------
`storage.db.performance()` aggregates the `outcomes` table. That table
holds 159 rows for 48 tickets: ticket 1000002 has 87 rows and 1000003
has 26, with contradictory results for the same entry. The raw net is
-683.04 while the account's 54 closed records net -140.55. The Overview
screen read the raw table, so it showed 159 trades and -683.04.

THE TEST
--------
* headline() over two closed records reports two trades and their net,
  not five outcome rows.
* by_pattern() groups the closed book, not the event log.
* the database view is still available, under an explicit name.
* server.py wires the headline into _overview_payload and /api/performance.

ISOLATION. config.DATA_DIR points at a temp directory and the database
used here is a throwaway file. Nothing real is written.

Run with:  python tests/test_overview_performance.py
"""
import os
import sys
import tempfile
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

from paper import performance
from storage.db import Database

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


def _closed(ticket, profit, patterns, pips):
    return {
        "ticket": ticket,
        "canonical": "XAUUSD",
        "direction": "BUY",
        "lots": 0.07,
        "entry": 4000.0,
        "current": 4000.0 + profit,
        "profit": profit,
        "profit_pips": pips,
        "r_multiple": profit / 50.0,
        "pattern_names": patterns,
        "close_reason": "TARGET",
        "closed_at": 1792968032.0 + ticket,
    }


# ============================================================
# 1. THE HEADLINE IS THE CLOSED BOOK
# ============================================================

@test
def test_headline_counts_the_closed_book_once():
    closed = [
        _closed(1, 10.0, ["A", "B"], 5.0),
        _closed(2, -4.0, ["A", "B"], -2.0),
    ]

    report = performance.headline(closed)

    check("headline: two trades, not five outcome rows",
          report["total_trades"] == 2, str(report["total_trades"]))
    check("headline: net is the sum of the closed book",
          report["net_profit"] == 6.0, str(report["net_profit"]))
    check("headline: one win and one loss",
          report["wins"] == 1 and report["losses"] == 1,
          "%sW/%sL" % (report["wins"], report["losses"]))
    check("headline: total pips is present",
          report["total_pips"] == 3.0, str(report.get("total_pips")))
    check("headline: it names its source",
          "closed book" in report.get("source", ""),
          report.get("source"))


@test
def test_headline_does_not_need_a_database():
    # The signature takes the closed records only. A caller cannot
    # accidentally point it at `outcomes`.
    import inspect

    signature = inspect.signature(performance.headline)

    check("headline: one parameter, the closed records",
          list(signature.parameters) == ["closed"],
          str(list(signature.parameters)))


# ============================================================
# 2. THE PATTERN TABLE IS ALSO THE CLOSED BOOK
# ============================================================

@test
def test_by_pattern_groups_the_closed_book():
    closed = [
        _closed(1, 10.0, ["A", "B"], 5.0),
        _closed(2, -4.0, ["A", "B"], -2.0),
    ]

    rows = performance.by_pattern(closed)

    check("by_pattern: one combination", len(rows) == 1, str(len(rows)))
    check("by_pattern: it counts two trades, not five",
          rows and rows[0]["total"] == 2,
          str(rows[0]["total"]) if rows else "no rows")
    check("by_pattern: net is the closed book",
          rows and rows[0]["net_profit"] == 6.0,
          str(rows[0]["net_profit"]) if rows else "no rows")
    check("by_pattern: one win and one loss",
          rows and rows[0]["wins"] == 1 and rows[0]["losses"] == 1,
          "%sW/%sL" % (rows[0]["wins"], rows[0]["losses"]) if rows else "no rows")


# ============================================================
# 3. THE DATABASE VIEW IS STILL AVAILABLE, UNDER ITS OWN NAME
# ============================================================

@test
def test_the_raw_database_view_is_separate():
    path = Path(tempfile.mkdtemp(prefix="acortex_perf_")) / "test.db"
    db = Database(path=path)

    for index in range(5):
        db.log_outcome({
            "ticket": 1,
            "closed_at": 100.0 + index,
            "canonical": "XAUUSD",
            "direction": "BUY",
            "profit": -0.45,
            "result": "LOSS",
        })

    raw = db.performance()

    check("database: five outcome rows", raw["total_trades"] == 5,
          str(raw["total_trades"]))
    check("headline: still two closed records",
          performance.headline([
              _closed(1, 10.0, ["A"], 5.0),
              _closed(2, -4.0, ["A"], -2.0),
          ])["total_trades"] == 2)


# ============================================================
# 4. SERVER WIRING
# ============================================================

@test
def test_server_uses_the_headline():
    with open(os.path.join(_ROOT, "server.py"), encoding="utf-8") as handle:
        source = handle.read()

    check("server: the Overview calls the headline helper",
          "_headline_performance()" in source)
    check("server: the Overview no longer assigns db.performance()",
          "performance = db.performance()" not in source)
    check("server: /api/performance labels the database view",
          '"database_performance"' in source)
    check("server: /api/performance labels the database pattern view",
          '"database_by_pattern"' in source)
    check("server: by_pattern comes from the closed book",
          '"by_pattern": paper_performance.by_pattern' in source)


# ============================================================
# RUN
# ============================================================

def main():
    print("OVERVIEW PERFORMANCE")
    print("=" * 60)

    for name, fn in _tests:
        print("\n%s" % name)
        try:
            fn()
        except Exception as error:
            _results["fail"] += 1
            print("  FAIL  raised %s: %s" % (type(error).__name__, error))

    print("\n" + "=" * 60)
    print("%d passed, %d failed" % (_results["pass"], _results["fail"]))

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
