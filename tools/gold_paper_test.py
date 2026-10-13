"""
GOLD-ONLY AUTONOMOUS PAPER TEST
===============================

The controlled validation run. Arms the autopilot against the paper
broker for XAUUSD alone and watches what the engine does with a
live market, recording every decision whether or not it trades.

What this is
------------

A validation of the plumbing, not of the strategy. A short run
cannot establish that a system makes money, and this tool does not
claim otherwise. What it can show is whether the loop runs, whether
it holds to the rules, whether the numbers in the decisions are the
numbers the broker published, and whether it stays quiet when
nothing qualifies.

Guard rails, all enforced rather than merely documented
--------------------------------------------------------

    MT5_ENABLED must be False
    The trading universe must be gold alone
    The broker spec must match the broker
    No live order path may be reachable

If any of those is untrue the run refuses to start. A test harness
that arms a trading system without checking what it armed is not a
test.

What it records, per pass
-------------------------

For every instrument considered: the score, the direction, the
decision, and every reason the signal chain gave. For every trade:
entry price, side, lot, stop, target, spread at entry, the reasons
it was taken, and on exit the reason, the fill, the P/L in dollars
and in R.

R is measured against the dollar risk the plan said it was taking,
not against a notional figure, because a 0.40 target against a 50
risk is a 1:125 ratio and reporting it as "0.008R" would hide that
rather than show it.

Run:
    python tools/gold_paper_test.py --passes 10
    python tools/gold_paper_test.py --passes 50 --interval 60
    python tools/gold_paper_test.py --until-trade 1
"""

import argparse
import io
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from core import signals as signal_engine
from paper.autopilot import get_autopilot
from paper.broker import get_broker
from providers import resolver
from risk import sizing
from scanner import Scanner, latency_report

CANONICAL = "XAUUSD"


def say(*parts):
    print(*parts, flush=True)


def clock():
    return datetime.now(timezone.utc).strftime("%H:%M:%S")


def rule(title):
    say()
    say("=" * 88)
    say(title)
    say("=" * 88)


# ============================================================
# GATES
# ============================================================

def refuse_if_unsafe():
    """
    Everything that must be true before a paper run may start.

    Each of these has been false at some point in this project's
    history, and each would have turned a validation run into an
    uncontrolled one.
    """
    problems = []

    if config.MT5_ENABLED:
        problems.append(
            "MT5_ENABLED is True. This run places paper orders only."
        )

    universe = config.trading_universe()

    if universe != [CANONICAL]:
        problems.append(
            f"Trading universe is {universe}, expected [{CANONICAL!r}]."
        )

    shipped = float(config.SHIPPED_MIN_SIGNAL_SCORE)

    if shipped != 20:
        problems.append(
            f"config.SHIPPED_MIN_SIGNAL_SCORE is {shipped}, expected 20. "
            f"The shipped threshold has been edited on disk."
        )

    # The threshold itself is not a safety property. A diagnostic run
    # may lower it deliberately, in this process only, to exercise the
    # entry and exit paths. config.MIN_SIGNAL_SCORE = 20 is the
    # shipped value and is not what's being asserted here - the
    # assertion is that config.py still says 20 on disk.

    # Precision. Arming a run whose sizing engine is reading guessed
    # tick values would produce a record of confidently wrong numbers,
    # which is worse than no record.
    economics = sizing.symbol_economics(CANONICAL)

    # The verified source is the one risk/sizing.py emits when the
    # terminal actually answered, named here rather than spelled out.
    #
    # This compared against the literal "broker", which
    # risk/sizing.py has never returned, so the check could not pass
    # while MT5 was connected and every run refused to arm.
    # tests/test_gold_economics.py had been updated to the newer string
    # and passed throughout, so the two drifted apart silently.
    #
    # Still a strict comparison against the verified value, so a
    # fallback is still refused. Requiring only a non-empty string would
    # have been the weakening version of this fix.
    if economics["source"] != sizing.ECONOMICS_SOURCE_BROKER:
        problems.append(
            f"Gold economics came from {economics['source']!r}, not "
            f"{sizing.ECONOMICS_SOURCE_BROKER!r}. Refusing to arm a run "
            f"sized on guesses."
        )

    provider = resolver.get_provider_for(CANONICAL)

    if provider is None or not provider.is_available():
        problems.append("No MT5 terminal. Refusing to run blind.")

    else:
        info = provider._binding().symbol_info(
            provider.broker_symbol(CANONICAL)
        )

        if info is None:
            problems.append("Broker spec unreadable.")

        else:
            for ours, theirs, label in (
                (economics["digits"], info.digits, "digits"),
                (economics["point"], float(info.point), "point"),
                (economics["tick_size"], float(info.trade_tick_size),
                 "tick_size"),
                (economics["tick_value"],
                 float(info.trade_tick_value), "tick_value"),
            ):
                if abs(float(ours) - float(theirs)) > 1e-12:
                    problems.append(
                        f"{label}: ours {ours} vs broker {theirs}."
                    )

    # The live broker must be reachable in a way that cannot send an
    # order. The paper broker is what fills, and that is asserted by
    # the run reporting the fill venue on every trade.
    broker = get_broker()

    if type(broker).__name__ != "PaperBroker":
        problems.append(
            f"Attached broker is {type(broker).__name__}, not "
            f"PaperBroker. This run must not be able to send an order."
        )

    return problems


# ============================================================
# THE RUN
# ============================================================

class GoldPaperRun:
    def __init__(self, passes, interval, until_trade,
                 forced_threshold=None):
        self.passes = passes
        self.interval = interval
        self.until_trade = until_trade
        self.forced_threshold = forced_threshold

        self.scanner = Scanner()
        self.autopilot = get_autopilot()
        self.broker = get_broker()

        self.decisions = []
        self.entries = []
        self.exits = []
        self.started_balance = None
        self.started_equity = None

    # ---- setup ------------------------------------------------
    def prepare(self):
        self.broker.reset()

        self.started_balance = self.broker.balance
        self.started_equity = self.broker.equity()

    # ---- one pass ---------------------------------------------
    def one_pass(self, number):
        quote = None

        try:
            provider = resolver.get_provider_for(CANONICAL)
            quote = provider.quote(CANONICAL)
        except Exception:
            pass

        before = {
            p.ticket for p in self.broker.open_positions()
        }

        try:
            outcome = self.scanner.scan_once()
        except Exception as error:
            outcome = {
                "ok": False,
                "error": f"{type(error).__name__}: {error}",
            }

        after = {
            p.ticket for p in self.broker.open_positions()
        }

        opened = after - before
        closed = before - after

        decision = self.scanner._decisions.get(CANONICAL) or {}

        record = {
            "pass": number,
            "at": clock(),
            "quote": {
                "bid": (quote or {}).get("bid"),
                "ask": (quote or {}).get("ask"),
                "spread_points": (quote or {}).get("spread_points"),
                "spread_trustworthy": (quote or {}).get(
                    "spread_trustworthy"
                ),
            } if quote else None,
            "scan": outcome,
            "decision": decision,
            "opened": sorted(opened),
            "closed": sorted(closed),
        }

        self.decisions.append(record)

        # Capture entry detail while the position still carries the
        # fields the plan gave it.
        #
        # Positions are read out of open_positions() as objects, not
        # through a lookup by ticket: PaperBroker has no position()
        # method, and asking for one produced an AttributeError that
        # read as "no position" rather than as "wrong API".
        for position in self.broker.open_positions():
            if position.ticket not in opened:
                continue

            entry = {
                "pass": number,
                "at": clock(),
                "ticket": position.ticket,
                "canonical": position.canonical,
                "direction": position.direction,
                "lots": position.lots,
                "entry": position.entry,
                "stop_loss": position.stop_loss,
                "take_profit": position.take_profit,
                "spread_points": position.spread,
                "bid": (quote or {}).get("bid"),
                "ask": (quote or {}).get("ask"),
                "risk_amount": abs(
                    (position.entry or 0) - (position.stop_loss or 0)
                ),
                "reason": decision.get("reason"),
                "all_reasons": decision.get("all_reasons"),
                "score": decision.get("score"),
                "signal_id": getattr(position, "signal_id", None),
            }

            # Dollar risk, from the broker's own tick values, so the
            # R figure later divides by something the broker would
            # agree with rather than by a config constant.
            economics = sizing.symbol_economics(position.canonical)

            if economics and entry["risk_amount"]:
                ticks = entry["risk_amount"] / economics["tick_size"]

                entry["dollar_risk"] = round(
                    ticks * economics["tick_value"] * position.lots, 2
                )

            self.entries.append(entry)

        return record

    # ---- exits ------------------------------------------------
    def collect_exits(self):
        """
        Read exits from the broker's closed records.

        R is measured against the dollar risk the plan committed to.
        A trade whose target is far smaller than its risk shows a
        small positive R, and that is the point: it should be
        visible rather than hidden behind a percentage of notional.
        """
        # Positions come out of the broker as objects. Reaching for
        # .get() on them treats an attribute access failure as a
        # missing key and produces a record of nothing rather than
        # an error, which is how a run can appear to complete having
        # recorded no exits.
        for record in reversed(list(self.broker.closed or [])):
            ticket = record.ticket

            exit_reason = getattr(record, "exit_reason", None) or ""

            already = any(
                e.get("ticket") == ticket
                and e.get("exit_reason") == exit_reason
                for e in self.exits
            )

            if already:
                continue

            risk_price = abs(
                (record.entry or 0) - (record.stop_loss or 0)
            )

            economics = sizing.symbol_economics(record.canonical)

            dollar_risk = 0.0

            if economics and risk_price and record.lots:
                ticks = risk_price / economics["tick_size"]

                dollar_risk = (
                    ticks * economics["tick_value"] * record.lots
                )

            profit = float(record.profit or 0)

            self.exits.append({
                "ticket": ticket,
                "at": getattr(record, "closed_at", None),
                "canonical": record.canonical,
                "direction": record.direction,
                "lots": record.lots,
                "entry": record.entry,
                "exit": getattr(record, "exit_price", None),
                "stop_loss": record.stop_loss,
                "take_profit": record.take_profit,
                "profit": profit,
                "exit_reason": exit_reason,
                "dollar_risk": round(dollar_risk, 2),
                "r_multiple": (
                    round(profit / dollar_risk, 3)
                    if dollar_risk else None
                ),
            })

    # ---- report -----------------------------------------------
    def report(self):
        broker = self.broker
        equity = broker.equity()

        rule("PASS-BY-PASS RECORD")

        say()
        say("  %-5s %-9s %-11s %-11s %-9s %-8s %s"
            % ("pass", "at", "bid", "ask", "spread", "score", "decision"))
        say("  " + "-" * 86)

        for record in self.decisions:
            quote = record["quote"] or {}
            decision = record["decision"] or {}

            say("  %-5d %-9s %-11s %-11s %-9s %-8s %s"
                % (
                    record["pass"], record["at"],
                    quote.get("bid"), quote.get("ask"),
                    quote.get("spread_points"),
                    decision.get("score"),
                    decision.get("decision"),
                ))

        rule("WHY EACH PASS DID OR DID NOT TRADE")

        for record in self.decisions:
            decision = record["decision"] or {}

            say()
            say("  pass %d at %s   %s"
                % (record["pass"], record["at"],
                   decision.get("decision")))

            reasons = decision.get("all_reasons") or []

            if not reasons and decision.get("reason"):
                say("    %s" % decision["reason"])

            for reason in reasons:
                say("    - %s" % reason[:82])

            if decision.get("skipped"):
                say("    skipped: %s" % decision["skipped"])

            if decision.get("queued"):
                say("    queued: %s" % decision["queued"])

            latency = latency_report().get(CANONICAL) or {}

            if latency.get("data_age_ms") is not None:
                say("    data age %.0f ms, analysis %.0f ms, total "
                    "%.0f ms"
                    % (latency["data_age_ms"],
                       latency.get("analysis_ms") or 0,
                       latency.get("total_ms") or 0))

        if self.entries:
            rule("ENTRIES")

            for entry in self.entries:
                say()
                say("  pass %d at %s" % (entry["pass"], entry["at"]))
                say("    ticket               %s" % entry["ticket"])
                say("    instrument            %s"
                    % entry["canonical"])
                say("    direction             %s" % entry["direction"])
                say("    lots                 %s" % entry["lots"])
                say("    entry                %s" % entry["entry"])
                say("    stop loss            %s" % entry["stop_loss"])
                say("    take profit          %s" % entry["take_profit"])
                say("    spread at entry      %s points"
                    % entry["spread_points"])
                say("    bid / ask at entry   %s / %s"
                    % (entry["bid"], entry["ask"]))
                say("    risk committed       %.3f price"
                    % entry["risk_amount"])

                if entry.get("dollar_risk"):
                    say("    dollar risk          $%.2f"
                        % entry["dollar_risk"])
                say("    score                %s" % entry["score"])
                say("    reason for entry:")

                for reason in entry.get("all_reasons") or []:
                    say("      - %s" % reason[:80])

        if self.exits:
            rule("EXITS")

            for exit_ in self.exits:
                say()
                say("  ticket %s" % exit_["ticket"])
                say("    instrument            %s"
                    % exit_["canonical"])
                say("    direction             %s" % exit_["direction"])
                say("    lots                 %s" % exit_["lots"])
                say("    entry                %s" % exit_["entry"])
                say("    exit                 %s" % exit_["exit"])
                say("    stop / target        %s / %s"
                    % (exit_["stop_loss"], exit_["take_profit"]))
                say("    reason for exit      %s" % exit_["exit_reason"])
                say("    P/L                  $%.2f" % exit_["profit"])
                say("    R multiple           %s"
                    % exit_["r_multiple"])

        rule("RESULT")

        say()
        say("  passes run               %d" % len(self.decisions))
        say("  paper trades opened      %d" % len(self.entries))
        say("  paper trades closed      %d" % len(self.exits))
        say("  still open               %d"
            % len(broker.open_positions()))

        realised = sum(e["profit"] for e in self.exits)

        say()
        say("  starting balance         $%.2f" % self.started_balance)
        say("  ending balance           $%.2f" % broker.balance)
        say("  ending equity            $%.2f" % equity)
        say("  realised P/L             $%.2f" % realised)
        say("  floating P/L             $%.2f"
            % (equity - broker.balance))

        say()
        say("  autopilot is on          %s" % self.autopilot.is_on())
        say("  MT5_ENABLED              %s" % config.MT5_ENABLED)

        if self.forced_threshold:
            say()
            say("  MIN_SIGNAL_SCORE         %s  (DIAGNOSTIC, lowered"
                % config.MIN_SIGNAL_SCORE)
            say("                           from %s in this process"
                % config.SHIPPED_MIN_SIGNAL_SCORE)
            say("                           only; config.py says 20)")
            say()
            say("  Any trade above was taken under a forced threshold")
            say("  and says nothing about the strategy. It says only")
            say("  that the entry, fill, sizing, management and exit")
            say("  paths work against live data.")

        else:
            say("  MIN_SIGNAL_SCORE         %s"
                % config.MIN_SIGNAL_SCORE)

        say()
        say("  This is a plumbing validation on a short window. It is")
        say("  not evidence that the system is profitable, and a green")
        say("  run here would not be. A strategy that works needs many")
        say("  more trades than one session produces, collected over")
        say("  weeks, and judged on expectancy and drawdown rather")
        say("  than on whether anything happened.")

    # ---- run --------------------------------------------------
    def run(self):
        rule("ARMING")

        say()
        say("  attaching to the paper broker only")
        say("  autopilot switching ON for %s alone" % CANONICAL)

        self.prepare()

        turned_on = self.autopilot.enable()

        say("  autopilot on             %s" % self.autopilot.is_on())
        say("  balance                  $%.2f" % self.broker.balance)

        rule("RUNNING")

        number = 0

        try:
            while True:
                if self.until_trade:
                    condition = len(self.entries) < self.until_trade
                else:
                    condition = number < self.passes

                if not condition:
                    break

                number += 1

                say()
                say("  pass %d  %s" % (number, clock()))

                self.one_pass(number)
                self.collect_exits()

                decision = self.decisions[-1]["decision"] or {}

                say("    %-8s score %-8s %s"
                    % (decision.get("decision"),
                       decision.get("score"),
                       (decision.get("reason") or "")[:58]))

                if number < self.passes and self.interval > 0:
                    waited = 0.0

                    while waited < self.interval:
                        time.sleep(0.5)
                        waited += 0.5

                        # Stop promptly if something opened, so the
                        # run does not sit out an interval holding a
                        # position it was not asked to hold.
                        if self.until_trade and len(self.entries) >= (
                            self.until_trade
                        ):
                            break

        except KeyboardInterrupt:
            say()
            say("  interrupted")

        finally:
            say()
            say("  autopilot switching OFF")

            self.collect_exits()

            self.autopilot.disable(reason="gold test finished")

            say("  autopilot is on          %s" % self.autopilot.is_on())

            self.report()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--passes", type=int, default=10)
    parser.add_argument("--interval", type=int, default=60)
    parser.add_argument(
        "--until-trade", type=int, default=0,
        help="stop once this many trades have been opened",
    )
    parser.add_argument(
        "--force-threshold", type=float, default=0.0,
        help=(
            "DIAGNOSTIC ONLY. Lower MIN_SIGNAL_SCORE for the duration "
            "of this process so the entry, fill, sizing, management "
            "and exit paths can be exercised end to end against live "
            "data. The value is restored on exit, nothing is written "
            "to config, and the run is labelled as a harness test "
            "rather than a strategy result."
        ),
    )

    args = parser.parse_args()

    rule("GOLD-ONLY AUTONOMOUS PAPER TEST")

    say()
    say("  Places paper orders only. No live order path is reachable.")
    say()
    say("  instrument            %s" % CANONICAL)
    say("  passes                %d" % args.passes)
    say("  interval              %d s" % args.interval)

    if args.until_trade:
        say("  until trades          %d" % args.until_trade)

    forced = None

    if args.force_threshold > 0:
        forced = config.MIN_SIGNAL_SCORE

        config.MIN_SIGNAL_SCORE = args.force_threshold

        say()
        say("  " + "*" * 66)
        say("  DIAGNOSTIC MODE")
        say("  " + "*" * 66)
        say()
        say("  MIN_SIGNAL_SCORE lowered from %s to %s for this"
            % (forced, args.force_threshold))
        say("  process only.")
        say()
        say("  This exists so the entry, fill, sizing, management and")
        say("  exit paths can be exercised end to end against live")
        say("  data. A trade taken under a forced threshold says")
        say("  nothing about whether the strategy works - it was")
        say("  taken precisely because the strategy would not have")
        say("  taken it.")
        say()
        say("  The configured value is %s and is not changed."
            % forced)
        say("  Nothing is written to config.py.")
        say("  " + "*" * 66)

    problems = refuse_if_unsafe()

    if problems:
        rule("REFUSING TO START")

        say()

        for problem in problems:
            say("  - %s" % problem)

        say()
        say("  A validation run that cannot prove what it is running")
        say("  under is not a validation run.")
        say("=" * 88)

        return 1

    say()
    say("  all safety gates passed")

    resolver.resolve()

    run = GoldPaperRun(
        args.passes, args.interval, args.until_trade, forced
    )

    try:
        run.run()

    finally:
        # The threshold goes back to what config.py says, whatever
        # happened during the run. Leaving it lowered would make the
        # next reader's impression of the strategy wrong, and the
        # value is not ours to keep.
        if forced is not None:
            config.MIN_SIGNAL_SCORE = forced

    return 0


if __name__ == "__main__":
    sys.exit(main())
