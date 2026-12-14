"""
Adopted-positions manager (separate lane, DISABLED by default).

Manages ONLY the ticket list in config.ADOPTED_TICKETS (old
manual XAUUSDz positions with no broker stops). Frozen C3 is
untouched: separate state file, separate logic, and the
manager is a no-op while config.ADOPTED_MANAGEMENT_ENABLED
is False.

Rules (owner-approved numbers, config-driven):
  1. Profitable positions get a broker-side breakeven+buffer
     stop immediately (buffer beyond entry, profit side).
     An underwater BUY instead gets a one-time protective stop
     at current price - 2x ATR(H1).
  2. Trailing stop 1.5x ATR(H1), profit-direction only, never
     widened, never removed (enforced here AND in the backend).
  3. Basket floor: close ALL adopted if combined net (after
     costs and swap — MT5 position profit is swap-inclusive;
     measured commission subtracted) falls 40% from the
     highest net since adoption, even before target.
  4. Basket target: close ALL at net >= $250; once reached,
     trailing basket exit on 30% giveback from peak net.

Every action is returned (and audit-logged by the caller)
with old/new stops, net, peak and floor level.
"""

import json
import os
import threading
import time

import config


def state_path():
    configured = getattr(config, "ADOPTED_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "adopted_positions.json")


def _commission_for(canonical):
    table = getattr(config, "COMMISSION_PER_LOT_USD", {}) or {}
    return float(table.get(str(canonical).upper(), 0.0) or 0.0)


def _lots_of(position):
    try:
        return float(position.get("volume")
                     or position.get("lots") or 0)
    except (TypeError, ValueError):
        return 0.0


def _canonical_of(position):
    name = str(position.get("canonical")
               or position.get("symbol") or "").upper()
    for known in ("XAUUSD", "BTCUSD"):
        if name.startswith(known):
            return known
    return name


class AdoptedManager:
    def __init__(self, state_path_override=None, enabled=None):
        self._path = state_path_override or state_path()
        self._lock = threading.Lock()
        self.enabled = (bool(getattr(
            config, "ADOPTED_MANAGEMENT_ENABLED", False))
            if enabled is None else bool(enabled))
        self.tickets = [int(t) for t in
                        (getattr(config, "ADOPTED_TICKETS", ()) or ())]
        self._state = self._load()

    # -- persistence --------------------------------------------------

    def _defaults(self):
        return {
            "tickets": list(self.tickets), "peak_net": None,
            "target_reached": False, "closed": False,
            "started_at": None, "per_ticket": {},
        }

    def _load(self):
        state = self._defaults()
        try:
            with open(self._path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("tickets") is not None:
                state.update(data)
        except Exception:
            pass
        # The ticket list is config-owned; state can never widen it.
        state["tickets"] = list(self.tickets)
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

    # -- net (after costs and swap) ------------------------------------

    @staticmethod
    def basket_net(positions):
        total = 0.0
        for position in positions or []:
            try:
                profit = float(position.get("profit") or 0)
            except (TypeError, ValueError):
                profit = 0.0
            # MT5 position profit is swap-inclusive; measured
            # commission is still to subtract.
            total += profit - _commission_for(
                _canonical_of(position)) * _lots_of(position)
        return round(total, 2)

    # -- evaluation ------------------------------------------------------

    def evaluate(self, positions, modify_fn, close_fn, atr_h1,
                 now=None):
        """
        modify_fn(ticket, new_stop, reason) -> dict/bool.
        close_fn(ticket, reason) -> dict/bool.
        Returns action dicts. No-op ([]) while disabled, closed,
        or when no adopted ticket is open.
        """
        if not self.enabled:
            return []
        now = time.time() if now is None else float(now)
        with self._lock:
            if self._state.get("closed"):
                return []
            wanted = set(int(t) for t in self.tickets)
            adopted = [p for p in (positions or [])
                       if int(p.get("ticket") or 0) in wanted]
            if not adopted:
                return []

            if self._state.get("started_at") is None:
                self._state["started_at"] = now

            net = self.basket_net(adopted)
            peak = self._state.get("peak_net")
            peak = net if peak is None else max(float(peak), net)
            self._state["peak_net"] = peak

            target = float(getattr(
                config, "ADOPTED_BASKET_TARGET_USD", 250.0))
            if net >= target:
                self._state["target_reached"] = True
            floor_level = peak * (1.0 - float(getattr(
                config, "ADOPTED_FLOOR_DRAWDOWN_PCT", 40.0)) / 100.0)
            trailing_level = peak * (1.0 - float(getattr(
                config, "ADOPTED_TRAILING_GIVEBACK_PCT", 30.0)) / 100.0) \
                if self._state.get("target_reached") else None

            actions = []

            def _close_all(trigger):
                for position in adopted:
                    ticket = int(position["ticket"])
                    reason = (
                        "ADOPTED BASKET EXIT (%s): net $%.2f, peak "
                        "$%.2f, floor $%.2f, target $%.2f"
                        % (trigger, net, peak, floor_level, target))
                    result = self._call(close_fn, ticket, reason)
                    actions.append({
                        "ticket": ticket, "action": "basket_close",
                        "reason": reason, "net": net,
                        "peak_net": peak, "floor_level": round(floor_level, 2),
                        "ok": result,
                    })
                self._state["closed"] = True

            if peak > 0 and net <= floor_level:
                _close_all("40% basket floor")
                self._state["target_reached"] = bool(
                    self._state.get("target_reached"))
                self._save()
                return actions
            if trailing_level is not None and net <= trailing_level:
                _close_all("30% trailing after target")
                self._save()
                return actions

            buffer = float(getattr(
                config, "ADOPTED_BE_BUFFER_USD", 2.50))
            trail_mult = float(getattr(
                config, "ADOPTED_TRAIL_ATR_MULT", 1.5))
            buy_mult = float(getattr(
                config, "ADOPTED_BUY_INITIAL_STOP_ATR_MULT", 2.0))
            atr_v = float(atr_h1 or 0)

            per_ticket = self._state.setdefault("per_ticket", {})

            for position in adopted:
                ticket = int(position["ticket"])
                info = per_ticket.setdefault(str(ticket), {
                    "best_price": None, "be_done": False,
                    "initial_done": False, "stop_placed": None})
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
                    result = self._call(
                        modify_fn, ticket, candidate, why)
                    if result:
                        info["stop_placed"] = candidate
                        actions.append({
                            "ticket": ticket, "action": why.split()[0],
                            "old_stop": current_sl,
                            "new_stop": candidate, "reason": why,
                            "net": net, "peak_net": peak,
                            "floor_level": round(floor_level, 2),
                            "ok": True})
                    return result

                # 1) breakeven+buffer (profitable side) or the
                #    one-time underwater-BUY protective stop.
                if is_buy and current < entry and not info["initial_done"]:
                    if atr_v > 0:
                        candidate = current - buy_mult * atr_v
                        if do_modify(candidate,
                                     "initial protective stop (underwater BUY, 2xATR)"):
                            info["initial_done"] = True
                elif not info["be_done"]:
                    be_stop = entry + buffer if is_buy else entry - buffer
                    valid = (be_stop < current) if is_buy \
                        else (be_stop > current)
                    if valid and improves(current_sl, be_stop):
                        if do_modify(be_stop,
                                     "breakeven+buffer stop"):
                            info["be_done"] = True

                # 2) trailing (only once some stop exists).
                effective_sl = info.get("stop_placed") or current_sl
                if effective_sl and atr_v > 0 and (
                        info["be_done"] or info["initial_done"]):
                    candidate = (best - trail_mult * atr_v) if is_buy \
                        else (best + trail_mult * atr_v)
                    if improves(float(effective_sl), candidate):
                        do_modify(candidate, "trail 1.5xATR(H1)")

            self._save()
            return actions

    @staticmethod
    def _call(fn, *args):
        try:
            result = fn(*args)
        except Exception:
            return False
        if isinstance(result, dict):
            return bool(result.get("ok", True))
        return bool(getattr(result, "ok", True))

    def snapshot(self):
        peak = self._state.get("peak_net")
        floor_pct = float(getattr(
            config, "ADOPTED_FLOOR_DRAWDOWN_PCT", 40.0))
        return {
            "enabled": self.enabled,
            "tickets": list(self.tickets),
            "closed": bool(self._state.get("closed")),
            "peak_net": peak,
            "floor_level": (round(float(peak)
                                  * (1.0 - floor_pct / 100.0), 2)
                            if peak is not None else None),
            "trailing_level": (
                round(float(peak) * (1.0 - float(getattr(
                    config, "ADOPTED_TRAILING_GIVEBACK_PCT", 30.0))
                    / 100.0), 2)
                if peak is not None and self._state.get("target_reached")
                else None),
            "target_usd": float(getattr(
                config, "ADOPTED_BASKET_TARGET_USD", 250.0)),
            "target_reached": bool(
                self._state.get("target_reached")),
            "per_ticket": self._state.get("per_ticket") or {},
            "started_at": self._state.get("started_at"),
        }
