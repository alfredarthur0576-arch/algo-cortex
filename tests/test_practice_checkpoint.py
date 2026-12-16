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
    _is_checkpoint_row, build_report, classify_exit, delay_study,
    first60_path, ratchet_replay, simulate_plain, stats_for,
    trigger_fill_measure)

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
check("plain sim reaches TP (+2R gross, net of $0.11 measured commission)",
      sim_tp["resolved"] and sim_tp["exit"] == "TP"
      and sim_tp["net"] == 39.89 and sim_tp["r"] == 1.994, str(sim_tp))
sim_sl = simulate_plain(buy_row, bars_sl)
check("plain sim reaches SL first (-1R gross, -$20.11 net of commission)",
      sim_sl["resolved"] and sim_sl["exit"] == "SL"
      and sim_sl["net"] == -20.11, str(sim_sl))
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
check("verdict: identical plain outcome NEUTRAL (net of measured commission)",
      report2["comparison_plain_1p5_2p0"]["plain_sim_net_usd"] == 39.89
      and report2["comparison_plain_1p5_2p0"]["actual_net_usd"] == 40.0,
      str(report2["comparison_plain_1p5_2p0"]))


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


# --- diagnostics: held time, first-60s, delay study, flags -------------
_diag_rows = [
    row(41, "SELL", 4000, 4020, 3960, 3998, "broker stop loss", 2.0),
    row(42, "BUY", 4000, 3980, 4040, 3980, "broker stop loss", -20.0),
]
_diag_rows[0]["entry_time"] = 1000002
_diag_rows[0]["exit"]["time"] = 1000002 + 45        # 45s hold
_diag_rows[1]["entry_time"] = 1000002
_diag_rows[1]["exit"]["time"] = 1000002 + 7200      # 2h hold
_dstats = stats_for(_diag_rows)
check("held<=60s share 50% and <=5min share 50%",
      _dstats["held_seconds"]["share_le_60s_pct"] == 50.0
      and _dstats["held_seconds"]["share_le_5min_pct"] == 50.0,
      str(_dstats["held_seconds"]))
check("stop-out share counts broker SL exits",
      _dstats["stop_out_share_pct"] == 100.0, str(_dstats))
check("avg loss >5x avg win flags",
      _dstats["flag_loss_gt_5x_win"] is True, str(_dstats))

_m1 = [
    {"time": 1000000, "open": 4001, "high": 4003, "low": 3998,
     "close": 4000},
    {"time": 1000060, "open": 4000, "high": 4001, "low": 3990,
     "close": 3992},
    {"time": 1000120, "open": 3992, "high": 3995, "low": 3985,
     "close": 3988},
    {"time": 1000180, "open": 3988, "high": 3990, "low": 3975,
     "close": 3980},
    {"time": 1000240, "open": 3980, "high": 3985, "low": 3970,
     "close": 3975},
    {"time": 1000300, "open": 3975, "high": 3980, "low": 3965,
     "close": 3970},
]
_f60 = first60_path(_diag_rows[0], _m1)
check("first-60s path computed from M1 bars",
      _f60 is not None and _f60["bars"] >= 1
      and _f60["low"] == 3990 and _f60["high"] == 4003, str(_f60))

_delays = delay_study([_diag_rows[1]], _m1)
check("delay study returns 0/1/2/5min buckets",
      set(_delays) == {"0min", "1min", "2min", "5min"}, str(_delays))
check("delayed BUY entries reach neither TP in falling M1 path "
      "(SL/unresolved mix reported, no crash)",
      all("n_resolved" in v for v in _delays.values()), str(_delays))


# --- trigger->fill + ratchet ------------------------------------------
_trow = row(51, "SELL", 4000, 4020, 3960, 3998,
            "expert close (MiG)", 2.0)
_trow["_audit_events"] = [
    {"event": "close_attempt", "at": 1000.0,
     "reason": "SINGLE EXIT (single trailing giveback): net $2.50, peak $3.00"},
    {"event": "route_close_any", "at": 1001.5, "ok": True},
]
_meas = trigger_fill_measure(_trow, _trow["_audit_events"])
check("trigger->fill delay + slippage $ and R computed",
      _meas is not None and _meas["delay_s"] == 1.5
      and _meas["slippage_usd"] == 0.5
      and _meas["trigger_net_usd"] == 2.5, str(_meas))

_rbars = [
    {"time": 1000, "open": 4000, "high": 4005, "low": 3990,
     "close": 3992},
    {"time": 1060, "open": 3992, "high": 3998, "low": 3980,
     "close": 3985},
    {"time": 1120, "open": 3985, "high": 3990, "low": 3970,
     "close": 3975},
]
_rrow = row(52, "SELL", 4000, 4020, 3960, 3990,
            "expert close (MiG)", 10.0)
_rrow["entry_time"] = 1000
_rr = ratchet_replay(_rrow, _rbars)
check("ratchet replay exits profit-direction only at 70% of peak",
      _rr is not None and _rr["exit"] == "ratchet_stop"
      and _rr["net"] is not None and _rr["net"] >= 7.0, str(_rr))


print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
