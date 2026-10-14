"""
THE MINIMAL WALL: experiment and manual trades must not move the counter.

The Version 1 sample is 50 trades taken under the SHIPPED strategy by
the AUTOPILOT. Two kinds of trade share its ledger and are not
evidence about it:

    EXPERIMENT  opened with the confidence bar lowered on purpose
    MANUAL      opened by a human from the Trade Ideas menu

Both share the account deliberately - the daily-loss governor, the
position cap and the balance are shared, so a manual trade really can
stop the bot. That coupling is honest. What must not be shared is
ATTRIBUTION, because an untagged experiment trade silently becomes
evidence for a strategy that was not running when it was opened.

ISOLATION. Every test drives the real broker against a temporary
account file. Nothing here touches the real data/ directory.

Run with:  python tests/test_sample_wall.py
"""
import json
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import experiment
import config
from paper import metrics
from paper.broker import STANDARD, EXPERIMENT, current_profile, reset_broker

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


class Sandbox:
    """A temp data directory standing in for the real one."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="acortexwall_")
        self.real_cwd = os.getcwd()
        self.real_record = experiment.RECORD
        # persistence.state_path() resolves `config.DATA_DIR` at CALL
        # time, so chdir alone does nothing - the first version of this
        # sandbox chdir'd into the temp dir and still overwrote the
        # live paper_account.json with a 10,000.00 balance and zero
        # trade history. DATA_DIR itself has to be redirected.
        self.real_data_dir = config.DATA_DIR
        config.DATA_DIR = self.dir
        os.chdir(self.dir)
        experiment.RECORD = os.path.join(self.dir, "experiment_originals.json")
        # startup_reconcile() already ran at import, against the REAL
        # data/ directory. If the live engine has the experiment
        # recorded, this test process legitimately HALTS on import -
        # which is the restart safety working, and is why the halt has
        # to be cleared here before any profile can be simulated.
        experiment.TRADING_HALT = None
        experiment.STARTUP_OUTCOME = None
        reset_broker(balance=10000.0)
        return self

    def __exit__(self, *exc):
        reset_broker(balance=None)
        config.DATA_DIR = self.real_data_dir
        experiment.RECORD = self.real_record
        os.chdir(self.real_cwd)
        shutil.rmtree(self.dir, ignore_errors=True)
        experiment.TRADING_HALT = None
        experiment.STARTUP_OUTCOME = None
        return False

    def set_experiment(self, active):
        """Pretend startup concluded as though the profile were in force."""
        experiment.TRADING_HALT = None
        os.environ[experiment.ENV_FLAG] = "1" if active else "0"
        experiment.STARTUP_OUTCOME = "applied" if active else "shipped"
        state = experiment.original_state()
        state["__intent__"] = "active" if active else "off"
        experiment._save(state)

    def open_one(self, profile=None, origin="bot"):
        broker = __import__("paper.broker", fromlist=["get_broker"]).get_broker()
        position = broker.open_position(
            "XAUUSD", "BUY", 0.10, 2000.00,
            stop_loss=1990.00, take_profit=2020.00,
            origin=origin, profile=profile,
        )
        broker.close_position(position.ticket, 2010.00, "TEST")
        return position


# ============================================================
# 1. TAGGING AT OPEN
# ============================================================

@test
def test_a_trade_is_tagged_with_the_profile_it_was_opened_under():
    with Sandbox() as box:
        box.set_experiment(False)
        check("tag: shipped strategy tags STANDARD",
              current_profile() == STANDARD, current_profile())

        box.set_experiment(True)
        check("tag: the experiment tags EXPERIMENT",
              current_profile() == EXPERIMENT, current_profile())


@test
def test_the_tag_survives_the_close():
    """to_dict() is what _close() builds the record from."""
    with Sandbox() as box:
        box.set_experiment(True)
        broker = box.open_one.__self__ if False else None
        position = box.open_one(profile=EXPERIMENT)

        broker = __import__("paper.broker",
                            fromlist=["get_broker"]).get_broker()
        record = [r for r in broker.closed if r["ticket"] == position.ticket][0]

        check("tag: the CLOSED record still carries profile=EXPERIMENT",
              record.get("profile") == EXPERIMENT, str(record.get("profile")))
        check("tag: and origin=bot", record.get("origin") == "bot")


@test
def test_the_tag_is_stamped_at_open_not_at_report():
    """
    A trade opened under the experiment and closed after `off` must
    stay EXPERIMENT.
    """
    with Sandbox() as box:
        box.set_experiment(True)
        position = box.open_one(profile=EXPERIMENT)

        box.set_experiment(False)          # the switch goes off
        check("freeze: current_profile() is STANDARD again",
              current_profile() == STANDARD)

        broker = __import__("paper.broker",
                            fromlist=["get_broker"]).get_broker()
        record = [r for r in broker.closed if r["ticket"] == position.ticket][0]
        check("freeze: the trade is STILL tagged EXPERIMENT",
              record.get("profile") == EXPERIMENT, str(record.get("profile")))


# ============================================================
# 2. THE COUNTER IGNORES THEM
# ============================================================

@test
def test_an_experiment_trade_does_not_move_the_counter():
    with Sandbox() as box:
        box.set_experiment(False)
        box.open_one(profile=STANDARD)
        box.open_one(profile=STANDARD)

        broker = __import__("paper.broker",
                            fromlist=["get_broker"]).get_broker()
        before = metrics.metrics(metrics.sample(broker.closed))

        box.open_one(profile=EXPERIMENT)
        after = metrics.metrics(metrics.sample(broker.closed))

        check("counter: 3 trades in the ledger",
              len(broker.closed) == 3, str(len(broker.closed)))
        check("counter: the EXPERIMENT trade is NOT counted",
              after["n"] == before["n"] == 2,
              "%s -> %s" % (before.get("n"), after.get("n")))
        check("counter: and the profit is unchanged",
              after["net_profit"] == before["net_profit"],
              "%s -> %s" % (before.get("net_profit"), after.get("net_profit")))
        check("counter: win rate unchanged",
              after["win_rate"] == before["win_rate"])


@test
def test_a_manual_trade_does_not_move_the_counter():
    with Sandbox() as box:
        box.set_experiment(False)
        box.open_one(profile=STANDARD)

        broker = __import__("paper.broker",
                            fromlist=["get_broker"]).get_broker()
        before = metrics.metrics(metrics.sample(broker.closed))

        box.open_one(profile=STANDARD, origin="manual")
        after = metrics.metrics(metrics.sample(broker.closed))

        check("counter: 2 trades in the ledger",
              len(broker.closed) == 2, str(len(broker.closed)))
        check("counter: the MANUAL trade is NOT counted",
              after["n"] == before["n"] == 1,
              "%s -> %s" % (before.get("n"), after.get("n")))
        check("counter: and the profit is unchanged",
              after["net_profit"] == before["net_profit"])


@test
def test_a_losing_experiment_trade_cannot_worsen_the_sample():
    """The direction that matters. A loser must not become evidence."""
    with Sandbox() as box:
        box.set_experiment(False)
        box.open_one(profile=STANDARD)

        broker = __import__("paper.broker",
                            fromlist=["get_broker"]).get_broker()
        before = metrics.metrics(metrics.sample(broker.closed))

        position = broker.open_position(
            "XAUUSD", "BUY", 0.10, 2000.00,
            stop_loss=1990.00, take_profit=2020.00,
            origin="bot", profile=EXPERIMENT,
        )
        broker.close_position(position.ticket, 1950.00, "STOP")
        after = metrics.metrics(metrics.sample(broker.closed))

        check("loss: the ledger has 2 trades", len(broker.closed) == 2)
        check("loss: the sample still counts 1", after["n"] == 1,
              str(after.get("n")))
        check("loss: sample drawdown untouched",
              after.get("max_drawdown") == before.get("max_drawdown"),
              "%s -> %s" % (before.get("max_drawdown"),
                            after.get("max_drawdown")))
        check("loss: sample profit still positive-only",
              after["net_profit"] == before["net_profit"],
              "%s -> %s" % (before.get("net_profit"), after.get("net_profit")))


@test
def test_exclusions_are_listed_not_silently_dropped():
    with Sandbox() as box:
        box.set_experiment(False)
        box.open_one(profile=STANDARD)
        box.open_one(profile=EXPERIMENT)
        box.open_one(profile=STANDARD, origin="manual")

        broker = __import__("paper.broker",
                            fromlist=["get_broker"]).get_broker()
        dropped = metrics.excluded(broker.closed)

        check("visible: 1 counted, 2 held out",
              len(metrics.sample(broker.closed)) == 1
              and len(dropped) == 2, "%s / %s" % (
                  len(metrics.sample(broker.closed)), len(dropped)))
        reasons = {d["reason"] for d in dropped}
        check("visible: the experiment is named",
              any("EXPERIMENT" in r for r in reasons), str(reasons))
        check("visible: the manual trade is named",
              any("manually" in r for r in reasons), str(reasons))


@test
def test_untagged_history_still_counts():
    """Positions that predate the tag are STANDARD. Discarding them
    would silently rewrite the sample after it was collected."""
    with Sandbox():
        check("history: an untagged trade counts", metrics.in_sample({}))
        check("history: a pre-tag ledger counts",
              len(metrics.sample([
                  {"ticket": 1}, {"ticket": 2}, {"ticket": 3}])) == 3)


# ============================================================
# 3. A HALTED ENGINE CANNOT STAMP EXPERIMENT
# ============================================================

@test
def test_a_halted_engine_tags_standard():
    """
    A halted engine is not permitted to trade at all. If it somehow
    did, the trade must not claim to be an experiment, or a halted
    process's trades would enter the sample as unattributable noise.
    """
    with Sandbox() as box:
        box.set_experiment(True)
        experiment.TRADING_HALT = "disk and flag disagree"
        check("halt: current_profile() falls back to STANDARD",
              current_profile() == STANDARD, current_profile())
        experiment.TRADING_HALT = None


def main():
    print("=" * 74)
    print("SAMPLE WALL - %d tests" % len(_tests))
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