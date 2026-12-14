"""
Practice checkpoint tool proofs: exit classification, stats,
plain 1.5x/2.0x same-entry simulation verdicts. Synthetic
rows/bars only - no files, no broker.

Run: python tests/test_practice_checkpoint.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from tools.practice_checkpoint import (
    _is_checkpoint_row, build_report, classify_exit, simulate_plain,
    stats_for)

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


def row(ticket, direction, entry, stop, target, exit_price, reason,
        net, r=None, mae_r=-0.4, mfe_r=0.9, entry_time=1000000):
    out = {
        "tag": "practice", "status": "closed", "ticket": ticket,
        "symbol": "XAUUSD", "direction": direction, "lots": 0.01,
        "entry_price": entry, "entry_time": entry_time,
        "stop": stop, "target": target,
        "mae_r": mae_r, "mfe_r": mfe_r, "mae_atr": -0.8,
        "mfe_atr": 1.8,
        "exit": {"price": exit_price, "time": entry_time + 7200,
                 "reason": reason, "net": net, "r": r},
    }
    return out


# --- classification -------------------------------------------------
check("manager single giveback classified",
      classify_exit(row(1, "BUY", 4000, 3980, 4040, 4006,
                        "expert close (MiG) (SINGLE EXIT (single "
                        "trailing giveback): net $6.00)", 6.0))
      == "single giveback")
check("hard $8 classified",
      classify_exit(row(2, "BUY", 4000, 3980, 4040, 4008,
                        "SINGLE EXIT (single hard close)", 8.5))
      == "hard $8 close")
check("basket target classified",
      classify_exit(row(3, "BUY", 4000, 3980, 4040, 4020,
                        "BASKET EXIT (basket profit target)", 3.3))
      == "basket $1 target")
check("weekend flatten classified",
      classify_exit(row(4, "SELL", 4000, 4020, 3960, 4010,
                        "PRACTICE WEEKEND FLATTEN (Friday 20:00 UTC "
                        "rule)", -10.0))
      == "weekend flatten")
check("untouched broker SL classified",
      classify_exit(row(5, "BUY", 4000, 3980, 4040, 3980,
                        "broker stop loss", -20.0))
      == "broker SL")
check("trailed stop exit classified BE/trail",
      classify_exit(row(6, "BUY", 4000, 3980, 4040, 4003,
                        "broker stop loss", 3.0))
      == "BE/trail stop")
check("audit reason wins over bare expert-close deal text",
      classify_exit({**row(8, "SELL", 4000, 4020, 3960, 3990,
                           "expert close (MiG)", 1.55),
                     "_audit_reason": "SINGLE EXIT (single trailing "
                                       "giveback): net $1.45"})
      == "single giveback")
check("broker TP classified",
      classify_exit(row(7, "SELL", 4000, 4020, 3960, 3960,
                        "broker take profit", 40.0))
      == "broker TP")


# --- stats ------------------------------------------------------------
rows = [
    row(11, "BUY", 4000, 3980, 4040, 4006, "SINGLE EXIT (single trailing giveback)", 6.0, r=0.3),
    row(12, "BUY", 4000, 3980, 4040, 3980, "broker stop loss", -20.0, r=-1.0),
    row(13, "SELL", 4000, 4020, 3960, 3960, "broker take profit", 40.0, r=2.0),
    row(14, "SELL", 4000, 4020, 3960, 4010, "broker stop loss", -10.0, r=-0.5),
]
st = stats_for(rows)
check("win rate 50%", st["win_rate_pct"] == 50.0, str(st))
check("avg win/loss $", st["avg_win_usd"] == 23.0
      and st["avg_loss_usd"] == 15.0, str(st))
check("PF = 46/30", st["profit_factor"] == round(46 / 30, 3), str(st))
check("total net $16", st["total_net_usd"] == 16.0, str(st))
check("breakeven win rate from actual avgs = 15/38",
      st["breakeven_win_rate_pct"] == round(15 / 38 * 100, 2), str(st))
check("avg R present", st["avg_r"] == round((0.3 - 1.0 + 2.0 - 0.5) / 4, 3),
      str(st))


# --- plain simulation ---------------------------------------------------
# BUY entry 4000 stop 3980 target 4040. Bars after entry_time.
bars_tp = [
    {"time": 1000100, "open": 4001, "high": 4005, "low": 3995,
     "close": 4004},
    {"time": 1001000, "open": 4004, "high": 4045, "low": 4002,
     "close": 4042},
]
bars_sl = [
    {"time": 1000100, "open": 4001, "high": 4005, "low": 3979,
     "close": 3985},
]
bars_both = [
    {"time": 1000100, "open": 4001, "high": 4045, "low": 3979,
     "close": 4000},
]
buy_row = row(21, "BUY", 4000, 3980, 4040, 4008,
              "SINGLE EXIT (single hard close)", 8.0, r=0.4)
sim_tp = simulate_plain(buy_row, bars_tp)
check("plain sim reaches TP (+2R, +$40 at 0.01)",
      sim_tp["resolved"] and sim_tp["exit"] == "TP"
      and sim_tp["net"] == 40.0 and sim_tp["r"] == 2.0, str(sim_tp))
sim_sl = simulate_plain(buy_row, bars_sl)
check("plain sim reaches SL first (-1R)",
      sim_sl["resolved"] and sim_sl["exit"] == "SL"
      and sim_sl["net"] == -20.0, str(sim_sl))
sim_both = simulate_plain(buy_row, bars_both)
check("same-bar double touch resolves to SL (pessimistic)",
      sim_both["exit"] == "SL", str(sim_both))

report = build_report([buy_row], bars_tp)
check("preliminary status below 30 closed trades",
      report["status"].startswith("PRELIMINARY"), report["status"])
check("verdict: management hurting vs plain TP hold (+8 vs +40)",
      report["comparison_plain_1p5_2p0"]["verdict"] == "HURTING"
      and report["verdict"] is not None, str(report["verdict"]))

win_row = row(22, "BUY", 4000, 3980, 4040, 4040,
              "broker take profit", 40.0, r=2.0)
report2 = build_report([win_row], bars_tp)
check("verdict: identical plain outcome is NEUTRAL",
      report2["comparison_plain_1p5_2p0"]["verdict"]
      == "NEUTRAL (identical net)", str(report2["comparison_plain_1p5_2p0"]))


# --- owner_close exclusion ----------------------------------------------
_oc = row(31, "SELL", 4000, 4020, 3960, 4010,
          "owner_close: owner decision market close", -6.44)
check("owner_close reason excluded from checkpoint population",
      _is_checkpoint_row(_oc) is False)
_oc2 = row(32, "SELL", 4000, 4020, 3960, 4010, "broker stop loss", -6.44)
_oc2["tag"] = "owner_close"
check("owner_close tag excluded from checkpoint population",
      _is_checkpoint_row(_oc2) is False)
_ok_row = row(33, "SELL", 4000, 4020, 3960, 4010, "broker stop loss", -6.44)
check("ordinary closed practice row stays in the population",
      _is_checkpoint_row(_ok_row) is True)


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
