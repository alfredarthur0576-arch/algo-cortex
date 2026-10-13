"""
The trading rules, exercised end to end.

Builds a real analysis from live data for Gold and Bitcoin and shows
what each rule does to a real signal: the lot cap, the entry-location
refusal, the basket take-profit verdict, and the cooldown.

Run: python tools/rules_demo.py
"""

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis import analyse_instrument
from core import signals as signal_engine
from paper.broker import PaperBroker
from risk import caps
from risk import entry as entry_location
from risk import basket as basket_module
from providers import resolver


def say(*parts):
    print(*parts, flush=True)


def main():
    resolver.resolve()

    say("=" * 76)
    say("TRADING RULES, ON LIVE DATA")
    say("=" * 76)

    # ---- Rule 1 ------------------------------------------------
    say()
    say("1. SIGNAL THRESHOLD")
    say("-" * 76)
    say("  MIN_SIGNAL_SCORE = %s   (unchanged)"
        % config.MIN_SIGNAL_SCORE)
    say("  A score at or above this is NECESSARY, never sufficient.")
    say("  The gates in order, each able to refuse with a reason:")
    say("    1 score          2 session filters     3 risk gates")
    say("    4 plan           5 entry location      6 cooldown")
    say("    7 pre-trade log  8 AI review           9 open")

    # ---- Rule 2 ------------------------------------------------
    say()
    say("2. LOT CAPS")
    say("-" * 76)

    for row in caps.describe():
        say("  %-8s %-10s max %.2f lots" % (
            row["canonical"], row["label"], row["max_lots"]
        ))

    say()
    say("  Applied AFTER sizing, so the cap can only reduce risk:")

    broker = PaperBroker(10000.0)

    oversized = broker.open_position(
        canonical="XAUUSD", direction="BUY", lots=0.9,
        mid_price=4140.0, stop_loss=4130.0, take_profit=4160.0,
        pattern_names=["TEST"],
    )

    say("    ordered 0.90 lots gold -> filled %.2f lots"
        % oversized.lots)
    say("    %s" % getattr(oversized, "cap_reason", ""))

    # ---- Rules 3, 5, 7 ----------------------------------------
    for canonical in ("XAUUSD", "BTCUSD"):
        say()
        say("=" * 76)
        say("%s" % canonical)
        say("=" * 76)

        analysis = analyse_instrument(canonical)

        if analysis.get("error"):
            say("  could not analyse: %s" % analysis["error"])
            continue

        context = entry_location.describe(analysis)

        say()
        say("3. ENTRY CONTEXT")
        say("-" * 76)
        say("  support      %s" % _fmt(context["support"]))
        say("  resistance   %s" % _fmt(context["resistance"]))
        say("  trend        %s" % context["trend"])
        say("  structure    %s" % context["structure_description"])

        mtf = context["multi_timeframe"]

        say("  MTF bias     %s  (%s)"
            % (mtf["bias"], mtf["agreement"]))

        for name, entry in sorted(
            (mtf["by_timeframe"] or {}).items()
        ):
            say("    %-5s %-8s %5s" % (
                name, entry.get("bias"), entry.get("score")
            ))

        indicators = context["indicators"]

        say("  RSI          %s" % _fmt(indicators.get("rsi")))
        say("  ATR          %s" % _fmt(indicators.get("atr")))
        say("  spread       %s" % context["spread_pips"])
        say("  candlesticks %s"
            % ", ".join(context["candlestick_patterns"] or []) or "none")

        say()
        say("5. ENTRY LOCATION, BOTH DIRECTIONS")
        say("-" * 76)

        for direction in ("BUY", "SELL"):
            verdict = entry_location.check(analysis, direction)

            mark = "allowed " if verdict["ok"] else "REFUSED "

            say("  %-5s %s  %s"
                % (direction, mark, verdict["reason"][:96]))

    # ---- Rules 4, 5, 6, 7 -------------------------------------
    say()
    say("=" * 76)
    say("BASKET PROFIT TAKING")
    say("=" * 76)
    say()
    say("  specified floor    $%.2f" % config.PROFIT_TAKE_MIN_FLOOR)
    say("  adaptive trigger   %.1fR of the basket's own stops"
        % config.PROFIT_TAKE_MIN_R)
    say()
    say("  The floor is necessary, not sufficient. Reaching it makes")
    say("  take-profit worth CONSIDERING; the adaptive number decides.")
    say()

    manager = basket_module.BasketManager()
    demo = PaperBroker(10000.0)

    position = demo.open_position(
        canonical="XAUUSD", direction="BUY", lots=0.20,
        mid_price=4140.00, stop_loss=4132.00, take_profit=4156.00,
        pattern_names=["TEST"],
    )

    say("  one 0.20 lot gold long, stop 8.00 below entry")
    say("  risk = 80 pips x $10 x 0.20 lots = $16.00")
    say()
    say("  %-14s %-10s %-10s %s"
        % ("price move", "P/L", "verdict", "target"))

    for move in (0.0, 0.40, 2.00, 4.00, 8.00, 12.00, 16.00):
        position.current = 4140.00 + move

        verdict = manager.evaluate(demo, {})

        say("  %-14s %-10s %-10s $%.2f"
            % ("+$%.2f" % move, "$%.2f" % verdict["basket_profit"],
               verdict["action"], verdict.get("target", 0)))

    say()
    say("  Note the target. It is %s of the basket's risk, not $0.40."
        % ("0.5R"))
    say("  $0.40 against $50 of risk is 1:125 and cannot be achieved.")

    say()
    say("6. LOSS CONTROL IS NEVER OVERRIDDEN")
    say("-" * 76)
    say("  daily loss limit      %.1f%%" % config.MAX_DAILY_LOSS_PERCENT)
    say("  consecutive losses    %d" % config.MAX_CONSECUTIVE_LOSSES)
    say("  max open positions    %d" % config.MAX_OPEN_POSITIONS)
    say("  max per group         %d" % 2)
    say("  reward:risk minimum   %.1f" % config.MIN_REWARD_RISK)
    say()
    say("  Take-profit can only close early. It cannot move a stop,")
    say("  lift a limit, or keep a position open.")

    say()
    say("7. THE COOLDOWN")
    say("-" * 76)
    say("  %d bars after a basket close, per instrument"
        % config.RESHOT_COOLDOWN_BARS)

    demo2 = PaperBroker(10000.0)

    p = demo2.open_position(
        canonical="BTCUSD", direction="SELL", lots=0.2,
        mid_price=83000.0, stop_loss=84000.0, take_profit=81000.0,
        pattern_names=["TEST"],
    )

    demo2.close_position(p.ticket, price=81000.0, reason="TEST")

    manager2 = basket_module.BasketManager()

    manager2.record_close(demo2, demo2.closed[-1:])

    say("  after closing BTCUSD: %s"
        % manager2.blocked_reason("BTCUSD"))
    say()
    say("  EURUSD is unaffected: %s"
        % (manager2.blocked_reason("EURUSD") or "no cooldown"))

    return 0


def _fmt(value):
    if value is None:
        return "n/a"

    if isinstance(value, float):
        return f"{value:.5f}"

    return str(value)


if __name__ == "__main__":
    sys.exit(main())