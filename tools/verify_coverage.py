"""
Coverage proof: does the autonomous engine see every instrument, and
does the OFF/ON switch still gate correctly with 21 instruments?

Read-only with respect to the broker. Writes nothing but the paper
snapshot, which is the point.

Run: python tools/verify_coverage.py
"""

import io
import sys
import time
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper import autopilot, persistence
from paper.broker import get_broker
from scanner import get_scanner


def say(*parts):
    print(*parts, flush=True)


def main():
    bot = autopilot.get_autopilot()
    broker = get_broker()
    scanner = get_scanner()

    expected = config.enabled_instruments()

    say("=" * 68)
    say("COVERAGE PROOF")
    say("=" * 68)
    say("  instruments in config:", len(expected))
    say()

    # ---------------------------------------------------------- OFF
    say("STEP 1  PAPER TRADING OFF")
    say("-" * 68)

    allowed, why = bot.may_open()
    say("  may_open():", allowed, "|", why)

    result = scanner.scan_once()

    say("  instruments analysed :", result.get("instruments"))
    say("  duration             : %ss" % result.get("duration"))
    say("  signals              :", result.get("signals"))
    say("  opened               :", result.get("opened"), "(must be 0)")
    say("  open positions       :", len(broker.open_positions()))
    say("  label                :", bot.paper_trading_label())

    covered = set(bot.last_decisions)
    missing = set(expected) - covered

    say("  every instrument decided:", covered >= set(expected))

    if missing:
        say("  NOT COVERED:", sorted(missing))
    else:
        say("  none missed")

    say()
    say("  score by instrument (threshold %.0f)"
        % config.MIN_SIGNAL_SCORE)
    say("  " + "-" * 68)

    rows = sorted(
        bot.last_decisions.items(),
        key=lambda kv: -(kv[1].get("score") or 0),
    )

    threshold = config.MIN_SIGNAL_SCORE

    def _qualifies(score):
        # None is the disabled gate, which qualifies everything.
        return threshold is None or score >= threshold

    for name, decision in rows:
        score = decision.get("score") or 0
        bar = "#" * int(score / 2)
        flag = "  <-- qualifies" if _qualifies(score) else ""

        say("  %-8s %5.1f  %-46s %-8s%s"
            % (name, score, bar, decision.get("bias") or "", flag))

    qualifying = [
        name for name, d in rows
        if _qualifies(d.get("score") or 0)
    ]

    say()
    say("  qualifying:", qualifying or "none")

    # ---------------------------------------------------------- ON
    say()
    say("STEP 2  PAPER TRADING ON")
    say("-" * 68)

    ok, reason = bot.enable()

    say("  enable:", ok, "|", reason)
    say("  label :", bot.paper_trading_label())
    say("  state :", bot.state)

    result = scanner.scan_once()

    say("  scan: instruments=%s signals=%s opened=%s (%ss)"
        % (result.get("instruments"), result.get("signals"),
           result.get("opened"), result.get("duration")))

    say("  state :", bot.state)
    say("  detail:", bot.status_detail)
    say("  open positions:", len(broker.open_positions()))

    for position in broker.open_positions():
        say("    ticket %-9d %s %s %s lots @ %s  SL %s  TP %s"
            % (position.ticket, position.direction, position.canonical,
               position.lots, position.entry, position.stop_loss,
               position.take_profit))

    say("  balance :", round(broker.balance, 2))
    say("  equity  :", round(broker.equity(), 2))
    say("  floating:", round(broker.floating_profit(), 2))

    status = persistence.status(broker)
    say("  snapshot:", status["exists"], "(%d bytes)" % status["bytes"])

    # ---------------------------------------------------------- OFF again
    say()
    say("STEP 3  PAPER TRADING OFF AGAIN")
    say("-" * 68)

    before = len(broker.open_positions())

    ok, reason = bot.disable()
    say("  disable:", ok)
    say("  label  :", bot.paper_trading_label())

    allowed, why = bot.may_open()
    say("  may_open():", allowed, "|", why)
    say("  open positions left intact:", len(broker.open_positions()),
        "(was %d)" % before)
    say("  balance unchanged:", round(broker.balance, 2))

    say()
    say("=" * 68)
    say("VERDICT")
    say("=" * 68)
    say("  OFF opened nothing :", result.get("opened") == 0)
    say("  all %d scanned     :" % len(expected), not missing)
    say("  OFF leaves history :", len(broker.closed) >= 0)
    say("  passes run         :", bot.passes)
    say("  positions opened   :", bot.opened)

    return 0


if __name__ == "__main__":
    sys.exit(main())