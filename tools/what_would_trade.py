"""
What would actually trade at each threshold?

Lowers the bar; counts the consequences. Answers the question that
matters when changing MIN_SIGNAL_SCORE: not "how many clear it" but
"how many positions, on how much money, in what market".

Run: python tools/what_would_trade.py
"""

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper.broker import get_broker
from scanner import MAX_POSITIONS_PER_GROUP


def say(*parts):
    print(*parts, flush=True)


def main():
    say("=" * 68)
    say("WHAT WOULD TRADE, BY THRESHOLD")
    say("=" * 68)
    say()

    # Read the live last pass rather than re-analysing: the numbers
    # below should be the ones the bot actually saw.
    import json
    import urllib.request

    with urllib.request.urlopen(
        "http://127.0.0.1:8000/api/control/paper-trading/status",
        timeout=20,
    ) as response:
        status = json.loads(response.read().decode())

    decisions = status.get("decisions") or {}

    if not decisions:
        say("  No completed pass on the server yet.")
        say("  Wait for one scan to finish, then re-run.")
        return 1

    ranked = sorted(
        decisions.items(),
        key=lambda kv: -(kv[1].get("score") or 0),
    )

    say(f"  {len(ranked)} instruments scored on the last pass.")
    say()
    say("  %-8s %6s  %-8s %s"
        % ("", "score", "bias", "would trade at"))
    say("  " + "-" * 66)

    marks = {20: "20", 25: "25", 30: "30", 40: "40", 65: "65"}

    for name, decision in ranked:
        score = decision.get("score") or 0
        bars = "".join(
            "*" if score >= t else " "
            for t in (20, 25, 30, 40, 65)
        )

        say("  %-8s %6.1f  %-8s [%s]  %s"
            % (name, score, decision.get("bias") or "", bars,
               ", ".join(
                   marks[t] for t in (20, 25, 30, 40, 65)
                   if score >= t
               ) or "-"))

    say()
    say("=" * 68)
    say("CONSEQUENCE AT EACH THRESHOLD")
    say("=" * 68)

    equity = get_broker().equity() or 10000.0
    risk_per_trade = equity * (config.RISK_PER_TRADE_PERCENT / 100.0)
    daily_limit = equity * (config.MAX_DAILY_LOSS_PERCENT / 100.0)

    say()
    say("  risk per trade      $%.2f  (%.1f%% of $%.0f)"
        % (risk_per_trade, config.RISK_PER_TRADE_PERCENT, equity))
    say("  daily loss limit    $%.2f  (%.1f%%)"
        % (daily_limit, config.MAX_DAILY_LOSS_PERCENT))
    say("  max positions       %d" % config.MAX_OPEN_POSITIONS)
    say("  max per group       %d" % MAX_POSITIONS_PER_GROUP)
    say()

    header = ("  %-8s %-10s %-9s %-12s %s"
              % ("thresh", "instruments", "positions", "at risk", "vs limit"))

    say(header)
    say("  " + "-" * 66)

    for threshold in (20, 25, 30, 40, 65):
        qualifying = [
            name for name, d in ranked
            if (d.get("score") or 0) >= threshold
        ]

        # Apply the per-group cap the way the scanner will.
        by_group = {}
        admitted = []

        for name in qualifying:
            group = config.INSTRUMENTS[name]["group"]
            used = by_group.get(group, 0)

            if used >= MAX_POSITIONS_PER_GROUP:
                continue

            if len(admitted) >= config.MAX_OPEN_POSITIONS:
                continue

            by_group[group] = used + 1
            admitted.append(name)

        at_risk = len(admitted) * risk_per_trade
        within = "yes" if at_risk <= daily_limit else "NO — EXCEEDS"

        say("  %-8s %-10s %-9s %-12s %s"
            % (threshold, len(qualifying), len(admitted),
               "$%.0f" % at_risk, within))

    say()
    say("  Positions at 20, by group:")
    say()

    at_20 = [
        name for name, d in ranked
        if (d.get("score") or 0) >= 20
    ]

    by_group = {}
    for name in at_20:
        by_group.setdefault(
            config.INSTRUMENTS[name]["group"], []
        ).append(name)

    for group, names in sorted(by_group.items()):
        say("    %-8s %s" % (group, ", ".join(names)))

    say()
    say("  NOTE  All of the above is from a RANGING market. The regime")
    say("  multiplier has already cut every score by 20% before it")
    say("  reaches the threshold, so a 29 here is the engine saying")
    say("  'this is the best setup available in a market with no trend'.")
    say()
    say("=" * 68)

    return 0


if __name__ == "__main__":
    sys.exit(main())