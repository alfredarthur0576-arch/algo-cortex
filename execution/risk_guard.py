"""
Risk guard, phase 1 (owner instruction 2026-12-16): stop
protection and risk visibility ONLY. No strategy, signal or
exit-rule changes live here.

  1. Emergency stop guard: sweep_emergency_stops() covers EVERY
     open position on the account, any magic (including manual
     magic 0). A position with no broker SL gets one at
     1.5 x ATR14(H1) from the current price, placed through the
     backend's modify_stop (profit-direction only, never widened,
     never removed - enforced again in the backend). Positions
     that already have a stop are never touched.
  2. Per-order risk card: build_risk_card() prices every order
     before it is sent - stop distance in $, risk in $ and % of
     the $2,000 virtual basis, combined open risk including the
     proposed order, and the remaining room under the shared
     cross-lane caps.
  3. Hard per-trade max loss: any order whose broker-stop risk
     exceeds 1.5% of the $2,000 virtual basis ($30.00) is refused
     with the exact reason; every refusal is counted (persisted)
     so how often the cap binds is on the record.

Post-fill SL/TP verification lives in execution/mt5_backend.py
(MT5Backend._post_fill_guard), next to the send site it guards.
"""

import json
import os
import threading
import time

import config

VIRTUAL_BASIS_USD = 2000.0
_LOCK = threading.Lock()
_STATE = None
_ATTEMPTS = {}          # ticket -> last modify attempt epoch


def _enabled():
    return bool(getattr(config, "RISK_GUARD_ENABLED", True))


def _cap_pct():
    return float(getattr(
        config, "RISK_GUARD_MAX_STOP_RISK_PCT_VIRTUAL", 1.5))


def _emergency_mult():
    return float(getattr(
        config, "RISK_GUARD_EMERGENCY_STOP_ATR_MULT", 1.5))


def _contract_for(canonical, contract=None):
    if contract:
        return float(contract)
    try:
        from execution import symbol_specs

        return symbol_specs.contract_for(canonical)
    except Exception:
        spec = (getattr(config, "INSTRUMENTS", {}) or {}).get(
            str(canonical or "").upper()) or {}
        return float(spec.get("contract") or 0) or 0.0


def stop_risk_usd(reference_price, stop_loss, lots, contract):
    """Dollars lost if the broker stop is hit at the reference price."""
    try:
        return (abs(float(reference_price) - float(stop_loss))
                * float(contract) * float(lots))
    except (TypeError, ValueError):
        return 0.0


def build_risk_card(canonical, direction, lots, reference_price,
                    stop_loss, take_profit=None, contract=None,
                    shared_counts=None, counter_regime=None,
                    regime_line=None):
    """Pure per-order risk card + the hard per-trade cap verdict."""
    basis = float(getattr(
        config, "PRACTICE_V2_VIRTUAL_BASIS_USD", VIRTUAL_BASIS_USD)
        or VIRTUAL_BASIS_USD)
    cap_pct = _cap_pct()
    cap_usd = round(basis * cap_pct / 100.0, 2)
    contract_v = _contract_for(canonical, contract)
    try:
        ref = float(reference_price)
        stop = float(stop_loss)
        lots_v = float(lots)
    except (TypeError, ValueError):
        ref = stop = lots_v = 0.0
    distance = abs(ref - stop) if ref > 0 and stop > 0 else 0.0
    risk = round(distance * contract_v * lots_v, 2) \
        if contract_v > 0 else 0.0
    counts = shared_counts or {}
    open_risk_now = float(counts.get("open_risk_usd") or 0.0)
    shared_cap_usd = float(counts.get("risk_cap_usd") or 40.0)
    allowed = True
    reason = ""
    if ref <= 0 or stop <= 0 or contract_v <= 0 or lots_v <= 0:
        allowed = False
        reason = (
            "RISK GUARD: the stop risk cannot be sized (reference, "
            "stop, contract or lots unreadable). Refusing rather "
            "than guessing.")
    elif risk > cap_usd + 1e-9:
        allowed = False
        reason = (
            "RISK GUARD per-trade max loss: this order's broker "
            "stop risks $%.2f (%.2f%% of the $%.0f virtual basis), "
            "above the %.2f%% cap of $%.2f. Order refused; nothing "
            "was sent. Fix: a tighter stop or a smaller size "
            "(0.01 is already the minimum lot), or owner approval "
            "to raise RISK_GUARD_MAX_STOP_RISK_PCT_VIRTUAL."
            % (risk, risk / basis * 100.0, basis, cap_pct, cap_usd))
    return {
        "canonical": str(canonical or "").upper(),
        "direction": str(direction or "").upper(),
        "lots": lots_v,
        "reference_price": ref,
        "stop_loss": stop,
        "take_profit": (float(take_profit)
                        if take_profit not in (None, "") else None),
        "contract_size": contract_v,
        "stop_distance_price": round(distance, 5),
        "stop_risk_usd": risk,
        "stop_risk_pct_virtual": round(risk / basis * 100.0, 3),
        "per_trade_cap_usd": cap_usd,
        "per_trade_cap_pct": cap_pct,
        "per_trade_headroom_usd": round(cap_usd - risk, 2),
        "virtual_basis_usd": basis,
        "combined_open_risk_usd": round(open_risk_now, 2),
        "combined_open_risk_incl_usd": round(open_risk_now + risk, 2),
        "shared": {
            "open": counts.get("open"),
            "max_open": counts.get("max_open"),
            "today": counts.get("today"),
            "max_daily": counts.get("max_daily"),
            "risk_cap_usd": shared_cap_usd,
            "risk_room_after_usd": round(
                shared_cap_usd - open_risk_now - risk, 2),
        },
        "allowed": allowed,
        "refusal_reason": reason,
        "counter_regime": counter_regime,
        "regime_line": regime_line,
        "checked_at": time.time(),
    }


# ---- persisted counters (how often the cap binds, emergency fires) --

def _state_path():
    configured = getattr(config, "RISK_GUARD_STATE_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "risk_guard_state.json")


def _load_state():
    global _STATE
    if _STATE is not None:
        return _STATE
    state = {"binds": 0, "last_bind": None,
             "emergency_count": 0, "last_emergency": None,
             "last_risk_card": None}
    try:
        with open(_state_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            state.update(data)
    except Exception:
        pass
    _STATE = state
    return _STATE


def _save_state():
    try:
        path = _state_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(_STATE, fh, indent=1, default=str)
        os.replace(tmp, path)
    except Exception:
        pass


def reset_for_tests():
    global _STATE
    _STATE = None
    _ATTEMPTS.clear()
    _load_state()


def record_card(card):
    """Remember the latest card so status surfaces can show it."""
    with _LOCK:
        state = _load_state()
        state["last_risk_card"] = card
        _save_state()


def record_refusal(card):
    """Count one per-trade-cap bind. Returns the running total."""
    with _LOCK:
        state = _load_state()
        state["binds"] = int(state.get("binds") or 0) + 1
        state["last_bind"] = {
            "at": time.time(), "card": card,
            "reason": (card or {}).get("refusal_reason", ""),
        }
        _save_state()
        return state["binds"]


def status():
    with _LOCK:
        state = _load_state()
        return {
            "enabled": _enabled(),
            "virtual_basis_usd": float(getattr(
                config, "PRACTICE_V2_VIRTUAL_BASIS_USD",
                VIRTUAL_BASIS_USD) or VIRTUAL_BASIS_USD),
            "per_trade_cap_pct": _cap_pct(),
            "per_trade_cap_usd": round(
                float(getattr(config, "PRACTICE_V2_VIRTUAL_BASIS_USD",
                              VIRTUAL_BASIS_USD) or VIRTUAL_BASIS_USD)
                * _cap_pct() / 100.0, 2),
            "emergency_stop_atr_mult": _emergency_mult(),
            "max_loss_binds": int(state.get("binds") or 0),
            "last_bind": state.get("last_bind"),
            "emergency_count": int(state.get("emergency_count") or 0),
            "last_emergency": state.get("last_emergency"),
            "averaging_flags": int(state.get("averaging_flags") or 0),
            "last_averaging_down": state.get("last_averaging_down"),
            "last_risk_card": state.get("last_risk_card"),
        }


# ---- averaging-down flag (alert/banner only, never blocks) --------


def _position_risk_known(position, canonical):
    """Broker-stop risk in $ if a stop exists, else None."""
    try:
        entry = float(position.get("price_open")
                      or position.get("entry") or 0)
        stop = float(position.get("sl")
                     or position.get("stop_loss") or 0)
        lots = float(position.get("volume")
                     or position.get("lots") or 0.01)
    except (TypeError, ValueError):
        return None
    contract = _contract_for(canonical)
    if entry <= 0 or stop <= 0 or contract <= 0:
        return None
    return abs(entry - stop) * contract * lots


def detect_averaging_down(prev_seen, positions,
                          stops_attached_tickets=None):
    """
    Flag adds-to-losers: a NEW ticket (absent from prev_seen)
    opened in the same symbol+direction as an already-open
    position that is currently in loss. Pure. prev_seen maps
    ticket -> {"symbol", "direction"}. Alert/banner only - this
    never blocks anything.
    """
    prev_seen = prev_seen or {}
    attached = set(stops_attached_tickets or ())
    current = {}
    for p in positions or []:
        if not isinstance(p, dict):
            continue
        t = int(p.get("ticket") or 0)
        if t > 0:
            current[t] = p
    flags = []
    for ticket, pos in current.items():
        if ticket in prev_seen:
            continue
        canonical = _canonical_of(pos)
        direction = "BUY" if _is_buy(pos) else "SELL"
        existing = []
        for old_ticket in prev_seen:
            if old_ticket == ticket or old_ticket not in current:
                continue
            old = current[old_ticket]
            if _canonical_of(old) != canonical:
                continue
            if ("BUY" if _is_buy(old) else "SELL") != direction:
                continue
            try:
                old_profit = float(old.get("profit") or 0)
            except (TypeError, ValueError):
                old_profit = 0.0
            if old_profit < 0:
                existing.append(old_ticket)
        if not existing:
            continue
        involved = [current[t] for t in existing] + [pos]
        known_risk = 0.0
        unstopped = 0
        for item in involved:
            r = _position_risk_known(item, _canonical_of(item))
            if r is None:
                unstopped += 1
            else:
                known_risk += r
        all_stopped = all(
            float(p.get("sl") or p.get("stop_loss") or 0) > 0
            or int(p.get("ticket") or 0) in attached
            for p in involved)
        flags.append({
            "event": "averaging_down_flag",
            "at": time.time(),
            "new_ticket": ticket,
            "existing_tickets": sorted(existing),
            "symbol": str(pos.get("symbol") or canonical),
            "canonical": canonical,
            "direction": direction,
            "combined_risk_usd": round(known_risk, 2),
            "unstopped_count": unstopped,
            "emergency_stop_attached": bool(all_stopped),
            "reason": (
                "ADDING TO A LOSER: ticket %d (%s %s) opened in "
                "the same direction as open losing ticket(s) %s. "
                "Combined stop risk $%.2f%s. Emergency stop %s. "
                "Flag only - nothing blocked."
                % (ticket, direction, pos.get("symbol") or canonical,
                   sorted(existing), known_risk,
                   " (+%d unstopped)" % unstopped if unstopped else "",
                   "attached to all involved positions"
                   if all_stopped else
                   "NOT attached to all involved positions")),
        })
    return flags


def averaging_records_path():
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "averaging_down.jsonl")


def append_averaging_record(record):
    """Append one flag/outcome row for the weekly review."""
    try:
        path = averaging_records_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        return True
    except Exception:
        return False


def note_averaging_down(flag):
    with _LOCK:
        state = _load_state()
        state["averaging_flags"] = int(state.get("averaging_flags") or 0) + 1
        state["last_averaging_down"] = flag
        _save_state()


# ---- emergency stop guard -------------------------------------------

def _canonical_of(position):
    name = str(position.get("canonical")
               or position.get("symbol") or "").upper()
    for known in ("XAUUSD", "BTCUSD"):
        if name.startswith(known):
            return known
    return name


def _is_buy(position):
    if str(position.get("direction") or "").upper() == "BUY":
        return True
    if str(position.get("direction") or "").upper() == "SELL":
        return False
    return int(position.get("type") or 0) == 0


def _call_ok(fn, *args):
    try:
        result = fn(*args)
    except Exception:
        return False
    if isinstance(result, dict):
        return bool(result.get("ok", True))
    return bool(getattr(result, "ok", True))


def _default_alert(action):
    """Best-effort Telegram alert (dormant without .env creds)."""
    try:
        from core.alerts import TelegramAlerter

        TelegramAlerter().alert_emergency_stop(
            ticket=action.get("ticket"),
            symbol=action.get("symbol"),
            direction=action.get("direction"),
            magic=action.get("magic"),
            stop=action.get("new_stop"),
            atr_h1=action.get("atr_h1"),
            ok=bool(action.get("ok")))
    except Exception:
        pass


def sweep_emergency_stops(positions, atr_by_canonical, modify_fn,
                          alert_fn=None, canonical_of=None,
                          now=None, retry_cooldown_s=20.0):
    """
    Place a broker-side stop on every position that has none.

    Applies to ALL positions on the account, any magic number,
    manual (0) included. A position that already carries a broker
    SL is never touched. Stop = current price -/+ 1.5 x ATR14(H1)
    (below for BUY, above for SELL), placed via modify_fn (the
    backend's modify_stop: profit-direction only, never widened,
    never removed, demo-proved at the send site, read-back
    verified). Returns one action dict per uncovered position;
    positions with a stop produce no action and no broker call.
    """
    if not _enabled():
        return []
    now = time.time() if now is None else float(now)
    atr_by_canonical = atr_by_canonical or {}
    alert = _default_alert if alert_fn is None else alert_fn
    actions = []
    for position in positions or []:
        if not isinstance(position, dict):
            continue
        try:
            sl = float(position.get("sl")
                       or position.get("stop_loss") or 0)
        except (TypeError, ValueError):
            sl = 0.0
        if sl > 0:
            continue                    # already protected: untouched
        ticket = int(position.get("ticket") or 0)
        if ticket <= 0:
            continue
        canonical = None
        if canonical_of is not None:
            try:
                canonical = canonical_of(position)
            except Exception:
                canonical = None
        canonical = canonical or _canonical_of(position)
        symbol = str(position.get("symbol") or canonical)
        buy = _is_buy(position)
        try:
            current = float(position.get("price_current")
                            or position.get("current")
                            or position.get("price_open") or 0)
        except (TypeError, ValueError):
            current = 0.0
        atr = atr_by_canonical.get(canonical)
        if atr is None:
            atr = atr_by_canonical.get(symbol)
        try:
            atr_v = float(atr or 0)
        except (TypeError, ValueError):
            atr_v = 0.0
        base = {
            "ticket": ticket,
            "magic": int(position.get("magic") or 0),
            "symbol": symbol,
            "canonical": canonical,
            "direction": "BUY" if buy else "SELL",
            "action": "emergency_stop",
            "old_stop": 0.0,
            "atr_h1": atr_v,
            "current_price": current,
            "at": now,
        }
        if atr_v <= 0 or current <= 0:
            actions.append({**base, "ok": False, "new_stop": None,
                            "skipped": True,
                            "reason": (
                                "Emergency stop guard: no usable "
                                "ATR14(H1) or current price for %s, so "
                                "no stop was placed on ticket %d. "
                                "Fix: terminal connected with H1 "
                                "history loaded."
                                % (canonical, ticket))})
            continue
        last_try = _ATTEMPTS.get(ticket)
        if last_try is not None and now - last_try < retry_cooldown_s:
            continue                    # rate-limited; next pass retries
        _ATTEMPTS[ticket] = now
        candidate = (current - _emergency_mult() * atr_v) if buy \
            else (current + _emergency_mult() * atr_v)
        reason = (
            "EMERGENCY STOP (risk guard): ticket %d (%s %s, magic %d) "
            "had NO broker stop. Placing %.5f = current %.5f %s "
            "1.5xATR14(H1)=%.5f, profit-direction only, never "
            "widened/removed."
            % (ticket, "BUY" if buy else "SELL", symbol,
               int(position.get("magic") or 0), candidate, current,
               "-" if buy else "+", atr_v))
        ok = _call_ok(modify_fn, ticket, candidate, reason)
        action = {**base, "ok": bool(ok), "new_stop": candidate,
                  "reason": reason}
        actions.append(action)
        with _LOCK:
            state = _load_state()
            if ok:
                state["emergency_count"] = int(
                    state.get("emergency_count") or 0) + 1
                state["last_emergency"] = action
                _ATTEMPTS.pop(ticket, None)
            _save_state()
        if alert is not None:
            try:
                alert(action)
            except Exception:
                pass
    return actions
