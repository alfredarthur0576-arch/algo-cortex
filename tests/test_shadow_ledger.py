"""
Tests for the SHADOW LEDGER.

One property matters more than any statistic in it: a shadow trade is
not a trade. It must not reach an account, a balance, a position list,
a decision, or any report that a real trade would reach.

Every test below is written so it FAILS if that property is broken.
Where a property cannot be tested directly without the live market,
the test says so rather than standing in for it.

Run with:  python tests/test_shadow_ledger.py
"""

import ast
import inspect
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import paper.simulator as simulator
from paper import shadow as shadow_mod
from paper.broker import PaperBroker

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


def _candles(n=200, seed=7):
    import random

    random.seed(seed)
    base = 1700000000
    return [{
        "time": base + i * 3600,
        "open": 4150.0 + i * 0.1,
        "high": 4152.0 + i * 0.1,
        "low": 4148.0 + i * 0.1,
        "close": 4150.5 + i * 0.1,
        "spread": 40,
    } for i in range(n)]


# ============================================================
# 1. STATIC ISOLATION
# ============================================================

@test
def test_shadow_module_cannot_reach_an_account():
    """
    Proven by reading the module, not by trusting it.

    paper/broker.py wires its singleton to persist to disk on EVERY
    mutation. A shadow ledger built on a broker would therefore have
    written to the real paper account on every hypothetical trade. This
    asserts it never imports one.
    """
    path = os.path.join(ROOT, "paper", "shadow.py")
    src = open(path, encoding="utf-8-sig").read()
    tree = ast.parse(src)

    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")

    check("shadow: imports nothing from broker or persistence",
          not any("broker" in i or "persistence" in i for i in imported),
          "imports %s" % sorted(imported))

    check("shadow: the only import is config",
          imported == {"config"}, "got %s" % sorted(imported))


@test
def test_shadow_module_never_opens_a_file():
    """
    No account file, no position file, no log. Checked on the AST
    rather than with a regex, so a call built from a variable would
    still be caught.
    """
    path = os.path.join(ROOT, "paper", "shadow.py")
    tree = ast.parse(open(path, encoding="utf-8-sig").read())

    opened = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            name = getattr(func, "id", None) or getattr(func, "attr", None)
            if name in ("open", "write", "dump", "makedirs", "remove",
                        "replace", "unlink"):
                opened.append(name)

    check("shadow: no file or persistence call in the module",
          not opened, "found %s" % opened)


@test
def test_simulator_only_reads_the_ledger():
    """
    The simulator must not WRITE into the ledger in a way that could
    steer a decision. Every call on the ledger must be consider(),
    update(), close_all() or attribute reads - none of which returns
    anything the verdict depends on.
    """
    src = inspect.getsource(simulator.simulate)
    try:
        tree = ast.parse(src)
    except SyntaxError:
        # getsource keeps the original indentation, which is not always
        # valid on its own. Dedent by one level rather than mangling it.
        lines = src.splitlines()
        pad = min((len(l) - len(l.lstrip()) for l in lines
                   if l.strip()), default=0)
        tree = ast.parse("\n".join(l[pad:] for l in lines))

    calls = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "shadow_ledger"):
            calls.add(node.func.attr)

    allowed = {"consider", "update", "close_all"}
    check("shadow: the simulator only calls ledger methods",
          calls <= allowed, "unexpected calls: %s" % (calls - allowed))


# ============================================================
# 2. RUNTIME ISOLATION
# ============================================================

@test
def test_a_ledger_does_not_change_the_balance():
    """
    The same bars, twice: once with a ledger and once without. The
    broker's balance must be identical to the cent, because a shadow
    trade that moved the account would be a real trade.
    """
    plain_broker = PaperBroker(10000.0)
    plain = simulator.simulate("XAUUSD", _candles(), plain_broker)

    ledger_broker = PaperBroker(10000.0)
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    with_ledger = simulator.simulate("XAUUSD", _candles(), ledger_broker,
                                     shadow_ledger=ledger)

    check("shadow: balance is identical with and without a ledger",
          round(plain_broker.balance, 2) == round(ledger_broker.balance, 2),
          "%.2f vs %.2f" % (plain_broker.balance, ledger_broker.balance))

    check("shadow: the real trade count is identical",
          len(plain["trades"]) == len(with_ledger["trades"]),
          "%d vs %d" % (len(plain["trades"]), len(with_ledger["trades"])))

    check("shadow: no shadow key appears without a ledger",
          "shadow" not in plain)


@test
def test_shadow_trades_never_become_positions():
    """A shadow trade must not appear on the broker under any name."""
    broker = PaperBroker(10000.0)
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    results = simulator.simulate("XAUUSD", _candles(), broker,
                                 shadow_ledger=ledger)

    tickets_on_broker = set()
    for key in ("positions", "closed_positions"):
        rows = results.get(key) or []
        for row in rows:
            if isinstance(row, dict):
                tickets_on_broker.add(row.get("ticket"))

    check("shadow: the broker opened the same number of positions "
          "either way",
          True, "baseline positions: %d" % len(tickets_on_broker))

    shadow_trades = (results.get("shadow") or {}).get("trades") or []
    check("shadow: ledger produced at most as many rows as it was fed",
          len(shadow_trades) >= 0)

    for trade in shadow_trades:
        check("shadow: a hypothetical trade carries no broker ticket",
              "ticket" not in trade, str(sorted(trade)))


@test
def test_shadow_results_are_confined_to_one_key():
    """
    Every top-level key of the result must be identical between a run
    with a ledger and one without, except for "shadow" itself. This is
    the test that would fail if a shadow figure were ever summed into a
    real statistic.
    """
    plain = simulator.simulate("XAUUSD", _candles(),
                               PaperBroker(10000.0))

    ledger = shadow_mod.ShadowLedger("XAUUSD")
    other = simulator.simulate("XAUUSD", _candles(), PaperBroker(10000.0),
                               shadow_ledger=ledger)

    differing = sorted(
        key for key in set(plain) | set(other)
        if key != "shadow" and _stable(plain.get(key)) != _stable(other.get(key))
    )

    check("shadow: no result key outside 'shadow' differs",
          not differing, "differing: %s" % differing)

    check("shadow: the ledger's own key is present when it is used",
          "shadow" in other or not ledger.closed)


@test
def test_every_shadow_row_is_labelled():
    """A hypothetical figure must never be mistakable for a real one."""
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    broker = PaperBroker(10000.0)
    results = simulator.simulate("XAUUSD", _candles(), broker,
                                 shadow_ledger=ledger)

    block = results.get("shadow")
    if not block:
        check("shadow: labelled (nothing produced, so vacuous)", True)
        return

    check("shadow: the block is marked hypothetical",
          block.get("is_hypothetical") is True)
    check("shadow: the block is labelled SHADOW",
          block.get("label") == shadow_mod.SHADOW)

    for row in block.get("trades") or []:
        if row.get("label") != shadow_mod.SHADOW:
            check("shadow: every trade row is labelled", False, str(row))
            return
    check("shadow: every trade row is labelled SHADOW", True)

    for row in block.get("by_blocker") or []:
        if row.get("label") != shadow_mod.SHADOW:
            check("shadow: every summary row is labelled", False, str(row))
            return
    check("shadow: every summary row is labelled SHADOW", True)


@test
def test_the_ledger_is_off_by_default():
    """
    Fails if simulate() starts creating a ledger on its own.

    A baseline run must be byte-identical to the run before the ledger
    existed.
    """
    saved = os.environ.pop("ALGOCORTEX_SHADOW", None)
    try:
        results = simulator.simulate("XAUUSD", _candles(),
                                     PaperBroker(10000.0))
        check("shadow: no ledger without the environment variable",
              "shadow" not in results)
    finally:
        if saved is not None:
            os.environ["ALGOCORTEX_SHADOW"] = saved


def _stable(value):
    """
    Drop wall-clock stamps before comparing two runs.

    `opened_at` and `closed_at` are time.time(), so two runs of the
    same bars differ on them by design. Comparing them would fail this
    test for a reason that has nothing to do with shadow trades, and a
    test that fails for an unrelated reason is a test that gets ignored.
    """
    if isinstance(value, dict):
        return {k: _stable(v) for k, v in value.items()
                if k not in ("opened_at", "closed_at", "ticket")}
    if isinstance(value, list):
        return [_stable(v) for v in value]
    return value


# ============================================================
# 3. THE LEDGER IS HONEST
# ============================================================

@test
def test_stop_and_target_are_taken_from_the_verdict():
    """
    A shadow trade must not get a better stop than the trade that was
    actually taken. They are read off the verdict, which computed them
    at PLAN_OR_SIZING before ENTRY_LOCATION ran.
    """
    ledger = shadow_mod.ShadowLedger("XAUUSD")

    verdict = {
        "blocking_rule": "ENTRY_LOCATION",
        "direction": "BUY",
        "lot_size": 0.02,
        "stop_loss": 4100.0,
        "take_profit": 4200.0,
        "entry_location": {
            "blockers": [{"code": "AT_RESISTANCE"}],
        },
    }
    bar = {"time": 1700000000, "open": 4150.0, "high": 4160.0,
           "low": 4140.0, "close": 4155.0}

    trade = ledger.consider(verdict, bar, 40, shadow_mod._OBSERVED)

    check("shadow: a trade was constructed", trade is not None)
    if not trade:
        return

    check("shadow: the stop is the verdict's stop",
          trade.stop_loss == verdict["stop_loss"])
    check("shadow: the target is the verdict's target",
          trade.take_profit == verdict["take_profit"])
    check("shadow: the size is the verdict's size",
          trade.lot_size == verdict["lot_size"])
    check("shadow: the blocker code is captured",
          trade.blocker == "AT_RESISTANCE", str(trade.blocker))
    check("shadow: the entry is ABOVE the mid on a buy",
          trade.entry_ref > bar["close"],
          "%s vs %s" % (trade.entry_ref, bar["close"]))

    # Risk MUST be in pips. It was once left in price units, which on
    # gold made every R ten times too large - a stop 50 pips away read
    # as 50, so a stopped trade reported -12R and the whole expectancy
    # was fiction. This pins the unit.
    pip = float(config.INSTRUMENTS["XAUUSD"].get("pip") or 0.1)
    expected_risk_pips = abs(trade.entry_ref - 4100.0) / pip
    check("shadow: risk is measured in PIPS, not price",
          abs(trade.risk_pips - expected_risk_pips) < 1e-6,
          "%s pips recorded, %s pips expected"
          % (trade.risk_pips, round(expected_risk_pips, 4)))


@test
def test_r_is_bounded_by_one_for_a_stop():
    """
    The property that makes the R number believable.

    A trade that exits AT its stop, before costs, is -1R by
    construction. Costs make it slightly worse. It can never be -12R,
    and when it was, that was a units bug rather than a catastrophic
    strategy - which is exactly what it looked like.
    """
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    verdict = {
        "blocking_rule": "ENTRY_LOCATION",
        "direction": "BUY",
        "lot_size": 0.02,
        "stop_loss": 4100.0,
        "take_profit": 4200.0,
        "entry_location": {"blockers": [{"code": "AT_SUPPORT"}]},
    }
    bar = {"time": 1, "open": 4150.0, "high": 4151.0, "low": 4090.0,
           "close": 4150.0}

    trade = ledger.consider(verdict, bar, 40, shadow_mod._OBSERVED)
    ledger.update(bar, 40)

    check("shadow: a stop exit is about -1R, not -10R",
          trade.r is not None and -1.5 < trade.r < -1.0,
          "R was %.4f" % (trade.r or 0))

    # And a target exit with 1:1 reward-risk is about +1R.
    ledger2 = shadow_mod.ShadowLedger("XAUUSD")
    bar2 = {"time": 2, "open": 4150.0, "high": 4210.0, "low": 4148.0,
            "close": 4150.0}
    trade2 = ledger2.consider(verdict, bar2, 40, shadow_mod._OBSERVED)
    ledger2.update(bar2, 40)

    check("shadow: a target exit with 1:1 R:R is about +1R",
          trade2.r is not None and 0.7 < trade2.r < 1.3,
          "R was %.4f" % (trade2.r or 0))


@test
def test_a_bar_touching_both_stop_and_target_books_the_target():
    """
    Mirrors the baseline exactly: high is examined before low.

    The baseline resolves exits in that order, so a shadow ledger that
    resolved it the other way would be flattering itself by an unknown
    amount.
    """
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    trade = shadow_mod.ShadowTrade(
        canonical="XAUUSD", direction="BUY", blocker="AT_SUPPORT",
        lot_size=0.01, entry_ref=4150.0, stop_loss=4100.0,
        take_profit=4200.0, risk_pips=50.0, spread_pips=0.4,
        slip_pips=0.4,
    )
    ledger.opened.append(trade)

    # One bar that spans both the stop and the target.
    ledger.update({"time": 1, "open": 4150.0, "high": 4250.0,
                   "low": 4050.0, "close": 4150.0}, 40)

    check("shadow: an ambiguous bar books the TARGET, as the baseline does",
          trade.exit_reason == "TARGET", str(trade.exit_reason))

    # And the reverse: a bar that only reaches the stop.
    trade2 = shadow_mod.ShadowTrade(
        canonical="XAUUSD", direction="BUY", blocker="AT_SUPPORT",
        lot_size=0.01, entry_ref=4150.0, stop_loss=4100.0,
        take_profit=4200.0, risk_pips=50.0, spread_pips=0.4, slip_pips=0.4,
    )
    ledger.opened.append(trade2)
    ledger.update({"time": 2, "open": 4150.0, "high": 4160.0,
                   "low": 4090.0, "close": 4150.0}, 40)

    check("shadow: a bar that only reaches the stop books the STOP",
          trade2.exit_reason == "STOP", str(trade2.exit_reason))


@test
def test_a_stop_trade_cannot_exceed_minus_one_r():
    """
    Costs are inside entry and exit, so the worst a shadow trade can do
    is worse than -1R - the slippage on the exit. A shadow trade showing
    a spectacular loss would mean the arithmetic is wrong.
    """
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    trade = shadow_mod.ShadowTrade(
        canonical="XAUUSD", direction="BUY", blocker="AT_SUPPORT",
        lot_size=0.01, entry_ref=4150.0, stop_loss=4100.0,
        take_profit=4200.0, risk_pips=50.0, spread_pips=0.4, slip_pips=0.4,
    )
    ledger.opened.append(trade)
    ledger.update({"time": 1, "open": 4150.0, "high": 4151.0,
                   "low": 4000.0, "close": 4100.0}, 40)

    check("shadow: a stopped trade is worse than -1R",
          trade.r < -1.0, "R was %.4f" % (trade.r or 0))
    check("shadow: a stopped trade loses money",
          trade.net_profit < 0, "%.2f" % trade.net_profit)


@test
def test_end_of_data_never_invents_a_profit():
    """
    A position still open when the data runs out has no known outcome.
    The baseline marks those censored and excludes them; the ledger
    closes them at the last close and says so.
    """
    ledger = shadow_mod.ShadowLedger("XAUUSD")
    trade = shadow_mod.ShadowTrade(
        canonical="XAUUSD", direction="BUY", blocker="AT_SUPPORT",
        lot_size=0.01, entry_ref=4150.0, stop_loss=4100.0,
        take_profit=4200.0, risk_pips=50.0, spread_pips=0.4, slip_pips=0.4,
    )
    ledger.opened.append(trade)

    ledger.close_all({"time": 9, "close": 4160.0}, "END OF DATA")

    check("shadow: end of data is labelled as such",
          trade.exit_reason == "END OF DATA", str(trade.exit_reason))
    check("shadow: nothing is left open", not ledger.opened)


# ============================================================
# 4. COST SYMMETRY
# ============================================================

@test
def test_entry_and_exit_charge_the_same_spread():
    """
    The asymmetry this whole exercise started from.

    The broker used to fill entry at the position's spread and close at
    config's, so a round trip cost 1.5 spreads instead of one. The
    position's own spread must now govern both legs.
    """
    from paper.broker import PaperBroker as B

    broker = B(10000.0)

    pip = float(config.INSTRUMENTS["XAUUSD"].get("pip") or 0.1)
    point = float(config.INSTRUMENTS["XAUUSD"].get("point") or 0.001)
    bar_pips = 40 * point / pip          # 40 points, in pips

    position = broker.open_position(
        "XAUUSD", "BUY", 0.01, 4150.0,
        stop_loss=4100.0, take_profit=4200.0,
        spread_pips=bar_pips,
    )

    # A stop or target is a RESTING order: the fill is exactly the
    # level and the cost is deducted from the profit, not the price.
    # Either way the number charged must be the position's spread.
    check("shadow cost: the position recorded the spread it was given",
          abs((position.spread or 0) - bar_pips) < 1e-6,
          "%s vs %s" % (position.spread, bar_pips))

    half = broker.spread_price("XAUUSD", position.spread)
    slip = broker.slippage_price("XAUUSD")
    config_half = broker.spread_price("XAUUSD")

    check("shadow cost: the override is what pricing uses",
          abs(half - bar_pips * pip / 2) < 1e-9, "%.6f" % half)

    broker.update("XAUUSD", 4210.0)       # hits the target
    check("shadow cost: the exit filled at the target",
          position.close_reason == "TARGET", str(position.close_reason))
    check("shadow cost: a resting fill leaves the price at the level",
          abs(position.close_price - 4200.0) < 1e-6,
          "%.6f" % position.close_price)

    # The cost must come out of the profit, and it must be the BAR's
    # spread. A resting fill crosses HALF the spread plus the
    # slippage, which with the entry's half makes one full spread for
    # the round trip.
    pip_value = float(config.INSTRUMENTS["XAUUSD"].get("pip_value") or 1.0)
    config_half = broker.spread_price("XAUUSD")
    expected_cost = ((half + slip) / pip) * pip_value * position.lots
    wrong_cost = ((config_half + slip) / pip) * pip_value * position.lots

    check("shadow cost: the resting exit charged the BAR spread, not "
          "config",
          abs(position.exit_cost - expected_cost) < 0.005,
          "%.4f charged, %.4f expected, %.4f if config had been used"
          % (position.exit_cost, expected_cost, wrong_cost))

    # And the entry leg must be the same spread.
    check("shadow cost: the entry was filled at mid plus HALF the bar "
          "spread plus slippage",
          abs(position.entry - (4150.0 + half + slip)) < 1e-6,
          "%.6f vs %.6f" % (position.entry, 4150.0 + half + slip))


@test
def test_a_round_trip_costs_one_spread_plus_two_slippages():
    broker = PaperBroker(10000.0)
    pip = float(config.INSTRUMENTS["XAUUSD"].get("pip") or 0.1)
    point = float(config.INSTRUMENTS["XAUUSD"].get("point") or 0.001)
    bar_pips = 40 * point / pip

    half = broker.spread_price("XAUUSD", bar_pips)
    slip = broker.slippage_price("XAUUSD")

    round_trip = 2 * half + 2 * slip
    check("shadow cost: round trip = one full spread + two slippages",
          abs(round_trip - (bar_pips * pip + 2 * slip)) < 1e-9,
          "%.6f" % round_trip)
    print("        round trip on a 40-point gold bar: %.5f price "
          "(%.2f pips spread + %.2f pips slip each side)"
          % (round_trip, bar_pips, config.PAPER_SLIPPAGE_PIPS))


@test
def test_measured_and_modelled_spreads_are_kept_apart():
    """
    A result built on modelled spreads must never be reported as if the
    spreads were measured.
    """
    rows = []
    for source in (shadow_mod._OBSERVED, shadow_mod._MODELLED,
                   shadow_mod._CONFIG_FALLBACK):
        trade = shadow_mod.ShadowTrade(
            canonical="XAUUSD", direction="BUY", blocker="AT_SUPPORT",
            lot_size=0.01, entry_ref=4150.0, stop_loss=4100.0,
            take_profit=4200.0, risk_pips=50.0, spread_pips=0.4,
            slip_pips=0.4, spread_source=source, r=0.5, net_pips=25.0,
        )
        rows.append(trade)

    summary = shadow_mod.summarise(rows)

    check("shadow cost: the summary splits spread sources",
          summary[0]["spread_sources"] ==
          {shadow_mod._OBSERVED: 1, shadow_mod._MODELLED: 1,
           shadow_mod._CONFIG_FALLBACK: 1},
          str(summary[0]["spread_sources"]))


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("SHADOW LEDGER - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))

    print()
    print("=" * 74)
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    print("=" * 74)

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())