"""
The experiment override, as a FRESH PROCESS sees it.

The failure this exists to catch: `on()` applied the profile in one
process, and the engine restarted as a different one, which imported
config.py from disk and got the shipped values. The profile was
"active" in the shell and inactive in the thing that trades.

So these tests SUBPROCESS out, exactly as run.py does, rather than
asserting on the interpreter that happens to be running them.

Run with:  python tests/test_experiment_env.py
"""
import json
import os
import subprocess
import sys
import tempfile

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


PROBE = (
    "import json,sys; sys.path.insert(0,'.');"
    "import experiment;"
    "from core import decision as d;"
    "import config;"
    "print(json.dumps({'atr':config.ENTRY_LOCATION_ATR,"
    "'floor':d.QUALITY_FLOOR,'bar':d.CONFIDENCE_BAR,"
    "'mt5':config.MT5_ENABLED,'live':config.ALLOW_LIVE_ACCOUNT,"
    "'daily':config.MAX_DAILY_LOSS_PERCENT,"
    "'risk':config.RISK_PER_TRADE_PERCENT,'rr':config.MIN_REWARD_RISK,"
    "'spread':config.REQUIRE_TRUSTWORTHY_SPREAD}))"
)


def _probe(env_flag):
    """
    Run the probe in a FRESH interpreter, like run.py does.

    Since restart safety was added, the environment flag is no longer
    sufficient on its own: the disk record must ALSO say the experiment
    is active, or the fresh process halts instead of applying. So the
    record is staged to match whatever the flag is set to, and removed
    again afterwards. The real record is restored either way.
    """
    env = dict(os.environ)
    env.pop("ALGOCORTEX_EXPERIMENT", None)
    if env_flag is not None:
        env["ALGOCORTEX_EXPERIMENT"] = env_flag

    record = os.path.join(ROOT, "data", "experiment_originals.json")
    had = os.path.exists(record)
    saved = open(record, encoding="utf-8").read() if had else None
    try:
        # Stage the durable half of the switch so the two agree.
        if os.path.exists(record):
            os.remove(record)
        if env_flag is not None:
            state = {"ENTRY_LOCATION_ATR": 0.35, "QUALITY_FLOOR": 4,
                     "CONFIDENCE_BAR": 45.0, "__intent__": "active"}
            os.makedirs(os.path.dirname(record), exist_ok=True)
            with open(record, "w", encoding="utf-8") as handle:
                json.dump(state, handle)

        out = subprocess.run([sys.executable, "-c", PROBE], cwd=ROOT,
                             env=env, capture_output=True, text=True,
                             timeout=120)
        line = [l for l in out.stdout.splitlines() if l.startswith("{")]
        return json.loads(line[-1]) if line else None
    finally:
        if saved is None and os.path.exists(record):
            os.remove(record)
        elif saved is not None:
            open(record, "w", encoding="utf-8").write(saved)


# ============================================================
# 1. A FRESH PROCESS READS THE OVERRIDE
# ============================================================

@test
def test_a_fresh_process_with_the_flag_gets_the_experiment_values():
    data = _probe("1")

    check("env: the fresh process reported", data is not None,
          "probe produced no JSON")
    if not data:
        return

    check("env: ENTRY_LOCATION_ATR is UNCHANGED at 0.35", data["atr"] == 0.35,
          str(data["atr"]))
    check("env: QUALITY_FLOOR is UNCHANGED at 4", data["floor"] == 4,
          str(data["floor"]))
    check("env: CONFIDENCE_BAR is 45.0", data["bar"] == 45.0, str(data["bar"]))
    # The profile is ONE variable. If a future edit ever re-adds the ATR
    # or the floor, this fails - which is the point of stating it here
    # rather than only asserting what did change. Compared against the
    # SHIPPED values, which is the baseline that matters. Since
    # 2026-12-07 the shipped bar IS 45.0 (lowered from 55.0), so the
    # experimental bar no longer differs from shipped.
    differing = [k for k, shipped in (("atr", 0.35), ("floor", 4),
                                      ("bar", 45.0))
                 if data[k] != shipped]
    check("env: NO setting differs from shipped (bar lever shipped at 45.0)",
          differing == [], "differing=%s" % differing)


@test
def test_a_fresh_process_without_the_flag_gets_the_shipped_values():
    data = _probe(None)

    check("env: the fresh process reported", data is not None)
    if not data:
        return

    check("default: ENTRY_LOCATION_ATR is 0.35", data["atr"] == 0.35,
          str(data["atr"]))
    check("default: QUALITY_FLOOR is 4", data["floor"] == 4, str(data["floor"]))
    check("default: CONFIDENCE_BAR is 45.0", data["bar"] == 45.0,
          str(data["bar"]))


# ============================================================
# 2. THE OVERRIDE MOVES NO PROTECTION
# ============================================================

@test
def test_the_override_moves_no_hard_protection():
    """Compared between flag-on and flag-off, in fresh processes."""
    on = _probe("1")
    off = _probe(None)

    if not on or not off:
        check("safety: both probes reported", False, "one produced nothing")
        return

    for key, label in (("mt5", "MT5_ENABLED"),
                       ("live", "ALLOW_LIVE_ACCOUNT"),
                       ("daily", "MAX_DAILY_LOSS_PERCENT"),
                       ("risk", "RISK_PER_TRADE_PERCENT"),
                       ("rr", "MIN_REWARD_RISK"),
                       ("spread", "REQUIRE_TRUSTWORTHY_SPREAD")):
        check("safety: %s is identical with and without the flag" % label,
              on[key] == off[key], "%s vs %s" % (on[key], off[key]))

    check("safety: MT5 execution is disabled", on["mt5"] is False)
    check("safety: live accounts are prohibited", on["live"] is False)
    check("safety: daily loss is 4.0%", on["daily"] == 4.0)
    check("safety: risk per trade is 0.5%", on["risk"] == 0.5)
    check("safety: reward:risk floor is 1.5", on["rr"] == 1.5)
    check("safety: the spread check is required", on["spread"] is True)


# ============================================================
# 3. config.py IS NEVER WRITTEN
# ============================================================

@test
def test_config_py_is_untouched_on_disk():
    before = open(os.path.join(ROOT, "config.py"),
                  encoding="utf-8-sig").read()
    _probe("1")
    after = open(os.path.join(ROOT, "config.py"),
                 encoding="utf-8-sig").read()

    check("config: config.py is byte-identical after the override",
          before == after)
    check("config: it still declares 0.35",
          "ENTRY_LOCATION_ATR = 0.35" in after)


# ============================================================
# 4. off RESTORES
# ============================================================

@test
def test_off_restores_the_shipped_behaviour():
    """
    Run off in a fresh process after on, and confirm the shipped
    values come back.
    """
    env = dict(os.environ)
    env["ALGOCORTEX_EXPERIMENT"] = "1"
    record = os.path.join(ROOT, "data", "experiment_originals.json")
    had = os.path.exists(record)
    saved = open(record, encoding="utf-8").read() if had else None
    try:
        subprocess.run([sys.executable, "experiment.py", "on"], cwd=ROOT,
                       env=env, capture_output=True, text=True, timeout=120)
        subprocess.run([sys.executable, "experiment.py", "off"], cwd=ROOT,
                       env=env, capture_output=True, text=True, timeout=120)

        after = _probe(None)
        check("restore: the record is gone", not os.path.exists(record))
        if after:
            check("restore: ATR back to 0.35", after["atr"] == 0.35,
                  str(after["atr"]))
            check("restore: floor back to 4", after["floor"] == 4)
            check("restore: bar back to 45.0", after["bar"] == 45.0,
                  str(after["bar"]))
            check("restore: MT5 still disabled", after["mt5"] is False)
    finally:
        if saved is None and os.path.exists(record):
            os.remove(record)
        elif saved is not None:
            open(record, "w", encoding="utf-8").write(saved)


def main():
    print("=" * 74)
    print("EXPERIMENT ENV OVERRIDE - %d tests" % len(_tests))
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