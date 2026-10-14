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

    # config.DATA_DIR is read at call time, so it can be redirected even
    # though config has already been imported by the time this runs.
    try:
        import config
        config.DATA_DIR = _TEMP
    except Exception:
        pass

    return _TEMP


def _cleanup():
    # Deliberately NOT removing the directory contents. A test that
    # failed has already told the story in its own output, and the
    # leftovers are the evidence; removing them makes a failed run look
    # like a clean one. The OS reclaims the temp directory.
    pass


def temp_root():
    """The temp directory, for a test that wants to inspect its writes."""
    return _TEMP