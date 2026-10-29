"""
MICRO_20 PROFILE - the 20.00 book, its stop, its wall and its fence.

WHAT IS UNDER TEST
------------------
    force_stop()        exactly ten pips, both directions
    run_label()         MICRO_20_<UTC date>, taken at OPEN
    active()            False unless the profile was applied at startup
    configure()         refuses the live roots and live-trading flags,
                        applies 20.00 / 0.01 only when it is safe
    first boot          a clean process records intent, applies the
                        book, and constructs it at 20.00 - not at the
                        live balance
    attribution         MICRO_20 is not part of the shipped sample,
                        and its run label survives persistence
    CLOSE ALL           refused while the profile is active

ISOLATION. `_isolation.isolate()` redirects the data, audit, journal
and control directories. The happy-path boot runs in a SUBPROCESS with
its own temporary root, because the point of that test is the ordering
inside a fresh process: constants applied before the broker exists.

Run with:  python tests/test_micro20_profile.py
"""
import datetime
import json
import os
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation
_isolation.isolate()
os.environ.pop("ALGOCORTEX_PROFILE", None)

from unittest import mock

import config
import micro20
import run_micro20
from paper import metrics
from paper import persistence
from paper.broker import (
    MICRO_20, PaperPosition, current_profile_or_explorer,
)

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


def _live_root():
    return os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "data")


# ============================================================
# 1. THE STOP THE PROFILE WAS APPROVED WITH
# ============================================================

@test
def test_force_stop_is_ten_pips_both_ways():
    buy = micro20.force_stop("BUY", 4000.0, 0.1, 3)
    sell = micro20.force_stop("SELL", 4000.0, 0.1, 3)

    check("stop: BUY is ten pips below the entry",
          abs(buy["price"] - 3999.0) < 1e-9, str(buy))
    check("stop: SELL is ten pips above the entry",
          abs(sell["price"] - 4001.0) < 1e-9, str(sell))
    check("stop: both report 10.0 pips",
          buy["pips"] == 10.0 and sell["pips"] == 10.0,
          "%s / %s" % (buy["pips"], sell["pips"]))
    check("stop: the reason names the profile",
          "MICRO_20" in buy["reason"], buy["reason"])


@test
def test_force_stop_refuses_unusable_inputs():
    check("stop: zero entry returns None",
          micro20.force_stop("BUY", 0, 0.1, 3) is None)
    check("stop: zero pip size returns None",
          micro20.force_stop("BUY", 4000.0, 0.0, 3) is None)
    check("stop: junk returns None",
          micro20.force_stop("BUY", "abc", 0.1, 3) is None)


@test
def test_run_label_is_the_open_date():
    when = datetime.datetime(2026, 10, 27, 23, 55,
                             tzinfo=datetime.timezone.utc)

    check("label: MICRO_20_<UTC date>",
          micro20.run_label(when) == "MICRO_20_2026-10-27",
          micro20.run_label(when))
    check("label: default is today's UTC date",
          micro20.run_label().startswith("MICRO_20_")
          and len(micro20.run_label()) == len("MICRO_20_2026-10-27"))


# ============================================================
# 2. NOT ACTIVE ON A PLAIN PROCESS
# ============================================================

@test
def test_a_plain_process_is_not_micro20():
    check("profile: startup outcome is off",
          micro20.STARTUP_OUTCOME in ("off", None),
          str(micro20.STARTUP_OUTCOME))
    check("profile: active() is False", not micro20.active())
    check("profile: no position is tagged MICRO_20",
          current_profile_or_explorer() != MICRO_20,
          current_profile_or_explorer())


# ============================================================
# 3. THE SAFETY FENCE
# ============================================================

@test
def test_the_fence_refuses_the_live_roots():
    saved_data = config.DATA_DIR
    saved_db = config.DATABASE_PATH
    saved_balance = config.PAPER_STARTING_BALANCE
    saved_lots = config.FIXED_LOT_SIZE

    try:
        config.DATA_DIR = _live_root()
        config.DATABASE_PATH = os.path.join(saved_db)

        problems = micro20.configure()

        check("fence: the live data root is refused", bool(problems),
              str(problems))
        check("fence: the reason names the data root",
              any("ALGOCORTEX_DATA_ROOT" in p for p in problems),
              str(problems))
        check("fence: nothing was applied on the refusal",
              config.PAPER_STARTING_BALANCE == saved_balance
              and config.FIXED_LOT_SIZE == saved_lots,
              "%s / %s" % (config.PAPER_STARTING_BALANCE,
                           config.FIXED_LOT_SIZE))

    finally:
        config.DATA_DIR = saved_data
        config.DATABASE_PATH = saved_db
        config.PAPER_STARTING_BALANCE = saved_balance
        config.FIXED_LOT_SIZE = saved_lots


@test
def test_the_fence_refuses_live_trading():
    saved = config.MT5_ENABLED
    saved_live = config.ALLOW_LIVE_ACCOUNT

    try:
        config.MT5_ENABLED = True
        problems = micro20.configure()

        check("fence: MT5_ENABLED=True is refused",
              any("MT5_ENABLED" in p for p in problems), str(problems))

        config.MT5_ENABLED = False
        config.ALLOW_LIVE_ACCOUNT = True
        problems = micro20.configure()

        check("fence: ALLOW_LIVE_ACCOUNT=True is refused",
              any("ALLOW_LIVE_ACCOUNT" in p for p in problems),
              str(problems))

    finally:
        config.MT5_ENABLED = saved
        config.ALLOW_LIVE_ACCOUNT = saved_live


@test
def test_recording_intent_in_the_live_root_is_refused():
    saved_data = config.DATA_DIR
    live_state = os.path.join(_live_root(), micro20.RECORD_NAME)

    try:
        config.DATA_DIR = _live_root()

        result = micro20.on()

        check("on: the live root is refused", result is None)
        check("on: no MICRO_20 record was written into the live data/",
              not os.path.exists(live_state), live_state)

    finally:
        config.DATA_DIR = saved_data


# ============================================================
# 4. FIRST BOOT IN A CLEAN PROCESS
# ============================================================

BOOT_CODE = """
import json
import config
import micro20

# Exactly what run_micro20._boot_profile() does: the import halts on a
# missing record, the record is written, and the reconciliation reruns.
micro20.on()
second = micro20.startup_reconcile()

from paper.broker import get_broker

broker = get_broker()

print("RESULT " + json.dumps({
    "second": second,
    "outcome": micro20.STARTUP_OUTCOME,
    "active": micro20.active(),
    "halt": micro20.halt_reason(),
    "balance": broker.starting_balance,
    "equity": broker.equity(),
    "leverage": broker.leverage,
    "lots": config.FIXED_LOT_SIZE,
    "label": micro20.run_label(),
    "close_all": micro20.close_all_blocked(),
}))
"""


@test
def test_a_clean_process_boots_the_20_00_book():
    root = tempfile.mkdtemp(prefix="micro20boot_")

    env = dict(os.environ)
    env.update({
        "ALGOCORTEX_PROFILE": "MICRO_20",
        "ALGOCORTEX_DATA_ROOT": root,
        "ALGOCORTEX_DB_ROOT": root,
        "ALGOCORTEX_DB_PATH": os.path.join(root, "algo_cortex.db"),
        "ALGOCORTEX_LOG_DIR": os.path.join(root, "logs"),
        "ALGOCORTEX_API_PORT": "8011",
    })

    try:
        done = subprocess.run(
            [sys.executable, "-c", BOOT_CODE],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=env, capture_output=True, text=True, timeout=120,
        )

        line = next((l for l in done.stdout.splitlines()
                     if l.startswith("RESULT ")), None)

        check("boot: the subprocess reported", line is not None,
              (done.stdout + done.stderr)[-800:])

        if not line:
            return

        result = json.loads(line[len("RESULT "):])

        check("boot: the profile applied", result["second"] == "applied",
              str(result))
        check("boot: active() is True", result["active"] is True)
        check("boot: no halt", not result["halt"], str(result["halt"]))
        check("boot: the book starts at 20.00",
              abs(result["balance"] - 20.0) < 1e-9, str(result["balance"]))
        check("boot: equity starts at 20.00",
              abs(result["equity"] - 20.0) < 1e-9, str(result["equity"]))
        check("boot: lots are fixed at 0.01",
              abs(result["lots"] - 0.01) < 1e-9, str(result["lots"]))
        check("boot: paper leverage is at least 1:500",
              result["leverage"] >= 500, str(result["leverage"]))
        check("boot: the run label is today's",
              result["label"].startswith("MICRO_20_"), result["label"])
        check("boot: CLOSE ALL is blocked", result["close_all"] is True)

        record = os.path.join(root, micro20.RECORD_NAME)

        check("boot: the record was written into the profile's root",
              os.path.exists(record), record)

        if os.path.exists(record):
            with open(record, encoding="utf-8") as handle:
                saved = json.load(handle)

            check("boot: the record says active",
                  saved.get("__intent__") == "active", str(saved))
            check("boot: the record carries the run label",
                  saved.get("run_label") == result["label"], str(saved))

    finally:
        shutil.rmtree(root, ignore_errors=True)


# ============================================================
# 5. A DISAGREEMENT HALTS
# ============================================================

@test
def test_record_and_flag_must_agree():
    saved_outcome = micro20.STARTUP_OUTCOME
    saved_halt = micro20.TRADING_HALT

    try:
        with mock.patch.object(micro20, "intent_active", lambda: True), \
                mock.patch.object(micro20, "flag_active", lambda: False):
            outcome = micro20.startup_reconcile()

        check("halt: record active and flag absent halts",
              outcome == "halted", outcome)
        check("halt: the reason names the disagreement",
              "DISAGREEMENT" in (micro20.TRADING_HALT or ""),
              str(micro20.TRADING_HALT))
        check("halt: a halted profile is not active",
              micro20.active() is False)

    finally:
        micro20.STARTUP_OUTCOME = saved_outcome
        micro20.TRADING_HALT = saved_halt


# ============================================================
# 6. ATTRIBUTION
# ============================================================

@test
def test_micro20_is_outside_the_shipped_sample():
    trade = {"ticket": 1, "canonical": "XAUUSD",
             "profile": "MICRO_20", "origin": "bot",
             "run_label": "MICRO_20_2026-10-27"}

    check("wall: not in the shipped sample",
          metrics.in_sample(trade) is False)

    dropped = metrics.excluded([trade])

    check("wall: it is reported as excluded, not dropped",
          len(dropped) == 1, str(dropped))
    check("wall: the reason names the separate book",
          "MICRO_20" in dropped[0]["reason"], str(dropped[0]))


@test
def test_the_report_is_empty_rather_than_wrong():
    report = metrics.micro20_report([])

    check("report: no trades", report["trades"] == 0)
    check("report: it says where the book lives",
          "own data root" in report["note"], report["note"])


@test
def test_the_run_label_survives_persistence():
    position = PaperPosition(
        ticket=1000001, canonical="XAUUSD", direction="BUY",
        lots=0.01, entry=4000.0, stop_loss=3999.0, take_profit=4001.5,
        opened_at=0.0, spread=0.0, slippage=0.0,
        profile=MICRO_20, run_label="MICRO_20_2026-10-27",
    )

    row = persistence.position_to_dict(position)

    check("persistence: run_label is written",
          row.get("run_label") == "MICRO_20_2026-10-27", str(row))

    rebuilt = PaperPosition(
        ticket=1, canonical="XAUUSD", direction="BUY", lots=0.01,
        entry=4000.0, stop_loss=3999.0, take_profit=4001.5,
        opened_at=0.0, spread=0.0, slippage=0.0,
        run_label=row.get("run_label"),
    )

    check("persistence: and read back",
          rebuilt.run_label == "MICRO_20_2026-10-27",
          str(rebuilt.run_label))


# ============================================================
# 7. THE ENTRY POINT'S OWN PATHS
# ============================================================

@test
def test_run_micro20_is_pointed_at_its_own_book():
    root = os.path.normcase(os.path.abspath(str(run_micro20.ROOT)))

    for name in ("ALGOCORTEX_DATA_ROOT", "ALGOCORTEX_DB_ROOT",
                 "ALGOCORTEX_LOG_DIR", "ALGOCORTEX_AUDIT_DIR",
                 "ALGOCORTEX_JOURNAL_DIR", "ALGOCORTEX_CONTROL_DIR",
                 "ALGOCORTEX_DB_PATH"):
        value = os.path.normcase(os.path.abspath(run_micro20.ENV[name]))
        check("entry: %s is under the MICRO_20 root" % name,
              value.startswith(root), value)

    check("entry: the profile flag is set",
          run_micro20.ENV["ALGOCORTEX_PROFILE"] == "MICRO_20")
    check("entry: the dashboard port is 8010",
          run_micro20.ENV["ALGOCORTEX_API_PORT"] == "8010")
    check("entry: it is not the live dashboard",
          run_micro20.PORT != 8000)


def main():
    print("=" * 74)
    print("MICRO_20 PROFILE - %d tests" % len(_tests))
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
