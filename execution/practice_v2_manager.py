"""
Practice v2 manager: cooldowns, scale-in invariants,
chandelier/BE stops. Pure helpers + stateful cooldowns;
broker actions via injected callbacks (route backend).
"""

import json
import os
import time
import traceback

import config
from execution.practice_v2 import can_add


# ---- v2 shadow evidence start + error accounting (2026-12-16) ----
# The detector bug fix deployment time is the START of v2 shadow
# evidence: no shadow evidence exists before it. Written by the
# deploy step to data/v2_evidence_start.json; read here so the
# flip gate, dashboard and checkpoint all agree on the boundary.

def evidence_start_path():
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "v2_evidence_start.json")


def evidence_start():
    """(ts, iso) of shadow evidence start, or (None, None)."""
    try:
        with open(evidence_start_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        ts = float(data.get("ts") or 0) or None
        return ts, data.get("iso")
    except Exception:
        return None, None


def count_v2_errors(rows, since_ts=None):
    """Decision-log error rows in the v2/shadow path."""
    n = 0
    for r in rows or []:
        if r.get("decision") != "error":
            continue
        if since_ts is not None and float(r.get("ts") or 0) < since_ts:
            continue
        n += 1
    return n


def log_v2_error(state, where, exc=None):
    """Record a v2/shadow-path exception: traceback to the
    decision log (counted by the flip gate), kept on state, and
    printed. Nothing in this path fails silently any more."""
    tb = "".join(traceback.format_exception(
        type(exc), exc, exc.__traceback__)) if exc is not None \
        else traceback.format_exc()
    try:
        state.errors.append("%s: %s" % (where, exc))
        if len(state.errors) > 100:
            state.errors = state.errors[-100:]
    except Exception:
        pass
    try:
        print("  V2 ERROR (%s): %s\n%s" % (where, exc, tb[-1500:]),
              flush=True)
    except Exception:
        pass
    try:
        from core import practice_decision_log as _pdl

        _pdl.append_decision({
            "decision": "error",
            "stage": "v2_error",
            "lane": "practice_v2",
            "gate": None,
            "reason": "%s: %s\n%s" % (where, exc, tb[-1800:]),
            "app_running": True,
        })
    except Exception:
        pass
    return tb


def v2_shadow_status(rows, now=None):
    """Pure status over decision-log rows (dashboard/checkpoint)."""
    now = time.time() if now is None else float(now)
    ev_ts, ev_iso = evidence_start()
    day_start = now - (now % 86400)
    evaluated_bars = set()
    unique_signals = set()
    errors_today = 0
    last_bar = None
    for r in rows or []:
        lane = str(r.get("lane") or "")
        if lane not in ("practice_v2_shadow", "practice_v2",
                        "practice_v2_heartbeat"):
            continue
        bt = r.get("bar_time")
        if bt is not None:
            try:
                bt_i = int(bt)
            except Exception:
                bt_i = None
            if bt_i is not None:
                if bt_i >= day_start:
                    evaluated_bars.add(bt_i)
                if last_bar is None or bt_i > last_bar:
                    last_bar = bt_i
        if lane in ("practice_v2_shadow", "practice_v2"):
            # Unique-signal counting is ELIGIBLE-only (amendment
            # (2)): every evaluated bar is logged, but only
            # eligible ("opened" shadow decision) signals count.
            sid = r.get("signal_id")
            if sid and r.get("decision") == "opened":
                if ev_ts is None or float(r.get("ts") or 0) >= ev_ts:
                    unique_signals.add(sid)
    if ev_ts is not None:
        errors_today = count_v2_errors(rows, since_ts=ev_ts)
    return {
        "evidence_start_ts": ev_ts,
        "evidence_start_iso": ev_iso,
        "last_evaluated_bar": last_bar,
        "bars_evaluated_today": len(evaluated_bars),
        "unique_signals": len(unique_signals),
        "errors_since_evidence_start": errors_today,
    }


# ---- durable shadow evidence (amendment (5)) -------------------------
# Pending signals persist to disk and rehydrate on startup; the
# flip gate reads durable log-derived counts, never in-memory
# counters alone. Shadow log is append-only JSONL:
#   {"event":"signal", signal_id, day, session, bar_time, ts,
#    canary, retro, block:{...}}
#   {"event":"outcome", signal_id, variant, exit_kind, net,
#    r_net, day, session, canary, retro, expired, resolved_at}

def _data_root():
    return getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")


def shadow_log_path():
    return os.path.join(str(_data_root()), "practice_v2_shadow_log.jsonl")


def pending_path():
    return os.path.join(str(_data_root()), "practice_v2_pending.json")


def canary_state_path():
    return os.path.join(str(_data_root()), "practice_v2_canary.json")


def append_shadow_event(record):
    try:
        path = shadow_log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        return True
    except Exception:
        return False


def save_pending(items):
    try:
        path = pending_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"pending": list(items or [])}, fh, default=str)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def load_pending():
    try:
        with open(pending_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        rows = data.get("pending") or []
        return [r for r in rows if isinstance(r, dict)]
    except Exception:
        return []


def read_canary_state():
    try:
        with open(canary_state_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def write_canary_state(state):
    try:
        path = canary_state_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(state, fh, default=str)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


def load_shadow_evidence():
    """Replay the durable shadow log into signals + outcomes."""
    signals = {}
    outcomes = []
    try:
        with open(shadow_log_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                if rec.get("event") == "signal" and rec.get("signal_id"):
                    signals[rec["signal_id"]] = rec
                elif rec.get("event") == "outcome":
                    outcomes.append(rec)
    except OSError:
        pass
    return {"signals": signals, "outcomes": outcomes}


def durable_counts(evidence=None):
    """Gate counts from the durable log (canary excluded)."""
    ev = evidence if evidence is not None else load_shadow_evidence()
    signals = {sid: r for sid, r in ev["signals"].items()
               if not r.get("canary")}
    outs = [o for o in ev["outcomes"] if not o.get("canary")]
    m15 = [o for o in outs if o.get("variant") == "m15"]
    h1 = [o for o in outs if o.get("variant") == "h1"]
    days = {o.get("day") for o in m15 if o.get("day")}
    sessions = {o.get("session") for o in m15
                if o.get("session") in ("asia", "london", "newyork")}
    counts = {}
    for o in m15:
        if o.get("day"):
            counts[o["day"]] = counts.get(o["day"], 0) + 1
    max_share = (max(counts.values()) / len(m15)) if m15 and counts else 1.0
    rs = [float(o["r_net"]) for o in m15 if o.get("r_net") is not None]
    return {
        "unique": len(signals),
        "resolved_m15": len(m15),
        "resolved_h1": len(h1),
        "expired_m15": sum(1 for o in m15 if o.get("expired")),
        "expired_h1": sum(1 for o in h1 if o.get("expired")),
        "retro_m15": sum(1 for o in m15 if o.get("retro")),
        "days": len(days),
        "sessions": sorted(sessions),
        "max_day_share": round(max_share, 4),
        "floor_avg_r_m15": (round(sum(rs) / len(rs), 4) if rs else None),
        "m15_outcomes": m15,
    }


def session_of_bar(bar_time):
    """Asia/London/NY by signal-bar UTC hour (amendment (4) windows;
    evening bars count toward days but toward no named session)."""
    h = time.gmtime(float(bar_time)).tm_hour
    if h < 7:
        return "asia"
    if h < 13:
        return "london"
    if h < 19:
        return "newyork"
    return "evening"


def diversity_ok(outcomes):
    """Amendment (4) evidence-diversity gate (2026-12-16): resolved
    signals span >=10 distinct trading days, >=3 distinct sessions
    (Asia/London/NY), and no single day contributes >25%."""
    rows = list(outcomes or [])
    days = {o.get("day") for o in rows if o.get("day")}
    sessions = {o.get("session") for o in rows
                if o.get("session") in ("asia", "london", "newyork")}
    counts = {}
    for o in rows:
        if o.get("day"):
            counts[o["day"]] = counts.get(o["day"], 0) + 1
    max_share = (max(counts.values()) / len(rows)) if rows and counts else 1.0
    ok = bool(len(days) >= 10 and len(sessions) >= 3 and max_share <= 0.25)
    return ok, {"days": len(days), "sessions": sorted(sessions),
                "max_day_share": round(max_share, 4), "n": len(rows)}


def m5_bars_for_resolve(raw_candles_by_tf=None, loader=None):
    """M5 bars for shadow-outcome resolution.

    BUG (found 2026-12-16 "continue" sweep): the scanner read
    analysis["timeframes"]["M5"]["candles"], a key
    analyse_timeframe never emits - and the scanner pops
    _candles_by_timeframe after archiving - so resolution always
    saw [] and no shadow signal could ever resolve. Correct
    sources in order: (1) the raw candles stashed by the scanner
    before popping, (2) the history store via loader()."""
    bars = ((raw_candles_by_tf or {}).get("M5") or [])
    if bars:
        return list(bars)
    if loader is not None:
        try:
            rows = loader() or []
            return list(rows[-2000:])
        except Exception:
            return []
    return []


def watchdog_due(last_eval_at, now=None, market_open=True,
                 armed=True, connected=True):
    """Silent-failure watchdog predicate (>2h without evaluating
    an M5 bar while market open, armed and MT5 connected)."""
    now = time.time() if now is None else float(now)
    if not (market_open and armed and connected):
        return False
    if not last_eval_at:
        return False
    return (now - float(last_eval_at)) > 7200.0


class V2State:
    def __init__(self):
        self.last_close_at = 0.0
        self.last_close_net = 0.0
        self.consec_losses = 0
        self.paused_until = 0.0
        self.realised_today = 0.0
        self.edge_state = "normal"
        self.errors = []
        self.shadow_signals = 0
        self.shadow_started_day = None
        self.shadow_signal_ids = set()
        self.shadow_resolved = 0
        self.shadow_net_avg_r = None
        self.shadow_floor_ci = None
        self.heartbeat = {}
        self.last_eval_at = 0.0
        self.last_eval_bar = None
        self.evals_today = 0
        self.evals_day = None
        self.watchdog_fired_at = 0.0
        self.shadow_outcomes_h1 = []

    def note_shadow_outcomes(self, outcomes):
        """outcomes: [{r_net_after_costs, day}] resolved only.
        Updates resolved count + floor avgR (+ day-cluster CI
        via checkpoint helper when available)."""
        rows = [o for o in (outcomes or [])
                if o.get("r") is not None]
        self.shadow_resolved = len(rows)
        if rows:
            self.shadow_net_avg_r = round(
                sum(float(o["r"]) for o in rows) / len(rows), 4)
            try:
                from tools.practice_checkpoint import (
                    paired_variant_stats as _pvs)

                _st = _pvs([{"day": o.get("day"),
                             "r_a": float(o["r"]), "r_b": 0.0}
                            for o in rows])
                self.shadow_floor_ci = _st.get("ci95_day_cluster")
            except Exception:
                self.shadow_floor_ci = None
        else:
            self.shadow_net_avg_r = None
            self.shadow_floor_ci = None
        return self.shadow_net_avg_r

    def note_v2_bar(self, block, verdict, bar_time, route_armed):
        """Record one evaluated M5 bar: update heartbeat bucket +
        eval timestamps, and return the decision-log rows to
        append (shadow row always; heartbeat aggregate row every
        12th evaluation of its hour bucket). Extracted from the
        scanner inline block so tests drive the identical path."""
        bar_time = int(bar_time)
        now = time.time()
        day = time.strftime("%Y-%m-%d", time.gmtime(bar_time))
        if self.evals_day != day:
            self.evals_day = day
            self.evals_today = 0
        self.evals_today += 1
        self.last_eval_at = now
        self.last_eval_bar = bar_time

        hb_key = time.strftime("%Y-%m-%d %H", time.gmtime(bar_time))
        bucket = self.heartbeat.setdefault(hb_key, {
            "m5_evaluated": 0, "triggers": {}, "removed": {},
            "eligible": 0, "last_bar": bar_time})
        bucket["m5_evaluated"] += 1
        bucket["last_bar"] = max(bucket["last_bar"], bar_time)
        trig = (block or {}).get("trigger") or "none"
        bucket["triggers"][trig] = bucket["triggers"].get(trig, 0) + 1
        if verdict.get("eligible"):
            bucket["eligible"] += 1
        else:
            stage_n = str(verdict.get("stage") or "?")
            bucket["removed"][stage_n] = (
                bucket["removed"].get(stage_n, 0) + 1)

        live_blocked = not verdict.get("eligible")
        rows = [{
            "bar_time": bar_time,
            "signal_id": "practice_v2|%d|%s|%s" % (
                bar_time, trig,
                (block or {}).get("direction") or "?"),
            "decision": ("opened" if verdict.get("eligible")
                         else "blocked"),
            "stage": verdict.get("stage"),
            "gate": None,
            "reason": str(verdict.get("reason") or "")[:400],
            "lane": ("practice_v2_shadow"
                     if not getattr(config, "PRACTICE_V2_LIVE_ENABLED",
                                    False)
                     else "practice_v2"),
            "grade": verdict.get("grade"),
            "live_blocked": bool(live_blocked),
            "blocking_cap": (None if verdict.get("eligible")
                             else verdict.get("stage")),
            "config_snapshot": {
                "logic": getattr(config, "LIVE_LOGIC_VERSION", ""),
                "shared_max_open": getattr(
                    config, "PRACTICE_SHARED_MAX_OPEN", 3),
                "shared_max_daily": getattr(
                    config, "PRACTICE_SHARED_MAX_DAILY_TRADES", 10),
                "shared_risk_pct": getattr(
                    config, "PRACTICE_SHARED_MAX_OPEN_RISK_PCT", 2.0),
                "shared_loss_usd": getattr(
                    config, "PRACTICE_SHARED_DAILY_LOSS_CAP_USD", -25.0),
            },
            "app_running": True,
            "route_armed": bool(route_armed),
            "mt5_connected": True,
        }]
        if bucket["m5_evaluated"] % 12 == 0:
            rows.append({
                "bar_time": bar_time,
                "decision": "heartbeat",
                "stage": "aggregate",
                "gate": None,
                "reason": "v2 detector heartbeat %s: %s" % (
                    hb_key, str(bucket)[:300]),
                "lane": "practice_v2_heartbeat",
                "app_running": True,
                "route_armed": bool(route_armed),
                "mt5_connected": True,
            })
        return rows

    def note_close(self, net, at=None):
        at = time.time() if at is None else float(at)
        self.last_close_at = at
        self.last_close_net = float(net or 0)
        self.realised_today += float(net or 0)
        if float(net or 0) < 0:
            self.consec_losses += 1
            if self.consec_losses >= 3:
                self.paused_until = at + 3600
        elif float(net or 0) > 0:
            self.consec_losses = 0

    def cooldown_ok(self, now=None):
        now = time.time() if now is None else float(now)
        if now < self.paused_until:
            return False, "paused after 3 consecutive losses"
        if self.last_close_net > 0 and now - self.last_close_at < 900:
            return False, "win cooldown (1 M15 bar)"
        if self.last_close_net < 0 and now - self.last_close_at < 2700:
            return False, "loss cooldown (3 M15 bars)"
        return True, "cooldown clear"

    def edge_update(self, closed_rows):
        rows = closed_rows or []
        if len(rows) < 20:
            self.edge_state = "normal"
            return self.edge_state
        wins = [float((r.get("exit") or {}).get("net") or 0)
                for r in rows if float((r.get("exit") or {}).get("net") or 0) > 0]
        losses = [abs(float((r.get("exit") or {}).get("net") or 0))
                  for r in rows if float((r.get("exit") or {}).get("net") or 0) < 0]
        pf = (sum(wins) / sum(losses)) if losses and sum(losses) > 0 else 99.0
        if pf < 0.7 or (len(rows) >= 30 and pf < 1.0):
            self.edge_state = "paused"
        elif pf < 1.0:
            self.edge_state = "reduced"
        else:
            self.edge_state = "normal"
        return self.edge_state


def try_add(route, positions, atr_m15, structure_intact,
            volatility_collapsing, grade, modify_fn, buy=True):
    """
    Scale-in with risk invariant: move earlier stops to
    BE-or-better and VERIFY each moved stop before adding.
    Returns (allowed, reason). The add itself is sent by
    the caller after this returns True.
    """
    allowed, reason = can_add(
        positions, atr_m15, structure_intact,
        volatility_collapsing, grade)
    if not allowed:
        return False, reason
    for p in positions:
        entry = float(p.get("price_open") or p.get("entry") or 0)
        lots = float(p.get("volume") or p.get("lots") or 0.01)
        buf = 0.10 * float(atr_m15 or 0)
        is_buy = buy
        be = entry + buf if is_buy else entry - buf
        current_sl = float(p.get("sl") or 0)
        improves = (be > current_sl) if is_buy else (
            current_sl == 0 or be < current_sl)
        if improves:
            res = modify_fn(int(p["ticket"]), be,
                            "breakeven+buffer stop (v2 add)")
            ok = bool(res.get("ok")) if isinstance(res, dict) else bool(
                getattr(res, "ok", False))
            if not ok:
                return False, (
                    "BE move unverified for ticket %s - add "
                    "refused (risk invariant)" % p.get("ticket"))
    return True, "BE verified; add allowed"
