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
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config

CHECKPOINT_N = 30
SIM_HORIZON_SECONDS = 45 * 86400


def _contract(canonical="XAUUSD"):
    try:
        from execution import symbol_specs

        v = symbol_specs.contract_for(canonical)
        if v:
            return float(v)
    except Exception:
        pass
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


def _primary_net(row):
    """Deal-derived net when available, else stored exit net."""
    dc = row.get("_deal_costs") or {}
    if dc.get("net") is not None:
        return float(dc["net"])
    return float((row.get("exit") or {}).get("net") or 0)


def _r_of(row):
    exit_row = row.get("exit") or {}
    # R always from the primary (deal-derived) net.
    entry = float(row.get("entry_price") or 0)
    stop = float(row.get("stop") or 0)
    net = _primary_net(row)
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
    nets = [_primary_net(r) for r in rows]
    stored_nets = [float((r.get("exit") or {}).get("net") or 0)
                   for r in rows]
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
        "total_stored_net_usd": round(sum(stored_nets), 2),
        "stored_net_delta_usd": round(
            sum(stored_nets) - sum(nets), 2),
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
        _primary_net(r) for r, _s in resolved), 2)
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


def trigger_fill_measure(row, audit_events):
    """Trigger->fill delay/slippage from audit events (pure).

    audit_events: list of dicts for this ticket with event/at/
    reason/result. Software closes only (close_attempt with
    EXIT/FLATTEN reason -> route_close_any ok)."""
    trig = None; fill = None
    for ev in audit_events or []:
        reason = str(ev.get("reason") or "")
        if str(ev.get("event")) == "close_attempt" and (
                "EXIT" in reason.upper()
                or "FLATTEN" in reason.upper()):
            trig = ev
        if str(ev.get("event")) == "route_close_any" and ev.get("ok"):
            fill = ev
    if not trig or not fill:
        return None
    import re as _re

    m = _re.search(r"net \$?([\-0-9.]+).*peak \$?([\-0-9.]+)",
                   str(trig.get("reason") or ""))
    trig_net = float(m.group(1)) if m else None
    peak = float(m.group(2)) if m else None
    actual_net = float((row.get("exit") or {}).get("net") or 0)
    entry = float(row.get("entry_price") or 0)
    stop = float(row.get("stop") or 0)
    risk_usd = (abs(entry - stop) * _contract(row.get("symbol"))
                * float(row.get("lots") or 0.01))
    delay = round(float(fill.get("at") or 0)
                  - float(trig.get("at") or 0), 3)
    slip = (round(trig_net - actual_net, 2)
            if trig_net is not None else None)
    return {
        "delay_s": delay,
        "trigger_net_usd": trig_net,
        "peak_usd": peak,
        "actual_net_usd": actual_net,
        "slippage_usd": slip,
        "giveback_from_peak_usd": (
            round(float(peak) * 0.30, 2) if peak is not None else None),
        "execution_slippage_vs_trigger_usd": slip,
        "slippage_r": (round(slip / risk_usd, 4)
                       if slip is not None and risk_usd else None),
        "trigger_price_implied_net_usd": trig_net,
    }


def ratchet_replay(row, bars):
    """Broker-side ratchet replay on bars (proposal only).

    Stop = peak profit minus 30% giveback (i.e. 70% of peak
    profit in price terms), armed at peak >= $2.00/0.01,
    hard close $8.00, BE+2.50 floored once armed, initial
    SL/TP from the row. First touch wins; same-bar stop
    checked before TP (pessimistic)."""
    entry = float(row.get("entry_price") or 0)
    stop0 = float(row.get("stop") or 0)
    target = float(row.get("target") or 0)
    if entry <= 0 or stop0 <= 0 or target <= 0 or not bars:
        return None
    buy = str(row.get("direction") or "").upper() == "BUY"
    contract = _contract(row.get("symbol"))
    lots = float(row.get("lots") or 0.01)
    risk_usd = abs(entry - stop0) * contract * lots
    entry_time = float(row.get("entry_time") or 0)
    be = entry + 2.50 if buy else entry - 2.50
    ratchet = stop0
    peak_p = 0.0
    for bar in bars:
        bt = float(bar.get("time") or 0)
        if bt + 60 <= entry_time:
            continue
        hi = float(bar.get("high") or 0); lo = float(bar.get("low") or 0)
        if buy:
            peak_p = max(peak_p, (hi - entry) * contract * lots)
            if peak_p >= 2.0:
                cand = entry + (0.7 * peak_p) / (contract * lots)
                ratchet = max(ratchet, cand, be)
            if lo <= ratchet:
                px = ratchet
                net = round((px - entry) * contract * lots, 2)
                return {"exit": "ratchet_stop", "price": round(px, 3),
                        "net": net,
                        "r": round(net / risk_usd, 3) if risk_usd else None}
            if hi >= target:
                net = round((target - entry) * contract * lots, 2)
                return {"exit": "TP", "price": target, "net": net,
                        "r": round(net / risk_usd, 3) if risk_usd else None}
            if peak_p >= 8.0:
                px = hi
                net = round((px - entry) * contract * lots, 2)
                return {"exit": "hard8", "price": round(px, 3),
                        "net": net,
                        "r": round(net / risk_usd, 3) if risk_usd else None}
        else:
            peak_p = max(peak_p, (entry - lo) * contract * lots)
            if peak_p >= 2.0:
                cand = entry - (0.7 * peak_p) / (contract * lots)
                ratchet = min(ratchet, cand, be)
            if hi >= ratchet:
                px = ratchet
                net = round((entry - px) * contract * lots, 2)
                return {"exit": "ratchet_stop", "price": round(px, 3),
                        "net": net,
                        "r": round(net / risk_usd, 3) if risk_usd else None}
            if lo <= target:
                net = round((entry - target) * contract * lots, 2)
                return {"exit": "TP", "price": target, "net": net,
                        "r": round(net / risk_usd, 3) if risk_usd else None}
            if peak_p >= 8.0:
                px = lo
                net = round((entry - px) * contract * lots, 2)
                return {"exit": "hard8", "price": round(px, 3),
                        "net": net,
                        "r": round(net / risk_usd, 3) if risk_usd else None}
    return {"exit": "unresolved", "price": None, "net": None, "r": None}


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
    audit_events_by_ticket = {}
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
                    _any_ticket = (event.get("ticket")
                                   or (event.get("extra") or {})
                                   .get("ticket"))
                    if _any_ticket is not None:
                        audit_events_by_ticket.setdefault(
                            int(_any_ticket), []).append(event)
                    if event.get("event") in (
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
        row["_audit_events"] = audit_events_by_ticket.get(
            int(row.get("ticket") or 0), [])
    return rows


def load_deal_costs(tickets):
    """Read-only MT5 deal history: per-ticket SIGNED sums.

    net = sum(profit + commission + swap + fee) over ALL deals
    of the position id. Commission/swap are signed (costs
    negative) and are NEVER subtracted again or abs-valued
    for the net. Returns {} when MT5 unavailable; callers
    flag absence explicitly, never zero-fill."""
    out = {}
    try:
        import datetime as _dt

        import MetaTrader5 as _mt5

        _mt5.initialize()
        frm = _dt.datetime(2026, 12, 1, tzinfo=_dt.timezone.utc)
        to = _dt.datetime.now(_dt.timezone.utc)
        deals = _mt5.history_deals_get(frm, to) or []
        _mt5.shutdown()
    except Exception:
        return out
    for d in deals:
        pid = int(getattr(d, "position_id", 0) or 0)
        if pid not in tickets:
            continue
        fee = float(getattr(d, "fee", 0) or 0)
        acc = out.setdefault(pid, {
            "commission": 0.0, "swap": 0.0, "fee": 0.0,
            "profit_sum": 0.0, "net": 0.0, "deals": 0})
        acc["commission"] += float(getattr(d, "commission", 0) or 0)
        acc["swap"] += float(getattr(d, "swap", 0) or 0)
        acc["fee"] += fee
        acc["profit_sum"] += float(getattr(d, "profit", 0) or 0)
        acc["net"] = round(acc["profit_sum"] + acc["commission"]
                           + acc["swap"] + acc["fee"], 2)
        acc["deals"] += 1
    return out


def cost_stack(row):
    """Deal-derived net + gross, spread added back exactly once.

    net (primary) = sum over deals of (profit + commission +
    swap + fee), all signed — commission/swap are already
    negative costs inside that sum and are NEVER subtracted
    again. gross (price-only) = deal_profit_sum + spread_est
    (spread added back once). Missing deal data is FLAGGED,
    never zero-filled. The stored review-row net (exit-deal
    profit only) is kept as a cross-check field only."""
    stored_net = float((row.get("exit") or {}).get("net") or 0)
    lots = float(row.get("lots") or 0.01)
    pts = row.get("_spread_points")
    spread_est = (float(pts) * 0.001
                  * _contract(row.get("symbol")) * lots) \
        if pts is not None else None
    dc = row.get("_deal_costs") or {}
    flags = []
    if pts is None:
        flags.append("spread_missing")
    if dc.get("net") is None:
        flags.append("deal_history_missing")
        net = None
        profit_sum = None
    else:
        net = round(float(dc["net"]), 2)
        profit_sum = round(float(dc.get("profit_sum") or 0), 2)
    gross = None
    if profit_sum is not None and spread_est is not None:
        gross = round(profit_sum + spread_est, 2)
    return {
        "net_usd": net,
        "stored_net_usd": round(stored_net, 2),
        "stored_net_delta_usd": (
            round(stored_net - net, 2) if net is not None else None),
        "spread_est_usd": (round(spread_est, 2)
                           if spread_est is not None else None),
        "commission_usd": (
            round(abs(float(dc["commission"])), 2)
            if dc.get("commission") is not None else None),
        "swap_usd": (
            round(abs(float(dc["swap"])), 2)
            if dc.get("swap") is not None else None),
        "fee_usd": (
            round(abs(float(dc.get("fee") or 0)), 2)
            if dc else None),
        "profit_sum_usd": profit_sum,
        "gross_usd": gross,
        "flags": flags,
    }


def cost_summary(rows):
    stacks = [cost_stack(r) for r in rows]
    commission = sum(s["commission_usd"] or 0 for s in stacks
                     if s["commission_usd"] is not None)
    spread = sum(s["spread_est_usd"] or 0 for s in stacks
                 if s["spread_est_usd"] is not None)
    swap = sum(s["swap_usd"] or 0 for s in stacks
               if s["swap_usd"] is not None)
    gross_sum = sum(s["gross_usd"] for s in stacks
                    if s["gross_usd"] is not None)
    flagged = sum(1 for s in stacks if s["flags"])
    return {
        "commission_usd": round(commission, 2),
        "spread_estimate_usd": round(spread, 2),
        "swap_usd": round(swap, 2),
        "gross_usd": round(gross_sum, 2),
        "flagged_rows": flagged,
        "note": ("gross = broker_net + spread_est + |commission| "
                 "+ |swap| (spread already inside fills, added "
                 "back once - never double-counted). Missing "
                 "inputs are flagged, not zero-filled."),
    }


def holm_adjust(pvalues):
    """Holm-Bonferroni adjusted p-values (dict in -> dict out)."""
    items = sorted((pvalues or {}).items(), key=lambda kv: kv[1])
    m = len(items)
    out = {}
    running = 0.0
    for i, (key, p) in enumerate(items):
        adj = min(1.0, (m - i) * float(p))
        running = max(running, adj)
        out[key] = round(min(1.0, running), 6)
    return out


def _norm_cdf(z):
    import math

    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def paired_variant_stats(pairs, seed=20261216, n_boot=5000):
    """Paired variant comparison with day-cluster bootstrap.

    pairs: [{day, r_a, r_b}] identical-signal outcomes.
    Returns mean diff (a-b), bootstrap CI, naive p, sigma,
    and power n for delta 0.10R / 0.05R at measured sigma."""
    import math
    import random

    diffs = [float(p["r_a"]) - float(p["r_b"]) for p in pairs
             if p.get("r_a") is not None and p.get("r_b") is not None]
    if len(diffs) < 3:
        return {"n": len(diffs), "mean_diff_r": None,
                "ci95": None, "p_naive": None, "sigma_diff_r": None,
                "power": {"delta_0_10R": None, "delta_0_05R": None}}
    mean_d = sum(diffs) / len(diffs)
    var = (sum((x - mean_d) ** 2 for x in diffs)
           / max(1, len(diffs) - 1))
    sigma = math.sqrt(var)
    # naive paired t p (normal approx)
    if sigma > 0:
        z = mean_d / (sigma / math.sqrt(len(diffs)))
        p_naive = 2 * (1 - _norm_cdf(abs(z)))
    else:
        p_naive = 1.0
    # day-cluster bootstrap
    by_day = {}
    for p in pairs:
        if p.get("r_a") is None or p.get("r_b") is None:
            continue
        by_day.setdefault(str(p.get("day") or "?"), []).append(
            float(p["r_a"]) - float(p["r_b"]))
    days = list(by_day)
    rng = random.Random(seed)
    boot = []
    for _ in range(int(n_boot)):
        picked = [rng.choice(days) for _ in days]
        vals = [d for day in picked for d in by_day[day]]
        boot.append(sum(vals) / len(vals))
    boot.sort()
    ci = [round(boot[int(0.025 * len(boot))], 4),
          round(boot[min(len(boot) - 1, int(0.975 * len(boot)))], 4)]

    def _n_needed(delta):
        if sigma <= 0 or delta <= 0:
            return None
        return int(math.ceil(((1.96 + 0.84) * sigma / delta) ** 2))

    # Weeks at measured rates are filled by caller.
    return {
        "n": len(diffs),
        "mean_diff_r": round(mean_d, 4),
        "ci95_day_cluster": ci,
        "p_naive": round(p_naive, 6),
        "sigma_diff_r": round(sigma, 4),
        "power": {"delta_0_10R": _n_needed(0.10),
                  "delta_0_05R": _n_needed(0.05)},
    }


def power_weeks(n_needed, signals_per_day):
    if n_needed is None or not signals_per_day:
        return None
    return round(n_needed / float(signals_per_day) / 5.0, 2)


def owner_close_summary():
    """owner_close bucket (2026-12-16 housekeeping): owner-closed
    trades kept in the trade review and day P&L, excluded from
    lane statistics. First-class bucket in checkpoint/daily."""
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    try:
        with open(os.path.join(str(root), "trade_reviews.json"),
                  encoding="utf-8") as fh:
            reviews = json.load(fh)
    except Exception:
        reviews = []
    out = []
    for r in reviews or []:
        if not isinstance(r, dict):
            continue
        reason = str(((r.get("exit") or {}).get("reason") or "")).lower()
        if r.get("tag") == "owner_close" or "owner_close" in reason:
            _src = str(r.get("source") or "")
            out.append({
                "ticket": r.get("ticket"),
                "symbol": r.get("symbol"),
                "direction": r.get("direction"),
                "net": (r.get("exit") or {}).get("net"),
                "time": (r.get("exit") or {}).get("time"),
                "origin": ("MiG-opened (hourly lane)"
                           if _src == "bot" else
                           "manual (terminal)" if _src == "manual"
                           else _src or "unknown"),
            })
    return {
        "count": len(out),
        "net_total_usd": round(sum(
            float(o["net"] or 0) for o in out), 2),
        "trades": out,
    }


def v2_shadow_summary():
    """v2 shadow progress for the daily report (2026-12-16):
    unique X/20 from the decision log, evidence start = detector
    fix deployment time. Resolved/floor live in the running
    process (reliability payload); absent here, stated."""
    try:
        from core import practice_decision_log as _pdl

        rows = _pdl.read_decisions(limit=5000)
    except Exception:
        rows = []
    try:
        from execution.practice_v2_manager import (
            v2_shadow_status as _v2ss)

        status = _v2ss(rows)
    except Exception:
        status = {}
    durable = {}
    canary = {}
    try:
        from execution.practice_v2_manager import (
            durable_counts as _dc_ck,
            read_canary_state as _rcs_ck)

        durable = _dc_ck()
        canary = _rcs_ck()
    except Exception:
        pass
    return {
        "unique_signals": status.get("unique_signals", 0),
        "unique_needed": 20,
        "bars_evaluated_today": status.get("bars_evaluated_today", 0),
        "last_evaluated_bar": status.get("last_evaluated_bar"),
        "errors_since_evidence_start": status.get(
            "errors_since_evidence_start", 0),
        "evidence_start_iso": status.get("evidence_start_iso"),
        "evidence_start_ts": status.get("evidence_start_ts"),
        "resolved_m15": durable.get("resolved_m15"),
        "resolved_h1": durable.get("resolved_h1"),
        "expired_m15": durable.get("expired_m15"),
        "expired_h1": durable.get("expired_h1"),
        "retro_m15": durable.get("retro_m15"),
        "floor_avg_r_m15": durable.get("floor_avg_r_m15"),
        "days": durable.get("days"),
        "sessions": durable.get("sessions"),
        "max_day_share": durable.get("max_day_share"),
        "canary": canary,
        "note": ("resolved/floor from the durable shadow log; "
                 "evidence starts at the detector-fix deployment"),
    }


def _view_stats(view_rows):
    nets = [_primary_net(r) for r in view_rows]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x < 0]
    return {
        "n": len(view_rows),
        "wins": len(wins), "losses": len(losses),
        "avg_win_usd": round(sum(wins) / len(wins), 2) if wins else None,
        "avg_loss_usd": (round(sum(losses) / len(losses), 2)
                         if losses else None),
        "net_usd": round(sum(nets), 2),
    }


def three_views(lane_rows):
    """Three-view table (2026-12-16 reporting fix):
    (a) lane-resolved only; (b) + MiG-opened owner closes at
    realised P&L; (c) all-in account incl. manual tickets.
    Nets are deal-derived where deals are readable."""
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    try:
        with open(os.path.join(str(root), "trade_reviews.json"),
                  encoding="utf-8") as fh:
            reviews = json.load(fh)
    except Exception:
        reviews = []
    reviews = [r for r in reviews
               if isinstance(r, dict) and r.get("status") == "closed"]

    def _is_owner_close(r):
        reason = str(((r.get("exit") or {}).get("reason") or "")).lower()
        return r.get("tag") == "owner_close" or "owner_close" in reason

    bot_owner = [r for r in reviews
                 if _is_owner_close(r) and r.get("source") == "bot"]
    all_closed = list(reviews)
    view_b = list(lane_rows) + bot_owner
    _lane_keys = {r.get("key") for r in lane_rows}
    view_c = list(lane_rows) + [r for r in all_closed
                                if r.get("key") not in _lane_keys]
    # attach deal costs once for every ticket in B/C extras
    extra_tickets = {int(r.get("ticket") or 0)
                     for r in view_b + view_c if r.get("ticket")}
    try:
        costs = load_deal_costs(extra_tickets)
    except Exception:
        costs = {}
    for r in view_b + view_c:
        dc = costs.get(int(r.get("ticket") or 0))
        if dc:
            r["_deal_costs"] = dc
    views = {
        "a_lane_only": _view_stats(list(lane_rows)),
        "b_plus_mig_owner_closes": _view_stats(view_b),
        "c_all_in_account": _view_stats(view_c),
        "owner_close_origins": [
            {"ticket": r.get("ticket"),
             "origin": ("MiG-opened (hourly lane)"
                        if r.get("source") == "bot" else
                        "manual (terminal)"
                        if r.get("source") == "manual"
                        else str(r.get("source") or "unknown"))}
            for r in reviews if _is_owner_close(r)],
    }
    # stop-out equivalence (view A basis)
    stop_usds = []
    for r in lane_rows:
        entry = float(r.get("entry_price") or 0)
        stop = float(r.get("stop") or 0)
        if entry > 0 and stop > 0:
            stop_usds.append(abs(entry - stop)
                             * _contract(r.get("symbol"))
                             * float(r.get("lots") or 0.01))
    avg_stop = (round(sum(stop_usds) / len(stop_usds), 2)
                if stop_usds else None)
    avg_win = views["a_lane_only"]["avg_win_usd"]
    views["stopout_line"] = {
        "avg_stop_usd": avg_stop,
        "one_stopout_equals_avg_wins": (
            round(avg_stop / avg_win, 2)
            if avg_stop and avg_win else None),
        "net_so_far_in_stopouts": (
            round(views["a_lane_only"]["net_usd"] / avg_stop, 2)
            if avg_stop else None),
    }
    return views


def daily_cap_summary():
    """Trades today / shared cap / daily-loss-stop pauses
    (daily report line, amendment 2026-12-17)."""
    import time as _time

    now = _time.time()
    day_start = now - (now % 86400)
    trades = 0
    try:
        root = getattr(config, "DATA_DIR", None) or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data")
        with open(os.path.join(str(root), "mt5_route", "ledger.json"),
                  encoding="utf-8") as fh:
            led = json.load(fh)
        trades = sum(
            1 for r in (led.get("opened") or [])
            if r.get("strategy_version") in ("practice", "practice_v2")
            and float(r.get("opened_at") or 0) >= day_start)
    except Exception:
        trades = None
    pauses_today = 0
    pauses_total = 0
    refused_today = []
    try:
        from core import practice_decision_log as _pdl

        for r in _pdl.read_decisions(limit=5000):
            if r.get("stage") == "shared_cap" and "daily loss" in str(
                    r.get("reason") or "").lower():
                pauses_total += 1
                if float(r.get("ts") or 0) >= day_start:
                    pauses_today += 1
            if (r.get("stage") in ("shared_cap", "daily_cap")
                    and float(r.get("ts") or 0) >= day_start):
                refused_today.append(time.strftime(
                    "%H:%M", time.gmtime(float(r.get("ts") or 0))))
    except Exception:
        pass
    return {
        "trades_today": trades,
        "cap": int(getattr(config, "PRACTICE_SHARED_MAX_DAILY_TRADES", 17)),
        "loss_pauses_today": pauses_today,
        "loss_pauses_total": pauses_total,
        "refused_by_cap_today": len(refused_today),
        "refused_by_cap_hours": refused_today,
    }


def build_report(rows, bars, m1_bars=None):
    # Attach actual per-deal commission/swap (read-only MT5).
    try:
        _tickets = {int(r.get("ticket") or 0) for r in (rows or [])}
        _deal_costs = load_deal_costs(_tickets)
        for _r in rows or []:
            _dc = _deal_costs.get(int(_r.get("ticket") or 0))
            if _dc is not None:
                _r["_deal_costs"] = _dc
    except Exception:
        pass
    stats = stats_for(rows)
    _bucket_avgs = {}
    for _r in rows or []:
        _bucket_avgs.setdefault(classify_exit(_r), []).append(
            _primary_net(_r))
    comparison = compare(rows, bars) if rows else None
    delays = delay_study(rows, m1_bars) if m1_bars else {}
    trade_records = []
    soft_closes = []
    for row in rows:
        meas = trigger_fill_measure(row, row.get("_audit_events"))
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
            "trigger_fill": meas,
        })
        if meas is not None:
            soft_closes.append({
                "ticket": row.get("ticket"),
                "bucket": classify_exit(row), **meas,
            })
    # Bucket slippage: SIGNED convention trigger_net - actual_net
    # (positive = fill cost profit; negative = fill was better
    # than the trigger evaluation). Absolute values are reported
    # separately and never labelled as a cost.
    _bucket_slip = {}
    for sc in soft_closes:
        _bucket_slip.setdefault(sc["bucket"], []).append(sc)
    bucket_slippage = {}
    for bucket, items in _bucket_slip.items():
        wins = [_primary_net(r)
                for r in rows if classify_exit(r) == bucket
                and _primary_net(r) > 0]
        avg_win = (sum(wins) / len(wins)) if wins else 0.0
        signed = [float(s["slippage_usd"] or 0) for s in items]
        signed_total = round(sum(signed), 2)
        signed_avg = round(sum(signed) / len(signed), 3)
        abs_avg = round(sum(abs(x) for x in signed) / len(signed), 3)
        bucket_slippage[bucket] = {
            "n": len(items),
            "signed_total_usd": signed_total,
            "signed_avg_usd": signed_avg,
            "avg_abs_slippage_usd": abs_avg,
            "favourable_fills": sum(1 for x in signed if x < 0),
            "unfavourable_fills": sum(1 for x in signed if x > 0),
            "zero_fills": sum(1 for x in signed if x == 0),
            "signed_pct_of_avg_win": (
                round(signed_avg / avg_win * 100.0, 2) if avg_win else None),
            "abs_pct_of_avg_win": (
                round(abs_avg / avg_win * 100.0, 2) if avg_win else None),
            "avg_delay_s": round(
                sum(s["delay_s"] or 0 for s in items) / len(items), 3),
            "avg_realised_win_usd": round(avg_win, 2) if wins else None,
            "convention": "slippage = trigger_net - actual_net; positive=cost, negative=favourable",
        }
    net_at_trigger = round(sum(
        s["trigger_net_usd"] or 0 for s in soft_closes), 2)
    net_actual_soft = round(sum(
        s["actual_net_usd"] or 0 for s in soft_closes), 2)
    ratchet = []
    if m1_bars:
        for row in rows:
            rr = ratchet_replay(row, m1_bars)
            if rr is not None:
                ratchet.append({
                    "ticket": row.get("ticket"), **rr,
                    "actual_net": (row.get("exit") or {}).get("net"),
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
        "net_after_actual_commission_usd": round(sum(
            _primary_net(r) for r in rows), 2),
        "comparison_plain_1p5_2p0": comparison,
        "verdict": verdict,
        "delay_study_m1": delays,
        "trade_records": trade_records,
        "software_close_measurements": soft_closes,
        "bucket_slippage": bucket_slippage,
        "net_at_trigger_price_usd": net_at_trigger,
        "net_actual_soft_closes_usd": net_actual_soft,
        "ratchet_replay_m1": ratchet,
        "owner_close": owner_close_summary(),
        "v2_shadow": v2_shadow_summary(),
        "views": three_views(rows),
        "daily_cap": daily_cap_summary(),
        "cadence_note": (
            "Scanner loop 3s tick / ~60s heavy passes "
            "(SCAN_INTERVAL_SECONDS=3, "
            "SCAN_HEAVY_MIN_INTERVAL_SECONDS=60); heartbeat "
            "gaps around closes measured from "
            "logs/scan_heartbeat.jsonl in the audit script."),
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
    print("Software-close trigger->fill measurements:")
    for sc in report.get("software_close_measurements") or []:
        print("  ticket %s (%s): delay %ss trig $%s actual $%s "
              "slippage $%s (%sR)"
              % (sc["ticket"], sc["bucket"], sc["delay_s"],
                 sc["trigger_net_usd"], sc["actual_net_usd"],
                 sc["slippage_usd"], sc["slippage_r"]))
    print("Bucket slippage (signed trigger-actual; +=cost, -=favourable):")
    for _b, _bs in sorted((report.get("bucket_slippage") or {}).items()):
        print("  %-24s n=%s signed_total $%s signed_avg $%s "
              "abs_avg $%s fav=%s unfav=%s zero=%s delay=%ss "
              "avg_win $%s signed %%win %s abs %%win %s"
              % (_b, _bs.get("n"), _bs.get("signed_total_usd"),
                 _bs.get("signed_avg_usd"), _bs.get("avg_abs_slippage_usd"),
                 _bs.get("favourable_fills"), _bs.get("unfavourable_fills"),
                 _bs.get("zero_fills"), _bs.get("avg_delay_s"),
                 _bs.get("avg_realised_win_usd"),
                 _bs.get("signed_pct_of_avg_win"),
                 _bs.get("abs_pct_of_avg_win")))
    print("Net if exits filled at trigger price: $%s vs actual "
          "(software closes) $%s"
          % (report.get("net_at_trigger_price_usd"),
             report.get("net_actual_soft_closes_usd")))
    _rat = report.get("ratchet_replay_m1") or []
    if _rat:
        _res = [r for r in _rat if r.get("net") is not None]
        if _res:
            print("Ratchet replay (M1, proposal only): n=%d avg "
                  "net $%.2f vs actual avg $%.2f; diff $%.2f"
                  % (len(_res),
                     sum(r["net"] for r in _res) / len(_res),
                     sum(float(r["actual_net"] or 0)
                         for r in _res) / len(_res),
                     sum(r["net"] - float(r["actual_net"] or 0)
                         for r in _res) / len(_res)))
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
    _oc = report.get("owner_close") or {}
    if _oc.get("count"):
        print("Owner closes (excluded from lane stats, kept in "
              "account P&L): %d trade(s), net $%.2f %s"
              % (_oc["count"], _oc["net_total_usd"],
                 [(o["ticket"], o["net"]) for o in _oc["trades"]]))
    _views = report.get("views") or {}
    if _views:
        print("Three views (net after commission/swap/slippage):")
        for _vk, _vl in (
                ("a_lane_only", "(a) lane-resolved only"),
                ("b_plus_mig_owner_closes",
                 "(b) + MiG-opened owner closes"),
                ("c_all_in_account", "(c) all-in account incl. manual")):
            _vs = _views.get(_vk) or {}
            print("  %-32s n=%s W=%s L=%s avgW $%s avgL $%s net $%s"
                  % (_vl, _vs.get("n"), _vs.get("wins"),
                     _vs.get("losses"), _vs.get("avg_win_usd"),
                     _vs.get("avg_loss_usd"), _vs.get("net_usd")))
        _sl = _views.get("stopout_line") or {}
        _n_stopouts = sum(
            1 for _r in report.get("_rows") or []
            if classify_exit(_r) in ("broker SL", "BE/trail stop"))
        print("Stop-outs so far (lane): %d" % _n_stopouts)
        if _sl.get("avg_stop_usd"):
            print("One average stop-out = $%s = %s average wins; "
                  "net so far = %s stop-outs"
                  % (_sl.get("avg_stop_usd"),
                     _sl.get("one_stopout_equals_avg_wins"),
                     _sl.get("net_so_far_in_stopouts")))
        _origins = _views.get("owner_close_origins") or []
        if _origins:
            print("owner_close origins: %s" % ", ".join(
                "%s=%s" % (o.get("ticket"), o.get("origin"))
                for o in _origins))
    _dcap = report.get("daily_cap") or {}
    print("Daily cap: trades today %s / %s; daily-loss-stop pauses "
          "today %s (total %s); refused by daily cap today %s (%s)"
          % (_dcap.get("trades_today"), _dcap.get("cap"),
             _dcap.get("loss_pauses_today"), _dcap.get("loss_pauses_total"),
             _dcap.get("refused_by_cap_today"),
             ", ".join(_dcap.get("refused_by_cap_hours") or [])))
    _hcap_ts = float(getattr(config, "PRACTICE_HOURLY_CAP17_FROM_TS", 0) or 0)
    if _hcap_ts:
        _hb = [r for r in report.get("_rows") or []
               if float(r.get("entry_time") or 0) < _hcap_ts]
        _ha = [r for r in report.get("_rows") or []
               if float(r.get("entry_time") or 0) >= _hcap_ts]
        print("Hourly-cap split (own daily cap 10 -> 17 at %s): "
              "before n=%d net $%.2f | after n=%d net $%.2f"
              % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_hcap_ts)),
                 len(_hb), sum(_primary_net(r) for r in _hb),
                 len(_ha), sum(_primary_net(r) for r in _ha)))
    _cap_ts = float(getattr(config, "PRACTICE_SHARED_CAP17_FROM_TS", 0) or 0)
    if _cap_ts:
        _before = [r for r in report.get("_rows") or []
                   if float(r.get("entry_time") or 0) < _cap_ts]
        _after = [r for r in report.get("_rows") or []
                  if float(r.get("entry_time") or 0) >= _cap_ts]
        print("Cap-change split (shared daily cap 10 -> 17 at %s): "
              "before n=%d net $%.2f | after n=%d net $%.2f"
              % (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(_cap_ts)),
                 len(_before),
                 sum(_primary_net(r) for r in _before),
                 len(_after),
                 sum(_primary_net(r) for r in _after)))
    _v2s = report.get("v2_shadow") or {}
    print("v2 shadow: unique %s/20, resolved M15 %s (expired %s), "
          "H1 %s (expired %s), bars evaluated today %s, "
          "errors since evidence start %s; evidence start = %s "
          "(detector-fix deployment); canary %s"
          % (_v2s.get("unique_signals"), _v2s.get("resolved_m15"),
             _v2s.get("expired_m15"), _v2s.get("resolved_h1"),
             _v2s.get("expired_h1"), _v2s.get("bars_evaluated_today"),
             _v2s.get("errors_since_evidence_start"),
             _v2s.get("evidence_start_iso") or "not yet recorded",
             ((_v2s.get("canary") or {}).get("status") or "not run")))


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
