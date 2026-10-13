"""
Why is every score so low?

The scores the bot reports are not the raw analysis. Three separate
things can pull them down before the threshold is even compared:

  1. The confluence score      patterns vs indicators agreement
  2. The regime multiplier     ranging markets get scaled down
  3. The learned adjustment    patterns that historically lost

This takes one instrument apart and shows each stage, so a low score
can be attributed rather than guessed at.

Run: python tools/why_low_scores.py [CANONICAL]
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
from learning import patterns as learning_patterns
from learning import regime as regime_module
from providers import resolver


def say(*parts):
    print(*parts, flush=True)


def main():
    which = sys.argv[1].upper() if len(sys.argv) > 1 else "XAUUSD"

    say("=" * 68)
    say(f"SCORE COMPOSITION — {which}")
    say("=" * 68)

    resolver.resolve()

    analysis = analyse_instrument(which)

    if analysis.get("error"):
        say("  could not analyse:", analysis["error"])
        return 1

    overall = analysis.get("overall") or {}
    raw = overall.get("score", 0)

    say()
    say("STAGE 1  CONFLUENCE (patterns vs indicators, all timeframes)")
    say("-" * 68)
    say(f"  combined score          {raw:.1f}")
    say(f"  bias                    {overall.get('bias')}")
    say(f"  agreement               {overall.get('agreement')}")
    say(f"  conflicting             {overall.get('conflicting')}")
    say()

    for name, entry in (overall.get("timeframe_bias") or {}).items():
        say("  %-5s bias=%-8s score=%5.1f weight=%.2f"
            % (name, entry.get("bias"), entry.get("score", 0),
               entry.get("weight", 0)))

    say()
    say("STAGE 2  REGIME MULTIPLIER")
    say("-" * 68)

    market_regime = analysis.get("regime") or {}
    multiplier = regime_module.regime_bias(market_regime)

    say(f"  regime                  {market_regime.get('regime')}")
    say(f"  detail                  {market_regime.get('detail')}")
    say(f"  multiplier              {multiplier:.3f}")
    say(f"  score after multiplier  {raw * multiplier:.1f}")

    say()
    say("STAGE 3  LEARNED PATTERN ADJUSTMENT")
    say("-" * 68)

    learned = learning_patterns.score_signal(analysis)

    say(f"  learned score           {learned.get('learned_score'):.1f}")
    say(f"  adjustment applied      {learned.get('applied')}")
    say(f"  any pattern suspended  {learned.get('suspended_hit')}")

    say()
    say("  pattern weights behind it:")
    say()

    for row in (learned.get("weights") or [])[:12]:
        say("    %-28s weight=%.2f  seen=%s  win%%=%s"
            % (row.get("pattern"), row.get("weight", 0),
               row.get("seen"), row.get("win_rate")))

    say()
    say("STAGE 4  THE PLAN THE BOT ACTUALLY COMPARES TO 30")
    say("-" * 68)

    plan = signal_engine.build_signal_plan(analysis)

    say(f"  decision                {plan.get('decision')}")
    say(f"  score                   {plan.get('score'):.1f}")
    say(f"  threshold               {config.MIN_SIGNAL_SCORE}")
    say()

    for reason in plan.get("reasons") or []:
        say("  -", reason)

    say()
    say("=" * 68)

    return 0


if __name__ == "__main__":
    sys.exit(main())