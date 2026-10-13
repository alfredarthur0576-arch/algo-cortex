"""
Does the reward-to-risk check actually check anything?

Every Bitcoin trade on record shows a reward:risk of 1.30 and 1.38,
against a stated minimum of 1.5. Either the check is not running or
it is reading the wrong number.

The plan reports `risk_reward` as target["reward_risk"], which comes
from config and is the multiplier it used to PLACE the target. That
number is >= the minimum by construction, so comparing it against the
minimum can never fail. The real ratio is between the final prices.

This builds plans and compares the reported figure against the ratio
actually implied by the numbers it returns.

Run: python tools/rr_check.py
"""

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from risk import sizing


def main():
    say = print

    say("=" * 76)
    say("REWARD:RISK — reported against actual")
    say("=" * 76)
    say()
    say("  config.MIN_REWARD_RISK = %s" % config.MIN_REWARD_RISK)
    say()

    cases = [
        ("BTCUSD", "SELL", 83156.44, 164.0, 83000.0),
        ("BTCUSD", "SELL", 83270.14, 269.0, 84000.0),
        ("GBPJPY", "SELL", 208.803, 12.6, 212.0),
        ("EURGBP", "BUY", 0.84765, 11.2, 0.8490),
        ("USDCHF", "SELL", 0.83267, 14.7, 0.8300),
        ("XAUUSD", "SELL", 4108.16, 39.0, 4080.0),
    ]

    say("  %-8s %-5s %-12s %-9s %-9s %-9s %s"
        % ("instr", "side", "entry", "reported", "actual", "verdict",
           "passes check?"))
    say("  " + "-" * 74)

    failures = []

    for canonical, direction, entry, stop_distance, target in cases:
        plan = sizing.build_trade_plan(
            canonical=canonical,
            instrument=canonical,
            direction=direction,
            entry=entry,
            support=None,
            resistance=None,
            atr=stop_distance / 1.5,
            balance=10000.0,
        )

        if not plan.get("ok"):
            say("  %-8s %-5s %-12s  plan rejected: %s"
                % (canonical, direction, entry, plan.get("reason")))
            continue

        reported = plan["risk_reward"]

        real_risk = abs(entry - plan["stop_loss"])
        real_reward = abs(plan["take_profit"] - entry)
        actual = real_reward / real_risk if real_risk else 0

        would_pass = reported >= config.MIN_REWARD_RISK
        really_ok = actual >= config.MIN_REWARD_RISK

        verdict = "ok" if really_ok else "VIOLATION"

        say("  %-8s %-5s %-12s %-9.2f %-9.2f %-9s %s"
            % (canonical, direction, entry, reported, actual, verdict,
               "yes" if would_pass else "no"))

        if not really_ok and would_pass:
            failures.append((canonical, entry, reported, actual))

    say()
    say("=" * 76)

    if failures:
        say("THE CHECK IS NOT WORKING")
        say("=" * 76)
        say()
        for canonical, entry, reported, actual in failures:
            say("  %s @ %s" % (canonical, entry))
            say("    reported %.2f, which is >= %.1f, so the gate passes"
                % (reported, config.MIN_REWARD_RISK))
            say("    actual   %.2f, which is below it" % actual)
            say()

        say("  Root cause: build_trade_plan returns")
        say("    risk_reward = target['reward_risk']")
        say("  which is the multiplier suggested_target used to place the")
        say("  target. It is config.MIN_REWARD_RISK by construction, so")
        say("  the comparison in build_signal_plan is")
        say("      if plan['risk_reward'] < config.MIN_REWARD_RISK")
        say("  and that can never be true. The gate is tautological.")
        say()
        say("  It should compare the ratio between the prices the plan")
        say("  actually returns, which is the number the order carries.")

    else:
        say("No violations found.")
        say("=" * 76)

    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())