"""
Practice-positions manager (adopted-style stops + fast-basket
exits, practice tickets only).

Owner-confirmed 2026-12-14:
  * Broker-side breakeven+buffer stop ($2.50 past entry) and
    1.5xATR(H1) trailing stop, profit-direction only, never
    widened/removed (enforced here AND in the backend) -
    kept from the adopted lane.
  * The adopted $250 basket target / 40% floor are REPLACED
    by the preregistered fast-basket exit rule
    (execution/exit_manager.py): basket of 3+ closes at net
    >= $1.00 per 0.01 lot (scaled by total lots), accepting
    $0.70 per 0.01 once profit falls back from its peak;
    a single position arms at $2.00 per 0.01, closes on a
    30% giveback from peak, hard close at $8.00 per 0.01.
    Never closes at a net loss under this rule. Exactly 2
    positions: neither rule applies (SL/TP only).
  * Weekend rule: at/after Friday 20:00 UTC all practice
    positions are flattened (risk-off close; may realise a
    loss - this is separate from the basket rule above).

Gold's mode is "fast_basket" FOR THIS LANE ONLY: the caller
passes only practice-filled positions, and the internal
ExitManager is called with mode_of=lambda _: PRACTICE_EXIT_MODE.
The global SYMBOL_STRATEGY_MODE for XAUUSD stays "trend", so
the scanner's main exit manager still never touches any
non-practice XAUUSD position. Proven in
tests/test_practice_mode.py.

Separate state file (per-ticket stop state); the basket
peaks live in the internal ExitManager instance owned by
the scanner for the process lifetime, like the main one.
"""

import json
import os
import threading
import time

import config
from execution.adopted_manager import AdoptedManager
from execution.exit_manager import ExitManager


def state_path():
    configured = getattr(config, "PRACTICE_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "practice_positions.json")


def _is_weekend_flatten_time(now):
    """True at/after the configured Friday hour (UTC)."""
    tm = time.gmtime(float(now))
    return (tm.tm_wday == int(getattr(
                config, "PRACTICE_WEEKEND_WEEKDAY", 4))
            and tm.tm_hour >= int(getattr(
                config, "PRACTICE_WEEKEND_HOUR_UTC", 20)))


class PracticeManager:
    def __init__(self, state_path_override=None, enabled=None):
        self._path = state_path_override or state_path()
        self._lock = threading.Lock()
        self.enabled = (bool(getattr(
            config, "PRACTICE_MODE_ENABLED", False))
            if enabled is None else bool(enabled))
        self._state = self._load()
        self._exit_manager = ExitManager()

    def _defaults(self):
        return {"started_at": None, "per_ticket": {}}

    def _load(self):
        state = self._defaults()
        try:
            with open(self._path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                for key in state:
                    if key in data:
                        state[key] = data[key]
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
        Weekend flatten first, then fast-basket exits (practice
        tickets only, lane mode), then BE/trail stop management
        for whatever remains open. `positions` must already be
        filtered to practice fills by the caller.
        """
        if not self.enabled:
            return []
        now = time.time() if now is None else float(now)
        with self._lock:
            if not positions:
                return []

            if self._state.get("started_at") is None:
                self._state["started_at"] = now

            actions = []

            # ---- Weekend flatten (Friday >= 20:00 UTC) ----------
            if _is_weekend_flatten_time(now):
                for position in positions:
                    ticket = int(position["ticket"])
                    reason = (
                        "PRACTICE WEEKEND FLATTEN (Friday %02d:00 UTC "
                        "rule): closing all practice positions before "
                        "the weekend close (net $%.2f)"
                        % (int(getattr(
                            config, "PRACTICE_WEEKEND_HOUR_UTC", 20)),
                           float(position.get("profit") or 0)))
                    result = AdoptedManager._call(
                        close_fn, ticket, reason)
                    actions.append({
                        "ticket": ticket, "action": "weekend_close",
                        "reason": reason,
                        "net": float(position.get("profit") or 0),
                        "ok": result,
                    })
                self._save()
                return actions

            # ---- Fast-basket exits (practice lane mode only) -----
            closed_ok = set()
            try:
                exit_actions = self._exit_manager.evaluate(
                    positions,
                    close_fn=close_fn,
                    mode_of=lambda _canon: str(getattr(
                        config, "PRACTICE_EXIT_MODE", "fast_basket")),
                )
            except Exception:
                exit_actions = []
            for action in exit_actions or []:
                item = dict(action)
                item["action"] = (
                    "basket_close"
                    if str(item.get("rule") or "").startswith("basket")
                    else "single_close")
                # Lane provenance on every audit row.
                item["source"] = "practice"
                actions.append(item)
                if item.get("ok"):
                    closed_ok.add(int(item["ticket"]))

            remaining = [p for p in positions
                         if int(p.get("ticket") or 0) not in closed_ok]

            # ---- BE+buffer and trailing stops (adopted-style) ----
            buffer = float(getattr(
                config, "PRACTICE_BE_BUFFER_USD", 2.50))
            trail_mult = float(getattr(
                config, "PRACTICE_TRAIL_ATR_MULT", 1.5))
            atr_v = float(atr_h1 or 0)
            per_ticket = self._state.setdefault("per_ticket", {})

            for position in remaining:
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
                            "source": "practice",
                            "ok": True})
                    return result

                if not info["be_done"]:
                    be_stop = entry + buffer if is_buy \
                        else entry - buffer
                    valid = (be_stop < current) if is_buy \
                        else (be_stop > current)
                    if valid and improves(current_sl, be_stop):
                        if do_modify(be_stop,
                                     "breakeven+buffer stop"):
                            info["be_done"] = True

                effective_sl = info.get("stop_placed") or current_sl
                if effective_sl and atr_v > 0 and info["be_done"]:
                    candidate = (best - trail_mult * atr_v) if is_buy \
                        else (best + trail_mult * atr_v)
                    if improves(float(effective_sl), candidate):
                        do_modify(candidate, "trail 1.5xATR(H1)")

            self._save()
            return actions

    def snapshot(self):
        return {
            "enabled": self.enabled,
            "mode": str(getattr(
                config, "PRACTICE_EXIT_MODE", "fast_basket")),
            "global_xau_mode": str(getattr(
                config, "SYMBOL_STRATEGY_MODE", {}).get("XAUUSD", "")),
            "weekend_rule": {
                "weekday": int(getattr(
                    config, "PRACTICE_WEEKEND_WEEKDAY", 4)),
                "hour_utc": int(getattr(
                    config, "PRACTICE_WEEKEND_HOUR_UTC", 20)),
            },
            "basket_peak": {
                str(k): {"tickets": sorted(v[0]), "peak": v[1]}
                for k, v in self._exit_manager._basket_peak.items()
            },
            "single_peak": dict(self._exit_manager._single_peak),
            "per_ticket": self._state.get("per_ticket") or {},
            "started_at": self._state.get("started_at"),
        }
