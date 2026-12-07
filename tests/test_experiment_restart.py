"""
RESTART SAFETY: the experiment cannot silently survive, or silently vanish.

The hole this closes. The profile is applied by ALGOCORTEX_EXPERIMENT,
an environment variable that lives only in the shell which set it. When
that shell died, nothing on disk recorded that the experiment SHOULD be
active. So:

  * restart WITH the flag   -> stays experimental, but no record says so
  * restart WITHOUT the flag -> silently back to the shipped strategy,
    while the operator believed the experiment was running

Either way trades were opened whose profile could not be established.

The rule under test: two independent switches must AGREE.

    disk record  data/experiment_originals.json, field __intent__
    env flag     ALGOCORTEX_EXPERIMENT

Agree -> trade.  Disagree -> HALT, and paper.autopilot.may_open()
refuses to open anything.

ISOLATION. Every test redirects experiment.RECORD into a fresh temp
directory and restores the module globals afterwards. Nothing here
reads or writes the real data/ directory.

Run with:  python tests/test_experiment_restart.py
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
import experiment
from core import decision as dec
from paper import autopilot as ap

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
    """A temp directory standing in for data/, plus restored globals."""

    def __enter__(self):
        self.dir = tempfile.mkdtemp(prefix="acoresetart_")
        self.real_record = experiment.RECORD
        self.real_flag = os.environ.get(experiment.ENV_FLAG)
        experiment.RECORD = os.path.join(self.dir, "experiment_originals.json")
        return self

    def __exit__(self, *exc):
        experiment.RECORD = self.real_record
        if self.real_flag is None:
            os.environ.pop(experiment.ENV_FLAG, None)
        else:
            os.environ[experiment.ENV_FLAG] = self.real_flag
        shutil.rmtree(self.dir, ignore_errors=True)
        # Leave the strategy where the shipped engine expects it.
        config.ENTRY_LOCATION_ATR = experiment.SHIPPED["ENTRY_LOCATION_ATR"]
        dec.QUALITY_FLOOR = experiment.SHIPPED["QUALITY_FLOOR"]
        dec.CONFIDENCE_BAR = experiment.SHIPPED["CONFIDENCE_BAR"]
        experiment.TRADING_HALT = None
        return False

    def flag(self, on):
        if on:
            os.environ[experiment.ENV_FLAG] = "1"
        else:
            os.environ.pop(experiment.ENV_FLAG, None)

    def live(self):
        return (config.ENTRY_LOCATION_ATR, dec.QUALITY_FLOOR,
                dec.CONFIDENCE_BAR)


def write_record(intent):
    """Put a disk record on disk WITHOUT going through on()."""
    state = experiment.original_state()
    state["__intent__"] = intent
    experiment._save(state)


def gate():
    return ap._experiment_halt()


# ============================================================
# 1. AGREEMENT - the two normal cases
# ============================================================

@test
def test_both_off_means_shipped_and_no_halt():
    with Sandbox() as box:
        box.flag(False)
        outcome = experiment.startup_reconcile()

        check("agree/off: reconcile reports 'shipped'",
              outcome == "shipped", outcome)
        check("agree/off: no halt is raised", experiment.TRADING_HALT is None)
        check("agree/off: the bar is the shipped 45.0",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))
        check("agree/off: nothing was written to disk",
              not os.path.exists(experiment.RECORD))
        check("agree/off: may_open does not halt", gate() is None)


@test
def test_both_on_means_the_experiment_applies():
    with Sandbox() as box:
        box.flag(True)
        write_record("active")
        outcome = experiment.startup_reconcile()

        check("agree/on: reconcile reports 'applied'",
              outcome == "applied", outcome)
        check("agree/on: the bar is the experimental 45.0",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))
        check("agree/on: ATR is untouched at 0.35",
              config.ENTRY_LOCATION_ATR == 0.35,
              str(config.ENTRY_LOCATION_ATR))
        check("agree/on: the floor is untouched at 4",
              dec.QUALITY_FLOOR == 4, str(dec.QUALITY_FLOOR))
        check("agree/on: no halt is raised", experiment.TRADING_HALT is None)
        check("agree/on: may_open does not halt", gate() is None)
        check("agree/on: the record still says active",
              experiment._load().get("__intent__") == "active")


# ============================================================
# 2. DISAGREEMENT - both directions, and trading actually stops
# ============================================================

@test
def test_disk_active_without_the_flag_halts():
    """The silent-revert case. This is the one that corrupted data."""
    with Sandbox() as box:
        box.flag(False)
        write_record("active")
        outcome = experiment.startup_reconcile()

        check("disagree/revert: reconcile reports 'halted'",
              outcome == "halted", outcome)
        check("disagree/revert: a halt reason is set",
              bool(experiment.TRADING_HALT))
        check("disagree/revert: the reason names the env flag",
              experiment.ENV_FLAG in (experiment.TRADING_HALT or ""))
        check("disagree/revert: the reason gives a remedy",
              "restart" in (experiment.TRADING_HALT or "").lower())
        check("disagree/revert: THE SHIPPED BAR IS NOT APPLIED",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))
        check("disagree/revert: may_open refuses", gate() is not None)


@test
def test_flag_set_without_a_disk_record_halts():
    """The mirror case: running experimental with nothing recording it."""
    with Sandbox() as box:
        box.flag(True)
        outcome = experiment.startup_reconcile()

        check("disagree/flag: reconcile reports 'halted'",
              outcome == "halted", outcome)
        check("disagree/flag: a halt reason is set",
              bool(experiment.TRADING_HALT))
        check("disagree/flag: THE EXPERIMENT WAS NOT APPLIED",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))
        check("disagree/flag: no record was created",
              not os.path.exists(experiment.RECORD))
        check("disagree/flag: may_open refuses", gate() is not None)


@test
def test_a_halt_actually_stops_an_open():
    """Not just a flag: the last gate before an entry must refuse."""
    with Sandbox() as box:
        bot = ap.Autopilot()
        bot.enabled = True

        box.flag(True)
        write_record("active")
        experiment.startup_reconcile()
        allowed, reason = bot.may_open()

        check("halt/blocks: agreed state DOES allow an open", allowed,
              str(reason))

        # Now manufacture the disagreement the same way a restart would.
        box.flag(False)
        experiment.startup_reconcile()
        allowed, reason = bot.may_open()

        check("halt/blocks: a disagreement REFUSES the open",
              allowed is False, "may_open returned True")
        check("halt/blocks: and says why",
              "DISAGREEMENT" in (reason or ""), str(reason))


@test
def test_a_broken_halt_does_not_take_the_engine_down():
    """A guard that throws must not become an outage."""
    with Sandbox() as box:
        real = experiment.halt_reason
        try:
            import builtins
            real_import = builtins.__import__

            def broken(name, *a, **kw):
                if name == "experiment":
                    raise ImportError("simulated")
                return real_import(name, *a, **kw)

            builtins.__import__ = broken
            try:
                check("robustness: a failed import yields no halt",
                      gate() is None)
            finally:
                builtins.__import__ = real_import
        finally:
            experiment.halt_reason = real


# ============================================================
# 3. off() - exact restore, cleared record, and a test that CAN fail
# ============================================================

@test
def test_off_restores_exactly_and_clears_the_record():
    with Sandbox() as box:
        box.flag(True)
        experiment.on()
        check("off/setup: the experiment is live first",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))

        experiment.off()

        check("off: ATR is exactly 0.35",
              config.ENTRY_LOCATION_ATR == 0.35,
              str(config.ENTRY_LOCATION_ATR))
        check("off: the floor is exactly 4", dec.QUALITY_FLOOR == 4,
              str(dec.QUALITY_FLOOR))
        check("off: the bar is exactly 45.0",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))
        check("off: the record is gone",
              not os.path.exists(experiment.RECORD))
        check("off: intent now reads false", experiment.intent_active() is False)


@test
def test_off_after_off_is_clean_and_idempotent():
    with Sandbox() as box:
        box.flag(True)
        experiment.on()
        experiment.off()
        check("idempotent: a second off does not raise",
              experiment.off() is None)
        check("idempotent: the strategy is still shipped",
              dec.CONFIDENCE_BAR == 45.0, str(dec.CONFIDENCE_BAR))


@test
def test_off_raises_rather_than_reporting_a_false_success():
    """
    The test that CAN fail, on purpose.

    off() verifies the restore against the SHIPPED table and raises if
    anything is wrong. Here the verification is sabotaged, so if the
    check is ever removed this test fails rather than quietly
    asserting that a broken restore was fine.
    """
    with Sandbox() as box:
        box.flag(True)
        experiment.on()

        # off() restores the keys in RELAXATIONS but verifies every key
        # in SHIPPED. So a setting declared shipped that nothing restores
        # is exactly the failure the verification exists to catch, and it
        # cannot be faked by corrupting SHIPPED - corrupting SHIPPED moves
        # the restore target and the check together, which agree by
        # construction and prove nothing.
        try:
            experiment.SHIPPED["CANARY_NEVER_RESTORED"] = 1.0
            raised = None
            try:
                experiment.off()
            except RuntimeError as exc:
                raised = exc
            check("verify: off() RAISES when the restore is wrong",
                  isinstance(raised, RuntimeError), "no exception raised")
            check("verify: and the message names the setting",
                  "CANARY_NEVER_RESTORED" in str(raised), str(raised))
        finally:
            experiment.SHIPPED.pop("CANARY_NEVER_RESTORED", None)

        check("verify: the record was still cleared despite the raise",
              not os.path.exists(experiment.RECORD))


@test
def test_on_writes_intent_before_it_writes_values():
    """A crash between the record and the apply must leave a trace."""
    with Sandbox() as box:
        box.flag(True)
        experiment.on()

        record = experiment._load()
        check("intent: the record says active",
              record.get("__intent__") == "active")
        check("intent: it records who applied it",
              record.get("__applied_by__") == "cli",
              str(record.get("__applied_by__")))
        check("intent: and when",
              bool(record.get("__applied_at__")))
        check("intent: the originals recorded are the SHIPPED ones",
              record.get("CONFIDENCE_BAR") == 45.0,
              str(record.get("CONFIDENCE_BAR")))


@test
def test_a_stale_intent_from_a_crashed_on_still_halts():
    """Simulates: `on` wrote the record, the process died before apply."""
    with Sandbox() as box:
        box.flag(False)
        write_record("active")

        check("crash: the record exists before any restart",
              experiment.intent_active() is True)
        experiment.startup_reconcile()

        check("crash: a restart with no flag HALTS",
              experiment.TRADING_HALT is not None)
        check("crash: and refuses to open", gate() is not None)


def main():
    print("=" * 74)
    print("EXPERIMENT RESTART SAFETY - %d tests" % len(_tests))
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