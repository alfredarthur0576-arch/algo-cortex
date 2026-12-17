"""
Practice v2 Opportunity Engine (gold only, tag practice_v2).

Preregistered in docs/PRACTICE_V2.md (owner-confirmed
2026-12-15 with amendments). SHADOW-FIRST: evaluate()
pure; execute_shadow() records hypothetical outcomes on
later bars; execute_live() (only after shadow gates pass
and PRACTICE_V2_LIVE_ENABLED) sends through route.open()
with tag practice_v2. Hourly lane is untouched.

Invariants (tested): never add to a loser; earlier stops
move to BE-or-better (verified) BEFORE any add; total
basket risk never increases; stops never widen/remove
(backend enforces too); grade C never opens.
"""

import time

import config

TAG = "practice_v2"
VIRTUAL_BASIS = 2000.0


def _tag():
    return str(getattr(config, "PRACTICE_V2_TAG", TAG))


def v2_opened_records(opened):
    rows = [r for r in (opened or [])
            if isinstance(r, dict)
            and r.get("strategy_version") == _tag()]
    return sorted(rows, key=lambda r: float(r.get("opened_at") or 0))


def _pct_rank(value, window):
    vals = sorted(x for x in window if x is not None)
    if not vals or value is None:
        return None
    return round(sum(1 for x in vals if x <= value) / len(vals) * 100.0, 1)


def regime_state(atr_h1_series, m15_bars, atr_m15_series=None):
    """Volatility regime from closed-bar series (pure)."""
    h1_vals = [float(x) for x in (atr_h1_series or []) if x]
    atr_pct = _pct_rank(h1_vals[-1] if h1_vals else None,
                        h1_vals[-500:]) if h1_vals else None
    ranges = []
    for i in range(20, len(m15_bars or [])):
        hi = max(float(b["high"]) for b in m15_bars[i - 20:i])
        lo = min(float(b["low"]) for b in m15_bars[i - 20:i])
        ranges.append(hi - lo)
    squeeze_pct = _pct_rank(ranges[-1] if ranges else None,
                            ranges[-500:]) if ranges else None
    last_range_atr = None
    if m15_bars and atr_m15_series:
        try:
            last = m15_bars[-1]
            av = float(atr_m15_series[-1] or 0)
            if av > 0:
                last_range_atr = round(
                    (float(last["high"]) - float(last["low"])) / av, 3)
        except Exception:
            last_range_atr = None
    dead = bool(atr_pct is not None and atr_pct < 20
                and last_range_atr is not None
                and last_range_atr < 0.65)
    spike = bool((atr_pct is not None and atr_pct > 95)
                 or (last_range_atr is not None
                     and last_range_atr >= 2.5))
    squeezed = bool(squeeze_pct is not None and squeeze_pct <= 20)
    return {
        "atr_pct": atr_pct, "squeeze_pct": squeeze_pct,
        "last_range_atr": last_range_atr,
        "dead": dead, "spike": spike, "squeezed": squeezed,
    }


def grade_of(confluence_score):
    if confluence_score is None:
        return "C"
    return "A" if confluence_score >= 8 else (
        "B" if confluence_score >= 5 else "C")


def evaluate_v2(analysis, opened, broker_positions, now=None,
                tick_time=None):
    """Pure eligibility. analysis carries practice_v2 block
    (detector), view confluence, quote, key_levels."""
    now = time.time() if now is None else float(now)
    analysis = analysis or {}
    records = v2_opened_records(opened)
    day_start = now - (now % 86400)
    today = [r for r in records
             if float(r.get("opened_at") or 0) >= day_start]
    realised = 0.0  # filled by caller-independent placeholder;
    # live path passes realised via analysis['_v2_realised_today'].

    def refuse(stage, reason, **extra):
        out = {"eligible": False, "stage": stage, "reason": reason,
               "tag": _tag(), "plan": None}
        out.update(extra)
        return out

    block = analysis.get("practice_v2") or {}
    if not block.get("ok"):
        return refuse(str(block.get("stage") or "detector"),
                      str(block.get("reason")
                          or "v2: no detector verdict."))

    grade = grade_of(((analysis.get("view") or {}).get(
        "confluence") or {}).get("score"))
    if grade == "C":
        return refuse("grade",
                      "Practice v2: grade C (%s) never opens. "
                      "Fix: wait for a grade B+ trigger."
                      % ((analysis.get("view") or {}).get(
                          "confluence", {}).get("score")))

    # Minute-0-after-hour skip (measured).
    minute = time.gmtime(now).tm_min
    if minute == 0:
        return refuse("minute0",
                      "Practice v2: minute 0 after the hour is "
                      "skipped (measured widest ranges). Fix: "
                      "next M5 close.")

    # Daily-break guard (MT5 session reality).
    try:
        from core.market_session import in_daily_break_guard

        _tb = (analysis.get("timeframes") or {}).get("M15") or {}
        _last_bar = (((_tb.get("candles") or [None])[-1])
                     if isinstance(_tb.get("candles"), list) else None)
        _blocked, _why = in_daily_break_guard(
            now=now, tick_time=tick_time,
            last_bar_time=(_last_bar or {}).get("time"),
            bar_span=900)
        if _blocked:
            return refuse("daily_break",
                          "Practice v2: %s. Fix: next M5 close "
                          "outside the break guard." % _why)
    except Exception:
        pass

    regime = block.get("regime") or {}
    if regime.get("dead"):
        return refuse("dead_market",
                      "Practice v2: dead market (ATR pct %s, "
                      "last range %sx ATR). Fix: stand aside "
                      "until volatility returns." % (
                          regime.get("atr_pct"),
                          regime.get("last_range_atr")))
    if regime.get("spike"):
        return refuse("spike",
                      "Practice v2: spike stand-aside (ATR pct "
                      "%s, last range %sx ATR). Fix: next calm "
                      "M5 close." % (regime.get("atr_pct"),
                                     regime.get("last_range_atr")))

    # Daily bounds on $2,000 virtual basis.
    realised = float(analysis.get("_v2_realised_today") or 0.0)
    if realised >= 30.0:
        return refuse("daily_lock",
                      "Practice v2: daily profit lock hit "
                      "(+$%.2f = +%.2f%% of $2,000 virtual). "
                      "Fix: resumes next UTC day."
                      % (realised, realised / VIRTUAL_BASIS * 100))
    if realised <= -25.0:
        return refuse("daily_cap",
                      "Practice v2: daily loss cap hit "
                      "($%.2f = %.2f%% of $2,000 virtual). "
                      "Fix: resumes next UTC day."
                      % (realised, realised / VIRTUAL_BASIS * 100))

    # Shared caps across lanes (hourly + v2 combined).
    try:
        from execution.practice_shared import shared_caps as _shared_v2

        _ok_s2, _why_s2, _counts_s2 = _shared_v2(
            opened, broker_positions,
            realised_today=float(
                analysis.get("_shared_realised_today")
                or realised), now=now)
        if not _ok_s2:
            return refuse("shared_cap", _why_s2)
    except Exception:
        pass

    max_open = int(getattr(config, "PRACTICE_V2_MAX_OPEN", 3))
    open_now = [p for p in (broker_positions or [])
                if int(p.get("ticket") or 0) in {
                    int(r["ticket"]) for r in records}]
    if len(open_now) >= max_open:
        return refuse("open_cap",
                      "Practice v2: %d open (cap %d)."
                      % (len(open_now), max_open))

    return {"eligible": True, "stage": "ready", "tag": _tag(),
            "grade": grade, "plan": block,
            "reason": str(block.get("reason") or "v2 ready.")}


def build_signal(analysis, block, variant="m15"):
    entry = float(block.get("entry") or 0)
    buy = block.get("direction") == "BUY"
    if variant == "h1":
        atrv = float(block.get("atr_h1") or 0)
    else:
        atrv = float(block.get("atr_m15") or 0)
    stop = entry - 1.5 * atrv if buy else entry + 1.5 * atrv
    target = entry + 3.0 * atrv if buy else entry - 3.0 * atrv
    return {
        "canonical": "XAUUSD", "label": "Gold (practice_v2)",
        "direction": block.get("direction"), "lots": 0.01,
        "entry": entry, "stop_loss": stop, "take_profit": target,
        "atr": atrv, "variant": variant,
        "setup_id": "practice_v2|XAUUSD|%s|%d" % (
            block.get("direction"),
            int(block.get("bar_time") or 0)),
        "strategy_version": _tag(), "strategy": "practice_v2",
        "entry_strategy": block, "score": 0,
        "plan": {"direction": block.get("direction"),
                 "entry": entry, "stop_loss": stop,
                 "take_profit": target, "lots": 0.01},
    }


def can_add(earlier_positions, atr_m15, structure_intact,
            volatility_collapsing, grade):
    """
    Scale-in predicate (pure). earlier_positions: broker dicts
    with profit(price units $ at 0.01 via 'profit'), direction.
    Returns (allowed, reason).
    """
    if grade == "C":
        return False, "grade C never adds"
    if not earlier_positions:
        return False, "no position 1 to add to"
    if not structure_intact:
        return False, "structure not intact"
    if volatility_collapsing:
        return False, "volatility collapsing"
    profits = [float(p.get("profit") or 0) for p in earlier_positions]
    if any(p < 0 for p in profits):
        return False, "never add to a loser (position 1 under water)"
    n = len(earlier_positions)
    need_atr = 0.5 if n == 1 else 1.0
    try:
        from execution import symbol_specs as _specs_v2

        contract = _specs_v2.contract_for("XAUUSD")
    except Exception:
        contract = 100.0
    gains_atr = []
    for p in earlier_positions:
        entry = float(p.get("price_open") or p.get("entry") or 0)
        cur = float(p.get("price_current") or entry)
        move = (cur - entry) if str(
            p.get("direction") or ("BUY" if int(p.get("type") or 0) == 0
                                   else "SELL")) == "BUY" else (entry - cur)
        gains_atr.append(move / atr_m15 if atr_m15 else 0.0)
    if min(gains_atr) < need_atr:
        return False, (
            "earliest position only +%.2f ATR (need +%.1f)"
            % (min(gains_atr), need_atr))
    return True, "add allowed"


def shadow_outcome(block, variant, future_bars, span_seconds=300,
                   costs_usd=0.31, expiry_seconds=86400):
    """Hypothetical outcome of a shadow signal on later bars
    (M1/M5 shape: time/open/high/low/close), per amendment (5):
    both variants resolved identically; gap fills at the open;
    same-bar double touch = stop first; unresolved after 24h
    resolves "expired" at the last close at/before expiry.
    Net deducts spread $0.20 + commission $0.11 (swap $0.00
    measured) = costs_usd. "net"/"r" are AFTER costs."""
    if not block or not block.get("ok"):
        return None
    entry = float(block.get("entry") or 0)
    buy = block.get("direction") == "BUY"
    if variant == "h1":
        stop = float(block.get("stop_h1") or 0)
        target = float(block.get("target_h1") or 0)
    else:
        stop = float(block.get("stop_m15") or 0)
        target = float(block.get("target_m15") or 0)
    if entry <= 0 or stop <= 0 or target <= 0:
        return None
    risk_usd = abs(entry - stop) * 100.0 * 0.01
    entry_time = float(block.get("bar_time") or 0)
    deadline = entry_time + float(expiry_seconds)

    def _result(px, kind, gap=False, expired=False):
        move = (px - entry) if buy else (entry - px)
        gross = round(move * 100.0 * 0.01, 2)
        net = round(gross - float(costs_usd), 4)
        r_net = round(net / risk_usd, 4) if risk_usd else None
        return {"variant": variant, "exit": kind, "exit_kind": kind,
                "net": net, "gross_net": gross, "r": r_net,
                "r_net": r_net, "gap": bool(gap),
                "expired": bool(expired)}

    prev_close = None
    for bar in future_bars or []:
        bt = float(bar.get("time") or 0)
        if bt + span_seconds <= entry_time:
            continue
        if bt >= deadline:
            if prev_close is not None:
                return _result(prev_close, "expired", expired=True)
            return {"variant": variant, "exit": "unresolved",
                    "exit_kind": "unresolved", "net": None, "r": None,
                    "r_net": None, "gap": False, "expired": False}
        o = float(bar.get("open") or 0)
        hi = float(bar.get("high") or 0)
        lo = float(bar.get("low") or 0)
        cl = float(bar.get("close") or 0)
        if buy:
            if o <= stop:
                return _result(o, "SL", gap=True)
            if o >= target:
                return _result(o, "TP", gap=True)
            if lo <= stop:
                return _result(stop, "SL")
            if hi >= target:
                return _result(target, "TP")
        else:
            if o >= stop:
                return _result(o, "SL", gap=True)
            if o <= target:
                return _result(o, "TP", gap=True)
            if hi >= stop:
                return _result(stop, "SL")
            if lo <= target:
                return _result(target, "TP")
        prev_close = cl
    return {"variant": variant, "exit": "unresolved",
            "exit_kind": "unresolved", "net": None, "r": None,
            "r_net": None, "gap": False, "expired": False}


def total_risk_ok(positions_after_be):
    """Basket risk at stops (<=0 is risk-free) never >0 after BE."""
    total = 0.0
    for p in positions_after_be or []:
        entry = float(p.get("price_open") or p.get("entry") or 0)
        stop = float(p.get("sl") or p.get("stop_loss") or 0)
        buy = str(p.get("direction") or (
            "BUY" if int(p.get("type") or 0) == 0 else "SELL")) == "BUY"
        risk = (entry - stop) if buy else (stop - entry)
        total += max(0.0, risk)
    return total <= 1e-9, round(total, 4)
