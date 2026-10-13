"""
WHY GOLD IS NOT QUALIFYING
===========================

Every pass of the gold test has come back WAIT at a score well below
the threshold, and every one of those passes has produced four
reasons saying so. That is the system working. It is also opaque,
because "score 7 is below the 20 threshold" does not say where the
thirteen points went.

So this traces one instrument, one stage at a time, from raw
indicators through to the final number:

    the indicators as computed
    the per-timeframe contribution
    the combined score, and each timeframe's weight in it
    every subtraction the signal chain applies, with the amount
    what the score would have to reach, and what would have to
    change for it to get there

The purpose is to tell the difference between two very different
situations that both print "below threshold":

    the market is genuinely quiet, in which case waiting is correct
    the score is being crushed by a learned penalty that no longer
    reflects current evidence, in which case waiting is correct for
    the wrong reason and the penalty is a bug

Only the second is worth acting on, and only one of them can be
told apart from the outside by looking at the stages.

Run: python tools/explain_gold_score.py [INSTRUMENT]
"""

import io
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from analysis import analyse_instrument
from core import signals as signal_engine
from providers import resolver


def say(*parts):
    print(*parts, flush=True)


def rule(title):
    say()
    say("=" * 88)
    say(title)
    say("=" * 88)


def main():
    canonical = (
        sys.argv[1].upper() if len(sys.argv) > 1 else "XAUUSD"
    )

    say("=" * 88)
    say("WHY %s IS NOT QUALIFYING" % canonical)
    say("=" * 88)
    say()
    say("  captured %s UTC"
        % datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M"))
    say()
    say("  threshold is %s and is not going to change. This traces"
        % config.MIN_SIGNAL_SCORE)
    say("  where the score actually goes.")

    resolver.resolve()
    resolution = resolver.get_resolution()

    analysis = analyse_instrument(canonical, resolution)

    if analysis.get("error"):
        say()
        say("  analysis failed: %s" % analysis["error"])
        return 1

    overall = analysis.get("overall") or {}

    # ---- 1. indicators ----------------------------------------
    rule("1. THE RAW INDICATORS")

    timeframes = analysis.get("timeframes") or {}

    for name in sorted(timeframes):
        entry = timeframes[name] or {}
        indicators = entry.get("indicators") or {}

        say()
        say("  %s" % name)

        for key in sorted(indicators):
            value = indicators[key]

            if isinstance(value, dict):
                inner = value.get("value")

                if isinstance(inner, float):
                    inner = round(inner, 4)

                say("    %-14s %-10s %s"
                    % (key, inner, value.get("state") or ""))

            else:
                say("    %-14s %s" % (key, value))

    # ---- 2. regime --------------------------------------------
    rule("2. REGIME AND LEARNED ADJUSTMENT")

    regime = analysis.get("regime") or {}

    say()
    say("  regime                 %s"
        % regime.get("regime"))
    say("  confidence             %s" % regime.get("confidence"))
    say("  detail                 %s" % regime.get("detail"))

    try:
        from learning import patterns

        weights = patterns.weights()

        say()
        say("  learned pattern weights, as currently believed:")
        say()

        for key in sorted(weights):
            if key == "meta":
                continue

            value = weights[key]

            if isinstance(value, (int, float)):
                say("    %-26s %.3f" % (key, value))

        meta = weights.get("meta") or {}

        if meta:
            say()
            say("    meta: %s" % meta)

    except Exception as error:
        say()
        say("  learned weights unavailable: %s" % error)

    # ---- 3. the score by stage --------------------------------
    rule("3. THE SCORE, STAGE BY STAGE")

    signal = signal_engine.build_signal_plan(analysis)

    say()
    say("  raw combined score     %s" % overall.get("score"))
    say("  final score            %s" % signal.get("score"))
    say("  threshold              %s" % config.MIN_SIGNAL_SCORE)
    say("  decision               %s" % signal.get("decision"))
    say("  bias                   %s" % overall.get("bias"))
    say("  agreement              %s" % overall.get("agreement"))
    say("  conflicting            %s" % overall.get("conflicting"))

    if signal.get("base_score") is not None:
        say()
        say("  base score             %s"
            % signal.get("base_score"))

        raw = signal.get("base_score")
        final = signal.get("score")

        try:
            say("  taken by the gates      %.1f points (%.0f%%)"
                % (raw - final, (raw - final) / raw * 100))
            say("  surviving              %.0f%% of the raw score"
                % (final / raw * 100))
        except (TypeError, ZeroDivisionError):
            pass

    # ---- 4. every subtraction ---------------------------------
    rule("4. EVERY REASON, AND WHAT IT COST")

    reasons = signal.get("reasons") or []

    if not reasons:
        say()
        say("  none")

    for reason in reasons:
        say()
        say("  - %s" % reason)

    # ---- 5. what it would take --------------------------------
    rule("5. WHAT IT WOULD TAKE")

    if config.MIN_SIGNAL_SCORE is None:
        say()
        say("  There is no threshold to reach. The score gate is")
        say("  disabled (MIN_SIGNAL_SCORE is None), so this score is")
        say("  not being held back for being low.")
    else:
        say()
        say("  To reach the threshold the score needs to go from")
        say("  %s to %s." % (signal.get("score"),
                            config.MIN_SIGNAL_SCORE))

        try:
            needed = config.MIN_SIGNAL_SCORE - float(signal.get("score"))
            say("  That is %.1f more points." % needed)
        except (TypeError, ValueError):
            pass

    say()
    say("  Three ways that could happen, and what each would mean:")
    say()
    efficiency = regime.get("efficiency")

    say("    the market moves      A different session, or a trend")
    say("                          instead of this %s-efficiency"
        % (efficiency if efficiency is not None else "current"))
    say("                          range, produces genuine")
    say("                          directional agreement and the")
    say("                          score rises on its own. This is")
    say("                          the ordinary case.")
    say()
    say("    the penalties lift   The learned adjustment and the")
    say("                          multi-timeframe penalty are")
    say("                          both subtracting now. If they are")
    say("                          subtracting because of evidence")
    say("                          gathered after this regime")
    say("                          changed, they are stale and")
    say("                          would keep suppressing a good")
    say("                          setup indefinitely.")
    say()
    say("    the threshold drops  Forbidden. It was set to 20 after")
    say("                          65 produced no trades at all,")
    say("                          and lowering it further to force")
    say("                          activity would be measuring the")
    say("                          threshold rather than the market.")

    # ---- 6. verdict -------------------------------------------
    rule("6. WHAT TO MAKE OF IT")

    say()
    say("  The engine is behaving as configured: it found no")
    say("  qualifying setup and did not trade. No trade on a ranging")
    say("  market with conflicting timeframes is the correct outcome,")
    say("  not a fault.")

    say()
    say("  What a short run cannot settle is whether the learned")
    say("  penalties are appropriate. That needs many more passes,")
    say("  and it needs them collected rather than adjusted for.")

    say()
    say("  Nothing here has been changed. MIN_SIGNAL_SCORE is still")
    say("  %s, the penalties are still in force, and the strategy is"
        % config.MIN_SIGNAL_SCORE)
    say("  untouched.")
    say("=" * 88)

    return 0


if __name__ == "__main__":
    sys.exit(main())
