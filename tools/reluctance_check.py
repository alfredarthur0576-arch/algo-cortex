"""
Reluctance backtest check (reliability layer, item 5).

Flags any blocking rule that would have blocked more than
RELUCTANCE_FLAG_PCT (default 5%) of historical signals, for
owner approval. Sources, in order:

1. reports/GATE_AUDIT.txt - the historical gate funnel
   (candidates/refusals per blocking gate). NOTE: this audit
   is the OLD frozen checklist strategy on XAUUSD H1, kept as
   the historical record the check was specified against.
2. Today's live reluctance meter (data/reliability/), if it
   has recorded anything.

Exit code 1 when anything is flagged, 0 when clean, so the
check can be wired into reviews. Read-only; blocks nothing.

Usage: python tools/reluctance_check.py
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config
from core.reluctance import flag_overblocking

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUDIT_TXT = os.path.join(ROOT, "reports", "GATE_AUDIT.txt")


def parse_gate_audit(path=AUDIT_TXT):
    """(candidates, {gate: count}) from GATE_AUDIT.txt, or (0, {})."""
    try:
        text = open(path, encoding="utf-8", errors="ignore").read()
    except OSError:
        return 0, {}
    match = re.search(r"candidates evaluated\s*:\s*(\d+)", text)
    candidates = int(match.group(1)) if match else 0
    counts = {}
    in_blocking = False
    for line in text.splitlines():
        if line.startswith("BLOCKING GATE"):
            in_blocking = True
            continue
        if in_blocking:
            if not line.strip() or set(line.strip()) <= {"-", "="}:
                if counts:
                    break
                continue
            parts = line.split()
            if len(parts) >= 3 and parts[0].isupper():
                try:
                    counts[parts[0]] = int(parts[2])
                except ValueError:
                    pass
            elif counts:
                break
    return candidates, counts


def main():
    threshold = float(getattr(config, "RELUCTANCE_FLAG_PCT", 5.0))
    flagged_any = False

    candidates, counts = parse_gate_audit()
    print("Historical gate audit (reports/GATE_AUDIT.txt)")
    print("=" * 64)
    if candidates and counts:
        total_blocked = sum(counts.values())
        print("candidates evaluated : %d" % candidates)
        print("refusals attributed  : %d (%.1f%% of candidates)"
              % (total_blocked, total_blocked / candidates * 100))
        flagged = flag_overblocking(counts, candidates, threshold)
        flagged_gates = {f["gate"] for f in flagged}
        for gate, count in sorted(counts.items(), key=lambda kv: -kv[1]):
            share = count / candidates * 100
            mark = "  FLAGGED >%.0f%%" % threshold \
                if gate in flagged_gates else ""
            print("  %-22s %6d  %5.1f%%%s" % (gate, count, share, mark))
        if flagged:
            flagged_any = True
            print("\nFLAGGED for owner approval (historical audit):")
            for row in flagged:
                print("  %s blocked %.1f%% of candidates"
                      % (row["gate"], row["share_pct"]))
        else:
            print("\nNo historical gate exceeds %.0f%%." % threshold)
    else:
        print("  (no parseable GATE_AUDIT.txt found)")

    print()
    print("Live reluctance meter (today, UTC)")
    print("=" * 64)
    try:
        from core.reliability import get_reliability

        snapshot = get_reliability().meter.snapshot()
        print("signals=%s opened=%s blocked=%s (%.1f%%)"
              % (snapshot["signals"], snapshot["opened"],
                 snapshot["blocked_total"],
                 snapshot["blocked_pct_of_signals"]))
        if snapshot["flagged_over_threshold"]:
            flagged_any = True
            for row in snapshot["flagged_over_threshold"]:
                print("  FLAGGED %s: %s blocks (%.1f%%)"
                      % (row["gate"], row["count"], row["share_pct"]))
        elif snapshot["signals"]:
            print("  No live gate over %.0f%% today." % threshold)
        else:
            print("  (no live signals recorded yet today)")
    except Exception as error:
        print("  live meter unavailable: %s" % error)

    print()
    print("RESULT: %s" % ("FLAGGED - owner approval needed"
                           if flagged_any else "clean"))
    return 1 if flagged_any else 0


if __name__ == "__main__":
    sys.exit(main())
