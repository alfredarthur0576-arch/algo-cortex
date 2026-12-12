"""
EXPOSURE PROTECTION TESTS
=========================

The correlation and exposure gate, and the trade-activity record that
makes its decisions visible.

Why this is tested at all
-------------------------

The exposure limit was raised from 3 open positions to 6 at the same
time as the per-group cap was introduced, which is the dangerous
combination: doubling the number of positions a bot can hold at once
while the thing that stops them all being the same bet is new code.

Two specific failure modes this guards against:

  A gate that counts nothing     returns True forever because it
                                  never finds an open position. A
                                  test that opens a position first and
                                  asserts the gate then refuses is the
                                  only thing that catches this.

  A gate that counts the wrong   groups by label instead of group, or
  thing                         forgets the candidate is not yet open.
                                  Both produce a number, so both look
                                  correct from the outside.

The activity record is tested because the dashboard presents it as the
strategy's result. A record that silently omitted closed trades, or
miscounted a win rate, would make the whole paper-testing phase
uninterpretable without ever raising an error.

Offline throughout. Nothing here opens a broker order or reaches a
terminal.

Run: python tests/test_exposure.py
"""

import inspect
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper.broker import PaperBroker
from scanner import (
    INSTRUMENT_GROUP,
    MAX_POSITIONS_PER_GROUP,
    may_open_with_exposure,
)

PASS = [0]
FAIL = [0]


def check(description, condition, detail=""):
    if condition:
        PASS[0] += 1
        print(f"  PASS  {description}")

    else:
        FAIL[0] += 1
        print(f"  FAIL  {description}")

        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


TMP = tempfile.mkdtemp(prefix="cortex_exposure_")


def open_on(broker, canonical, direction="BUY", lots=0.01):
    """Open a position directly, bypassing sizing and the gates."""
    return broker.open_position(
        canonical=canonical,
        direction=direction,
        lots=lots,
        mid_price=1.0,
        stop_loss=0.98,
        take_profit=1.05,
        pattern_names=["TEST"],
    )


# ============================================================
# 1. THE GROUP MAP
# ============================================================

def test_group_map():
    section("1. THE GROUP MAP")

    check(
        "every enabled instrument has a group",
        all(
            INSTRUMENT_GROUP.get(k)
            for k in config.enabled_instruments()
        ),
        str([k for k in config.enabled_instruments()
             if not INSTRUMENT_GROUP.get(k)]),
    )

    # The whole point of the gate is that these share a risk. If
    # EURUSD and EURJPY were in different groups the gate would let
    # both open, which is the exact exposure it exists to prevent.
    eurusd_group = INSTRUMENT_GROUP.get("EURUSD")
    eurjpy_group = INSTRUMENT_GROUP.get("EURJPY")
    eurgbp_group = INSTRUMENT_GROUP.get("EURGBP")

    check(
        "the three EUR pairs are recognised as one group",
        eurusd_group == eurjpy_group == eurgbp_group,
        f"EURUSD={eurusd_group} EURJPY={eurjpy_group} "
        f"EURGBP={eurgbp_group}",
    )

    check(
        "gold and the tech index are in different groups",
        INSTRUMENT_GROUP.get("XAUUSD") != INSTRUMENT_GROUP.get("USTEC"),
        f"XAUUSD={INSTRUMENT_GROUP.get('XAUUSD')} "
        f"USTEC={INSTRUMENT_GROUP.get('USTEC')}",
    )

    check(
        "a stock and a currency pair are in different groups",
        INSTRUMENT_GROUP.get("AAPL") != INSTRUMENT_GROUP.get("GBPUSD"),
    )


# ============================================================
# 2. THE GATE
# ============================================================

def test_gate_allows_empty_account():
    section("2. THE GATE, EMPTY ACCOUNT")

    broker = PaperBroker(10000.0)

    # The gate reads the singleton broker, not the local one, so
    # monkeypatching is required to test against a clean account.
    import scanner as scanner_module

    original = scanner_module.get_broker
    scanner_module.get_broker = lambda: broker

    try:
        allowed, reason = may_open_with_exposure("EURUSD")

        check("an empty account allows a trade", allowed, str(reason))
        check("and gives no reason for refusing", reason is None, str(reason))

        allowed, _ = may_open_with_exposure("AAPL")
        check("a different group also allows", allowed)

    finally:
        scanner_module.get_broker = original


def test_gate_refuses_when_full():
    section("3. THE GATE, GROUP AT ITS LIMIT")

    broker = PaperBroker(10000.0)

    import scanner as scanner_module

    original = scanner_module.get_broker
    scanner_module.get_broker = lambda: broker

    try:
        for _ in range(MAX_POSITIONS_PER_GROUP):
            open_on(broker, "EURUSD")

        check(
            f"forex now holds {MAX_POSITIONS_PER_GROUP} positions",
            len(broker.open_positions()) == MAX_POSITIONS_PER_GROUP,
        )

        allowed, reason = may_open_with_exposure("EURJPY")

        check("a third forex position is refused", not allowed)
        check(
            "the reason names the group",
            INSTRUMENT_GROUP.get("EURUSD") in (reason or ""),
            str(reason),
        )
        check(
            "and names the limit",
            str(MAX_POSITIONS_PER_GROUP) in (reason or ""),
            str(reason),
        )

        # The other direction matters equally: a full forex book must
        # not block an unrelated asset class.
        allowed, reason = may_open_with_exposure("XAUUSD")

        check(
            "gold is still allowed while forex is full",
            allowed,
            str(reason),
        )

        allowed, _ = may_open_with_exposure("AAPL")
        check("and so is a stock", allowed)

    finally:
        scanner_module.get_broker = original


def test_gate_counts_what_is_really_open():
    section("4. THE GATE COUNTS REAL POSITIONS")

    broker = PaperBroker(10000.0)

    import scanner as scanner_module

    original = scanner_module.get_broker
    scanner_module.get_broker = lambda: broker

    try:
        # One open allows a second; filling the group to its cap
        # refuses the next.
        first = open_on(broker, "GBPUSD")

        allowed, _ = may_open_with_exposure("EURGBP")
        check("one forex position allows a second", allowed)

        broker.open_position(
            canonical="EURGBP", direction="SELL", lots=0.01,
            mid_price=1.0, stop_loss=1.02, take_profit=0.95,
            pattern_names=["TEST"],
        )

        while len(broker.open_positions()) < MAX_POSITIONS_PER_GROUP:
            open_on(broker, "EURGBP")

        check(
            f"forex now holds {MAX_POSITIONS_PER_GROUP} positions",
            len(broker.open_positions()) == MAX_POSITIONS_PER_GROUP,
        )

        allowed, reason = may_open_with_exposure("AUDUSD")
        check("one beyond the group cap is refused", not allowed,
              str(reason))

        # Closing one must free a slot. A gate that counts lifetime
        # positions rather than open ones would lock the account
        # permanently after a few trades, which is the failure mode
        # this assertion exists to catch.
        broker.close_position(first.ticket, price=1.0, reason="TEST")

        check(
            "the closed position is gone",
            len(broker.open_positions()) == MAX_POSITIONS_PER_GROUP - 1,
            f"{len(broker.open_positions())} still open",
        )

        allowed, reason = may_open_with_exposure("AUDUSD")

        check(
            "closing one frees the slot again",
            allowed,
            str(reason),
        )

    finally:
        scanner_module.get_broker = original


def test_gate_unknown_instrument():
    section("5. THE GATE, UNKNOWN INSTRUMENT")

    broker = PaperBroker(10000.0)

    import scanner as scanner_module

    original = scanner_module.get_broker
    scanner_module.get_broker = lambda: broker

    try:
        # Refusing is the safe direction: an instrument with no group
        # cannot be reasoned about, and guessing a group would let it
        # bypass the cap.
        allowed, reason = may_open_with_exposure("NOTAREALPAIR")

        check("an unknown instrument is refused", not allowed)
        check("and says so", "NOTAREALPAIR" in (reason or ""), str(reason))

        allowed, _ = may_open_with_exposure(None)
        check("a missing instrument is refused", not allowed)

    finally:
        scanner_module.get_broker = original


# ============================================================
# 6. THE SCANNER USES IT
# ============================================================

def test_scanner_wiring():
    section("6. THE SCANNER APPLIES IT")

    source = inspect.getsource(sys.modules["scanner"])

    check(
        "the scanner consults the exposure gate",
        "may_open_with_exposure(" in source,
    )

    check(
        "the autopilot gate is still there",
        "autopilot.may_open()" in source,
    )

    # Both gates must pass. An `or` between them would mean either
    # one alone authorises a trade.
    check(
        "both gates are required, not either",
        "elif not exposed:" in source,
        "an `or` here would let one gate alone authorise a trade",
    )

    # The refusal must still be recorded, with its reason.
    #
    # This used to assert the literal text '"skipped": exposure_reason',
    # which pinned the old formatting rather than the behaviour: it said
    # nothing about whether the refusal was NAMED, and the whole point
    # of the change is that it now is. The cap moved to config and became
    # GROUP_CAP, so the recording goes through
    # record_group_cap_refusal() instead of a bare dict write.
    #
    # Both halves are asserted, and the naming half is new - a refusal
    # that is only a sentence cannot be counted or classified by a gate
    # report, which is the defect this replaced.
    check(
        "a refusal is recorded with its reason",
        "exposure_reason," in source
        and "record_group_cap_refusal(" in source,
        "the exposure refusal is no longer passed to a recorder",
    )

    check(
        "and it is recorded under a NAME, not only as a sentence",
        "blocking_rule=GROUP_CAP" in source
        and "skipped=reason" in source,
        "a refusal nothing can classify is a refusal nothing can report",
    )


# ============================================================
# 7. THE ACTIVITY RECORD
# ============================================================

def test_activity_record():
    section("7. THE ACTIVITY RECORD")

    from server import _paper_activity
    import paper.broker as broker_module

    original = broker_module._broker
    broker_module._broker = PaperBroker(10000.0)

    try:
        report = _paper_activity()

        check("an empty account reports no open positions",
              report["open"] == [], str(report["open"]))

        check("and no closed trades",
              report["closed"] == [])

        check("win rate is undefined rather than zero",
              report["summary"]["win_rate"] is None,
              "a 0% win rate on zero trades reads as 'everything lost'")

        # A bot trade.
        winner = broker_module._broker.open_position(
            canonical="EURUSD", direction="BUY", lots=0.02,
            mid_price=1.1000, stop_loss=1.0950, take_profit=1.1100,
            pattern_names=["HAMMER"],
        )

        # A hand-placed trade.
        manual = broker_module._broker.open_position(
            canonical="AAPL", direction="BUY", lots=0.01,
            mid_price=180.0, stop_loss=178.0, take_profit=185.0,
            pattern_names=["MANUAL"],
        )

        report = _paper_activity()

        check("both positions are listed",
              len(report["open"]) == 2, str(len(report["open"])))

        # An open position's P/L must be its running value, not the
        # realised field, which is only ever written on close and so
        # reads 0.00 while the position is losing money. A column
        # showing +0.00 beside a live -38.26 is the worst kind of
        # wrong: it reads as "not yet" when the loss is real.
        floating = sum(r["profit"] for r in report["open"])

        check(
            "open P/L is the running value, not zero",
            abs(floating) > 0.0 or abs(
                broker_module._broker.floating_profit()
            ) == 0,
            f"sum of open profit {floating}, "
            f"account floating "
            f"{broker_module._broker.floating_profit()}",
        )

        check(
            "open P/L sums to the account's floating figure",
            abs(
                floating
                - broker_module._broker.floating_profit()
            ) < 0.05,
            f"{floating} vs "
            f"{broker_module._broker.floating_profit()}",
        )

        # Move the price so the position is genuinely in profit, then
        # confirm the sign flips rather than staying pinned at zero.
        broker_module._broker.update("EURUSD", 1.1050)
        moved = _paper_activity()

        eur = next(
            r for r in moved["open"] if r["canonical"] == "EURUSD"
        )

        check(
            "a position in profit reports a positive figure",
            eur["profit"] > 0,
            f"EURUSD profit {eur['profit']} after a 50 pip move",
        )

        sources = {r["canonical"]: r["source"] for r in report["open"]}
        check("the bot's trade is attributed to the bot",
              sources.get("EURUSD") == "bot", str(sources))
        check("the hand-placed trade is attributed to you",
              sources.get("AAPL") == "manual", str(sources))

        check("the threshold travels with the record",
              "threshold" in report["autopilot"],
              "the panel needs it to explain what it is looking for")

        check("the note explains the bot/manual split",
              "manual" in report["note"].lower())

        # Close the winner at a profit and the manual one at a loss.
        broker_module._broker.close_position(
            winner.ticket, price=1.1100, reason="TARGET"
        )
        broker_module._broker.close_position(
            manual.ticket, price=178.0, reason="MANUAL"
        )

        report = _paper_activity()
        summary = report["summary"]

        check("both closes are listed", len(report["closed"]) == 2)
        check("one is counted as a bot trade",
              summary["bot_closed"] == 1, str(summary["bot_closed"]))
        check("one is counted as manual",
              summary["manual_closed"] == 1, str(summary["manual_closed"]))

        # The whole point: a losing manual trade must not drag the
        # bot's win rate down, and a winning bot trade must not be
        # diluted by it.
        check("the win rate counts bot trades only",
              summary["win_rate"] == 100.0, str(summary["win_rate"]))

        check("net realised counts bot trades only",
              summary["net"] > 0,
              f"net={summary['net']} — a manual loss leaked in")

        reasons = [r["reason"] for r in report["closed"]]
        check("the close reason is preserved",
              "TARGET" in reasons, str(reasons))

        check("newest close is first",
              report["closed"][0]["reason"] == "MANUAL",
              f"expected MANUAL (closed last), got {reasons}")

        # Every open position showed 0.00 while the header reported
        # the real floating total, because to_dict() read self.profit
        # and that is only written in _close(). Assert the per-position
        # figures add up to the account's own number: the two are
        # rendered on the same screen and must not disagree.
        from paper.broker import PaperBroker as _PB

        fresh = _PB(10000.0)
        live = fresh.open_position(
            canonical="EURUSD", direction="BUY", lots=0.05,
            mid_price=1.1000, stop_loss=1.0950, take_profit=1.1100,
            pattern_names=["TEST"],
        )
        fresh.update("EURUSD", 1.1050)

        row = fresh.open_positions()[0].to_dict()

        check(
            "to_dict reports a live position's running P/L",
            row["profit"] > 0,
            f"profit={row['profit']} on a 50 pip winner",
        )
        check(
            "and says the position is not realised",
            row["realised"] is False,
        )
        check(
            "the position matches what the account reports",
            abs(row["profit"] - fresh.floating_profit()) < 0.05,
            f"{row['profit']} vs {fresh.floating_profit()}",
        )

        # After a close it must report the realised figure instead, so
        # history is not silently rewritten with a running value.
        fresh.close_position(live.ticket, price=1.1100, reason="TARGET")
        closed_row = fresh.closed[0]

        check(
            "a closed trade reports realised P/L",
            closed_row["profit"] > 0,
            str(closed_row["profit"]),
        )
        check(
            "and is flagged as realised",
            closed_row["realised"] is True,
        )
        check(
            "and the realised total lands in the balance",
            abs(fresh.balance - 10000.0 - closed_row["profit"]) < 0.05,
            f"balance={fresh.balance} profit={closed_row['profit']}",
        )

        # closed_at has to survive into the stored record, not just the
        # dict handed to the dashboard. Without it a restored history
        # can say how long each trade was held but not when it ended,
        # so the record cannot be put back in order or checked against
        # the audit log.
        check(
            "a closed trade carries its close time",
            closed_row.get("closed_at") is not None,
            "closed_at was missing from the record",
        )
        check(
            "and the held time agrees with it",
            abs(
                (closed_row["closed_at"] - closed_row["opened_at"])
                - closed_row["duration_seconds"]
            ) <= 1,
            "duration_seconds disagrees with the two timestamps",
        )

    finally:
        broker_module._broker = original


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 68)
    print("EXPOSURE PROTECTION AND THE ACTIVITY RECORD")
    print("=" * 68)

    test_group_map()
    test_gate_allows_empty_account()
    test_gate_refuses_when_full()
    test_gate_counts_what_is_really_open()
    test_gate_unknown_instrument()
    test_scanner_wiring()
    test_activity_record()

    print()
    print("=" * 68)
    print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
    print("=" * 68)

    return 1 if FAIL[0] else 0


if __name__ == "__main__":
    sys.exit(main())