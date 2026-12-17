"""
TEST ISOLATION - import this FIRST in any test that touches real state.

WHAT THIS IS FOR
----------------
Two paths in this project cannot be redirected by changing directory:

    config.DATA_DIR    resolved at CALL time by persistence.state_path()
    execution/audit.py LOG_DIR, resolved at IMPORT time

The second one is append-only and dated by day. A test that places a
paper order therefore writes `orders_<today>.jsonl` into the LIVE order
journal, and no later run can remove those lines without violating
append-only. That is not theoretical: a single isolation audit put
1,243 fabricated order events into today's real journal - demo_
verified, place_attempt, place_filled - for a bot that had placed
none. Afterwards the journal read as though the system had been
trading all morning.

USAGE
-----
    import sys, os
    sys.path.insert(0, os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _isolation; _isolation.isolate()      # <- before anything else

    from paper import broker                     # safe afterwards

`isolate()` must run before `execution.audit` is first imported,
because the journal directory is bound at import time. Importing this
module first is what guarantees that ordering.
"""
import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

_ROOT = None
_TEMP = None


def isolate():
    """Redirect every writable path this project owns into a temp dir.

    Safe to call more than once. Returns the temp directory.
    """
    global _ROOT, _TEMP

    if _ROOT is None:
        _ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        # The project root has to be importable, and a test invoked as
        # `python tests/test_x.py` only gets `tests/` on the path.
        if _ROOT not in sys.path:
            sys.path.insert(0, _ROOT)

    if _TEMP is None:
        _TEMP = tempfile.mkdtemp(prefix="acortex_test_")
        atexit.register(_cleanup)

    os.environ["ALGOCORTEX_AUDIT_DIR"] = os.path.join(_TEMP, "orders")

    # The decision journal and the control audit are append-only and
    # dated by day, so a test that closes a position or posts CLOSE ALL
    # writes fabricated EXIT lines into the LIVE record where they can
    # never be removed. Both directories are resolved at call time and
    # honour these overrides.
    #
    # Observed 2026-10-26: 16 EXIT lines for tickets 1000002/1000003
    # appeared in the live journal, none of them in the ledger. They
    # came from test_close_attribution.py and test_governor_feed.py,
    # which call signals.close_position/enforce_exits on a reset
    # singleton and were only isolating the audit and governor paths.
    os.environ["ALGOCORTEX_JOURNAL_DIR"] = os.path.join(_TEMP, "journal")
    os.environ["ALGOCORTEX_CONTROL_DIR"] = os.path.join(_TEMP, "control")

    # config.DATA_DIR is read at call time, so it can be redirected even
    # though config has already been imported by the time this runs.
    try:
        import config
        config.DATA_DIR = _TEMP
        # Fake terminals must not be pinned to the real account.
        config.MT5_EXPECTED_SERVER = None
        config.MT5_EXPECTED_LOGIN = None
    except Exception:
        pass

    _isolate_governor(_TEMP)
    _isolate_reliability(_TEMP)

    return _TEMP


def _isolate_governor(temp_dir):
    """
    Repoint the LIVE risk governor at a throwaway state file.

    A THIRD path this project owns, and the one that bites hardest.

    `risk/governor.py` builds a module-level `Governor` at IMPORT time
    and its constructor captures `config.LOG_DIR / "governor.json"`.
    Redirecting config.LOG_DIR afterwards therefore changes nothing -
    the path was already bound.

    It matters because `paper/broker.py` hands out a `governed=True`
    SINGLETON, and `reset_broker()` - the entry point most tests use -
    resets that singleton rather than making a fresh one. A governed
    broker reads the real risk ledger, so every test that opens a
    position through it inherits whatever the live bot recorded that day.

    Observed 2026-10-15: the governor halted on four consecutive losses,
    and `open_position` began returning None - a refusal, not an error.
    Four suites that had passed minutes earlier failed with
    `NoneType has no attribute 'ticket'`, for reasons that had nothing
    to do with what they were testing. `PaperBroker`'s own comment
    predicts exactly this: "a backtest or a unit test could open all
    its positions today and none tomorrow purely because the ledger
    changed." The flag `governed=False` exists for that reason, but the
    singleton is governed and most tests reach it.

    So the state file moves into the temp directory. Tests start from a
    clean ledger, the live one is never written, and a suite's result
    stops depending on what the bot did that day.

    Safe to skip on failure: a test that does not import the governor
    must not break because this could not be redirected.
    """
    try:
        from risk import governor as governor_module

        governor = governor_module.get_governor()
    except Exception:
        return

    try:
        governor.state_path = Path(temp_dir) / "governor.json"
        # Drop anything already cached, so the first read comes from the
        # new path rather than from state loaded before the redirect.
        governor.state = {}
    except Exception:
        pass



def _isolate_reliability(temp_dir):
    """
    Reset the reliability-layer singletons (Telegram alerter,
    reluctance meter, slippage tracker, drawdown guard) so their
    state files land in the temp dir and no peak-balance or counter
    leaks between tests. State paths resolve from config.DATA_DIR
    at construction time, which isolate() has just redirected.
    """
    try:
        from execution import drawdown_guard

        drawdown_guard._guard = None
    except Exception:
        pass

    try:
        from core import reliability, reluctance

        reliability._service = None
        reluctance._meter = None
    except Exception:
        pass


def _cleanup():
    # Deliberately NOT removing the directory contents. A test that
    # failed has already told the story in its own output, and the
    # leftovers are the evidence; removing them makes a failed run look
    # like a clean one. The OS reclaims the temp directory.
    pass


def temp_root():
    """The temp directory, for a test that wants to inspect its writes."""
    return _TEMP