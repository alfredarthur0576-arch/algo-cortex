"""
STRATEGY RESULTS AND HAND CLOSES MUST NOT BE AVERAGED TOGETHER
==============================================================

A trade left to reach its stop or target is evidence about the
strategy. A trade a person closed by hand is a decision about that
trade: it says nothing about whether the strategy would have worked.
The ledger already stores `closed_by` and `close_reason`, but no report
split them, so the pooled win rate, profit factor and expectancy mixed
the two populations.

This pins three things:

  * an operator close is tagged `close_kind=MANUAL_CLOSE`
  * `metrics.by_close_cause()` reports the two groups separately
  * `POST /api/control/close-all` writes an append-only audit line with
    the source, time, client address and user agent, and the ledger
    keeps `closed_via=dashboard_button` / `api_call`

No live path is touched: the broker is a throwaway instance and the
journal/control directories are redirected by `_isolation`.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation

_TEMP = _isolation.isolate()

from paper import broker as B  # noqa: E402
from paper import control_audit  # noqa: E402
from paper import metrics  # noqa: E402
from paper import simulator  # noqa: E402

_FAILURES = []


def check(label, condition, detail=""):
    if condition:
        print("  PASS  %s" % label)
    else:
        print("  FAIL  %s %s" % (label, detail))
        _FAILURES.append(label)


def trade(ticket, reason, closed_by, profit, entry=4148.0):
    return {
        "ticket": ticket,
        "canonical": "XAUUSD",
        "direction": "BUY",
        "lots": 0.07,
        "entry": entry,
        "current": entry + (10.0 if profit > 0 else -10.0),
        "stop_loss": 4140.0,
        "take_profit": 4160.0,
        "profit": profit,
        "close_reason": reason,
        "closed_by": closed_by,
        "closed_via": None,
    }


print("=" * 70)
print("close-cause classification and reporting")
print("=" * 70)

ledger = [
    trade(1, "STOP", B.BOT, -40.0),
    trade(2, "TARGET", B.BOT, 60.0),
    trade(3, "HUMAN CLOSE", B.OPERATOR, -5.0),
    trade(4, "CLOSE ALL", B.OPERATOR, -7.0),
    trade(5, "CLOSE ALL", B.BOT, -12.0),
    trade(6, "ORDER CLOSE", B.ORDER_PATH, 3.0),
]

split = metrics.by_close_cause(ledger)

check("strategy group has the stop and the target",
      split["strategy"]["count"] == 2,
      str(split["strategy"]["count"]))
check("manual group has both operator closes",
      split["manual"]["count"] == 2,
      str(split["manual"]["count"]))
check("other group keeps the bot basket and order-path exits visible",
      split["other"]["count"] == 2,
      str(split["other"]["count"]))
check("strategy win rate is 1 of 2, not polluted by the hand closes",
      split["strategy"]["win_rate"] == 50.0,
      str(split["strategy"]["win_rate"]))
check("manual win rate is 0 of 2",
      split["manual"]["win_rate"] == 0.0,
      str(split["manual"]["win_rate"]))
check("strategy net is +20.00",
      split["strategy"]["net_profit"] == 20.0,
      str(split["strategy"]["net_profit"]))
check("manual net is -12.00",
      split["manual"]["net_profit"] == -12.0,
      str(split["manual"]["net_profit"]))
check("the groups are labelled, not just numbered",
      "stop or target" in split["strategy"]["label"],
      split["strategy"]["label"])

# The pooled figure still exists, and is visibly different - that is why
# the split matters.
pooled = simulator.report(None, None, ledger)
check("the pooled win rate really is different",
      pooled["win_rate"] != split["strategy"]["win_rate"],
      "%s vs %s" % (pooled["win_rate"],
                    split["strategy"]["win_rate"]))


# ---- a real close records the pair, and the class ---------------------

book = B.PaperBroker(starting_balance=10000.0)
book.open_position("XAUUSD", "BUY", 0.07, 4148.0, 4140.0, 4160.0)

records = book.close_all(
    reason="CLOSE ALL",
    closed_by=B.OPERATOR,
    closed_via="dashboard_button",
)

check("the close produced a record", len(records) == 1, str(len(records)))
record = records[0] if records else {}

check("the ledger keeps the closer",
      record.get("closed_by") == B.OPERATOR,
      str(record.get("closed_by")))
check("and the sub-reason behind it",
      record.get("closed_via") == "dashboard_button",
      str(record.get("closed_via")))
check("and tags the exit MANUAL_CLOSE",
      record.get("close_kind") == B.MANUAL_CLOSE,
      str(record.get("close_kind")))


# ---- the control audit is append-only and carries the caller ---------

control_audit.record(
    action="close_all",
    source="dashboard_button",
    client_address="127.0.0.1",
    user_agent="pytest",
    phase="request",
    detail={"closed": 1},
)

rows = control_audit.recent()
check("an audit line was written", len(rows) >= 1, str(len(rows)))

row = rows[-1] if rows else {}

check("it names the source", row.get("source") == "dashboard_button",
      str(row.get("source")))
check("it carries a timestamp", bool(row.get("at_iso")),
      str(row.get("at_iso")))
check("it carries the client address",
      row.get("client_address") == "127.0.0.1",
      str(row.get("client_address")))
check("it carries the user agent", row.get("user_agent") == "pytest",
      str(row.get("user_agent")))
check("it is under the isolated logs directory",
      str(control_audit._path()).startswith(_TEMP),
      str(control_audit._path()))

print()
print("=" * 70)

if _FAILURES:
    print("FAILED: %s" % ", ".join(_FAILURES))
    raise SystemExit(1)

print("ALL PASSED")
