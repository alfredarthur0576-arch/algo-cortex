"""
Paper monitoring for XAUUSD. Observation only.

Reads market data, runs the real analysis and the real entry gates, and
records what they decided. It does NOT trade:

  - no order is ever constructed or submitted
  - no broker backend is instantiated
  - no position, paper or otherwise, is opened
  - the arm gate is never touched
  - no setting is written

Every pass and every refusal is appended to a JSONL log so the record
can be read after the fact without trusting this script's summary.

Usage:
    python tools/paper_monitor.py --passes 20 --interval 60
    python tools/paper_monitor.py --report
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from data import fetcher, history_feed
from paper import parity

CANONICAL = "XAUUSD"
LOG_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs"
)
LOG_PATH = os.path.join(LOG_DIR, "paper_monitor.jsonl")
os.makedirs(LOG_DIR, exist_ok=True)


# ============================================================
# THE SAFETY ASSERTIONS
# ============================================================

def assert_safe_to_observe():
    """
    Refuse to run unless the system is in a state where observing it
    cannot lead to an order.

    This is checked at every start, not once at import, so a config
    edited while a previous run was going is caught rather than
    inherited.
    """
    problems = []

    if config.MT5_ENABLED:
        problems.append("MT5_ENABLED is True")

    if getattr(config, "ALLOW_LIVE_ACCOUNT", False):
        problems.append("ALLOW_LIVE_ACCOUNT is True")

    if getattr(config, "ALLOW_CONTEST_ACCOUNT", False):
        problems.append("ALLOW_CONTEST_ACCOUNT is True")

    try:
        from providers.platform_gate import may_submit_live_order

        allowed, _, code, _ = may_submit_live_order()
        if allowed:
            problems.append(
                "may_submit_live_order() returned True (%s)" % code
            )
    except Exception as exc:
        problems.append(
            "could not confirm the live gate: %s: %s"
            % (type(exc).__name__, exc)
        )

    return problems


# ============================================================
# ONE OBSERVATION PASS
# ============================================================

def observe_once(log=True):
    """
    One pass: fetch, analyse, apply the production gates, record.

    Returns a dict describing the pass. `decision` is what production
    would have decided; nothing acts on it.
    """
    started = time.time()

    bundle = fetcher.full_instrument(CANONICAL, config.SCAN_TIMEFRAMES)

    if bundle.get("error"):
        return {
            "at": datetime.now(timezone.utc).isoformat(),
            "decision": "DATA_ERROR",
            "detail": bundle["error"],
        }

    candles = bundle.get("candles") or {}
    quote = bundle.get("quote") or {}

    missing = [
        tf for tf in config.SCAN_TIMEFRAMES if not candles.get(tf)
    ]

    analysis = parity.build_analysis(
        candles, int(started), CANONICAL, quote=quote,
        timeframes=list(config.SCAN_TIMEFRAMES),
    )

    decision = parity.decide(
        analysis, CANONICAL,
        score_threshold=config.MIN_SIGNAL_SCORE,
        quote=quote,
        when=int(started),
    )

    overall = analysis.get("overall") or {}
    health = analysis.get("timeframe_health") or {}

    # parity.decide() reports its refusals in `reasons` (a list); there
    # is no single `reason` key. Reading `reason` returned None, and
    # the log then reported every rejection as "(none recorded)" -
    # which is exactly the kind of blank that makes a monitoring log
    # worthless after the fact.
    reasons = decision.get("reasons") or []
    if isinstance(reasons, str):
        reasons = [reasons]

    try:
        from core import session as session_module
        market_open, session_note = session_module.is_market_open(
            CANONICAL
        )
    except Exception:
        market_open, session_note = None, "session state unavailable"

    record = {
        "at": datetime.now(timezone.utc).isoformat(),
        "symbol": bundle.get("broker_symbol"),
        "bid": quote.get("bid"),
        "ask": quote.get("ask"),
        "spread_points": quote.get("spread_points"),
        "market_open": market_open,
        "session_note": session_note,
        "decision": "SIGNAL" if decision.get("ok") else "NO TRADE",
        "engine_decision": decision.get("decision"),
        "reason": reasons[0] if reasons else None,
        "reasons": reasons,
        "bias": overall.get("bias"),
        "score": overall.get("score"),
        "agreement": overall.get("agreement"),
        "conflicting": overall.get("conflicting"),
        "context_timeframes": overall.get("context_timeframes"),
        "regime": decision.get("regime"),
        "contributions": {
            tf: (d or {}).get("contribution")
            for tf, d in (overall.get("timeframe_bias") or {}).items()
        },
        "freshness": {
            tf: {
                "bars": (h or {}).get("bars"),
                "age_minutes": (h or {}).get("age_minutes"),
                "stale": (h or {}).get("stale"),
            }
            for tf, h in health.items()
        },
        "missing_timeframes": missing,
        "plan": {
            k: decision.get(k)
            for k in ("direction", "entry", "stop_loss", "take_profit",
                      "risk_reward", "lots")
        },
    }

    if log:
        with open(LOG_PATH, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")

    return record


# ============================================================
# REPORTING
# ============================================================

def report():
    if not os.path.exists(LOG_PATH):
        print("No log yet at %s" % LOG_PATH)
        return

    rows = []
    with open(LOG_PATH, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except Exception:
                    pass

    print("=" * 74)
    print("PAPER MONITOR LOG  %s" % LOG_PATH)
    print("=" * 74)
    print("  passes recorded : %d" % len(rows))

    if not rows:
        return

    print("  from           : %s" % rows[0]["at"])
    print("  to             : %s" % rows[-1]["at"])

    signals = [r for r in rows if r.get("decision") == "SIGNAL"]
    print()
    print("  SIGNALS        : %d" % len(signals))

    reasons = Counter()
    for r in rows:
        if r.get("decision") != "SIGNAL":
            reasons[r.get("reason") or "(none recorded)"] += 1

    if reasons:
        print()
        print("  REJECTIONS BY REASON")
        total = sum(reasons.values())
        for reason, n in reasons.most_common():
            print("    %-52s %5d  %5.1f%%"
                  % (str(reason)[:52], n, 100.0 * n / max(1, total)))

    closed = [r for r in rows if r.get("market_open") is False]
    if closed:
        print()
        print("  MARKET CLOSED ON %d of %d passes" % (len(closed), len(rows)))
        print("    %s" % closed[0].get("session_note"))
        print("    Signals are refused while closed, by design.")

    spreads = [r.get("spread_points") for r in rows
               if r.get("spread_points") is not None]
    if spreads:
        print()
        print("  spread points  : min %s  median %s  max %s"
              % (min(spreads), sorted(spreads)[len(spreads) // 2],
                 max(spreads)))

    stale = [
        tf for r in rows
        for tf, h in (r.get("freshness") or {}).items()
        if (h or {}).get("stale")
    ]
    if stale:
        print()
        print("  STALE TIMEFRAME OCCURRENCES")
        for tf, n in Counter(stale).most_common():
            print("    %-10s %d" % (tf, n))

    print()
    print("  Reminder: a logged SIGNAL is what the gates would have done.")
    print("  Nothing was ordered. edge_demonstrated remains False.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--passes", type=int, default=0,
                    help="how many observation passes to run")
    ap.add_argument("--interval", type=int, default=60,
                    help="seconds between passes")
    ap.add_argument("--report", action="store_true",
                    help="summarise the existing log and exit")
    args = ap.parse_args()

    if args.report:
        report()
        return

    problems = assert_safe_to_observe()
    if problems:
        print("REFUSING TO MONITOR. Not safe to observe:")
        for p in problems:
            print("  - %s" % p)
        sys.exit(1)

    print("Paper monitoring: observation only.")
    print("  MT5_ENABLED=%s  live=%s  contest=%s"
          % (config.MT5_ENABLED, config.ALLOW_LIVE_ACCOUNT,
             config.ALLOW_CONTEST_ACCOUNT))
    print("  logging to %s" % LOG_PATH)
    print("  passes=%d interval=%ds" % (args.passes, args.interval))
    print()

    for i in range(1, args.passes + 1):
        # Re-checked every pass, not just at start.
        problems = assert_safe_to_observe()
        if problems:
            print("STOPPING: %s" % "; ".join(problems))
            break

        try:
            r = observe_once()
            print("[%3d/%d] %s  %-9s %-46s score=%-6s spread=%s"
                  % (i, args.passes, r["at"][11:19], r.get("decision"),
                     str(r.get("reason") or "")[:46], r.get("score"),
                     r.get("spread_points")))
        except Exception as exc:
            print("[%3d/%d] ERROR %s: %s"
                  % (i, args.passes, type(exc).__name__, exc))

        if i < args.passes:
            time.sleep(args.interval)

    print()
    report()


if __name__ == "__main__":
    main()
