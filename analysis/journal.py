"""
Analysis journal (Master Brief Item 1).

Every MiG analysis — each H1-close scanner analysis and each
chat "analyse" view build — appends one row: bias, grade,
confluence components, tradeable flag, price and ATR. A
filler then adds the realised price change after 1/3/7 days
in ATR units, so the grading question "does A-grade beat B
and C?" becomes measurable instead of rhetorical.

Rows are deduped per (source, symbol, hour) in-process: the
scanner passes every few seconds, and one H1 close is one
analysis, not hundreds. The journal is append-only JSONL at
data/analysis_journal.jsonl (gitignored live state). Filling
is a pure function over rows + D1 bars; it never edits the
analysis or trading paths (observe-only).
"""

import bisect
import json
import os
import threading
import time

import config

HORIZONS_DAYS = (1, 3, 7)
_seen = set()
_seen_lock = threading.Lock()


def journal_path():
    configured = getattr(config, "ANALYSIS_JOURNAL_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "analysis_journal.jsonl")


def _hour_key(ts):
    return int(float(ts)) // 3600


def price_atr_from_analysis(analysis):
    """(price, atr) for journal rows: quote mid, else last M15
    close; H1 ATR preferred, else the view's M15-based ATR."""
    analysis = analysis or {}
    quote = analysis.get("quote") or {}
    price = 0.0
    try:
        bid = float(quote.get("bid") or 0)
        ask = float(quote.get("ask") or 0)
        if bid > 0 and ask > 0:
            price = (bid + ask) / 2.0
    except (TypeError, ValueError):
        price = 0.0
    if not price:
        setup = ((analysis.get("timeframes") or {}).get("M15") or {})
        indicators = setup.get("indicators") or {}
        for key in ("close", "last_close", "price"):
            try:
                price = float((indicators.get(key) or {}).get("value")
                              if isinstance(indicators.get(key), dict)
                              else indicators.get(key) or 0)
            except (TypeError, ValueError):
                price = 0.0
            if price:
                break

    atr_value = 0.0
    h1 = ((analysis.get("timeframes") or {}).get("H1") or {})
    try:
        atr_value = float(
            ((h1.get("indicators") or {}).get("atr") or {})
            .get("value") or 0)
    except (TypeError, ValueError):
        atr_value = 0.0
    if not atr_value:
        try:
            from analysis.view import _atr_of

            atr_value = float(_atr_of(analysis) or 0)
        except Exception:
            atr_value = 0.0
    return price, atr_value


def record(source, symbol, view, price, atr_value, ts=None):
    """
    Append one journal row unless this (source, symbol, hour)
    was already recorded by this process. Returns the row or
    None (duplicate / unusable). Never raises.
    """
    try:
        ts = time.time() if ts is None else float(ts)
        key = (str(source), str(symbol).upper(), _hour_key(ts))
        with _seen_lock:
            if key in _seen:
                return None
            _seen.add(key)

        components = {}
        confluence = (view or {}).get("confluence") or {}
        for name, comp in (confluence.get("components") or {}).items():
            if isinstance(comp, dict):
                components[name] = comp.get("points")

        row = {
            "ts": ts,
            "source": str(source),
            "symbol": str(symbol or (view or {}).get("canonical")
                          or "").upper(),
            "bias": (view or {}).get("bias"),
            "grade": (view or {}).get("grade"),
            "tradeable_now": bool((view or {}).get("tradeable_now")),
            "alignment": (view or {}).get("alignment"),
            "confluence_score": confluence.get("score"),
            "components": components,
            "price": float(price or 0),
            "atr": float(atr_value or 0),
            "horizons": {},
        }
        path = journal_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(row) + "\n")
        return row
    except Exception:
        return None


def record_from_analysis(source, symbol, analysis, view, ts=None):
    price, atr_value = price_atr_from_analysis(analysis)
    return record(source, symbol, view, price, atr_value, ts=ts)


def read_rows(path=None):
    rows = []
    try:
        with open(path or journal_path(), encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return rows


def fill_forward(rows, bars_by_symbol):
    """
    Add 1/3/7-day realised moves (ATR units) to copies of rows.
    bars_by_symbol: {SYMBOL: [{time, close}, ...]} sorted.
    Directional move is signed by bias (bullish +, bearish -,
    neutral 0 -> directional column stays None).
    """
    prepared = {}
    for symbol, bars in (bars_by_symbol or {}).items():
        ordered = sorted(bars, key=lambda b: float(b["time"]))
        prepared[str(symbol).upper()] = (
            [float(b["time"]) for b in ordered],
            ordered,
        )

    filled = []
    for row in rows or []:
        out = dict(row)
        horizons = dict(out.get("horizons") or {})
        symbol = str(out.get("symbol") or "").upper()
        entry = prepared.get(symbol)
        price = float(out.get("price") or 0)
        atr_value = float(out.get("atr") or 0)
        if entry and price > 0 and atr_value > 0:
            times, bars = entry
            sign = {"bullish": 1.0, "bearish": -1.0}.get(
                str(out.get("bias") or "").lower(), 0.0)
            for days in HORIZONS_DAYS:
                key = "%dd" % days
                if key in horizons:
                    continue
                target = float(out["ts"]) + days * 86400
                # D1 bars are stamped at the open: the horizon
                # close is the close of the bar containing the
                # target instant (last bar starting at/before it).
                idx = bisect.bisect_right(times, target) - 1
                if idx < 0 or idx >= len(bars):
                    continue
                # Not matured yet: target lies beyond the last
                # available bar's day. Never fill from a stale bar.
                if target >= times[idx] + 86400:
                    continue
                close = float(bars[idx]["close"])
                move_atr = (close - price) / atr_value
                horizons[key] = {
                    "move_atr": round(move_atr, 4),
                    "directional_atr": (
                        round(sign * move_atr, 4) if sign else None),
                    "close": close,
                    "bar_time": float(bars[idx]["time"]),
                }
        out["horizons"] = horizons
        filled.append(out)
    return filled


def grade_report(rows):
    """
    A/B/C grading on filled rows: mean directional move (ATR)
    at 1/3/7d per grade, directional win share, counts.
    Neutral-bias rows are excluded from directional stats
    (counted separately).
    """
    report = {}
    for grade in ("A", "B", "C"):
        stats = {"rows": 0, "directional_rows": 0}
        for days in HORIZONS_DAYS:
            stats["%dd_n" % days] = 0
            stats["%dd_mean_directional_atr" % days] = None
            stats["%dd_win_share" % days] = None
        report[grade] = stats

    by_grade_days = {g: {d: [] for d in HORIZONS_DAYS}
                     for g in ("A", "B", "C")}
    for row in rows or []:
        grade = row.get("grade")
        if grade not in report:
            continue
        report[grade]["rows"] += 1
        if row.get("bias") in ("bullish", "bearish"):
            report[grade]["directional_rows"] += 1
        for days in HORIZONS_DAYS:
            horizon = (row.get("horizons") or {}).get("%dd" % days) or {}
            directional = horizon.get("directional_atr")
            if directional is not None:
                by_grade_days[grade][days].append(float(directional))

    for grade, stats in report.items():
        for days in HORIZONS_DAYS:
            values = by_grade_days[grade][days]
            stats["%dd_n" % days] = len(values)
            if values:
                stats["%dd_mean_directional_atr" % days] = round(
                    sum(values) / len(values), 4)
                stats["%dd_win_share" % days] = round(
                    sum(1 for v in values if v > 0) / len(values), 3)
    return report
