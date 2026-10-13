"""
Confirm the journal captures every field the brief requires.

Opens a throwaway paper position through the real signal path so the
records are produced by production code rather than by hand, then
checks the fields the user listed are present in them.

Run: python tools\verify_journal.py
"""

import io
import sys
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from paper import journal
from paper.broker import PaperBroker

REQUIRED_ENTRY = [
    "entry", "score", "final_score", "direction", "lots",
    "stop_loss", "take_profit", "support", "resistance",
    "entry_reason",
]

REQUIRED_EXIT = [
    "exit", "exit_reason", "profit", "r_multiple",
]

REQUIRED_REJECT = ["decision", "score", "all_reasons"]


def main():
    say = print

    say("=" * 76)
    say("JOURNAL FIELD COVERAGE")
    say("=" * 76)

    # Build a signal-shaped record and a position, the way the real
    # call site does.
    signal = {
        "canonical": "XAUUSD",
        "label": "Gold",
        "broker_symbol": "XAUUSDz",
        "direction": "BUY",
        "score": 27.5,
        "base_score": 31.0,
        "timeframe_grade": {
            "band": "PARTIAL",
            "reason": "22% of the directional weight is against.",
        },
        "lots": 0.2,
        "entry": 4140.10,
        "mid": 4138.5,
        "stop_loss": 4132.0,
        "take_profit": 4148.2,
        "reward_risk": 1.5,
        "signal_id": "VERIFY",
        "reasons": [
            "Learned adjustment down to 27.",
            "Score 27 is above the 20 threshold.",
        ],
        "patterns": ["HAMMER", "BULLISH HARAMI"],
        "plan": {
            "stop_pips": 81.0,
            "take_profit_pips": 121.0,
            "sizing": {"capped": True, "actual_risk": 16.2},
        },
    }

    analysis = {
        "label": "Gold",
        "group": "metals",
        "key_levels": {
            "support": {"price": 4128.4},
            "resistance": {"price": 4146.9},
        },
    }

    broker = PaperBroker(10000.0)

    position = broker.open_position(
        canonical="XAUUSD", direction="BUY", lots=0.9,
        mid_price=4138.5, stop_loss=4132.0, take_profit=4148.2,
        pattern_names=["HAMMER"],
    )

    say()
    say("  lot cap in force at the broker: %.2f (ordered 0.90)"
        % position.lots)

    journal.entry(signal, analysis, position,
                  {"decision": "OPENED", "reason": "verify"})

    broker.update("XAUUSD", 4148.2)

    record = broker.closed[-1] if broker.closed else None

    if record:
        journal.exit(record, note="verify")

    journal.rejected(
        "BTCUSD",
        {"label": "Bitcoin", "group": "crypto",
         "key_levels": {"support": {"price": 82000},
                        "resistance": {"price": 82500}}},
        {
            "bias": "BEARISH",
            "score": 12.0,
            "base_score": 13.5,
            "timeframe_grade": {"band": "PARTIAL"},
            "direction": "SELL",
            "reasons": [
                "Learned adjustment down to 12.",
                "Market reads as ranging so conviction is reduced.",
                "Score 12 is below the 20 threshold.",
            ],
        },
        "WAIT",
        extra={"skipped": "Score below threshold"},
    )

    records = journal.read(limit=10)

    entry = next((r for r in records if r["type"] == "ENTRY"), None)
    exit_ = next((r for r in records if r["type"] == "EXIT"), None)
    reject = next((r for r in records if r["type"] == "REJECTED"), None)

    ok = True

    for label, required, record in (
        ("ENTRY", REQUIRED_ENTRY, entry),
        ("EXIT", REQUIRED_EXIT, exit_),
        ("REJECTED", REQUIRED_REJECT, reject),
    ):
        say()
        say("  %s record" % label)

        if record is None:
            say("    FAIL  no %s record was written" % label)
            ok = False
            continue

        for field in required:
            present = (
                field in record and record[field] is not None
            )

            if not present:
                ok = False

            value = record.get(field)

            if isinstance(value, str) and len(value) > 40:
                value = value[:40] + "..."

            say("    %-4s %-16s %s"
                % ("OK" if present else "MISS", field, value))

    say()
    say("=" * 76)
    say("  score vs final_score, both preserved: entry %s vs %s"
        % (entry.get("score"), entry.get("final_score")))
    say("=" * 76)

    say()
    say("  VERDICT:", "ALL FIELDS PRESENT" if ok else "GAPS FOUND")

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())