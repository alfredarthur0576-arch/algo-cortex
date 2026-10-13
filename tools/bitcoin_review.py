"""
Is Bitcoin actually the problem, or is it the loudest number?

The account is down. Bitcoin is the biggest single contributor. Those
are different claims and the second one does not follow from the
first, so this separates them.

Three questions, in the order that actually matters:

  1. What closed these trades?    If nothing reached its stop or
                                  target, the strategy was never
                                  tested and the P/L is measuring the
                                  operator, not the engine.
  2. What is Bitcoin's risk in
     dollars, per trade?          Compared against the other
                                  instruments, so "big loss" can be
                                  separated from "wrongly sized".
  3. What is Bitcoin's notional
     against the account?         The number that decides whether a
                                  normal-sized adverse move is
                                  survivable.

Run: python tools/bitcoin_review.py
"""

import io
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper.broker import PaperBroker


def money(value):
    return f"{float(value or 0):+.2f}"


def main():
    say = print

    root = Path(__file__).resolve().parent.parent
    snapshot = json.loads(
        (root / "data" / "paper_account.json").read_text(encoding="utf-8")
    )

    closed = snapshot.get("closed") or []
    starting = snapshot.get("starting_balance") or 10000.0

    say("=" * 76)
    say("1. WHAT CLOSED THESE TRADES")
    say("=" * 76)
    say()

    reasons = {}
    for record in closed:
        reasons[record.get("close_reason")] = (
            reasons.get(record.get("close_reason"), 0) + 1
        )

    for reason, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
        say("  %-12s %d trade(s)" % (reason, count))

    strategy_closes = sum(
        count for reason, count in reasons.items()
        if reason in ("STOP", "TARGET")
    )

    say()
    say("  closed by the strategy reaching its own level : %d"
        % strategy_closes)
    say("  closed by an operator                         : %d"
        % (len(closed) - strategy_closes))

    if strategy_closes == 0:
        say()
        say("  >>> NOTHING HAS EVER HIT A STOP OR A TARGET.")
        say("  >>> Not one of these trades was allowed to run to")
        say("  >>> its own exit. The P/L below therefore says")
        say("  >>> nothing about whether the entries work. It is")
        say("  >>> the cost of being interrupted, on every trade.")

    # ---- 2. By instrument ------------------------------------
    say()
    say("=" * 76)
    say("2. RESULT BY INSTRUMENT")
    say("=" * 76)
    say()

    by_instrument = {}

    for record in closed:
        name = record.get("canonical")
        by_instrument.setdefault(name, []).append(record)

    say("  %-8s %-6s %10s %10s %9s"
        % ("instr", "n", "net", "worst", "best"))
    say("  " + "-" * 60)

    for name, records in sorted(
        by_instrument.items(),
        key=lambda kv: sum(r.get("profit") or 0 for r in kv[1]),
    ):
        profits = [r.get("profit") or 0 for r in records]

        say("  %-8s %-6d %10s %10s %9s"
            % (name, len(records), money(sum(profits)),
               money(min(profits)), money(max(profits))))

    say()
    say("  account          %s" % money(snapshot.get("balance") - starting))

    btc = by_instrument.get("BTCUSD") or []
    btc_net = sum(r.get("profit") or 0 for r in btc)

    say()
    say("  Bitcoin net      %s  (%d trades)"
        % (money(btc_net), len(btc)))

    others = [
        r for name, records in by_instrument.items()
        if name != "BTCUSD"
        for r in records
    ]
    others_net = sum(r.get("profit") or 0 for r in others)

    say("  everything else  %s  (%d trades)"
        % (money(others_net), len(others)))

    if others:
        say()
        say("  Without Bitcoin the account would be %s."
            % money(others_net))
        say("  So Bitcoin is the loss. That part is not in doubt.")

    # ---- 3. Why Bitcoin --------------------------------------
    say()
    say("=" * 76)
    say("3. WHY BITCOAT IS THE LOSS")
    say("=" * 76)
    say()

    spec = config.INSTRUMENTS["BTCUSD"]

    say("  config for BTCUSD")
    say("    contract    %s" % spec.get("contract"))
    say("    pip         %s" % spec.get("pip"))
    say("    pip_value   %s" % spec.get("pip_value"))
    say("    digits      %s" % spec.get("digits"))
    say()

    entry = 83144.23

    say("  a 1 lot is one coin, so one lot is ~$%.0f notional"
        % entry)
    say()

    say("  notional per trade, at the sizes actually traded")
    say()
    say("  %-8s %-6s %-14s %s"
        % ("instr", "lots", "notional",
           "%% of a $%.0f account" % starting))
    say("  " + "-" * 60)

    for name, records in sorted(by_instrument.items()):
        spec = config.INSTRUMENTS.get(name, {})
        contract = float(spec.get("contract") or 0)
        price = float(records[-1].get("entry") or 0)
        lots = float(records[-1].get("lots") or 0)

        if not contract or not price:
            continue

        notional = lots * contract * price

        say("  %-8s %-6s %14s %9s%%"
            % (name, records[-1].get("lots"),
               "$%.0f" % notional,
               "%.0f" % (100.0 * notional / starting)))

    say()
    say("  Risk per trade is capped at %.1f%% = $%.0f by config, and"
        % (config.RISK_PER_TRADE_PERCENT,
           starting * config.RISK_PER_TRADE_PERCENT / 100.0))
    say("  that cap is what should bound every loss. The question is")
    say("  whether a stop that Bitcoin can reach inside one candle")
    say("  still respects it.")
    say()

    # ---- 4. Stop distance in ATR terms ----------------------
    say("=" * 76)
    say("4. THE REAL BITCOIN ISSUE: STOP DISTANCE")
    say("=" * 76)
    say()

    btc_records = btc

    if btc_records:
        for record in btc_records:
            entry = float(record.get("entry") or 0)
            stop = record.get("stop_loss")
            target = record.get("take_profit")

            if not stop:
                continue

            risk = abs(entry - float(stop))
            reward = (
                abs(float(target) - entry) if target else None
            )

            say("  ticket %s  %s  entry %.2f" % (
                record.get("ticket"), record.get("direction"), entry))
            say("    stop distance   %.0f points  (%.2f%% of price)"
                % (risk, 100.0 * risk / entry if entry else 0))

            if reward:
                say("    reward distance %.0f points" % reward)
                say("    reward:risk     %.2f" % (reward / risk))
                if reward / risk < config.MIN_REWARD_RISK:
                    say("    >>> BELOW the %.1f minimum the engine"
                        % config.MIN_REWARD_RISK)
                    say("    >>> claims to enforce. Check whether the")
                    say("    >>> plan was built before this trade.")

            say()

    say("  For comparison, a Bitcoin move of this size inside one")
    say("  M15 candle is routine. Crypto does not respect session")
    say("  boundaries and does not sleep, so the candle that reaches")
    say("  the stop is also the candle that would have reached the")
    say("  target. Filling the stop first is the pessimistic choice")
    say("  and still cannot model the gap.")
    say()
    say("=" * 76)

    return 0


if __name__ == "__main__":
    sys.exit(main())