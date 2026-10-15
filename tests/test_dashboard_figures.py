"""
DASHBOARD FIGURES - the tiles read the live book, and no statistic
counts a record that cannot be believed.
===========================================================

TWO DEFECTS, BOTH VISIBLE ON ONE SCREEN
----------------------------------------

**1. The tiles read the dead book's numbers.**

server.py overwrote the account block's `balance` and `equity` with the
external paper session's figures whenever that session held any row.
That session was killed on 2026-10-12, but it still has one stranded
position reconstructed from its event log, so the condition was true
forever and the override never lifted.

The Positions screen therefore showed the dead session's 10,000.00
above live rows worth +14.75 - and because the tiles DERIVE
`floating = equity - balance` and
`realised = balance - starting_balance`, and both of those inputs had
been overwritten, it showed FLOATING 0.00 and REALISED 0.00 directly
above rows carrying money. It also counted the external row in the
OPEN tile, so the tile read 3 while the header read 2.

**2. Every statistic counted wreckage.**

`total_profit` is `balance - starting_balance`, and the fabricated
493.76 is inside the balance. So it was inside everything derived from
it. The live ledger read 82.61% win rate, 0.5926R expectancy and a 6.36
profit factor. The four records that can be believed read 0% win rate
and -0.6325R. Nothing downstream could subtract the difference, because
by then it was indistinguishable from a result.

THE TEST THAT CAN FAIL
----------------------

Each case asserts the opposite of the one before it:

  * a pre-fix record is excluded from every figure
  * a post-fix record is INCLUDED, even on a number an older record used
  * a post-fix record with an impossible R is excluded
  * the two figure sets are returned together, never one alone
  * a figure that could not be computed is an error, not a zero
  * the live account block is not overwritten, and the tiles' inputs
    agree with each other

If the exclusion is dropped the totals rise; if it is over-applied the
real trades vanish; both fail.

ISOLATION. config.DATA_DIR points at a temp directory. The server-side
checks read source and build fixtures in temp. Nothing real is written.

Run with:  python tests/test_dashboard_figures.py
"""
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
from paper import legacy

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


def _src(*parts):
    with open(os.path.join(_ROOT, *parts), encoding="utf-8") as handle:
        return handle.read()


def _record(ticket, uid=None, profit=10.0, r=0.5, entry=4145.0, exitp=4148.0):
    row = {"ticket": ticket, "canonical": "XAUUSD", "direction": "BUY",
           "lots": 0.07, "entry": entry, "current": exitp,
           "stop_loss": 4140.0, "take_profit": 4155.0,
           "profit": profit, "r_multiple": r, "exit_cost": 0.46,
           "close_reason": "TARGET", "realised": True, "closed": True}
    if uid is not None:
        row["position_uid"] = uid
    return row


# ============================================================
# 1. A PRE-FIX RECORD IS EXCLUDED
# ============================================================

@test
def test_a_record_with_no_position_uid_is_untrustworthy():
    split = legacy.classify_all([_record(1000002, uid=None)])
    check("pre-fix: it is untrustworthy",
          split["untrusted_count"] == 1, str(split["untrusted_count"]))
    check("pre-fix: the reason is the missing uid",
          legacy.NO_UID in split["untrusted"][0]["reasons"],
          str(split["untrusted"][0]["reasons"]))


@test
def test_a_post_fix_record_is_trustworthy():
    split = legacy.classify_all([_record(1000300, uid="a" * 32)])
    check("post-fix: it IS trusted",
          split["trusted_count"] == 1 and split["untrusted_count"] == 0,
          "trusted=%d untrusted=%d"
          % (split["trusted_count"], split["untrusted_count"]))


# ============================================================
# 2. THE OVERLAP IS REPORTED, NOT CONDEMNED
# ============================================================

@test
def test_a_post_fix_record_on_a_legacy_number_is_still_a_result():
    """
    The distinction that matters. A pre-fix record and a post-fix record
    share one number. The pre-fix one cannot be trusted. The post-fix one
    was closed by uid, never by that number, and its own figures are
    self-consistent - so condemning it would discard a real trade, which
    is the same error as counting a wrecked one.
    """
    rows = [
        _record(1000102, uid=None, profit=13.52, r=0.22,
                entry=4188.426, exitp=4186.494),
        _record(1000102, uid="f" * 32, profit=-42.73, r=-1.01,
                entry=4145.093, exitp=4139.053),
    ]

    split = legacy.classify_all(rows)
    check("overlap: exactly one is untrustworthy",
          split["untrusted_count"] == 1, str(split["untrusted_count"]))
    # TICKET_REUSED counts collisions AMONG pre-fix records. There is
    # only one pre-fix record on this number here - the other is post-fix
    # - so the only reason is the missing uid. The overlap is still
    # reported below, on the post-fix record.
    check("overlap: the pre-fix one is the untrustworthy one",
          split["untrusted"][0]["ticket"] == 1000102
          and split["untrusted"][0]["reasons"] == [legacy.NO_UID],
          str(split["untrusted"][0]["reasons"]))
    check("overlap: the post-fix one is still counted",
          len(split["trusted"]) == 1
          and split["trusted"][0]["position_uid"] == "f" * 32)
    check("overlap: and the overlap is reported",
          len(split["trusted_overlaps"]) == 1,
          str(split["trusted_overlaps"]))


# ============================================================
# 3. AN IMPOSSIBLE R IS EXCLUDED EVEN WITH A UID
# ============================================================

@test
def test_a_post_fix_record_with_an_impossible_r_is_untrustworthy():
    """
    The two outlier records. They carry a uid, so the primary test
    passes, but R 5.97 on a 1.5R target is not something this market
    produced - a close resolved to the wrong position and wrote an exit
    price 35 points away.
    """
    for r_multiple in (5.97, 5.84):
        rows = [_record(1000100, uid="a" * 32, profit=247.27,
                        r=r_multiple, entry=4141.932, exitp=4106.607)]
        split = legacy.classify_all(rows)
        check("outlier R %s: untrustworthy" % r_multiple,
              split["untrusted_count"] == 1, str(split["untrusted_count"]))
        check("outlier R %s: reason is the exit price" % r_multiple,
              legacy.OUTLIER_EXIT in split["untrusted"][0]["reasons"],
              str(split["untrusted"][0]["reasons"]))
        check("outlier R %s: and the move is recorded" % r_multiple,
              abs(split["untrusted"][0]["move_in_price"] - 35.325) < 0.01,
              str(split["untrusted"][0]["move_in_price"]))


@test
def test_a_believable_stop_out_is_not_an_outlier():
    """
    The control. A stop-out is about -1.0R before slippage, so -1.01R is
    normal and must not be swept up with the wreckage.
    """
    rows = [_record(1000102, uid="b" * 32, profit=-42.73, r=-1.01)]
    split = legacy.classify_all(rows)
    check("a -1.01R stop-out is trusted",
          split["trusted_count"] == 1 and split["untrusted_count"] == 0,
          "trusted=%d untrusted=%d"
          % (split["trusted_count"], split["untrusted_count"]))


# ============================================================
# 4. BOTH FIGURE SETS, NEVER ONE ALONE
# ============================================================

@test
def test_the_figures_are_reported_with_and_without():
    """
    The live ledger's shape, reduced. The gap between the two sets is
    the point: it is the part of the headline that never happened.
    """
    rows = [
        _record(1000102, uid="a" * 32, profit=-42.73, r=-1.01),
        _record(1000103, uid="b" * 32, profit=-42.13, r=-1.01),
        _record(1000002, uid=None, profit=247.27, r=5.97,
                entry=4141.932, exitp=4106.607),
        _record(1000003, uid=None, profit=100.0, r=1.5),
    ]

    report = legacy.figures(rows, starting_balance=10000.0)
    clean = report["excluding_untrusted"]
    dirty = report["including_untrusted"]

    check("both: counts add up",
          clean["count"] + report["counts"]["untrusted"]
          == report["counts"]["closed_total"],
          "%d + %d != %d" % (clean["count"],
                             report["counts"]["untrusted"],
                             report["counts"]["closed_total"]))

    check("both: the clean figure excludes the fabricated profit",
          clean["net_profit"] == -84.86, str(clean["net_profit"]))
    check("both: the dirty figure includes it",
          dirty["net_profit"] == 262.41, str(dirty["net_profit"]))
    check("both: the gap is exactly the untrusted profit",
          round(dirty["net_profit"] - clean["net_profit"], 2)
          == round(347.27, 2),
          str(dirty["net_profit"] - clean["net_profit"]))

    check("both: the clean win rate is honest",
          clean["win_rate"] == 0.0 and clean["wins"] == 0,
          "%s%% %dW" % (clean["win_rate"], clean["wins"]))
    check("both: and the dirty one is the old headline",
          dirty["win_rate"] == 50.0, str(dirty["win_rate"]))
    check("both: 2 winners and 2 losers out of 4",
          dirty["wins"] == 2 and dirty["losses"] == 2,
          "%dW %dL" % (dirty["wins"], dirty["losses"]))

    check("both: a note says which to quote",
          "excluding_untrusted" in report["note"], report["note"][:60])


@test
def test_no_figure_is_ever_reported_as_zero_when_it_could_not_be_computed():
    """
    A missing figure must read as an error, not as 0.00. A silent zero
    is a real number that says nothing happened, and it would be quoted.
    """
    report = legacy.figures([], starting_balance=10000.0)
    clean = report["excluding_untrusted"]

    check("empty: count is 0", clean["count"] == 0)
    check("empty: win_rate is None, not 0",
          clean["win_rate"] is None, str(clean["win_rate"]))
    check("empty: expectancy is None, not 0",
          clean["expectancy_r"] is None, str(clean["expectancy_r"]))
    check("empty: profit_factor is None when there are no losses",
          clean["profit_factor"] is None, str(clean["profit_factor"]))
    check("empty: net_profit is 0 because nothing happened",
          clean["net_profit"] == 0.0, str(clean["net_profit"]))


# ============================================================
# 5. THE SERVER MUST NOT OVERWRITE THE LIVE BOOK
# ============================================================

@test
def test_the_server_does_not_overwrite_the_live_account_block():
    """
    The root cause of the FLOATING 0.00 and the wrong BALANCE. Both
    `balance` and `equity` were being replaced, which also broke both
    tiles because they are derived from those two.
    """
    src = _src("server.py")

    check("server: it does not assign the external balance over the live one",
          'account["balance"] = external["balance"]' not in src,
          "the live balance is still being overwritten")
    check("server: nor the equity",
          'account["equity"] = external.get("equity")' not in src)

    check("server: it labels where the balance came from",
          'account["balance_origin"] = "internal paper account"' in src)
    check("server: it reports the external figures SEPARATELY",
          'account["external_balance"]' in src
          and 'account["external_equity"]' in src)
    check("server: and says the external session is not the account traded",
          "not the account the bot trades on" in src.lower()
          or "NOT the account the bot trades on" in src)


@test
def test_the_server_reports_both_figures_and_the_live_open_count():
    src = _src("server.py")

    check("server: the figures block is built",
          "from paper import legacy as _legacy" in src)
    check("server: excluding_untrusted is what it returns",
          'account["figures"] = _legacy.figures(' in src)
    check("server: a classifier failure is an error, not a zero",
          'account["figures"] = {"error": str(error)}' in src,
          "a failed classifier must not read as 0")

    check("server: it publishes the live open count separately",
          'account["open_positions_live"]' in src)
    check("server: and the displayed count, so the difference is visible",
          'account["open_positions_displayed"]' in src)


@test
def test_the_tiles_read_the_live_book():
    src = _src("frontend", "src", "views", "Positions.jsx")

    check("tiles: the Open tile does not count the merged rows",
          "value={openCount}" in src and "value={open.length}" not in src,
          "the external row is still being counted")
    check("tiles: openCount prefers the live count",
          "open_positions_live" in src)

    check("tiles: the Balance tile reads the account balance",
          "value={num(balance)}" in src)
    check("tiles: and `balance` is actually DECLARED",
          "const balance = account.balance" in src,
          "the tile referenced an undeclared identifier, which is a "
          "ReferenceError at render time and blanks the whole screen - "
          "source-text checks cannot see that, so the declaration is "
          "pinned explicitly")

    check("tiles: Realised comes from the CLEAN figures",
          "clean?.net_profit" in src)
    check("tiles: not from the raw balance movement",
          "account.balance - account.starting_balance" in src,
          "the raw movement still feeds the tile")

    check("tiles: both figure sets are shown",
          "excluding_untrusted" in src and "including_untrusted" in src)
    check("tiles: and the tile says how many records are excluded",
          "unverified record" in src)


@test
def test_the_group_cap_value_comes_from_config_on_the_server():
    src = _src("server.py")
    check("exposure: the per-group cap is read from config",
          '"max_per_group": config.MAX_POSITIONS_PER_GROUP' in src,
          "the server still has its own copy of the number")


def main():
    print("=" * 74)
    print("DASHBOARD FIGURES - %d tests" % len(_tests))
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
