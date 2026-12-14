"""
Practice-positions manager (adopted-style, dynamic tickets).

Owner instruction 2026-12-14: practice positions sit under
adopted-style management - broker-side breakeven+buffer stop,
1.5xATR(H1) trailing (profit-direction only, never widened,
never removed; enforced here AND in the backend), basket
target with 30% peak trailing, and a 40%-from-peak basket
floor. Net is after costs and swap, exactly as the adopted
lane measures it (shared basket_net).

Unlike the adopted lane (a fixed config ticket list), the
practice ticket set is dynamic: the caller passes the broker
positions that belong to practice ledger fills. Baskets are
episodes: once a basket exit closes the episode, the next
practice position starts a fresh peak/floor state.

Recording only until a stop actually improves or a basket
exit fires; every action is returned for the caller's audit
log. Separate state file; frozen C3 and the adopted lane are
untouched.
"""

import json
import os
import threading
import time

import config
from execution.adopted_manager import AdoptedManager


def state_path():
    configured = getattr(config, "PRACTICE_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "practice_positions.json")


class PracticeManager:
    def __init__(self, state_path_override=None, enabled=None):
        self._path = state_path_override or state_path()
        self._lock = threading.Lock()
        self.enabled = (bool(getattr(
            config, "PRACTICE_MODE_ENABLED", False))
            if enabled is None else bool(enabled))
        self._state = self._load()

    def _defaults(self):
        return {
            "peak_net": None, "target_reached": False,
            "closed": False, "started_at": None, "per_ticket": {},
        }

    def _load(self):
        state = self._defaults()
        try:
            with open(self._path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                state.update(data)
        except Exception:
            pass
        return state

    def _save(self):
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            tmp = self._path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self._state, fh, indent=1, default=str)
            os.replace(tmp, self._path)
        except Exception:
            pass

    @staticmethod
    def basket_net(positions):
        return AdoptedManager.basket_net(positions)

    def evaluate(self, positions, modify_fn, close_fn, atr_h1,
                 now=None):
        """
        AdoptedManager.evaluate semantics, dynamic ticket set.
        `positions` must already be filtered to practice fills.
        """
        if not self.enabled:
            return []
        now = time.time() if now is None else float(now)
        with self._lock:
            if self._state.get("closed"):
                if positions:
                    return []
                # Episode finished and the book is flat: the next
                # practice position starts a fresh basket state.
                self._state = self._defaults()
                self._save()
                return []

            if not positions:
                return []

            if self._state.get("started_at") is None:
                self._state["started_at"] = now

            net = self.basket_net(positions)
            peak = self._state.get("peak_net")
            peak = net if peak is None else max(float(peak), net)
            self._state["peak_net"] = peak

            target = float(getattr(
                config, "PRACTICE_BASKET_TARGET_USD", 250.0))
            if net >= target:
                self._state["target_reached"] = True
            floor_level = peak * (1.0 - float(getattr(
                config, "PRACTICE_FLOOR_DRAWDOWN_PCT", 40.0)) / 100.0)
            trailing_level = peak * (1.0 - float(getattr(
                config, "PRACTICE_TRAILING_GIVEBACK_PCT", 30.0))
                / 100.0) if self._state.get("target_reached") else None

            actions = []

            def _close_all(trigger):
                for position in positions:
                    ticket = int(position["ticket"])
                    reason = (
                        "PRACTICE BASKET EXIT (%s): net $%.2f, peak "
                        "$%.2f, floor $%.2f, target $%.2f"
                        % (trigger, net, peak, floor_level, target))
                    result = AdoptedManager._call(
                        close_fn, ticket, reason)
                    actions.append({
                        "ticket": ticket, "action": "basket_close",
                        "reason": reason, "net": net,
                        "peak_net": peak,
                        "floor_level": round(floor_level, 2),
                        "ok": result,
                    })
                self._state["closed"] = True

            if peak > 0 and net <= floor_level:
                _close_all("40% basket floor")
                self._save()
                return actions
            if trailing_level is not None and net <= trailing_level:
                _close_all("30% trailing after target")
                self._save()
                return actions

            buffer = float(getattr(
                config, "PRACTICE_BE_BUFFER_USD", 2.50))
            trail_mult = float(getattr(
                config, "PRACTICE_TRAIL_ATR_MULT", 1.5))
            atr_v = float(atr_h1 or 0)
            per_ticket = self._state.setdefault("per_ticket", {})

            for position in positions:
                ticket = int(position["ticket"])
                info = per_ticket.setdefault(str(ticket), {
                    "best_price": None, "be_done": False,
                    "stop_placed": None})
                is_buy = int(position.get("type") or 0) == 0 \
                    or str(position.get("direction") or "").upper() == "BUY"
                entry = float(position.get("price_open")
                              or position.get("entry") or 0)
                current = float(position.get("price_current")
                                or position.get("price_open") or 0)
                if entry <= 0 or current <= 0:
                    continue
                current_sl = float(position.get("sl") or 0)

                best = info.get("best_price")
                if best is None:
                    best = current
                best = max(best, current) if is_buy \
                    else min(best, current)
                info["best_price"] = best

                def improves(old_sl, candidate):
                    if old_sl <= 0:
                        return True
                    return candidate > old_sl if is_buy \
                        else candidate < old_sl

                def do_modify(candidate, why):
                    if atr_v <= 0 and why.startswith("trail"):
                        return False
                    if not improves(current_sl, candidate):
                        return False
                    result = AdoptedManager._call(
                        modify_fn, ticket, candidate, why)
                    if result:
                        info["stop_placed"] = candidate
                        actions.append({
                            "ticket": ticket,
                            "action": why.split()[0],
                            "old_stop": current_sl,
                            "new_stop": candidate, "reason": why,
                            "net": net, "peak_net": peak,
                            "floor_level": round(floor_level, 2),
                            "ok": True})
                    return result

                # 1) Breakeven+buffer once price is on the profit
                #    side of that stop. Practice fills always carry
                #    a broker stop already, so there is no
                #    underwater-protective-stop branch (that was
                #    for stop-less adopted manual tickets).
                if not info["be_done"]:
                    be_stop = entry + buffer if is_buy \
                        else entry - buffer
                    valid = (be_stop < current) if is_buy \
                        else (be_stop > current)
                    if valid and improves(current_sl, be_stop):
                        if do_modify(be_stop,
                                     "breakeven+buffer stop"):
                            info["be_done"] = True

                # 2) Trailing 1.5xATR(H1) from the best price seen,
                #    only once breakeven is banked (adopted rule).
                effective_sl = info.get("stop_placed") or current_sl
                if effective_sl and atr_v > 0 and info["be_done"]:
                    candidate = (best - trail_mult * atr_v) if is_buy \
                        else (best + trail_mult * atr_v)
                    if improves(float(effective_sl), candidate):
                        do_modify(candidate, "trail 1.5xATR(H1)")

            self._save()
            return actions

    def snapshot(self):
        peak = self._state.get("peak_net")
        floor_pct = float(getattr(
            config, "PRACTICE_FLOOR_DRAWDOWN_PCT", 40.0))
        return {
            "enabled": self.enabled,
            "closed": bool(self._state.get("closed")),
            "peak_net": peak,
            "floor_level": (round(float(peak)
                                  * (1.0 - floor_pct / 100.0), 2)
                            if peak is not None else None),
            "trailing_level": (
                round(float(peak) * (1.0 - float(getattr(
                    config, "PRACTICE_TRAILING_GIVEBACK_PCT", 30.0))
                    / 100.0), 2)
                if peak is not None and self._state.get("target_reached")
                else None),
            "target_usd": float(getattr(
                config, "PRACTICE_BASKET_TARGET_USD", 250.0)),
            "target_reached": bool(
                self._state.get("target_reached")),
            "per_ticket": self._state.get("per_ticket") or {},
            "started_at": self._state.get("started_at"),
        }
