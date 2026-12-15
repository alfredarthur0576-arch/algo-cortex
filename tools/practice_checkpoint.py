"""
Practice Mode checkpoint report (owner follow-up 2026-12-14).

After 30 closed practice trades (runs any time; below 30 the
verdict is labelled PRELIMINARY): win rate, average win/loss
$, profit factor, average R, exit-reason shares, net P/L
after costs, MAE/MFE distribution, break-even win rate from
the actual average win/loss, and a same-entries simulation:
what plain 1.5x/2.0x ATR broker stop/target (no BE/trail, no
fast-basket exits) would have made on the identical fills,
bar by bar (M15 history; same-bar double touch resolves to
the stop first - pessimistic). States plainly whether the
fast-basket/BE-trail management is helping or hurting.

Read-only. Sources: data/trade_reviews.json (practice rows),
data/mt5_route/ledger.json (spread points per ticket),
data/history (data.history.read_rows) for the simulation.

Run: python tools/practice_checkpoint.py [--json]
"""

import argparse
import json
import os
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config

CHECKPOINT_N = 30
SIM_HORIZON_SECONDS = 45 * 86400


def _contract(canonical="XAUUSD"):
    spec = config.INSTRUMENTS.get(canonical) or {}
    return float(spec.get("contract") or 100.0)


def _commission_per_lot(canonical="XAUUSD"):
    table = getattr(config, "COMMISSION_PER_LOT_USD", {}) or {}
    return float(table.get(canonical, 0.0) or 0.0)


def classify_exit(row):
    """Exit-reason bucket for one closed practice review row."""
    # Manager closes land in deal history as a bare "expert
    # close" (the close reason is not carried in the deal
    # comment), so the audit trail's practice_action reason
    # for this ticket - loaded by load_rows() - wins when
    # present.
    reason = str(row.get("_audit_reason")
                 or ((row.get("exit") or {}).get("reason") or ""))
    text = reason.lower()
    if "weekend flatten" in text:
        return "weekend flatten"
    if "single hard close" in text:
        return "hard $8 close"
    if "single trailing giveback" in text or "single exit" in text:
        return "single giveback"
    if "basket profit target" in text:
        return "basket $1 target"
    if "basket trailing accept" in text:
        return "basket trailing accept ($0.70)"
    if "basket exit" in text:
        return "basket $1 (other)"
    if "take profit" in text:
        return "broker TP"
    if "stop loss" in text or "stop-out" in text or "stop out" in text:
        entry = float(row.get("entry_price") or 0)
        stop = float(row.get("stop") or 0)
        exit_price = float((row.get("exit") or {}).get("price") or 0)
        risk_dist = abs(entry - stop)
        if entry > 0 and stop > 0 and exit_price > 0 and risk_dist > 0:
            moved = (0.05 * risk_dist)
            if str(row.get("direction") or "").upper() == "BUY" \
                    and exit_price > stop + moved:
                return "BE/trail stop"
            if str(row.get("direction") or "").upper() != "BUY" \
                    and exit_price < stop - moved:
                return "BE/trail stop"
        return "broker SL"
    return "other"


def _r_of(row):
    exit_row = row.get("exit") or {}
    if exit_row.get("r") is not None:
        return float(exit_row["r"])
    entry = float(row.get("entry_price") or 0)
    stop = float(row.get("stop") or 0)
    net = exit_row.get("net")
    if entry > 0 and stop > 0 and net is not None:
        risk_usd = (abs(entry - stop) * _contract(row.get("symbol"))
                    * float(row.get("lots") or 0.01))
        if risk_usd > 0:
            return float(net) / risk_usd
    return None


def _percentile(values, pct):
    if not values:
        return None
    ordered = sorted(values)
    rank = min(len(ordered) - 1,
               max(0, int(round(pct / 100.0 * (len(ordered) - 1)))))
    return round(float(ordered[rank]), 3)


def held_seconds(row):
    exit_row = row.get("exit") or {}
    try:
        return float(exit_row.get("time")) - float(
            row.get("entry_time") or 0)
    except (TypeError, ValueError):
        return None


def first60_path(row, m1_bars):
    """Bar-based price path over [entry, entry+60s] from M1 bars."""
    if not m1_bars:
        return None
    entry_time = float(row.get("entry_time") or 0)
    entry = float(row.get("entry_price") or 0)
    if entry_time <= 0 or entry <= 0:
        return None
    window = [b for b in m1_bars
              if float(b.get("time") or 0) + 60 >= entry_time
              and float(b.get("time") or 0) <= entry_time + 60]
    if not window:
        return None
    buy = str(row.get("direction") or "").upper() == "BUY"
    risk_dist = abs(entry - float(row.get("stop") or entry)) or None
    lo = min(float(b["low"]) for b in window)
    hi = max(float(b["high"]) for b in window)
    last_close = float(window[-1].get("close") or entry)
    if buy:
        adverse = entry - lo
        favourable = hi - entry
    else:
        adverse = hi - entry
        favourable = entry - lo
    return {
        "bars": len(window),
        "low": lo, "high": hi, "last_close": last_close,
        "adverse_R_60s": (round(adverse / risk_dist, 3)
                          if risk_dist else None),
        "favourable_R_60s": (round(favourable / risk_dist, 3)
                             if risk_dist else None),
        "close_move_R_60s": (round(
            ((last_close - entry) if buy else (entry - last_close))
            / risk_dist, 3) if risk_dist else None),
    }


def delay_study(rows, m1_bars):
    """
    What-if (proposal only): same entries delayed 1/2/5 minutes
    after the H1 close, plain 1.5x/2.0x exits, M1 path. Entry
    price = open of the M1 bar starting at close+delay, where
    close = the minute floor of the original entry_time
    (fills land ~2s after the close). Original risk/reward
    distances are preserved around the delayed entry.
    """
    out = {}
    if not m1_bars:
        return out
    by_time = {int(b["time"]): b for b in m1_bars}
    for delay in (0, 60, 120, 300):
        nets, rs, exits = [], [], {}
        for row in rows:
            entry_time = float(row.get("entry_time") or 0)
            close_time = int(entry_time // 60) * 60
            bar = by_time.get(close_time + delay)
            if bar is None:
                continue
            delayed_entry = float(bar.get("open") or 0)
            if delayed_entry <= 0:
                continue
            orig_entry = float(row.get("entry_price") or 0)
            risk_dist = abs(orig_entry - float(row.get("stop") or 0))
            reward_dist = abs(float(row.get("target") or 0)
                              - orig_entry)
            if risk_dist <= 0 or reward_dist <= 0:
                continue
            buy = str(row.get("direction") or "").upper() == "BUY"
            shifted = dict(row)
            shifted["entry_price"] = delayed_entry
            shifted["entry_time"] = close_time + delay + 1
            shifted["stop"] = (delayed_entry - risk_dist if buy
                               else delayed_entry + risk_dist)
            shifted["target"] = (delayed_entry + reward_dist if buy
                                 else delayed_entry - reward_dist)
            sim = simulate_plain(shifted, m1_bars, span_seconds=60)
            if sim is None:
                continue
            exits[sim["exit"]] = exits.get(sim["exit"], 0) + 1
            if sim.get("resolved"):
                nets.append(sim["net"])
                if sim.get("r") is not None:
                    rs.append(sim["r"])
        out[str(delay // 60) + "min"] = {
            "n_resolved": len(nets),
            "avg_net_usd": (round(sum(nets) / len(nets), 2)
                            if nets else None),
            "total_net_usd": round(sum(nets), 2),
            "avg_r": (round(sum(rs) / len(rs), 3) if rs else None),
            "exit_mix": exits,
        }
    return out


def stats_for(rows):
    nets = [float((r.get("exit") or {}).get("net") or 0) for r in rows]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    rs = [v for v in (_r_of(r) for r in rows) if v is not None]
    avg_win = round(statistics.fmean(wins), 2) if wins else 0.0
    avg_loss = round(abs(statistics.fmean(losses)), 2) if losses else 0.0
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    if gross_loss == 0:
        pf = "inf (no losses)" if gross_win > 0 else None
    else:
        pf = round(gross_win / gross_loss, 3)
    breakeven = None
    if avg_win > 0 and avg_loss > 0:
        breakeven = round(avg_loss / (avg_win + avg_loss) * 100.0, 2)
    mae_r = [float(r["mae_r"]) for r in rows if r.get("mae_r") is not None]
    mfe_r = [float(r["mfe_r"]) for r in rows if r.get("mfe_r") is not None]
    mae_atr = [float(r["mae_atr"]) for r in rows
               if r.get("mae_atr") is not None]
    mfe_atr = [float(r["mfe_atr"]) for r in rows
               if r.get("mfe_atr") is not None]
    buckets = {}
    for row in rows:
        bucket = classify_exit(row)
        buckets[bucket] = buckets.get(bucket, 0) + 1
    held = sorted(v for v in (held_seconds(r) for r in rows)
                  if v is not None)
    stop_outs = buckets.get("broker SL", 0) \
        + buckets.get("BE/trail stop", 0)
    return {
        "n": len(rows),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": (round(len(wins) / len(rows) * 100.0, 2)
                         if rows else None),
        "avg_win_usd": avg_win,
        "avg_loss_usd": avg_loss,
        "profit_factor": pf,
        "avg_r": (round(statistics.fmean(rs), 3) if rs else None),
        "total_net_usd": round(sum(nets), 2),
        "breakeven_win_rate_pct": breakeven,
        "exit_buckets": buckets,
        "mae_r": {"p10": _percentile(mae_r, 10),
                  "p50": _percentile(mae_r, 50),
                  "p90": _percentile(mae_r, 90), "n": len(mae_r)},
        "mfe_r": {"p10": _percentile(mfe_r, 10),
                  "p50": _percentile(mfe_r, 50),
                  "p90": _percentile(mfe_r, 90), "n": len(mfe_r)},
        "mae_atr_p50": _percentile(mae_atr, 50),
        "mfe_atr_p50": _percentile(mfe_atr, 50),
        "held_seconds": {
            "n": len(held),
            "min": round(held[0], 1) if held else None,
            "p50": _percentile(held, 50),
            "p90": _percentile(held, 90),
            "max": round(held[-1], 1) if held else None,
            "share_le_60s_pct": (round(
                sum(1 for v in held if v <= 60) / len(held) * 100.0, 2)
                if held else None),
            "share_le_5min_pct": (round(
                sum(1 for v in held if v <= 300) / len(held) * 100.0, 2)
                if held else None),
            "buckets": {
                "<60s": sum(1 for v in held if v < 60),
                "1-5min": sum(1 for v in held if 60 <= v < 300),
                "5-60min": sum(1 for v in held if 300 <= v < 3600),
                ">60min": sum(1 for v in held if v >= 3600),
            },
        },
        "stop_out_share_pct": (round(stop_outs / len(rows) * 100.0, 2)
                               if rows else None),
        "flag_loss_gt_5x_win": bool(avg_loss > 0 and avg_win > 0
                                    and avg_loss > 5 * avg_win),
    }


def simulate_plain(row, bars, span_seconds=900):
    """
    Plain 1.5x/2.0x outcome for one entry: first touch of the
    ORIGINAL broker stop/target on the bar path (same-bar
    double touch -> stop first). Returns dict or None when the
    entry levels are unusable. Unresolved at horizon/data end
    returns resolved=False with the mark-to-market net.
    """
    entry = float(row.get("entry_price") or 0)
    stop = float(row.get("stop") or 0)
    target = float(row.get("target") or 0)
    entry_time = float(row.get("entry_time") or 0)
    if entry <= 0 or stop <= 0 or target <= 0 or not bars:
        return None
    buy = str(row.get("direction") or "").upper() == "BUY"
    contract = _contract(row.get("symbol"))
    lots = float(row.get("lots") or 0.01)
    risk_usd = abs(entry - stop) * contract * lots
    commission = _commission_per_lot(row.get("symbol")) * lots

    def _net(exit_price):
        move = (exit_price - entry) if buy else (entry - exit_price)
        return move * contract * lots - commission

    horizon = entry_time + SIM_HORIZON_SECONDS
    last_close = None
    for bar in bars:
        bar_time = float(bar.get("time") or 0)
        if bar_time + span_seconds <= entry_time:
            continue
        if bar_time > horizon:
            break
        high = float(bar.get("high") or 0)
        low = float(bar.get("low") or 0)
        last_close = float(bar.get("close") or 0)
        if buy:
            if low <= stop:
                return {"resolved": True, "exit": "SL",
                        "net": round(_net(stop), 2),
                        "r": round(_net(stop) / risk_usd, 3)
                        if risk_usd else None}
            if high >= target:
                return {"resolved": True, "exit": "TP",
                        "net": round(_net(target), 2),
                        "r": round(_net(target) / risk_usd, 3)
                        if risk_usd else None}
        else:
            if high >= stop:
                return {"resolved": True, "exit": "SL",
                        "net": round(_net(stop), 2),
                        "r": round(_net(stop) / risk_usd, 3)
                        if risk_usd else None}
            if low <= target:
                return {"resolved": True, "exit": "TP",
                        "net": round(_net(target), 2),
                        "r": round(_net(target) / risk_usd, 3)
                        if risk_usd else None}
    return {"resolved": False, "exit": "unresolved",
            "net": round(_net(last_close), 2) if last_close else None,
            "r": None}


def compare(rows, bars):
    sims = []
    for row in rows:
        sim = simulate_plain(row, bars)
        if sim is not None:
            sims.append((row, sim))
    resolved = [(r, s) for r, s in sims if s.get("resolved")]
    actual_net = round(sum(
        float((r.get("exit") or {}).get("net") or 0)
        for r, _s in resolved), 2)
    sim_net = round(sum(s["net"] for _r, s in resolved), 2)
    actual_rs = [v for v in (_r_of(r) for r, _s in resolved)
                 if v is not None]
    sim_rs = [s["r"] for _r, s in resolved if s.get("r") is not None]
    if actual_net > sim_net:
        verdict = "HELPING"
    elif actual_net < sim_net:
        verdict = "HURTING"
    else:
        verdict = "NEUTRAL (identical net)"
    return {
        "resolved": len(resolved),
        "unresolved": len(sims) - len(resolved),
        "actual_net_usd": actual_net,
        "plain_sim_net_usd": sim_net,
        "actual_avg_r": (round(statistics.fmean(actual_rs), 3)
                         if actual_rs else None),
        "plain_sim_avg_r": (round(statistics.fmean(sim_rs), 3)
                            if sim_rs else None),
        "sim_tp_count": sum(1 for _r, s in resolved
                            if s.get("exit") == "TP"),
        "sim_sl_count": sum(1 for _r, s in resolved
                            if s.get("exit") == "SL"),
        "verdict": verdict,
    }


def _is_checkpoint_row(row):
    """Checkpoint population: closed practice rows, minus owner closes."""
    if not isinstance(row, dict):
        return False
    if row.get("tag") != "practice" or row.get("status") != "closed":
        return False
    if row.get("checkpoint_excluded"):
        return False
    reason = str(((row.get("exit") or {}).get("reason") or "")).lower()
    return "owner_close" not in reason


def load_rows():
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    reviews = []
    try:
        with open(os.path.join(str(root), "trade_reviews.json"),
                  encoding="utf-8") as fh:
            reviews = json.load(fh)
    except Exception:
        reviews = []
    rows = [r for r in reviews
            if isinstance(r, dict) and _is_checkpoint_row(r)]
    ledger = {}
    try:
        with open(os.path.join(str(root), "mt5_route", "ledger.json"),
                  encoding="utf-8") as fh:
            ledger_data = json.load(fh)
        for rec in ledger_data.get("opened") or []:
            ledger[int(rec.get("ticket"))] = rec
    except Exception:
        pass
    audit_reasons = {}
    audit_spreads = {}
    try:
        import glob as _glob

        _repo_root = os.path.dirname(os.path.dirname(
            os.path.abspath(__file__)))
        _audit_files = []
        for _base in (os.path.join(str(root), "orders"),
                      os.path.join(_repo_root, "storage", "orders")):
            _audit_files.extend(sorted(_glob.glob(os.path.join(
                _base, "orders_*.jsonl"))))
        for path in _audit_files:
            with open(path, encoding="utf-8") as fh:
                for line in fh:
                    try:
                        event = json.loads(line)
                    except Exception:
                        continue
                    if event.get("event") == "route_filled":
                        fticket = (event.get("ticket")
                                   or (event.get("extra") or {})
                                   .get("ticket"))
                        fspread = (event.get("spread_points")
                                   if event.get("spread_points")
                                   is not None else
                                   (event.get("extra") or {})
                                   .get("spread_points"))
                        if fticket is not None and fspread is not None:
                            audit_spreads[int(fticket)] = fspread
                    elif event.get("event") in (
                            "practice_action", "route_close_any"):
                        ticket = (event.get("ticket")
                                  or (event.get("extra") or {})
                                  .get("ticket"))
                        reason = (event.get("reason")
                                  or (event.get("extra") or {})
                                  .get("reason") or "")
                        # Only close actions carry an exit reason;
                        # modify actions (BE/trail) must not
                        # override a broker-SL exit classification.
                        if ticket is not None and (
                                "EXIT" in str(reason).upper()
                                or "FLATTEN" in str(reason).upper()):
                            audit_reasons[int(ticket)] = str(reason)
    except Exception:
        audit_reasons = {}

    for row in rows:
        rec = ledger.get(int(row.get("ticket") or 0)) or {}
        pts = rec.get("spread_points")
        if pts is not None:
            row["_spread_points"] = pts
        audit_reason = audit_reasons.get(int(row.get("ticket") or 0))
        if audit_reason:
            row["_audit_reason"] = audit_reason
        if row.get("_spread_points") is None:
            aspread = audit_spreads.get(int(row.get("ticket") or 0))
            if aspread is not None:
                row["_spread_points"] = aspread
    return rows


def cost_summary(rows):
    total_commission = 0.0
    total_spread_est = 0.0
    for row in rows:
        lots = float(row.get("lots") or 0.01)
        total_commission += _commission_per_lot(
            row.get("symbol")) * lots
        pts = row.get("_spread_points")
        if pts is not None:
            total_spread_est += (float(pts) * 0.001
                                 * _contract(row.get("symbol")) * lots)
    return {
        "commission_usd": round(total_commission, 2),
        "spread_estimate_usd": round(total_spread_est, 2),
        "note": ("broker net is swap-inclusive; commission above is "
                 "the measured per-lot table (XAU $0). Spread "
                 "estimate is the entry spread cost already "
                 "inside fill prices, shown for transparency."),
    }


def build_report(rows, bars, m1_bars=None):
    stats = stats_for(rows)
    _bucket_avgs = {}
    for _r in rows or []:
        _bucket_avgs.setdefault(classify_exit(_r), []).append(
            float((_r.get("exit") or {}).get("net") or 0))
    comparison = compare(rows, bars) if rows else None
    delays = delay_study(rows, m1_bars) if m1_bars else {}
    trade_records = []
    for row in rows:
        trade_records.append({
            "ticket": row.get("ticket"),
            "direction": row.get("direction"),
            "entry_kind": (row.get("context") or {}).get("entry_kind"),
            "spread_points": row.get("_spread_points"),
            "held_seconds": held_seconds(row),
            "exit_bucket": classify_exit(row),
            "first60": first60_path(row, m1_bars) if m1_bars else None,
            "net": (row.get("exit") or {}).get("net"),
            "r": _r_of(row),
        })
    verdict = None
    if comparison:
        verdict = (
            "Fast-basket/BE-trail management is %s versus plain "
            "1.5x/2.0x on the same entries (actual $%.2f vs plain "
            "$%.2f on %d resolved entries)."
            % (comparison["verdict"], comparison["actual_net_usd"],
               comparison["plain_sim_net_usd"],
               comparison["resolved"]))
    return {
        "n_closed": len(rows),
        "checkpoint_n": CHECKPOINT_N,
        "status": ("CHECKPOINT" if len(rows) >= CHECKPOINT_N
                   else "PRELIMINARY (%d of %d closed trades)"
                   % (len(rows), CHECKPOINT_N)),
        "stats": stats,
        "bucket_avg_usd": {
            k: round(sum(v) / len(v), 2) if v else None
            for k, v in sorted(_bucket_avgs.items())
        },
        "_rows": rows,
        "costs": cost_summary(rows),
        "comparison_plain_1p5_2p0": comparison,
        "verdict": verdict,
        "delay_study_m1": delays,
        "trade_records": trade_records,
    }


def _print(report):
    stats = report["stats"]
    print("Practice Mode checkpoint: %s" % report["status"])
    print("Closed practice trades: %d" % report["n_closed"])
    print("Win rate: %s%% (%dW / %dL)"
          % (stats["win_rate_pct"], stats["wins"], stats["losses"]))
    print("Average win $%.2f | average loss $%.2f | PF %s"
          % (stats["avg_win_usd"], stats["avg_loss_usd"],
             stats["profit_factor"]))
    print("Average R: %s | net P/L after costs: $%.2f"
          % (stats["avg_r"], stats["total_net_usd"]))
    print("Costs: %s" % json.dumps(report["costs"]))
    print("Break-even win rate (from actual avg win/loss): %s%%"
          % stats["breakeven_win_rate_pct"])
    print("Exit shares (avg $ per bucket):")
    total = max(1, stats["n"])
    _by_bucket = {}
    for _r in report.get("_rows") or []:
        _by_bucket.setdefault(classify_exit(_r), []).append(
            float((_r.get("exit") or {}).get("net") or 0))
    for bucket, count in sorted(stats["exit_buckets"].items(),
                                key=lambda kv: -kv[1]):
        _vals = _by_bucket.get(bucket) or []
        _avg = (round(sum(_vals) / len(_vals), 2) if _vals else None)
        print("  %-28s %d (%.1f%%) avg $%s"
              % (bucket, count, count / total * 100.0, _avg))
    print("MAE (R): p10 %s p50 %s p90 %s | MFE (R): p10 %s p50 %s p90 %s"
          % (stats["mae_r"]["p10"], stats["mae_r"]["p50"],
             stats["mae_r"]["p90"], stats["mfe_r"]["p10"],
             stats["mfe_r"]["p50"], stats["mfe_r"]["p90"]))
    print("MAE/MFE p50 (ATR): %s / %s"
          % (stats["mae_atr_p50"], stats["mfe_atr_p50"]))
    held = stats.get("held_seconds") or {}
    print("Time held: min %ss p50 %ss p90 %ss max %ss | closed "
          "<=60s: %s%% | <=5min: %s%% | buckets %s"
          % (held.get("min"), held.get("p50"), held.get("p90"),
             held.get("max"), held.get("share_le_60s_pct"),
             held.get("share_le_5min_pct"), held.get("buckets")))
    print("Stop-out share (broker SL + BE/trail): %s%%"
          % stats.get("stop_out_share_pct"))
    if stats.get("flag_loss_gt_5x_win"):
        print("FLAG: average loss ($%.2f) is more than 5x average "
              "win ($%.2f)" % (stats["avg_loss_usd"],
                               stats["avg_win_usd"]))
    print("Per-trade records (spread pts at entry; stops_level "
          "measured at report time in JSON meta):")
    for rec in report.get("trade_records") or []:
        f60 = rec.get("first60") or {}
        print("  ticket %s %s (%s) spread=%s held=%ss bucket=%s "
              "net=%s R=%s first60 advR=%s favR=%s closeR=%s"
              % (rec.get("ticket"), rec.get("direction"),
                 rec.get("entry_kind"), rec.get("spread_points"),
                 rec.get("held_seconds"), rec.get("exit_bucket"),
                 rec.get("net"), rec.get("r"),
                 f60.get("adverse_R_60s"), f60.get("favourable_R_60s"),
                 f60.get("close_move_R_60s")))
    delays = report.get("delay_study_m1") or {}
    if delays:
        print("What-if delayed entries (M1, plain 1.5x/2.0x, "
              "proposal only):")
        for label in ("0min", "1min", "2min", "5min"):
            d = delays.get(label)
            if d:
                print("  delay %s: resolved %d avg $%s (total $%s) "
                      "avgR %s exits %s"
                      % (label, d["n_resolved"], d["avg_net_usd"],
                         d["total_net_usd"], d["avg_r"], d["exit_mix"]))
    comp = report["comparison_plain_1p5_2p0"]
    if comp:
        print("Plain 1.5x/2.0x simulation (same entries, resolved "
              "%d, unresolved %d): actual $%.2f (avgR %s) vs plain "
              "$%.2f (avgR %s); sim TP %d / SL %d"
              % (comp["resolved"], comp["unresolved"],
                 comp["actual_net_usd"], comp["actual_avg_r"],
                 comp["plain_sim_net_usd"], comp["plain_sim_avg_r"],
                 comp["sim_tp_count"], comp["sim_sl_count"]))
        print("VERDICT: %s" % report["verdict"])


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    rows = load_rows()
    bars = []
    m1_bars = []
    try:
        from data import history as _history

        bars = _history.read_rows("XAUUSD", "M15") or []
        if not bars:
            bars = _history.read_rows("XAUUSD", "H1") or []
        m1_bars = _history.read_rows("XAUUSD", "M1") or []
    except Exception:
        bars = []
        m1_bars = []
    report = build_report(rows, bars, m1_bars=m1_bars)
    # Broker spec measured at report time (stops/freeze levels
    # are symbol facts; assumed stable - stated, not hidden).
    try:
        import MetaTrader5 as _mt5

        _mt5.initialize()
        _info = _mt5.symbol_info("XAUUSDz")
        report["broker_spec_at_report"] = {
            "point": _info.point,
            "stops_level_points": _info.trade_stops_level,
            "freeze_level_points": _info.trade_freeze_level,
            "spread_points_now": _info.spread,
        }
        _mt5.shutdown()
    except Exception as error:
        report["broker_spec_at_report"] = {"error": str(error)}
    if args.json:
        print(json.dumps(report, indent=1, default=str))
    else:
        _print(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
