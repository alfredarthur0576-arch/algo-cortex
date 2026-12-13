"""
Tiered drawdown guard - the ONLY new blocking logic in the
reliability layer (preregistered in docs/GATES.md 2026-12-13,
commits f7c3a62 + db5003c, BEFORE this was enabled).

Tiers (realised drawdown % of the account, peak-to-current
realised balance, peak persisted across restarts):
  YELLOW >= DD_YELLOW_PCT (MC p50)  alert only
  ORANGE >= DD_ORANGE_PCT (MC p80)  new sizes halved + alert
  RED    >  DD_RED_PCT  (MC p95)    pause NEW entries only,
         or live PF clearly below the backtest range
         (>= DD_LIVE_BELOW_RANGE_MIN_TRADES closed live trades
         at PF < DD_LIVE_BELOW_RANGE_PF)

Safety-by-construction: this module has NO close, modify or
cancel capability. It is consulted only before a NEW entry is
sent (entry_gate). Open positions, broker stops/targets and
the exit manager are completely untouched by it - there is
simply no API here that could touch them.

RED is edge-triggered: it engages on an upward crossing and,
once the owner resumes (dashboard button or Telegram
/resume), stays disarmed until drawdown falls back below the
red line and crosses again. Auto-resume exists but defaults
OFF (config.DD_GUARD_AUTO_RESUME).
"""

import json
import os
import time

import config

TIER_ORDER = {"green": 0, "yellow": 1, "orange": 2, "red": 3}

STATE_FILENAME = "drawdown_guard.json"


def _state_path():
    configured = getattr(config, "DD_GUARD_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "mt5_route", STATE_FILENAME)


class DrawdownGuard:
    def __init__(self, state_path=None, on_transition=None):
        self._path = state_path or _state_path()
        self._on_transition = on_transition
        self.enabled = bool(getattr(config, "DD_GUARD_ENABLED", True))
        self.yellow_pct = float(getattr(config, "DD_YELLOW_PCT", 14.40))
        self.orange_pct = float(getattr(config, "DD_ORANGE_PCT", 17.92))
        self.red_pct = float(getattr(config, "DD_RED_PCT", 21.34))
        self.live_pf_limit = float(
            getattr(config, "DD_LIVE_BELOW_RANGE_PF", 0.70))
        self.live_min_trades = int(
            getattr(config, "DD_LIVE_BELOW_RANGE_MIN_TRADES", 30))
        self.auto_resume = bool(
            getattr(config, "DD_GUARD_AUTO_RESUME", False))
        self._state = self._load()

    # -- persistence ------------------------------------------------

    def _load(self):
        defaults = {
            "peak_balance": None, "tier": "green", "dd_pct": 0.0,
            "red_paused": False, "red_edge_available": True,
            "orange_counter": 0, "resumes": [], "transitions": [],
            "updated_at": None,
        }
        try:
            with open(self._path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                defaults.update(data)
        except Exception:
            pass
        return defaults

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, indent=1, default=str)
            os.replace(tmp, self._path)
        except Exception:
            pass

    # -- evaluation ---------------------------------------------------

    def evaluate(self, balance, live_pf=None, live_closed_trades=0):
        """
        Update the tier from the current realised balance.
        Returns a snapshot dict. Never touches positions.
        """
        state = self._state
        previous_tier = state.get("tier") or "green"
        try:
            balance = float(balance)
        except (TypeError, ValueError):
            return self.snapshot()

        peak = state.get("peak_balance")
        if peak is None or balance > float(peak):
            peak = balance
            state["peak_balance"] = peak
        peak = float(peak)
        dd_pct = ((peak - balance) / peak * 100.0) if peak > 0 else 0.0
        state["dd_pct"] = round(dd_pct, 4)

        live_below = (
            live_pf is not None
            and int(live_closed_trades or 0) >= self.live_min_trades
            and float(live_pf) < self.live_pf_limit)

        raw_tier = "green"
        if dd_pct >= self.yellow_pct:
            raw_tier = "yellow"
        if dd_pct >= self.orange_pct:
            raw_tier = "orange"
        red_raw = dd_pct > self.red_pct or live_below
        if red_raw:
            raw_tier = "red"

        # Edge-triggered RED: engage on crossing, stay disarmed
        # after an owner resume until DD falls back below red.
        if red_raw and self.enabled and state.get("red_edge_available", True) \
                and not state.get("red_paused"):
            state["red_paused"] = True
            state["red_edge_available"] = False
        if not red_raw:
            state["red_edge_available"] = True
            if self.auto_resume and state.get("red_paused"):
                state["red_paused"] = False

        if state.get("red_paused") and self.enabled:
            tier = "red"
        elif TIER_ORDER.get(raw_tier, 0) >= TIER_ORDER["orange"]:
            tier = raw_tier if raw_tier == "orange" else "orange"
        else:
            tier = raw_tier
        if live_below and state.get("red_paused"):
            tier = "red"

        state["tier"] = tier
        state["live_below_range"] = bool(live_below)
        state["updated_at"] = time.time()

        changed = tier != previous_tier
        self._save()
        if changed:
            event = {
                "tier": tier, "previous_tier": previous_tier,
                "dd_pct": round(dd_pct, 4), "at": time.time(),
                "live_below_range": bool(live_below),
            }
            state.setdefault("transitions", []).append(event)
            state["transitions"] = state["transitions"][-50:]
            self._save()
            if self._on_transition is not None:
                try:
                    self._on_transition(event)
                except Exception:
                    pass
        return self.snapshot()

    def entry_gate(self):
        """
        Consulted ONLY before sending a new entry.
        Returns {allowed, size_multiplier, tier, reason}.

        ORANGE halving: multiplier 0.5. At the broker minimum lot
        (0.01 fixed) a literal half lot cannot be sent, so the
        gate deterministically allows alternate entries only -
        the other half are withheld WITH the reason recorded by
        the caller. Above minimum lot the caller applies the
        0.5 multiplier to the requested size.
        """
        if not self.enabled:
            return {"allowed": True, "size_multiplier": 1.0,
                    "tier": self._state.get("tier", "green"),
                    "reason": "drawdown guard disabled"}
        tier = self._state.get("tier", "green")
        dd_pct = float(self._state.get("dd_pct") or 0.0)
        if self._state.get("red_paused"):
            return {"allowed": False, "size_multiplier": 0.0,
                    "tier": "red",
                    "reason": (
                        "RED drawdown tier (%.2f%% realised "
                        "drawdown): new entries paused. Open "
                        "positions, stops and the exit manager "
                        "are unaffected. Resume from the "
                        "dashboard or Telegram /resume."
                        % dd_pct)}
        if tier == "orange":
            counter = int(self._state.get("orange_counter") or 0) + 1
            self._state["orange_counter"] = counter
            self._save()
            if counter % 2 == 0:
                return {"allowed": False, "size_multiplier": 0.5,
                        "tier": "orange",
                        "reason": (
                            "ORANGE drawdown tier (%.2f%%): size "
                            "halved - this entry withheld at the "
                            "broker minimum lot." % dd_pct)}
            return {"allowed": True, "size_multiplier": 0.5,
                    "tier": "orange",
                    "reason": "ORANGE drawdown tier: size halved"}
        return {"allowed": True, "size_multiplier": 1.0, "tier": tier,
                "reason": "tier %s" % tier}

    def resume(self, source="dashboard"):
        """Owner override: disarm RED until the next crossing."""
        self._state["red_paused"] = False
        self._state["red_edge_available"] = False
        self._state.setdefault("resumes", []).append(
            {"source": source, "at": time.time(),
             "dd_pct": self._state.get("dd_pct")})
        self._save()
        return self.snapshot()

    def snapshot(self):
        state = self._state
        return {
            "enabled": self.enabled,
            "tier": state.get("tier", "green"),
            "dd_pct": float(state.get("dd_pct") or 0.0),
            "yellow_pct": self.yellow_pct,
            "orange_pct": self.orange_pct,
            "red_pct": self.red_pct,
            "red_paused": bool(state.get("red_paused")),
            "peak_balance": state.get("peak_balance"),
            "live_below_range": bool(state.get("live_below_range")),
            "auto_resume": self.auto_resume,
            "resumes": (state.get("resumes") or [])[-5:],
            "last_transition": (state.get("transitions") or [None])[-1],
            "updated_at": state.get("updated_at"),
        }


_guard = None


def get_guard(on_transition=None):
    global _guard
    if _guard is None:
        _guard = DrawdownGuard(on_transition=on_transition)
    return _guard
