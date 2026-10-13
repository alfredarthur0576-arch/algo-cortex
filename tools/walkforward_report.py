"""
Run the walk-forward evaluation and print it.

Read-only. Reads candles, simulates, places nothing.

Run:  python tools/walkforward_report.py
"""

import datetime as dt
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import config
from backtest import walkforward as wf


def when(epoch):
    if not isinstance(epoch, (int, float)):
        return str(epoch)

    return dt.datetime.fromtimestamp(
        epoch, dt.timezone.utc
    ).strftime("%Y-%m-%d")


def rule(title):
    print()
    print("=" * 78)
    print(title)
    print("=" * 78)


def row(label, result):
    print()
    print(f"  {label}")
    print(f"    {when(result['from'])} -> {when(result['to'])}  "
          f"({result['bars']} bars)")
    print(f"    trades {result['trades']:<5} "
          f"win {result['win_rate']:<6} "
          f"PF {str(result['profit_factor']):<6} "
          f"expect {result['expectancy']:<8} "
          f"net {result['net_profit']:<10} "
          f"DD {result['max_drawdown']}")

    exits = result.get("exits") or {}

    if exits.get("count"):
        print(f"    MFE in R: mean {exits['mean_mfe_r']}  "
              f"median {exits['median_mfe_r']}  "
              f"reached {config.PROFIT_TAKE_MIN_R}R: "
              f"{exits['reached_half_r']}/{exits['count']}  "
              f"reached {config.MIN_REWARD_RISK}R: "
              f"{exits['reached_target_r']}/{exits['count']}")

        print(f"    mean give-back: {exits['mean_given_back_pips']} pips")

        for note in exits.get("notes") or []:
            print(f"    NOTE: {note}")

    censored = result.get("censored") or {}

    if censored.get("count"):
        print(f"    censored (open at end, excluded): "
              f"{censored['count']}  unrealised "
              f"{censored['unrealised_at_end']}")

    by_reason = result.get("by_reason") or []

    if by_reason:
        print("    exits by reason: " + ", ".join(
            f"{r['reason']} n={r['count']} net={r['net']}"
            for r in by_reason
        ))


print()
print("ALgO-CORTEX  -  WALK-FORWARD EVALUATION, XAUUSD")
print()
print(f"  MIN_SIGNAL_SCORE       : {config.MIN_SIGNAL_SCORE} (shipped)")
print(f"  MIN_REWARD_RISK        : {config.MIN_REWARD_RISK}")
print(f"  RISK_PER_TRADE_PERCENT : {config.RISK_PER_TRADE_PERCENT}")
print(f"  MAX_DAILY_LOSS_PERCENT : {config.MAX_DAILY_LOSS_PERCENT}")
print(f"  PROFIT_TAKE_MIN_R      : {config.PROFIT_TAKE_MIN_R}")
print("  MT5_ENABLED            :", config.MT5_ENABLED)

TIMEFRAME = sys.argv[1] if len(sys.argv) > 1 else "H1"

rule(f"WALK-FORWARD, {TIMEFRAME}, FINAL 25% HELD BACK UNTOUCHED")

outcome = wf.full_evaluation("XAUUSD", TIMEFRAME, final_fraction=0.25,
                             folds=4)

if outcome.get("error"):
    print("  ERROR:", outcome["error"])
    raise SystemExit(1)

history = outcome.get("history") or {}

print()
print("  HISTORY (validated before use)")
print(f"    source      : {history.get('source')}")
print(f"    bars        : {outcome['bars_total']}")
print(f"    from        : {when(outcome['history_from'])}")
print(f"    to          : {when(outcome['history_to'])}")
print(f"    span        : {history.get('span_days')} days")
print(f"    valid       : {history.get('valid')}")

development = outcome["development"]

rule("DEVELOPMENT PERIOD  (everything below may be looked at)")

print()
print(f"  {when(development['from'])} -> {when(development['to'])}  "
      f"({development['bars']} bars)")

for fold in (development["walk_forward"].get("folds") or []):
    if fold.get("error"):
        print(f"    fold error: {fold['error']}")
        continue

    row(f"FOLD: {fold['label']}", fold)

aggregate = (development["walk_forward"].get("aggregate") or {})

rule("DEVELOPMENT AGGREGATE")

print()
for key in ("folds", "trades", "profitable_folds", "consistency",
            "mean_expectancy", "worst_expectancy", "best_expectancy",
            "mean_profit_factor", "worst_fold", "best_fold"):
    if key in aggregate:
        print(f"  {key:22}: {aggregate[key]}")

final = outcome["final_test"]

rule("FINAL TEST PERIOD  (never tuned on, evaluated once)")

print()
print(f"  Declared before any evaluation ran, and read exactly once.")
print(f"  {when(final['from'])} -> {when(final['to'])}  "
      f"({final['bars']} bars)")

row("FINAL TEST", final["result"])

costs = final["result"].get("costs") or {}

rule("COSTS, ALREADY INCLUDED IN EVERY FIGURE ABOVE")

print()
print(f"  spread per fill    : {costs.get('spread_pips')} pips")
print(f"  slippage each side : {costs.get('slippage_pips_each_side')} pips")
print(f"  round trip         : {costs.get('round_trip_pips')} pips")

verdict = outcome["verdict"]

rule("VERDICT")

print()
print(f"  EDGE DEMONSTRATED: "
      f"{'YES' if verdict.get('edge_demonstrated') else 'NO'}")

print()
print(f"  {verdict.get('summary')}")

for reason in verdict.get("reasons") or []:
    print(f"    - {reason}")

print()