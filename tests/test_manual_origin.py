"""
MANUAL ORDERS ARE TAGGED MANUAL AND KEPT OUT OF BOT STATISTICS

The dashboard's order endpoint reaches `execution.paper_backend.PaperBackend`,
which called `broker.open_position(...)` without an origin. The broker's
default is "bot", so every manual order was stamped as a bot trade at open,
carried that label through the close, and counted as evidence about the
strategy in the 50-trade sample.

This test drives the real `PaperBackend.place` path against an in-memory
broker with a fixed quote. It asserts:

  1. the open position carries origin="manual";
  2. the closed record inherits it;
  3. `metrics.in_sample` (the bot sample) excludes it;
  4. an untagged historical record still counts as bot, because excluding
     it would silently discard real history.

Offline. No MT5, no network, no live ledger. The broker is a fresh
`PaperBroker`, the quote is injected, and the audit journal is redirected
by `_isolation` before any project import.

Run: python tests/test_manual_origin.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

config.DATA_DIR = Path(tempfile.mkdtemp(prefix="cortex_manual_origin_"))

from execution.contract import OrderRequest
from execution.paper_backend import PaperBackend
from paper import metrics
from paper.broker import PaperBroker


_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def main():
    print("=" * 70)
    print("MANUAL ORDERS: ORIGIN AND BOT-STATISTICS EXCLUSION")
    print("=" * 70)

    # A fixed quote, so nothing reaches a provider or the network.
    quote = {"mid": 4200.0, "digits": 2, "pip": 0.10}

    from providers import resolver

    real_quote = resolver.quote
    resolver.quote = lambda canonical: dict(quote)

    # The backend imports `get_broker` from the module at call time, so
    # patching the module attribute gives it this broker and only this.
    import paper.broker as paper_broker

    broker = PaperBroker(10000.0, governed=False)
    real_get_broker = paper_broker.get_broker
    paper_broker.get_broker = lambda: broker

    try:
        backend = PaperBackend()

        result = backend.place(OrderRequest(
            canonical="XAUUSD",
            direction="BUY",
            lots=0.01,
            stop_loss=4195.0,
            take_profit=4220.0,
            idempotency_key="MANUAL-TEST-1",
        ))

        check("the manual order fills", result.ok is True,
              str(result.reason))

        open_rows = broker.open_positions()
        check("exactly one position is open", len(open_rows) == 1,
              str(len(open_rows)))

        check("the open position is tagged manual",
              open_rows[0].origin == "manual", str(open_rows[0].origin))

        ticket = open_rows[0].ticket

        record = broker.close_position(ticket, reason="MANUAL")

        check("the close produced a closed record", bool(record))
        check("the closed record inherits origin=manual",
              record.get("origin") == "manual", str(record.get("origin")))
        check("the closed record is not a bot trade",
              metrics.in_sample(record) is False, str(record.get("origin")))
        check("the bot sample is empty",
              metrics.sample([record]) == [], str(metrics.sample([record])))

        # Control: an order the bot opened is still bot. This proves the
        # exclusion above is caused by the origin tag and not by some
        # other property of the record (for example its MANUAL pattern
        # name) that would exclude everything.
        bot = broker.open_position(
            canonical="XAUUSD",
            direction="BUY",
            lots=0.01,
            mid_price=4200.0,
            stop_loss=4195.0,
            take_profit=4220.0,
            pattern_names=["MANUAL"],
            signal_id="BOT-CONTROL",
            origin="bot",
        )

        bot_record = broker.close_position(bot.ticket, reason="MANUAL")

        check("a bot order is still in the bot sample",
              metrics.in_sample(bot_record) is True,
              str(bot_record.get("origin")))

        # Untagged history must still count. Every record predating the
        # tag was a bot trade; excluding it would shrink the sample to
        # satisfy a filter added later.
        untagged = {"origin": None, "profile": "STANDARD"}
        check("an untagged historical record still counts as bot",
              metrics.in_sample(untagged) is True, str(untagged))

    finally:
        resolver.quote = real_quote
        paper_broker.get_broker = real_get_broker

    print()
    print("=" * 70)
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    print("=" * 70)

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
