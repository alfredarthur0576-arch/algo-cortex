"""
Practice Mode lane (gold only, owner instruction 2026-12-14).

The live auto opener while donchian_c3 is disabled. Separate
from the signals pipeline by design: the checklist pipeline's
reward:risk gate (>= 1.5) would refuse every practice trade
(owner parameters are 1.5x stop / 2.0x target = 1.33), and its
duplicate/same-direction checks read the paper book, not the
MT5 route book. This lane instead evaluates the practice
detector block attached to the fresh analysis and, only when
every practice stage passes, hands a plan to route.open() -
where the hard gates still run in full:

  * route.may_open(): armed, MT5 enabled, fresh reconcile,
    ledger halt/daily-loss (4%)/daily-trades/streak caps,
    pending-order and position caps, kill via STOP/halt;
  * route.open(): mandatory stop AND target, one-fill-per-setup
    (ledger-persisted), MAX_STOP_RISK, drawdown guard;
  * backend pre-send: demo proof at the send site and the
    spread ceiling (metals 6.0 pips today) plus
    SPREAD_UNKNOWN refusal on an unmeasurable spread.

Practice limits on top (config.PRACTICE_*): max 3 open,
max 1 new per UTC clock hour, max 10 per UTC day, fixed
0.01 lot (route._cap_lots also forces the sent size),
no sizing up after losses, no averaging into losers -
entries exist only at fresh H1 closes under these caps.

Every fill is tagged config.PRACTICE_TAG ("practice") via
the signal's strategy_version, so practice trades never
enter C3 forward-test evidence (reliability live stats
filter on the frozen tag; trade review records the tag).

PRACTICE_PARAMS_CONFIRMED=False is a hard pre-first-order
hold: evaluate() refuses with that exact reason until the
owner confirms the parameters (config flip + restart).
"""

import json
import os
import time

import config


def _tag():
    return str(getattr(config, "PRACTICE_TAG", "practice"))


def practice_opened_records(opened):
    """Ledger 'opened' records tagged practice, oldest first."""
    rows = [r for r in (opened or [])
            if isinstance(r, dict) and r.get("strategy_version") == _tag()]
    return sorted(rows, key=lambda r: float(r.get("opened_at") or 0))


def practice_tickets(opened):
    return {int(r["ticket"]) for r in practice_opened_records(opened)
            if r.get("ticket") is not None}


def practice_open_positions(positions, opened):
    """Broker positions (snapshot shape) that are practice fills."""
    tickets = practice_tickets(opened)
    return [p for p in (positions or [])
            if isinstance(p, dict)
            and int(p.get("ticket") or 0) in tickets]


def _spread_pips(quote, canonical):
    """Measured spread in pips from bid/ask, or None if unmeasurable."""
    quote = quote or {}
    try:
        bid = float(quote.get("bid"))
        ask = float(quote.get("ask"))
    except (TypeError, ValueError):
        return None
    pip = float((config.INSTRUMENTS.get(canonical) or {}).get("pip")
                or 0.1)
    if pip <= 0 or ask < bid:
        return None
    return (ask - bid) / pip


def _utc_day_start(ts):
    return ts - (ts % 86400)


def evaluate(analysis, opened, broker_positions, now=None):
    """
    Pure eligibility check. Returns a dict:
      eligible, stage, reason, plan (detector block when ready),
      counts {open, today, this_hour}, spread_pips, spread_cap_pips

    Stage order mirrors the entry-trace gate order exactly, so
    the scanner's recorded reason and the dashboard's first
    blocker are the same sentence.
    """
    now = time.time() if now is None else float(now)
    analysis = analysis or {}
    canonical = str(getattr(config, "PRACTICE_SYMBOL", "XAUUSD")
                    or "XAUUSD").upper()
    records = practice_opened_records(opened)
    open_now = practice_open_positions(broker_positions, opened)
    day_start = _utc_day_start(now)
    hour_start = now - (now % 3600)
    today_records = [r for r in records
                     if float(r.get("opened_at") or 0) >= day_start]
    hour_records = [r for r in records
                    if float(r.get("opened_at") or 0) >= hour_start]
    counts = {
        "open": len(open_now),
        "today": len(today_records),
        "this_hour": len(hour_records),
    }

    def refuse(stage, reason):
        return {
            "eligible": False, "stage": stage, "reason": reason,
            "plan": None, "canonical": canonical, "counts": counts,
            "spread_pips": None, "spread_cap_pips": None,
        }

    # 1. Lane enabled (the caller only runs it while enabled, but
    #    the pure check stays honest for trace/tests).
    if not getattr(config, "PRACTICE_MODE_ENABLED", False):
        return refuse(
            "disabled",
            "Practice Mode is disabled by config "
            "(PRACTICE_MODE_ENABLED=False). No entry source is "
            "live for gold while C3 is off.")

    # 2. Owner parameter confirmation (pre-first-order hold).
    if not getattr(config, "PRACTICE_PARAMS_CONFIRMED", False):
        return refuse(
            "confirmation",
            "Practice Mode is built and enabled, but waiting for "
            "owner confirmation of its parameters before the "
            "first automatic order. Nothing will be sent until "
            "PRACTICE_PARAMS_CONFIRMED is set True and the "
            "system restarts.")

    # 3. Weekend rule: no new practice entries at/after Friday
    #    20:00 UTC (owner-confirmed 2026-12-14). The manager
    #    flattens all practice positions in the same window.
    try:
        from execution.practice_manager import (
            _is_weekend_flatten_time as _weekend_blocked)

        if _weekend_blocked(now):
            return refuse(
                "weekend",
                "Practice Mode: weekend rule - no new practice "
                "entries at or after Friday %02d:00 UTC (now %s). "
                "Entries resume at the next H1 close after the "
                "weekend rule clears."
                % (int(getattr(config, "PRACTICE_WEEKEND_HOUR_UTC",
                               20)),
                   time.strftime("%A %H:%M UTC", time.gmtime(now))))
    except Exception:
        pass

    # 4. Detector block from the fresh analysis (H1 window /
    #    bias / ATR stages carry their own exact reasons).
    block = analysis.get("practice") or {}
    if not block.get("ok"):
        return refuse(
            str(block.get("stage") or "detector"),
            str(block.get("reason")
                or "Practice Mode: no detector verdict on the "
                   "latest analysis."))

    # 5. Spread gate (pre-check; backend re-checks at send).
    group = str((config.INSTRUMENTS.get(canonical) or {}).get("group")
                or "metals")
    cap = float((getattr(config, "MAX_SPREAD_PIPS", {}) or {})
                .get(group, 6.0))
    pips = _spread_pips(analysis.get("quote"), canonical)
    base = {
        "eligible": False, "plan": block, "canonical": canonical,
        "counts": counts, "spread_pips": pips,
        "spread_cap_pips": cap,
    }
    if pips is None:
        return {**base, "stage": "spread",
                "reason": (
                    "Practice Mode: the gold spread cannot be "
                    "measured from the live quote (bid/ask "
                    "unreadable), so the spread gate refuses - "
                    "an unmeasurable spread is never guessed "
                    "into a pass. Fix: wait for a readable "
                    "live quote inside the H1-close window "
                    "(terminal connected, market open).")}

    if pips > cap:
        return {**base, "stage": "spread",
                "reason": (
                    "Practice Mode: gold spread is %.2f pips, "
                    "above the %.1f-pip ceiling for %s "
                    "(MAX_SPREAD_PIPS). Waiting for the spread "
                    "to tighten inside the H1-close window."
                    % (pips, cap, group))}

    # 5b. Shared caps across lanes (hourly + v2 combined).
    try:
        from execution.practice_shared import shared_caps as _shared

        _ok_shared, _why_shared, _shared_counts = _shared(
            opened, broker_positions,
            realised_today=float(
                analysis.get("_shared_realised_today") or 0.0),
            now=now)
        counts.update(_shared_counts)
        if not _ok_shared:
            return {**base, "stage": "shared_cap",
                    "reason": _why_shared}
    except Exception:
        pass

    # 6. Practice caps: open count, clock-hour, daily.
    max_open = int(getattr(config, "PRACTICE_MAX_OPEN", 3))
    if counts["open"] >= max_open:
        return {**base, "stage": "open_cap",
                "reason": (
                    "Practice Mode: %d practice position(s) are "
                    "open (cap %d). No new practice entry until "
                    "one closes." % (counts["open"], max_open))}

    max_hour = int(getattr(config, "PRACTICE_MAX_PER_CLOCK_HOUR", 1))
    if counts["this_hour"] >= max_hour:
        last = hour_records[-1] if hour_records else {}
        return {**base, "stage": "hour_cap",
                "reason": (
                    "Practice Mode: a practice order already "
                    "opened this UTC hour (at %s, ticket %s); "
                    "the cap is %d new per clock hour."
                    % (time.strftime(
                        "%H:%M:%SZ", time.gmtime(
                            float(last.get("opened_at") or now))),
                       last.get("ticket"), max_hour))}

    max_daily = int(getattr(config, "PRACTICE_MAX_DAILY_TRADES", 10))
    if counts["today"] >= max_daily:
        return {**base, "stage": "daily_cap",
                "reason": (
                    "Practice Mode: %d practice trades opened "
                    "today (cap %d, UTC day). The cap resets at "
                    "UTC midnight." % (counts["today"], max_daily))}

    return {**base, "eligible": True, "stage": "ready",
            "reason": str(block.get("reason") or "Practice setup ready.")}


INFRASTRUCTURE_GATES = {
    "route_gate": "PRACTICE_ROUTE_GATE",
    "kill_switch": "PRACTICE_INFRASTRUCTURE",
    "disabled": "PRACTICE_INFRASTRUCTURE",
    "detector": "PRACTICE_INFRASTRUCTURE",
    "confirmation": "PRACTICE_CONFIRMATION",
}


def gate_class(stage_or_gate):
    """rule vs infrastructure for a lane stage or meter gate."""
    text = str(stage_or_gate or "")
    if text in INFRASTRUCTURE_GATES:
        return "infrastructure"
    if text.startswith("PRACTICE_"):
        if text in (
                "PRACTICE_ROUTE_GATE", "PRACTICE_INFRASTRUCTURE",
                "PRACTICE_CONFIRMATION", "PRACTICE_DISABLED"):
            return "infrastructure"
        return "rule"
    return "rule"


METER_GATES = {
    "bias": "PRACTICE_NEUTRAL_BIAS",
    "atr": "PRACTICE_ATR",
    "spread": "PRACTICE_SPREAD",
    "weekend": "PRACTICE_WEEKEND",
    "open_cap": "PRACTICE_POSITION_CAP",
    "hour_cap": "PRACTICE_HOUR_CAP",
    "daily_cap": "PRACTICE_DAILY_CAP",
    "route_gate": "PRACTICE_ROUTE_GATE",
    "kill_switch": "PRACTICE_INFRASTRUCTURE",
    "confirmation": "PRACTICE_CONFIRMATION",
    "disabled": "PRACTICE_INFRASTRUCTURE",
    "detector": "PRACTICE_INFRASTRUCTURE",
    "window": "PRACTICE_WINDOW",
}


def meter_gate_for_stage(stage):
    return METER_GATES.get(str(stage or ""), "PRACTICE_DETECTOR")


class DecisionCounter:
    """
    Reluctance counting per H1 decision opportunity (owner
    follow-up 2026-12-14), NOT per 3-second scanner pass.

    One opportunity = one H1 close (bar_time). observe() is
    called every pass; it emits meter events exactly once per
    bar: ("signal",) plus ("opened",) on a fill, or
    ("signal",) + ("blocked", gate, reason) when harmful
    stage is finalised. Finalisation happens at a fill, at
    window expiry, or when the next bar supersedes. Refusals
    inside the window only update the pending stage/reason,
    so the recorded reason is the last refusal before expiry
    (or the fill outcome). Pure: the scanner applies events
    to the reliability meter.
    """

    def __init__(self):
        self._pending = None    # {bar_time, stage, reason}
        self._finalised = set()
        self.missed_infrastructure = []

    def _finalise_blocked(self, events):
        pending = self._pending
        self._pending = None
        if pending is None or pending["bar_time"] in self._finalised:
            return
        self._finalised.add(pending["bar_time"])
        events.append(("signal",))
        events.append(("blocked",
                       meter_gate_for_stage(pending["stage"]),
                       pending["reason"]))
        if gate_class(pending["stage"]) == "infrastructure":
            self.missed_infrastructure.append({
                "bar_time": pending["bar_time"],
                "gate": meter_gate_for_stage(pending["stage"]),
                "reason": pending["reason"],
            })

    def observe(self, bar_time, stage, reason, opened=False):
        events = []
        if bar_time is None:
            return events
        bar_time = int(bar_time)

        if opened:
            if self._pending and self._pending["bar_time"] != bar_time:
                self._finalise_blocked(events)
            self._pending = None
            if bar_time not in self._finalised:
                self._finalised.add(bar_time)
                events.append(("signal",))
                events.append(("opened",))
            return events

        if str(stage or "") == "window":
            self._finalise_blocked(events)
            return events

        if bar_time in self._finalised:
            return events

        if self._pending and self._pending["bar_time"] != bar_time:
            self._finalise_blocked(events)

        self._pending = {
            "bar_time": bar_time,
            "stage": str(stage or "detector"),
            "reason": str(reason or ""),
        }
        return events


def build_signal(analysis, plan_block):
    """route.open() signal dict for an eligible practice plan."""
    block = plan_block or {}
    canonical = "XAUUSD"
    levels = (analysis or {}).get("key_levels") or {}
    bar_time = int(block.get("bar_time") or 0)
    return {
        "canonical": canonical,
        "label": "Gold (practice)",
        "direction": block.get("direction"),
        "lots": float(getattr(config, "PRACTICE_LOT", 0.01)),
        "entry": block.get("entry"),
        "stop_loss": block.get("stop_loss"),
        "take_profit": block.get("take_profit"),
        "atr": block.get("atr"),
        "bias": ("BULLISH" if block.get("direction") == "BUY"
                 else "BEARISH"),
        "overall_bias": block.get("overall_bias"),
        "view_bias": block.get("view_bias"),
        "fallback": bool(block.get("fallback")),
        "entry_kind": block.get("entry_kind")
        or ("fallback" if block.get("fallback") else "standard"),
        "fallback_info": block.get("fallback_info"),
        "htf_trends": block.get("htf_trends"),
        "regime200": block.get("regime200"),
        "support": (levels.get("support") or {}).get("price"),
        "resistance": (levels.get("resistance") or {}).get("price"),
        "patterns": [],
        "plan": {
            "direction": block.get("direction"),
            "entry": block.get("entry"),
            "stop_loss": block.get("stop_loss"),
            "take_profit": block.get("take_profit"),
            "lots": float(getattr(config, "PRACTICE_LOT", 0.01)),
        },
        # One fill per H1-close setup, ledger-persisted by the route.
        "setup_id": "practice|%s|%s|%d" % (
            canonical, block.get("direction"), bar_time),
        # The evidence firewall: route ledger, reliability stats
        # and trade review all key off this tag, never the C3 tag.
        "strategy_version": _tag(),
        "strategy": "practice",
        "entry_strategy": block,
        "score": 0,
    }


def exit_geometry_shadow_record(ticket, plan_block):
    """Forward shadow logging for the exit-geometry lab
    (preregistered docs/EXIT_GEOMETRY_PLAN.md): the X0-X4
    initial SL/TP per variant for one new hourly fill.
    Logging only - no orders, no behaviour change."""
    block = plan_block or {}
    entry = float(block.get("entry") or 0)
    atr = float(block.get("atr") or 0)
    direction = str(block.get("direction") or "").upper()
    sign = 1.0 if direction == "BUY" else -1.0
    def lv(mult):
        return round(entry + sign * mult * atr, 5)
    return {
        "ticket": int(ticket),
        "canonical": "XAUUSD",
        "direction": direction,
        "entry": entry,
        "atr_h1": atr,
        "variants": {
            "X0": {"stop": lv(-1.5), "target": lv(2.0)},
            "X1": {"stop": lv(-1.5), "target": lv(2.0)},
            "X2": {"stop": lv(-1.5), "target": lv(2.0),
                   "time_stop_h": 3},
            "X3": {"stop": lv(-1.0), "target": lv(2.0)},
            "X4": {"stop": lv(-1.5), "target": lv(4.5),
                   "be_at_r": 0.5, "trail_atr_mult": 1.5},
            "X5": {"stop": lv(-1.5), "target": lv(2.0),
                   "invalidation": "M15 swing-break close or H1 bias flip"},
        },
    }


def h1_shadow_record(close_ts, analysis, presult):
    """Decision-level shadow record for one H1 close (entry-quality
    lab, preregistered docs/ENTRY_QUALITY_PLAN.md): logged for
    EVERY directional-bias H1 close, traded or not. Pure builder;
    the scanner appends it (logging only, no behaviour change)."""
    analysis = analysis or {}
    presult = presult or {}
    overall = str(((analysis.get("overall") or {}).get("bias") or "")).upper()
    view = str(((analysis.get("view") or {}).get("bias") or "")).lower()
    reg = analysis.get("regime200") or {}
    sm = analysis.get("structure_multi") or {}
    plan = presult.get("plan") or {}
    outcome = presult.get("outcome") or {}
    quote = analysis.get("quote") or {}
    try:
        spread_usd = round(abs(float(quote.get("ask") or 0)
                               - float(quote.get("bid") or 0))
                           * 100.0 * 0.01, 4)
    except Exception:
        spread_usd = 0.20
    hour = time.gmtime(int(close_ts)).tm_hour
    session = ("asia" if hour < 7 else "london" if hour < 13
               else "newyork" if hour < 19 else "evening")
    return {
        "event": "decision",
        "decision_id": "h1shadow|%d|%s" % (int(close_ts), overall),
        "close_ts": int(close_ts),
        "buy": overall == "BULLISH",
        "bias": overall, "view_bias": view,
        "d1_trend": (sm.get("D1") or {}).get("trend"),
        "h4_trend": (sm.get("H4") or {}).get("trend"),
        "above200": reg.get("above"),
        "sma200": reg.get("sma200"),
        "d1_close": reg.get("close"),
        "session": session,
        "atr_h1": plan.get("atr"),
        "spread_usd": spread_usd,
        "h1_close_price": plan.get("entry"),
        "lane_action": {
            "traded": bool(presult.get("opened")),
            "ticket": outcome.get("ticket"),
            "reason": (None if presult.get("opened")
                       else str(presult.get("stage") or presult.get("reason") or "")[:160]),
        },
        "retro": False,
        "day": time.strftime("%Y-%m-%d", time.gmtime(int(close_ts))),
    }


def h1_shadow_path():
    root = getattr(config, "DATA_DIR", None) or "data"
    return os.path.join(str(root), "h1_shadow_decisions.jsonl")


def append_h1_shadow(record):
    try:
        path = h1_shadow_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, default=str) + "\n")
        return True
    except Exception:
        return False


def execute(route, analysis, opened, broker_positions, now=None):
    """
    Evaluate, then (only when eligible) route.may_open() +
    route.open(). Returns the evaluate() dict plus outcome.
    """
    verdict = evaluate(analysis, opened, broker_positions, now=now)

    if not verdict.get("eligible"):
        return {**verdict, "opened": False, "outcome": None}

    allowed, reason, _checks = route.may_open()
    if not allowed:
        return {**verdict, "opened": False, "outcome": None,
                "stage": "route_gate", "reason": reason}

    # Kill switch surface: route arming governs the lane (the
    # scanner only calls this while armed); TRADING_ENABLED is
    # the signals-path disarm and is honoured here too.
    if not getattr(config, "TRADING_ENABLED", False):
        return {**verdict, "opened": False, "outcome": None,
                "stage": "kill_switch",
                "reason": (
                    "Practice Mode: TRADING_ENABLED is False "
                    "(bot disarmed), so no practice order is "
                    "sent. Re-arm trading to resume.")}

    signal = build_signal(analysis, verdict.get("plan") or {})
    outcome = route.open(signal=signal, analysis=analysis)
    return {**verdict, "opened": bool(outcome.get("opened")),
            "outcome": outcome,
            "reason": str(outcome.get("reason")
                          or verdict.get("reason"))}
