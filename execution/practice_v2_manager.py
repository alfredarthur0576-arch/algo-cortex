"""
Practice v2 manager: cooldowns, scale-in invariants,
chandelier/BE stops. Pure helpers + stateful cooldowns;
broker actions via injected callbacks (route backend).
"""

import time

import config
from execution.practice_v2 import can_add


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
