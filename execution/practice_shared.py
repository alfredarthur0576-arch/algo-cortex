"""Shared practice caps across hourly + v2 lanes (pure).

One envelope: max 3 open total, one shared daily trade cap,
one shared daily loss cap, open-risk cap as % of the $2,000
virtual account. Both lanes consult shared_caps() before
any entry; neither lane can exceed the combined envelope.
"""

import time

import config

PRACTICE_TAGS = ("practice", "practice_v2")
VIRTUAL_BASIS = 2000.0


def shared_records(opened):
    rows = [r for r in (opened or [])
            if isinstance(r, dict)
            and r.get("strategy_version") in PRACTICE_TAGS]
    return sorted(rows, key=lambda r: float(r.get("opened_at") or 0))


def open_positions_shared(broker_positions, opened):
    tickets = {int(r["ticket"]) for r in shared_records(opened)
               if r.get("ticket") is not None}
    return [p for p in (broker_positions or [])
            if isinstance(p, dict)
            and int(p.get("ticket") or 0) in tickets]


def position_risk_usd(position):
    entry = float(position.get("price_open")
                  or position.get("entry") or 0)
    stop = float(position.get("sl") or position.get("stop_loss") or 0)
    lots = float(position.get("volume") or position.get("lots") or 0.01)
    _sym = str(position.get("canonical") or position.get("symbol") or "").upper()
    _canon = "XAUUSD" if _sym.startswith("XAUUSD") else (
        "BTCUSD" if _sym.startswith("BTCUSD") else _sym or "XAUUSD")
    try:
        from execution import symbol_specs

        contract = symbol_specs.contract_for(_canon)
    except Exception:
        contract = 100.0
    if entry <= 0 or stop <= 0:
        return 0.0
    return abs(entry - stop) * contract * lots


def shared_caps(opened, broker_positions, realised_today=0.0,
                now=None):
    """Combined counts + refusal reason (None if allowed)."""
    now = time.time() if now is None else float(now)
    records = shared_records(opened)
    day_start = now - (now % 86400)
    today = [r for r in records
             if float(r.get("opened_at") or 0) >= day_start]
    open_now = open_positions_shared(broker_positions, opened)
    open_risk = round(sum(position_risk_usd(p) for p in open_now), 2)
    max_open = int(getattr(config, "PRACTICE_SHARED_MAX_OPEN", 3))
    max_daily = int(getattr(
        config, "PRACTICE_SHARED_MAX_DAILY_TRADES", 10))
    risk_cap_pct = float(getattr(
        config, "PRACTICE_SHARED_MAX_OPEN_RISK_PCT", 2.0))
    risk_cap_usd = VIRTUAL_BASIS * risk_cap_pct / 100.0
    counts = {
        "open": len(open_now),
        "today": len(today),
        "open_risk_usd": open_risk,
        "open_risk_pct": round(open_risk / VIRTUAL_BASIS * 100.0, 3),
        "max_open": max_open,
        "max_daily": max_daily,
        "risk_cap_usd": round(risk_cap_usd, 2),
        "risk_cap_pct": risk_cap_pct,
    }
    if len(open_now) >= max_open:
        return False, (
            "Practice shared cap: %d open across lanes (cap %d). "
            "Fix: wait for a position to close."
            % (len(open_now), max_open)), counts
    if len(today) >= max_daily:
        return False, (
            "Practice shared cap: %d trades today across lanes "
            "(cap %d). Fix: resumes at UTC midnight."
            % (len(today), max_daily)), counts
    if open_risk >= risk_cap_usd:
        return False, (
            "Practice shared risk cap: $%.2f open risk "
            "(%.2f%% of $2,000 virtual, cap %.2f%%). Fix: wait "
            "for risk to reduce."
            % (open_risk, counts["open_risk_pct"], risk_cap_pct)), counts
    loss_cap = float(getattr(
        config, "PRACTICE_SHARED_DAILY_LOSS_CAP_USD", -25.0))
    if float(realised_today or 0) <= loss_cap:
        return False, (
            "Practice shared daily loss cap hit ($%.2f = %.2f%% "
            "of $2,000 virtual). Fix: resumes next UTC day."
            % (float(realised_today),
               float(realised_today) / VIRTUAL_BASIS * 100)), counts
    return True, "", counts
