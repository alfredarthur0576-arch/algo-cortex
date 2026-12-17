"""
ALgO-CORTEX - API Server
========================

Stdlib HTTP server. Serves the built React dashboard and the JSON
API the frontend talks to.

Why the API is thin
-------------------
All the logic lives in Python modules. This file only moves JSON in
and out. Anything a route does that is not a lookup lives in
signals.py, session.py or the providers, so it can be tested
without a server.

Routes
------
GET  /api/health              service and connection state
GET  /api/theme               the burgundy palette, one source of truth
GET  /api/account             balance, equity, margin, leverage
GET  /api/overview            everything at a glance
GET  /api/instruments         the instrument list with specs
GET  /api/intelligence        every instrument: quote, patterns, levels
GET  /api/signals             latest signals with reasons
GET  /api/analyze/{id}        full analysis for one instrument
GET  /api/candles/{id}        candle series for the chart
GET  /api/positions           open and closed positions
GET  /api/performance         win rate, profit, expectancy, drawdown
GET  /api/patterns            pattern catalogue and performance
GET  /api/sessions            session clocks and market states
GET  /api/settings            current config
GET  /api/admin               diagnostics and provider status
GET  /api/governor            risk gate status

POST /api/scan                run one scan now
POST /api/backtest            run a backtest
POST /api/control/arm         engage trading
POST /api/control/disarm      kill switch
POST /api/control/dry-run     toggle dry run
POST /api/control/start       start the scanner loop
POST /api/control/stop        stop the scanner loop
POST /api/control/close       close a position by ticket
POST /api/control/close-all   close every position
POST /api/ai/review           ask the configured AI about one instrument
"""

import json
import socketserver
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from concurrent.futures import ThreadPoolExecutor

import config
from core import guard
from core import session as session_filters
from core import signals as signal_engine
from core import manual as manual_engine
from core import ideas as idea_engine
from core import tuning as tuning_engine
from ai import analyst
from analysis import analyse_instrument
from mig import actions as mig_actions
from mig import audit as mig_audit
from mig import chat as mig_chat
from mig import status as mig_status
from patterns import catalogue
from signalfeed import api as signal_feed_api
from signalfeed import start_background as start_signal_feed
from paper.autopilot import get_autopilot, restore as restore_paper
from paper.broker import OPERATOR, get_broker
from providers import resolver
from risk.governor import get_governor
from scanner import get_scanner
from storage.db import get_db


# One confirmation store for the process. In memory, single use, two-minute
# expiry - see mig/chat.Pending. A restart clears it, deliberately.
_MIG_PENDING = mig_chat.Pending()

# Manual-order pending confirmations (Item A). The state lives HERE,
# in the server, never in chat: a proposal (ATR stop, soft-gate
# reduced-size override, market-closed pending offer) is tokenised
# with a 60-second expiry, and the second request redeems it. Chat
# stays pure - it only asks and relays.
_MANUAL_PENDING = {}
_MANUAL_ALERTS = []
_VIEW_CACHE = {}
_MANUAL_CONFIRM_TTL_SECONDS = 60


def _manual_pending_create(params):
    import secrets as _secrets

    now = time.time()
    for stale in [t for t, p in _MANUAL_PENDING.items()
                  if p.get("expires_at", 0) < now]:
        _MANUAL_PENDING.pop(stale, None)

    token = _secrets.token_hex(4)
    _MANUAL_PENDING[token] = {
        **params, "expires_at": now + _MANUAL_CONFIRM_TTL_SECONDS}
    return token


def _manual_pending_take(token):
    item = _MANUAL_PENDING.pop(str(token), None)

    if item is None:
        return None, (
            "Unknown or already-used confirmation token. Nothing "
            "was placed; submit the order again.")

    if time.time() > item.get("expires_at", 0):
        return None, (
            "Confirmation expired (60 seconds). Nothing was "
            "placed; submit the order again at the current price.")

    return item, None


FRONTEND = config.FRONTEND_BUILD

# Short-lived cache for chart payloads, keyed by instrument and
# timeframe. Cleared by the scanner so a new candle shows promptly.
_candle_cache = {}
_cache_lock = threading.Lock()

# Analysis is CPU-bound, not I/O-bound, so several at once just
# thrash the interpreter. Three is enough to keep the UI responsive
# without making every request slow.
_analysis_pool = ThreadPoolExecutor(
    max_workers=3, thread_name_prefix="analysis"
)

# Yahoo rate-limits by client. Several requests arriving together
# from a dashboard that polls four endpoints every few seconds got
# 94 seconds for six requests, with several failing outright. One
# outbound request at a time fixes both the failure and the latency.
_fetch_lock = threading.Lock()

# A request waits at most this long for the outbound lock before
# going ahead regardless. Long enough to smooth out a burst, short
# enough that no browser request ever looks like a hang.
_FETCH_LOCK_TIMEOUT = 2.5

# Cached analysis per instrument, for the same reason as candles.
_analysis_cache = {}

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".png": "image/png",
    ".woff2": "font/woff2",
}


# ============================================================
# PAYLOAD BUILDERS
# ============================================================

def _calendar_payload():
    """
    The derived economic calendar's own coverage.

    `state` is ok / expiring / expired / unknown and `warning` is the
    sentence to show when it is not ok. `blocks_trading` is always
    false: this is a coverage warning, not a gate.
    """
    try:
        from data import calendar as economic_calendar

        return economic_calendar.fomc_coverage()

    except Exception as error:
        return {
            "state": "unknown",
            "ok": False,
            "warning": "Economic calendar coverage unreadable: %s" % error,
            "blocks_trading": False,
        }


def _feeds_payload():
    """
    What each data provider is doing right now.

    Built from the live resolver rather than a stored snapshot, so a
    provider that has died since the last check shows as dead instead
    of continuing to report what it was doing an hour ago.
    """
    try:
        status = resolver.provider_status()

    except Exception as error:
        return {"providers": {}, "mode": None, "error": str(error)}

    providers = {}
    entries = status.get("providers") if isinstance(status, dict) else status

    for name, info in (entries or {}).items():
        providers[name] = {
            "label": info.get("label") or name,
            "available": bool(info.get("available")),
            "realtime": bool(info.get("realtime")),
            "requires_auth": bool(info.get("requires_auth")),
            "last_error": info.get("last_error"),
            "instrument_count": len(info.get("instruments") or []),
        }

    return {
        "mode": status.get("mode") if isinstance(status, dict) else None,
        "providers": providers,
    }


def _data_freshness_payload():
    """
    How old the stored gold candles are, and whether the market is
    shut.

    A feed can be reachable while the data behind it is days old -
    which is exactly the situation during a weekend closure, and the
    one a reader most needs labelled rather than left to infer from a
    frozen price.
    """
    payload = {
        "canonical": "XAUUSD",
        "timeframes": {},
        "stale": False,
        "market_open": None,
    }

    try:
        from data import history as history_module

        for timeframe in ("M15", "H1", "H4"):
            stats = history_module.series_stats("XAUUSD", timeframe)

            if not stats or not stats.get("candles"):
                continue

            last = stats.get("last_epoch") or 0

            payload["timeframes"][timeframe] = {
                "candles": stats.get("candles"),
                "last": stats.get("last"),
                "last_epoch": last,
            }

        newest = max(
            (v.get("last_epoch") or 0)
            for v in payload["timeframes"].values()
        ) if payload["timeframes"] else 0

        if newest:
            age_hours = (time.time() - newest) / 3600.0
            payload["age_hours"] = round(age_hours, 1)

            try:
                from data.provenance import market_open
                payload["market_open"] = bool(market_open())
            except Exception:
                payload["market_open"] = None

            # "Stale" means the data should be moving and is not.
            # During a closure the newest bar is legitimately old, so
            # age alone is not evidence of a fault; the market being
            # shut is reported separately so a reader can judge.
            payload["stale"] = age_hours > 4
            payload["stale_reasons"] = []

            if payload["stale"]:
                if payload["market_open"] is False:
                    payload["stale_reasons"].append(
                        "market is closed, so no newer bars are expected"
                    )
                elif payload["market_open"]:
                    payload["stale_reasons"].append(
                        "market is open but the newest bar is "
                        f"{age_hours:.0f}h old"
                    )
                else:
                    payload["stale_reasons"].append(
                        f"market state unknown; newest bar is "
                        f"{age_hours:.0f}h old"
                    )

            # True only when this should worry someone.
            payload["stale_while_open"] = bool(
                payload["stale"] and payload["market_open"]
            )

    except Exception as error:
        payload["error"] = str(error)

    return payload


def _account_payload():
    broker = get_broker()

    try:
        signal_engine.refresh_positions()
    except Exception:
        pass

    summary = broker.summary()
    summary["safety"] = guard.full_report()

    # The out-of-process paper session, folded into the header figures.
    #
    # This bar is read first and believed. It sat at balance 10,000.00,
    # equity 10,000.00, floating 0.00, OPEN 0 while a trade was open and
    # +48 in profit, because it reports the internal singleton and the
    # session trades in its own process. The Positions screen had
    # already been corrected; this one was missed, and two surfaces on
    # one page disagreeing is worse than either being wrong alone.
    #
    # Only the MONEY and COUNT fields are taken. Safety, margin and
    # leverage stay with the internal broker, because those describe
    # the account this process actually owns.
    try:
        from external_positions_view import external_positions

        external = external_positions()
    except Exception:
        external = {"open": [], "closed": []}

    if external.get("open") or external.get("closed"):
        summary = dict(summary)

        # The internal broker stays authoritative for MONEY.
        #
        # This used to copy the external session's balance and equity
        # straight over the top. That is wrong twice over. It reported
        # an account this process does not own, and it did so silently
        # enough to pass: with an external session running, the header
        # read 10,000.00 while the autopilot status endpoint on the
        # same page read 10,062.60 for the same money.
        #
        # The governor reads the balance. A header that can be
        # overwritten by a second process is a header nobody can
        # reason about, so the external figures are surfaced under
        # their own key and never merged into the governing figures.
        summary["external_session"] = {
            "running": external.get("running"),
            "open": len(external.get("open", [])),
            "closed": len(external.get("closed", [])),
            "last_pass_at": external.get("last_pass_at"),
            "internal_open": len(broker.open_positions()),
            "balance": external.get("balance"),
            "equity": external.get("equity"),
            "separable": True,
            "note": (
                "A second paper book in another process. Its money is "
                "NOT included in balance or equity above, and it is "
                "NOT seen by the daily-loss governor. Two books "
                "against one apparent account is a configuration to "
                "avoid, not one to reconcile."
            ),
        }

    return summary


def _market_card(analysis):
    """
    One instrument, condensed for the Market Intelligence grid.

    Kept deliberately small. Sending every indicator and every
    pattern for fourteen instruments makes the grid slow to paint
    for information nobody reads at a glance. The full picture is
    on the Analyzer screen.
    """
    overall = analysis.get("overall") or {}
    quote = analysis.get("quote") or {}
    levels = analysis.get("key_levels") or {}
    structure = analysis.get("structure") or {}
    setup_tf = config.TF_ROLES.get("setup", "M15")
    setup = (analysis.get("timeframes") or {}).get(setup_tf, {})
    indicators = setup.get("indicators") or {}
    patterns = setup.get("pattern_summary") or {}

    return {
        "canonical": analysis.get("canonical"),
        "label": analysis.get("label"),
        "group": analysis.get("group"),
        "provider": analysis.get("provider"),
        "realtime": analysis.get("realtime"),
        "broker_symbol": analysis.get("broker_symbol"),
        "quote": {
            "bid": quote.get("bid"),
            "ask": quote.get("ask"),
            "mid": quote.get("mid"),
            "spread_points": quote.get("spread_points"),
            "spread_pips": quote.get("spread_pips"),
            "digits": quote.get("digits"),
            "delayed": quote.get("delayed"),
        },
        "spec": analysis.get("spec"),
        "bias": overall.get("bias"),
        "score": overall.get("score"),
        "agreement": overall.get("agreement"),
        "conflicting": overall.get("conflicting"),
        "rsi": (indicators.get("rsi") or {}).get("value"),
        "rsi_zone": (indicators.get("rsi") or {}).get("zone"),
        "atr": (indicators.get("atr") or {}).get("value"),
        "adx": (indicators.get("adx") or {}).get("adx"),
        "macd_cross": (indicators.get("macd") or {}).get("cross"),
        "ma_trend": (indicators.get("sma") or {}).get("trend"),
        "volume": (indicators.get("volume") or {}).get("assessment"),
        "patterns": {
            "bullish": patterns.get("bullish", []),
            "bearish": patterns.get("bearish", []),
            "neutral": patterns.get("neutral", []),
        },
        "top_pattern": (
            setup.get("current_pattern") or {}
        ).get("name"),
        "structure": structure.get("trend"),
        "support": levels.get("support"),
        "resistance": levels.get("resistance"),
        "decision": (analysis.get("signal") or {}).get("decision"),
        "session": session_filters.session_for(
            analysis.get("canonical")
        ),
    }


def _intelligence_payload():
    """
    The Market Intelligence screen, in one response.

    Deliberately serves from the last scan's results and does NOT
    refetch. Fetching fourteen instruments times four timeframes on
    every dashboard poll took longer than the HTTP timeout and
    hammered the providers' rate limits for data that changes every
    five minutes anyway.

    If the scanner has not run yet, a single scan is kicked off in
    the background and the current (empty) result is returned, so the
    page paints immediately and fills in on the next poll.
    """
    scanner = get_scanner()
    cached = scanner.results or {}

    cards = [
        _market_card(analysis)
        for analysis in cached.values()
        if not analysis.get("error")
    ]

    # Preserve configured order rather than dict order.
    order = {c: i for i, c in enumerate(config.enabled_instruments())}
    cards.sort(key=lambda c: order.get(c["canonical"], 99))

    missing = [
        canonical for canonical in config.enabled_instruments()
        if canonical not in cached
    ]

    # First view with nothing cached: run one scan now.
    if not cached and not scanner.running:
        ok, reason = scanner.start()
        print(f"  Intelligence requested a first scan: {reason}")

    return {
        "instruments": cards,
        "missing": missing,
        "scanner": scanner.status(),
        "sessions": session_filters.session_clocks(),
    }


def _signals_payload(limit=40):
    """
    Signals from the last scan, merged with logged history.

    The live list is what the scanner just produced; the history is
    what has been persisted. A signal that never made it to either
    is invisible, which is the intent.
    """
    scanner = get_scanner()
    db = get_db()

    live = []

    for canonical, analysis in (scanner.results or {}).items():
        if analysis.get("error"):
            continue

        signal = analysis.get("signal")

        if not signal:
            continue

        execution = analysis.get("execution") or {}

        live.append({
            "canonical": canonical,
            "label": analysis.get("label"),
            "decision": signal.get("decision"),
            "bias": signal.get("bias"),
            "score": signal.get("score"),
            "agreement": signal.get("agreement"),
            "direction": signal.get("direction"),
            "entry": signal.get("entry"),
            "stop_loss": signal.get("stop_loss"),
            "take_profit": signal.get("take_profit"),
            "risk_reward": signal.get("risk_reward"),
            "lots": signal.get("lots"),
            "patterns": signal.get("patterns"),
            "reasons": signal.get("reasons"),
            "filters": signal.get("filters"),
            "ai": analysis.get("ai"),
            "execution": execution,
            "execution_decision": execution.get("decision"),
            # Market regime and the entry quality checklist.
            #
            # Both gates live in core/signals.build_signal_plan and
            # both were refusing live setups correctly while being
            # invisible here. This payload builds its own row rather
            # than reusing the scanner's decision record, so a field
            # has to be forwarded explicitly or it simply does not
            # appear - and a gate that refuses without saying so looks
            # exactly like a scanner that has stopped working.
            "regime": (signal.get("regime") or {}).get("regime"),
            # The two regime readings, separately named. `regime` above
            # is kept for existing consumers and still means whatever
            # the decision said it means; these two cannot be confused
            # with each other or with it.
            "analysis_regime": signal.get("analysis_regime"),
            "regime_gate_regime": signal.get("regime_gate_regime"),
            # SAFETY or STRATEGY. Without it a refusal on the dashboard
            # cannot be distinguished from a money-protection refusal,
            # because both arrive as a bare rule name.
            "gate_class": signal.get("gate_class"),
            # Ties this row to the audit log line for the same pass.
            "scan_id": signal.get("scan_id"),
            "reasons": signal.get("reasons"),
            "regime_check": signal.get("regime_check"),
            "quality": signal.get("quality"),
            "quality_score": signal.get("quality_score"),
            "quality_maximum": signal.get("quality_maximum"),
            "quality_check": signal.get("quality_check"),
            "blocking_rule": signal.get("blocking_rule"),
            "live": True,
        })

    return {
        "signals": live,
        "history": db.recent_signals(limit),
    }


def _headline_performance():
    """
    The Overview's money figures, from the account's closed book.

    `db.performance()` aggregates the append-only `outcomes` event log.
    That log holds duplicate and fabricated rows - 159 rows for 48
    tickets on 2026-12-03, with six closed trades missing - so it must
    not drive the headline. The raw view stays available at
    `/api/performance` as `database_performance`.
    """
    from paper import performance as paper_performance

    return paper_performance.headline(get_broker().closed)


def _overview_payload():
    broker = get_broker()
    scanner = get_scanner()
    db = get_db()

    try:
        signal_engine.refresh_positions()
    except Exception:
        pass

    performance = _headline_performance()

    return {
        "account": broker.summary(),
        "safety": guard.full_report(),
        "scanner": scanner.status(),
        "performance": performance,
        "open_positions": broker.open_positions(),
        "positions": [p.to_dict() for p in broker.open_positions()],
        "database": db.stats(),
        "signals": _signals_payload(10)["signals"],
    }


def _mig_snapshot(now=None):
    """
    The read-only status interface MiG answers from.

    Everything here is read from the engine's own in-memory state: the
    scanner's last scan and latest results, the autopilot's last decisions,
    and the broker's open book. No file in `data/` or `storage/` is opened,
    and nothing here writes, closes or changes anything.

    `prices` prefers the mark on an open position (the freshest price the
    engine has) and falls back to the scanner's quote for that instrument.
    A missing price stays missing; it is not filled in from anywhere else.
    """
    broker = get_broker()
    scanner = get_scanner()
    autopilot = get_autopilot()

    now = time.time() if now is None else now
    midnight = now - (now % 86400)

    positions = []

    for position in broker.open_positions():
        positions.append({
            "ticket": getattr(position, "ticket", None),
            "position_uid": getattr(position, "position_uid", None),
            "canonical": getattr(position, "canonical", None),
            "direction": getattr(position, "direction", None),
            "lots": getattr(position, "lots", None),
            "entry": getattr(position, "entry", None),
            "current": getattr(position, "current", None),
            "stop_loss": getattr(position, "stop_loss", None),
            "take_profit": getattr(position, "take_profit", None),
            "opened_at": getattr(position, "opened_at", None),
        })

    closed_today = [
        record for record in broker.closed
        if float(record.get("closed_at") or record.get("opened_at") or 0)
        >= midnight
    ]

    opened_today = sum(
        1 for record in broker.closed
        if float(record.get("opened_at") or 0) >= midnight
    ) + sum(
        1 for position in broker.open_positions()
        if float(getattr(position, "opened_at", 0) or 0) >= midnight
    )

    profits = [float(record.get("profit") or 0) for record in closed_today]

    prices = {}

    for canonical, analysis in (scanner.results or {}).items():
        quote = (analysis or {}).get("quote") or {}
        value = quote.get("mid") or quote.get("close")

        if value is not None:
            prices[canonical] = value

    for position in broker.open_positions():
        if getattr(position, "current", None) is not None:
            prices[position.canonical] = position.current

    decisions = {}

    for canonical, row in (autopilot.last_decisions or {}).items():
        if not isinstance(row, dict):
            continue

        decisions[canonical] = {
            key: row.get(key) for key in (
                "decision", "blocking_rule", "gate_class", "reason",
                "quality_score", "quality_maximum", "regime", "score",
                "skipped", "direction", "confidence",
            )
        }

    # The scanner's own decision rows cover route passes too (the
    # paper autopilot's do not, and it is off while the route runs).
    # Merge theirs underneath so MiG can answer per-symbol questions
    # for whichever book actually traded.
    for canonical, row in (getattr(scanner, "_decisions", {}) or {}).items():
        if not isinstance(row, dict):
            continue

        # A practice-lane row (written by the scanner this pass)
        # must win over a stale paper-autopilot row: while the
        # route is armed the autopilot does not run, so its last
        # row would otherwise shadow the live practice reason
        # forever.
        if canonical in decisions and not isinstance(
                row.get("practice"), dict):
            continue

        decisions[canonical] = {
            key: row.get(key) for key in (
                "decision", "blocking_rule", "gate_class", "reason",
                "quality_score", "quality_maximum", "regime", "score",
                "skipped", "direction", "confidence", "reasons",
                "practice",
            )
        }

    # Spread now, per symbol, from the same quotes the dashboard
    # shows - plus the tick logger's counters (in-memory only).
    spread = {}

    for canonical, analysis in (scanner.results or {}).items():
        quote = (analysis or {}).get("quote") or {}
        spread[canonical] = {
            "bid": quote.get("bid"),
            "ask": quote.get("ask"),
            "spread_points": quote.get("spread_points"),
            "spread_trustworthy": quote.get("spread_trustworthy"),
        }

    # Routed symbols the scanner is not covering right now (e.g.
    # BTCUSD while the route is disarmed and the paper universe is
    # gold-only) still get a live quote read, so the spread answer
    # covers every instrument the route may trade.
    try:
        from data import fetcher as _fetcher
        from execution.mt5_autopilot import route_canonicals

        for canonical in route_canonicals():
            if canonical in spread:
                continue
            quote = _fetcher.quote(canonical) or {}
            spread[canonical] = {
                "bid": quote.get("bid"),
                "ask": quote.get("ask"),
                "spread_points": quote.get("spread_points"),
                "spread_trustworthy": quote.get("spread_trustworthy"),
            }
    except Exception:
        pass

    try:
        from data import tick_logger as _tick_logger

        _logger = _tick_logger.get_logger()
        tick_status = _logger.status() if _logger is not None else {}
    except Exception:
        tick_status = {}

    # This week's closed paper book, from memory (broker.closed is
    # loaded from disk by the broker at boot; nothing is read here).
    week_start = now - 7 * 86400
    week_records = [
        record for record in broker.closed
        if float(record.get("closed_at") or record.get("opened_at") or 0)
        >= week_start
    ]
    week_profits = [float(record.get("profit") or 0)
                    for record in week_records]
    week = {
        "closed": len(week_records),
        "wins": sum(1 for value in week_profits if value > 0),
        "losses": sum(1 for value in week_profits if value < 0),
        "net": round(sum(week_profits), 2),
    }

    # Per-symbol views (bias/grade/confluence), nearest levels and
    # latest trigger patterns for MiG's analyse/why answers. Built
    # from the same in-memory analysis the dashboard renders.
    views = {}
    level_lines = {}
    pattern_lines = {}

    try:
        from analysis.view import build_view as _build_view

        for canonical, analysis in (scanner.results or {}).items():
            if not isinstance(analysis, dict) or analysis.get("error"):
                continue

            try:
                views[canonical] = _build_view(
                    analysis,
                    decision=decisions.get(canonical))
            except Exception:
                continue

            # Analysis journal (chat analyse path, observe-only).
            try:
                from analysis import journal as _journal

                _journal.record_from_analysis(
                    "chat", canonical, analysis, views[canonical])
            except Exception:
                pass

            kl = analysis.get("key_levels") or {}
            nearest = []
            for side in ("support", "resistance"):
                lvl = kl.get(side) or {}
                if lvl.get("price") is not None:
                    nearest.append({
                        "type": lvl.get("type"),
                        "price": lvl.get("price"),
                        "score": lvl.get("score"),
                        "source": lvl.get("source"),
                    })
            if nearest:
                level_lines[canonical] = nearest

            _setup = ((analysis.get("timeframes") or {}).get("M15") or {})
            _triggers = [
                p.get("name") for p in (_setup.get("trigger_patterns") or [])
                if isinstance(p, dict) and p.get("name")
            ]
            _current = _setup.get("current_pattern")
            _current_name = (
                _current.get("name") if isinstance(_current, dict)
                else _current)
            pattern_lines[canonical] = {
                "triggers": _triggers,
                "current": _current_name,
            }
    except Exception:
        views, level_lines, pattern_lines = {}, {}, {}

    # Routed symbols the scanner is not covering right now (BTCUSD
    # while the route is disarmed) still answer analyse/why from a
    # 60-second cached on-demand analysis. The cache bounds the cost
    # to at most one extra analysis per symbol per minute.
    try:
        from execution.mt5_autopilot import route_canonicals

        for canonical in route_canonicals():
            if canonical in views:
                continue
            cached = _VIEW_CACHE.get(canonical)
            if cached is not None and time.time() - cached[0] < 60:
                analysis = cached[1]
            else:
                from analysis import analyse_instrument as _analyse

                analysis = _analyse(canonical)
                _VIEW_CACHE[canonical] = (time.time(), analysis)
            if not isinstance(analysis, dict) or analysis.get("error"):
                continue
            from analysis.view import build_view as _build_view2

            views[canonical] = _build_view2(
                analysis, decision=decisions.get(canonical))

            # Analysis journal (chat analyse, on-demand cache path).
            try:
                from analysis import journal as _journal

                _journal.record_from_analysis(
                    "chat", canonical, analysis, views[canonical])
            except Exception:
                pass
            kl = analysis.get("key_levels") or {}
            nearest = []
            for side in ("support", "resistance"):
                lvl = kl.get(side) or {}
                if lvl.get("price") is not None:
                    nearest.append({
                        "type": lvl.get("type"),
                        "price": lvl.get("price"),
                        "score": lvl.get("score"),
                        "source": lvl.get("source"),
                    })
            if nearest:
                level_lines[canonical] = nearest
            _setup = ((analysis.get("timeframes") or {}).get("M15") or {})
            pattern_lines[canonical] = {
                "triggers": [
                    p.get("name")
                    for p in (_setup.get("trigger_patterns") or [])
                    if isinstance(p, dict) and p.get("name")
                ],
                "current": (
                    _setup.get("current_pattern") or {}
                ).get("name") if isinstance(
                    _setup.get("current_pattern"), dict)
                else _setup.get("current_pattern"),
            }
    except Exception:
        pass

    safety = guard.full_report()

    # Calendar coverage is a warning, never a verdict. It is read here
    # from the engine's module, not from a file, and `blocks_trading`
    # is always false - the FOMC list running out must not stop the bot.
    try:
        from data import calendar as economic_calendar

        calendar_status = economic_calendar.fomc_coverage()
    except Exception as error:
        calendar_status = {
            "state": "unknown",
            "ok": False,
            "warning": "FOMC coverage could not be read: %s" % error,
            "blocks_trading": False,
        }

    # News is read from the pipeline's in-memory snapshot. This function
    # does not fetch and does not open a file, so MiG remains able to
    # answer from the same state the dashboard shows.
    try:
        import news as news_layer

        news_status = news_layer.status()
        news_headlines = news_layer.headlines(limit=5)

    except Exception as error:
        news_status = {
            "status": "NEWS_FEED_DOWN",
            "warning": "News status could not be read: %s" % error,
            "sources": {},
            "next": [],
            "would_block": None,
            "blocks_trading": False,
        }
        news_headlines = []

    atr_h1 = {}
    for canonical, analysis in (scanner.results or {}).items():
        try:
            _h1 = ((analysis or {}).get("timeframes") or {}).get("H1") or {}
            _val = (((_h1.get("indicators") or {}).get("atr") or {})
                    .get("value"))
            if _val:
                atr_h1[canonical] = float(_val)
        except Exception:
            continue

    # MT5 demo route block (dashboard clarity): the route is a SEPARATE
    # engine from the paper autopilot above. `entries_enabled`/`state`/
    # `open_count` in this snapshot describe the PAPER engine only; while
    # the route is armed the paper autopilot is off by design. This block
    # lets the dashboard show both engines, labelled, instead of one
    # misleading overall word. Read-only; route.status() does not connect
    # to a terminal while unarmed.
    mt5_route_block = {
        "armed": False,
        "state": "OFF",
        "send_ready": False,
        "send_reason_short": "route OFF",
        "send_reason": "MT5 demo route is OFF.",
        "strategies": {},
        "strategy_tag": (
            str(getattr(config, "PRACTICE_TAG", "practice"))
            if getattr(config, "PRACTICE_MODE_ENABLED", False)
            else getattr(config, "STRATEGY_VERSION_TAG", "")),
        "live_logic_version": getattr(config, "LIVE_LOGIC_VERSION", ""),
        "open_positions": None,
        "bot_positions": None,
        "last_signals": {},
        "active_entry_source": {
            "label": "Practice Mode (gold)"
            if getattr(config, "PRACTICE_MODE_ENABLED", False)
            else "None (C3 disabled)",
            "practice_enabled": bool(getattr(
                config, "PRACTICE_MODE_ENABLED", False)),
            "practice_params_confirmed": bool(getattr(
                config, "PRACTICE_PARAMS_CONFIRMED", False)),
            "donchian_c3_enabled": bool(getattr(
                config, "DONCHIAN_C3_ENABLED", True)),
        },
    }
    try:
        from core import entry_strategy as _entry_strategy
        from execution.mt5_autopilot import (
            get_route as _get_route_snapshot,
            route_canonicals as _route_canonicals_snapshot)

        _route_snapshot = _get_route_snapshot()
        _rstatus_snapshot = _route_snapshot.status() or {}
        _risk_snapshot = _rstatus_snapshot.get("risk") or {}
        _armed_snapshot = bool(
            _rstatus_snapshot.get("armed")
            or _route_snapshot.is_armed())
        _halted_snapshot = False
        try:
            _halted_snapshot = bool(
                (_route_snapshot.ledger.state or {}).get("halted"))
        except Exception:
            _halted_snapshot = False
        _demo_verified_snapshot = False
        try:
            from execution import selector as _selector_snapshot

            _sel_snapshot = _selector_snapshot.status() or {}
            _demo_verified_snapshot = bool(
                (((_sel_snapshot.get("backends") or {}).get("mt5") or {})
                 .get("demo_verified")))
        except Exception:
            _demo_verified_snapshot = False
        _dry_snapshot = bool(getattr(config, "DRY_RUN", False))
        _send_ready_snapshot = bool(
            _armed_snapshot
            and getattr(config, "MT5_ENABLED", False)
            and _demo_verified_snapshot
            and not _dry_snapshot
            and not _halted_snapshot)
        if _send_ready_snapshot:
            _reason_short_snapshot = "route armed, demo verified"
            _reason_snapshot = (
                "Auto route armed and demo verified — MiG can send "
                "orders to MT5 (demo).")
        elif _halted_snapshot:
            _reason_short_snapshot = "route halted"
            _reason_snapshot = "Route is halted — clear the halt first."
        elif _dry_snapshot:
            _reason_short_snapshot = "dry run on"
            _reason_snapshot = "Dry run is ON — orders are never sent."
        elif not getattr(config, "MT5_ENABLED", False):
            _reason_short_snapshot = "MT5 disabled in config"
            _reason_snapshot = "MT5_ENABLED is False in the running process."
        elif _armed_snapshot and not _demo_verified_snapshot:
            _reason_short_snapshot = "demo account not verified"
            _reason_snapshot = (
                "No verified demo account on the MT5 backend.")
        else:
            _reason_short_snapshot = "route OFF"
            _reason_snapshot = "MT5 demo route is OFF."
        _bot_list_snapshot = _risk_snapshot.get("bot_positions") or []
        _all_list_snapshot = _risk_snapshot.get("all_positions") or (
            _bot_list_snapshot)
        _open_snapshot = _risk_snapshot.get("open_positions")
        if _open_snapshot is None and _risk_snapshot:
            _open_snapshot = len(_all_list_snapshot)
        _strategies_snapshot = {}
        for _canon_snapshot in _route_canonicals_snapshot():
            try:
                if (getattr(config, "PRACTICE_MODE_ENABLED", False)
                        and _canon_snapshot == str(getattr(
                            config, "PRACTICE_SYMBOL", "XAUUSD")
                            ).upper()):
                    _strategies_snapshot[_canon_snapshot] = "practice"
                else:
                    _strategies_snapshot[_canon_snapshot] = (
                        _entry_strategy.active(_canon_snapshot))
            except Exception:
                continue
        _last_signals_snapshot = {}
        for _canon_snapshot, _row_snapshot in decisions.items():
            _last_signals_snapshot[_canon_snapshot] = {
                "decision": _row_snapshot.get("decision"),
                "blocking_rule": _row_snapshot.get("blocking_rule"),
                "reason": str(
                    _row_snapshot.get("reason")
                    or ((_row_snapshot.get("reasons") or [None])[0])
                    or "")[:240],
            }
        mt5_route_block = {
            "armed": _armed_snapshot,
            "state": "ARMED" if _armed_snapshot else "OFF",
            "send_ready": _send_ready_snapshot,
            "send_reason_short": _reason_short_snapshot,
            "send_reason": _reason_snapshot,
            "strategies": _strategies_snapshot,
            "strategy_tag": (
                str(getattr(config, "PRACTICE_TAG", "practice"))
                if getattr(config, "PRACTICE_MODE_ENABLED", False)
                else getattr(config, "STRATEGY_VERSION_TAG", "")),
            "live_logic_version": getattr(
                config, "LIVE_LOGIC_VERSION", ""),
            "open_positions": _open_snapshot,
            "bot_positions": (
                len(_bot_list_snapshot) if _risk_snapshot else None),
            "last_signals": _last_signals_snapshot,
            "active_entry_source": {
                "label": "Practice Mode (gold)"
                if getattr(config, "PRACTICE_MODE_ENABLED", False)
                else "Donchian C3"
                if getattr(config, "DONCHIAN_C3_ENABLED", True)
                else "None (C3 disabled)",
                "practice_enabled": bool(getattr(
                    config, "PRACTICE_MODE_ENABLED", False)),
                "practice_params_confirmed": bool(getattr(
                    config, "PRACTICE_PARAMS_CONFIRMED", False)),
                "donchian_c3_enabled": bool(getattr(
                    config, "DONCHIAN_C3_ENABLED", True)),
            },
        }
    except Exception:
        pass

    paper_engine_block = {
        "state": autopilot.state if autopilot.enabled else "OFF",
        "entries_enabled": bool(autopilot.enabled),
        "open_positions": len(positions),
    }

    return {
        "engine_up": True,
        "now": now,
        "last_scan": getattr(scanner, "last_scan", None),
        "scan_interval": getattr(config, "SCAN_INTERVAL_SECONDS", None),
        "scanner_running": bool(getattr(scanner, "running", False)),
        # Paper-engine fields (legacy names kept for chat/tests; the
        # dashboard labels them PAPER ENGINE — see paper_engine below).
        "entries_enabled": bool(autopilot.enabled),
        "state": autopilot.state if autopilot.enabled else "OFF",
        "paper_engine": paper_engine_block,
        "mt5_route": mt5_route_block,
        "live_logic_version": getattr(config, "LIVE_LOGIC_VERSION", ""),
        "focus": "XAUUSD",
        "prices": prices,
        "decisions": decisions,
        "open_positions": positions,
        "open_count": len(positions),
        "balance": round(broker.balance, 2),
        "equity": round(broker.equity(), 2),
        "floating": broker.floating_profit(),
        "can_reach_broker": bool(safety.get("can_reach_broker")),
        "calendar": calendar_status,
        "news": news_status,
        "headlines": news_headlines,
        "spread": spread,
        "atr_h1": atr_h1,
        "tick_logger": tick_status,
        "week": week,
        "views": views,
        "levels": level_lines,
        "patterns": pattern_lines,
        "mt5_enabled": bool(getattr(config, "MT5_ENABLED", False)),
        "allow_live_account": bool(
            getattr(config, "ALLOW_LIVE_ACCOUNT", False)),
        "today": {
            "since": "UTC midnight",
            "closed": len(closed_today),
            "wins": sum(1 for value in profits if value > 0),
            "losses": sum(1 for value in profits if value < 0),
            "net": round(sum(profits), 2),
            "opened": opened_today,
        },
        "report": {
            "since": "UTC midnight",
            "closed": len(closed_today),
            "wins": sum(1 for value in profits if value > 0),
            "losses": sum(1 for value in profits if value < 0),
            "net": round(sum(profits), 2),
            "best": round(max(profits), 2) if profits else None,
            "worst": round(min(profits), 2) if profits else None,
            "open": len(positions),
            "floating": broker.floating_profit(),
            "balance": round(broker.balance, 2),
            "equity": round(broker.equity(), 2),
            "passes": autopilot.passes,
            "opened": autopilot.opened,
        },
    }


def _mt5_readonly_book():
    """
    Read-only MT5 account + positions snapshot for display/sync.

    Never writes to the ledger and never sends: account_info and
    positions_get through the existing binding only. Used by the
    sync light and chart overlays whether the route is armed or not.
    """
    try:
        from execution.mt5_account import _binding, ensure_initialised
        from execution.mt5_autopilot import (
            _account_dict, get_route, route_canonicals)

        mt5 = _binding()
        if mt5 is None:
            return {"ok": False,
                    "error": "MetaTrader5 binding unavailable."}
        if not ensure_initialised():
            return {"ok": False,
                    "error": "MT5 terminal not connected."}
        info = mt5.account_info()
        if info is None:
            return {"ok": False, "error": "No MT5 account logged in."}

        account = _account_dict(info)
        route = get_route()
        positions = route._read_positions(mt5)

        ticks = {}
        for canonical in route_canonicals():
            from execution.mt5_autopilot import route_broker_symbol

            tick = mt5.symbol_info_tick(route_broker_symbol(canonical))
            if tick is not None:
                tick_ms = int(getattr(tick, "time_msc", 0) or 0)
                ticks[canonical] = {
                    "bid": float(getattr(tick, "bid", 0) or 0),
                    "ask": float(getattr(tick, "ask", 0) or 0),
                    "time_msc": tick_ms,
                    "age_seconds": (
                        time.time() - tick_ms / 1000.0) if tick_ms else None,
                }

        return {"ok": True, "account": account,
                "positions": positions, "ticks": ticks}

    except Exception as error:
        return {"ok": False, "error": str(error)}


def _exit_plan_for(position, ledger_opened=None):
    """Display-only exit-plan line for an open MT5 position."""
    rec = None
    for item in (ledger_opened or []):
        if isinstance(item, dict) and int(item.get("ticket") or 0) == int(
                position.get("ticket") or 0):
            rec = item
            break
    version = str((rec or {}).get("strategy_version") or "")
    if version == "practice_v2":
        return (
            "Early exit rule active (v2): scale out one position "
            "at +1R, remainder to breakeven then 2xATR(M15) "
            "chandelier trail; time stop 6h; broker TP/SL are "
            "the backstop"
        )
    if version == "practice":
        return (
            "Early exit rule active: single position arms at "
            "+$2, closes on 30% giveback from peak, hard close "
            "at $8; broker TP/SL are the backstop"
        )
    return (
        "Broker TP/SL backstop only (no early-exit rule for "
        "this position)"
    )


def _exit_summary_for(row, audit_reason=None, peak_usd=None):
    """Plain-English closed-trade exit line (display only)."""
    from tools.practice_checkpoint import classify_exit

    enriched = dict(row or {})
    if audit_reason:
        enriched["_audit_reason"] = audit_reason
    bucket = classify_exit(enriched)
    net = float(((row or {}).get("exit") or {}).get("net") or 0)
    who = "broker" if bucket in ("broker TP", "broker SL") else "MiG"
    if bucket == "single giveback":
        if peak_usd is not None:
            giveback = round(float(peak_usd) * 0.30, 2)
            exec_slip = round(float(peak_usd) * 0.70 - net, 2)
            return (
                "closed by MiG: single trailing giveback, "
                "peak +$%.2f, closed at %s; giveback from peak "
                "$%.2f (designed rule); execution slippage vs "
                "trigger $%.2f (cost; negative = favourable)"
                % (float(peak_usd),
                   ("+$%.2f" % net) if net >= 0
                   else ("-$%.2f" % abs(net)),
                   giveback, exec_slip))
        return (
            "closed by MiG: single trailing giveback, closed "
            "at %s" % (("+$%.2f" % net) if net >= 0
                      else ("-$%.2f" % abs(net))))
    labels = {
        "broker TP": "closed by broker: take-profit backstop hit",
        "broker SL": "closed by broker: stop-loss backstop hit",
        "BE/trail stop": "closed by broker: trailed stop (BE/trail)",
        "hard $8 close": (
            "closed by MiG: hard close at $8 (net %s)" % ("+$%.2f" % net)),
        "basket $1 target": (
            "closed by MiG: basket target (net %s)" % ("+$%.2f" % net)),
        "basket trailing accept ($0.70)": (
            "closed by MiG: basket trailing accept (net %s)"
            % ("+$%.2f" % net)),
        "weekend flatten": (
            "closed by MiG: weekend flatten (net %s)"
            % ("+$%.2f" % net if net >= 0 else "-$%.2f" % abs(net))),
    }
    if bucket in labels:
        return labels[bucket]
    reason = str(((row or {}).get("exit") or {}).get("reason") or "")
    return "closed by %s: %s (net %s)" % (
        who, reason[:120], ("+$%.2f" % net) if net >= 0
        else ("-$%.2f" % abs(net)))


def _sync_status():
    """
    Dashboard <-> MT5 sync light (read-only).

    Green: MT5 reachable, fresh ticks, and (when armed) the bot
    positions at the broker match the route ledger exactly.
    Amber: route OFF - MT5 book shown for information only.
    Red: unreachable, stale ticks during market hours, a non-demo
    account, or a bot-position mismatch while armed.
    """
    from execution.mt5_autopilot import (
        canonical_for_broker_symbol, get_route, route_canonicals)

    route = get_route()
    armed = bool(route.is_armed())
    book = _mt5_readonly_book()
    broker = get_broker()

    base = {
        "checked_at": time.time(),
        "route_armed": armed,
        "auto_close_enabled": bool(
            getattr(config, "AUTO_CLOSE_ENABLED", True)),
        "paper": {
            "balance": round(float(broker.balance or 0), 2),
            "open_positions": len(broker.open_positions()),
        },
    }

    if not book.get("ok"):
        return {**base, "state": "red",
                "message": f"MT5 sync failed: {book.get('error')}",
                "mt5": None,
                "mt5_send": {
                    "auto_ready": False, "manual_ready": False,
                    "ready": False, "reason_short": "terminal unreadable",
                    "reason": ("MT5 terminal/book unreadable: %s"
                               % book.get('error')),
                }}

    account = book["account"]
    positions = book.get("positions") or []
    bot_magic = int(getattr(config, "MT5_MAGIC", 20260001))
    sampler_magic = int(getattr(config, "COST_SAMPLER_MAGIC", 777001))
    bot_positions = [p for p in positions
                     if int(p.get("magic") or 0) == bot_magic]
    sampler_positions = [p for p in positions
                         if int(p.get("magic") or 0) == sampler_magic]
    manual_positions = [p for p in positions
                        if int(p.get("magic") or 0) not in (
                            bot_magic, sampler_magic)]

    from execution.mt5_autopilot import mask_login
    from execution.exit_manager import symbol_mode

    _ledger_opened_sync = []
    try:
        _ledger_opened_sync = route.ledger.state.get("opened") or []
    except Exception:
        _ledger_opened_sync = []

    positions = [
        {
            **p,
            "canonical": canonical_for_broker_symbol(p.get("symbol")),
            "mode": symbol_mode(
                canonical_for_broker_symbol(p.get("symbol"))
                or p.get("symbol")),
            "source": (
                "bot" if int(p.get("magic") or 0) == bot_magic else
                "sampler" if int(p.get("magic") or 0) == sampler_magic
                else "manual"),
            "exit_plan": _exit_plan_for(p, _ledger_opened_sync),
            "backstop_note": "Broker SL/TP are the backstop",
        }
        for p in positions
    ]

    mt5_summary = {
        "login_masked": mask_login(account.get("login")),
        "server": account.get("server"),
        "demo": account.get("trade_mode") == 0,
        "balance": account.get("balance"),
        "equity": account.get("equity"),
        "margin": account.get("margin"),
        "margin_free": account.get("margin_free"),
        "positions_total": len(positions),
        "bot_positions": len(bot_positions),
        "manual_positions": len(manual_positions),
        "sampler_positions": len(sampler_positions),
        "ticks": book.get("ticks") or {},
    }

    # Non-demo terminal is a hard red regardless of mode.
    if account.get("trade_mode") not in (None, 0):
        return {**base, "state": "red",
                "message": (
                    "MT5 account is NOT demo (trade_mode=%s). MiG "
                    "refuses to run against it." % account.get("trade_mode")),
                "mt5": mt5_summary}

    problems = []

    # Stale ticks during expected market hours.
    try:
        from data import provenance

        gold_open_expected = provenance.market_open()
    except Exception:
        gold_open_expected = False

    for canonical, tick in (book.get("ticks") or {}).items():
        age = tick.get("age_seconds")
        if age is None or age <= 120:
            continue
        expected = True if canonical == "BTCUSD" else gold_open_expected
        if expected:
            problems.append(
                f"{canonical} tick is {int(age)}s old during "
                "market hours")

    # Armed: broker bot book must match the ledger bot book exactly.
    if armed:
        try:
            status = route.status()
            risk = status.get("risk") or {}
            ledger_bot = risk.get("bot_positions") or []
            ledger_tickets = {
                int(p.get("ticket")) for p in ledger_bot
                if isinstance(p, dict)}
            broker_tickets = {
                int(p.get("ticket")) for p in bot_positions}
            if ledger_tickets != broker_tickets:
                problems.append(
                    "Bot positions differ: MT5 has %s, route "
                    "ledger has %s"
                    % (sorted(broker_tickets), sorted(ledger_tickets)))
            ledger_balance = risk.get("balance")
            if ledger_balance is not None and account.get("balance") \
                    is not None:
                diff = abs(float(account["balance"])
                           - float(ledger_balance))
                tolerance = max(1.0, abs(float(ledger_balance)) * 0.001)
                if diff > tolerance:
                    problems.append(
                        "Balance differs: MT5 %s vs ledger %s"
                        % (account.get("balance"), ledger_balance))
        except Exception as error:
            problems.append(f"route ledger compare failed: {error}")

    # ---- MT5 send capability (unmistakable dashboard state) ---
    # auto_ready: route armed + MT5 enabled + demo verified +
    # not dry-run + not halted. manual_ready: execution backend
    # currently selected is MT5 and demo-verified. can_reach_broker
    # (live-account sense) is unchanged in safety payloads.
    _sel_current = None
    _manual_ready = False
    try:
        from execution import selector as _selector

        _sel_status = _selector.status()
        _sel_current = _sel_status.get("current")
        _mt5_backend = ((_sel_status.get("backends") or {})
                        .get("mt5") or {})
        _manual_ready = bool(
            _sel_current == "mt5" and _mt5_backend.get("demo_verified"))
    except Exception:
        pass

    _halted = False
    try:
        from execution.mt5_autopilot import get_route as _get_route

        _halted = bool(_get_route().ledger.state.get("halted"))
    except Exception:
        pass

    _demo_ok = account.get("trade_mode") == 0
    _dry_run = bool(getattr(config, "DRY_RUN", False))
    _auto_ready = bool(armed and getattr(config, "MT5_ENABLED", False)
                       and _demo_ok and not _dry_run and not _halted)
    _manual_ready = bool(_manual_ready and _demo_ok and not _dry_run)

    if _auto_ready:
        _reason_short = "route armed, demo verified"
        _reason = ("Auto route armed and demo verified — MiG can "
                   "send orders to MT5 (demo).")
    elif _manual_ready:
        _reason_short = "manual MT5 backend selected"
        _reason = ("Manual MT5 backend selected and demo verified "
                   "— MiG can send orders from manual commands.")
    elif _halted:
        _reason_short = "route halted"
        _reason = "Route is halted — clear the halt before MiG can send orders."
    elif _dry_run:
        _reason_short = "dry run on"
        _reason = "Dry run is ON — orders are built and logged, never sent."
    elif not getattr(config, "MT5_ENABLED", False):
        _reason_short = "MT5 disabled in config"
        _reason = "MT5_ENABLED is False in the running process — MiG cannot send orders."
    elif not _demo_ok:
        _reason_short = "account is not demo"
        _reason = "Connected account is NOT demo — MiG refuses to send."
    else:
        _reason_short = "route OFF + manual backend is paper"
        _reason = ("Auto route is OFF and the manual execution "
                   "backend is paper — MiG cannot send orders. "
                   "Arm the route (auto) or select MT5 Demo in Trade (manual).")

    base["mt5_send"] = {
        "auto_ready": _auto_ready,
        "manual_ready": _manual_ready,
        "ready": bool(_auto_ready or _manual_ready),
        "manual_backend": _sel_current,
        "reason_short": _reason_short,
        "reason": _reason,
    }

    # Risk guard phase 1 visibility: last per-order risk card,
    # per-trade-cap bind count, and a banner while an emergency
    # stop placement is recent (1 hour).
    try:
        from execution import risk_guard as _rg_status

        _rg = _rg_status.status()
    except Exception:
        _rg = {}
    _rg_banner = None
    _last_em = (_rg or {}).get("last_emergency") or {}
    if _last_em and (time.time() - float(_last_em.get("at") or 0)) < 3600:
        _rg_banner = (
            "EMERGENCY STOP: ticket %s (%s %s, magic %s) had no "
            "broker stop; risk guard placed SL %s at %s UTC."
            % (_last_em.get("ticket"), _last_em.get("direction"),
               _last_em.get("symbol"), _last_em.get("magic"),
               _last_em.get("new_stop"),
               time.strftime("%H:%M:%SZ",
                             time.gmtime(float(_last_em.get("at") or 0)))))
    base["risk_guard"] = _rg
    base["risk_guard_banner"] = _rg_banner

    # Regime line (entry-quality display): D1 close vs SMA200.
    try:
        _rg_cache = getattr(_sync_status, "_regime_cache", None)
        if (_rg_cache is None
                or time.time() - _rg_cache[0] > 300):
            from data import history as _hist_rg

            _d1_rg = [b for b in (_hist_rg.read_rows("XAUUSD", "D1") or [])
                     if int(b["time"]) + 86400 <= time.time()][-200:]
            if len(_d1_rg) >= 200:
                _closes_rg = [float(b["close"]) for b in _d1_rg]
                _sma_rg = sum(_closes_rg) / len(_closes_rg)
                _last_rg = _closes_rg[-1]
                _line_rg = (
                    "Gold D1 %.2f vs 200-day %.2f — %s (%s regime)"
                    % (_last_rg, _sma_rg,
                       "above" if _last_rg > _sma_rg else "below",
                       "bull" if _last_rg > _sma_rg else "bear"))
            else:
                _line_rg = None
            _sync_status._regime_cache = (time.time(), _line_rg)
            base["regime_line"] = _line_rg
        else:
            base["regime_line"] = _rg_cache[1]
    except Exception:
        base["regime_line"] = None

    # Averaging-down banner (alert only, 1h window).
    _avg_banner = None
    _last_avg = (_rg or {}).get("last_averaging_down") or {}
    if _last_avg and (time.time() - float(_last_avg.get("at") or 0)) < 3600:
        _avg_banner = _last_avg.get("reason")
    base["averaging_down_banner"] = _avg_banner

    # v2 silent-failure watchdog banner: detector evaluated zero
    # M5 bars for >2h while armed (log-derived).
    _v2_banner = None
    try:
        if armed:
            from core import practice_decision_log as _pdl_wd
            from execution.practice_v2_manager import (
                v2_shadow_status as _v2ss_wd)
            from execution.practice_v2_manager import (
                watchdog_due as _wd_due)

            _wd_status = _v2ss_wd(_pdl_wd.read_decisions(limit=5000))
            _wd_last_bar = _wd_status.get("last_evaluated_bar")
            _wd_ev_ts = _wd_status.get("evidence_start_ts")
            _wd_anchor = float(_wd_last_bar or 0) or (
                float(_wd_ev_ts) if _wd_ev_ts else 0)
            if _wd_anchor and _wd_due(_wd_anchor, market_open=True,
                                      armed=True, connected=True):
                _v2_banner = (
                    "V2 SHADOW WATCHDOG: the practice_v2 detector "
                    "has not evaluated an M5 bar for over 2 hours "
                    "(last evaluated bar %s). Shadow evidence is "
                    "not accumulating; check the detector path."
                    % (time.strftime(
                        "%Y-%m-%d %H:%M:%SZ",
                        time.gmtime(float(_wd_last_bar)))
                       if _wd_last_bar else "never"))
    except Exception:
        _v2_banner = None
    base["v2_watchdog_banner"] = _v2_banner

    # Daily canary failure banner (amendment (5)).
    _canary_banner = None
    try:
        from execution.practice_v2_manager import (
            read_canary_state as _rcs_banner)

        _cs = _rcs_banner()
        if _cs.get("status") == "failed":
            _canary_banner = (
                "V2 CANARY FAILED: today's synthetic test signal "
                "(%s) produced no outcome. Detect->log->resolve "
                "path needs attention." % _cs.get("signal_id"))
    except Exception:
        _canary_banner = None
    base["v2_canary_banner"] = _canary_banner

    if problems:
        return {**base, "state": "red",
                "message": "Sync mismatch: " + "; ".join(problems),
                "mt5": mt5_summary,
                "positions": positions}

    if not armed:
        return {**base, "state": "amber",
                "message": (
                    "Route OFF (analysis/dashboard mode). MT5 book "
                    "shown read-only: %d bot, %d manual, %d sampler "
                    "position(s) at the broker."
                    % (len(bot_positions), len(manual_positions),
                       len(sampler_positions))),
                "mt5": mt5_summary,
                "positions": positions}

    return {**base, "state": "green",
            "message": (
                "In sync: MT5 demo book matches the route ledger "
                "(%d bot position(s))." % len(bot_positions)),
            "mt5": mt5_summary,
            "positions": positions}


def _scanner_safe_status():
    """
    Scanner liveness fields without Scanner.status(): status()
    reads self._ranking, which only exists after the first pass,
    so it raises in a fresh/serve-only process. These fields are
    plain attributes and always readable.
    """
    scanner = get_scanner()
    return {
        "running": bool(getattr(scanner, "running", False)),
        "last_scan": getattr(scanner, "last_scan", None),
        "scan_count": getattr(scanner, "scan_count", 0),
        "last_error": getattr(scanner, "last_error", None),
        "last_tick": getattr(scanner, "last_tick", None),
    }


def _dir_writable(path):
    """Probe-write one file in a directory; True if it worked."""
    import os

    try:
        probe = os.path.join(path, ".selftest_probe_%d" % os.getpid())
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True
    except Exception:
        return False


def _reliability_selftest_checks(service):
    """Live callables for the startup self-test (report-only)."""

    def _telegram():
        ok = service.alerter.configured
        return ok, (
            "TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID set (env/.env)"
            if ok else
            "NOT set: Telegram alerts dormant until .env provides both")

    def _healthchecks():
        ok = service.pinger.configured
        return ok, (
            "HEALTHCHECKS_PING_URL set: dead-man's switch armed"
            if ok else
            "NOT set: external heartbeat dormant (see docs)")

    def _mt5():
        from execution.mt5_autopilot import mask_login

        book = _mt5_readonly_book()
        if not book.get("ok"):
            return False, str(book.get("error") or "MT5 book unreadable")
        account = book.get("account") or {}
        demo = account.get("trade_mode") == 0
        masked = mask_login(account.get("login"))
        return demo, "%s on %s, %s, %d position(s) visible" % (
            masked, account.get("server"),
            "DEMO" if demo else "NOT DEMO - route must refuse",
            len(book.get("positions") or []))

    def _scanner():
        try:
            status = _scanner_safe_status()
        except Exception as error:
            return False, "scanner status unreadable: %s" % error
        running = bool(status.get("running"))
        last_scan = status.get("last_scan")
        age = ("never" if not last_scan
               else "%.0fs ago" % (time.time() - float(last_scan)))
        return running, "running=%s, last pass %s, passes=%s" % (
            running, age, status.get("scan_count"))

    def _writable():
        from execution import audit as _audit_module

        targets = {
            "audit log": str(getattr(_audit_module, "LOG_DIR", "")),
            "reliability state": str(Path(service._path).parent),
            "reluctance store": str(Path(service.meter._path).parent),
            "drawdown guard": str(Path(service.guard._path).parent),
        }
        bad = [name for name, path in targets.items()
               if not path or not _dir_writable(path)]
        return (not bad), (
            "all writable" if not bad
            else "not writable: %s" % ", ".join(bad))

    def _route():
        try:
            status = _mt5_route_status() or {}
        except Exception as error:
            return False, "route status unreadable: %s" % error
        return True, "route state=%s (self-test never changes it)" % (
            status.get("state"))

    def _guard():
        snap = service.guard.snapshot()
        return True, "tier=%s dd=%.2f%% enabled=%s thresholds=%s/%s/%s" % (
            snap.get("tier"), snap.get("dd_pct"), snap.get("enabled"),
            snap.get("yellow_pct"), snap.get("orange_pct"),
            snap.get("red_pct"))

    def _sanity():
        ok = (not getattr(config, "LIVE_TRADING", False)) and bool(
            getattr(config, "STRATEGY_VERSION_TAG", ""))
        return ok, "LIVE_TRADING=%s, strategy tag=%s, logic=%s" % (
            getattr(config, "LIVE_TRADING", False),
            getattr(config, "STRATEGY_VERSION_TAG", ""),
            getattr(config, "LIVE_LOGIC_VERSION", ""))

    return {
        "telegram_credentials": _telegram,
        "healthchecks_heartbeat": _healthchecks,
        "mt5_demo_book": _mt5,
        "scanner": _scanner,
        "storage_writable": _writable,
        "route_state_reported": _route,
        "drawdown_guard": _guard,
        "config_sanity": _sanity,
    }


def _run_selftest():
    from core.reliability import get_reliability
    from core.selftest import run_selftest

    service = get_reliability()
    report = run_selftest(_reliability_selftest_checks(service))
    try:
        service._state["selftest_last"] = report
        service._save()
    except Exception:
        pass
    return report


def _apply_drawdown_resume(source="dashboard"):
    """Owner resume of a RED drawdown pause (one tap)."""
    from core.reliability import get_reliability

    service = get_reliability()
    snapshot = service.guard.resume(source)

    try:
        from execution import audit

        audit.record("drawdown_resume", extra={
            "source": source, "tier": snapshot.get("tier"),
            "dd_pct": snapshot.get("dd_pct"),
            "red_paused": snapshot.get("red_paused")})
    except Exception:
        pass

    return {
        "ok": True,
        "guard": snapshot,
        "reason": (
            "Entries resumed by owner via %s. The RED pause stays "
            "disarmed until drawdown falls below the red line and "
            "crosses it again; tiers keep evaluating." % source),
    }


def _news_context_payload():
    """Latest shadow news-context summary (Item 5). Read-only."""
    configured = False
    try:
        from ai import analyst

        configured = any(
            p.get("configured")
            for p in analyst.provider_status().values()
            if isinstance(p, dict))
    except Exception:
        configured = False
    try:
        from news.context import latest as _latest_summary

        latest_row = _latest_summary()
    except Exception as error:
        return {"configured": configured, "latest": None,
                "shadow_only": True, "error": str(error)}
    return {"configured": configured, "latest": latest_row,
            "shadow_only": True}


def _refresh_news_context():
    """Generate one shadow summary now (never vetoes anything)."""
    from news.context import summarise_once

    prices = {}
    try:
        book = _mt5_readonly_book()
        if book.get("ok"):
            for canonical, tick in (book.get("ticks") or {}).items():
                bid = float(tick.get("bid") or 0)
                ask = float(tick.get("ask") or 0)
                if bid > 0 and ask > 0:
                    prices[canonical] = (bid + ask) / 2.0
    except Exception:
        prices = {}

    try:
        from core.reliability import get_reliability

        alerter = get_reliability().alerter
    except Exception:
        alerter = None

    return summarise_once(prices=prices, alerter=alerter)


_TRACE_HINTS = {
    "STATE_CONSISTENCY": "Clear the paper state audit failure (Monitor panel) — entries block until the books agree.",
    "PROVENANCE": "Wait for a fresh, identified live quote (terminal connected and ticking).",
    "QUOTE_MISMATCH": "Scanner/decision quote mismatch — clears on the next scan.",
    "NO_BIAS": "Strategy returned no usable direction.",
    "SCORE_GATE": "Checklist score below threshold (checklist path only).",
    "CONFLICT": "Wait for timeframes to stop fighting.",
    "SESSION_FILTER": "Wait for market open + session window + acceptable spread (see sub-checks).",
    "BASKET_COOLDOWN": "Wait for the post-basket cooldown to expire.",
    "NO_QUOTE": "Quote feed must return a price first.",
    "PLAN_OR_SIZING": "Fix plan inputs (entry/stop/target/lots) — see the reason.",
    "MIN_LOT_RISK": "Minimum-lot risk exceeds the profile cap.",
    "REWARD_RISK": "Target must give at least the minimum reward:risk (1.5R).",
    "ENTRY_LOCATION": "Entry must not be into the level.",
    "INTO_TREND": "Trade with the higher-timeframe structure.",
    "REGIME_GATE": "Wait for a trending regime aligned with the direction.",
    "QUALITY_CHECKLIST": "Setup must clear the quality floor and confidence bar.",
    "DUPLICATE_SETUP": "This exact setup already traded — a new bar/setup is needed.",
    "SAME_DIRECTION_MAX_OPEN": "Close a same-direction position or wait for one to close.",
    "SESSION_TIME": "Wait for London/New York hours (08:00–22:00 UTC).",
    "NO_SETUP": "Strategy produced no setup — see the strategy gate above.",
}

_TRACE_DECISION_ORDER = [
    ("State consistency", "STATE_CONSISTENCY"),
    ("Data provenance", "PROVENANCE"),
    ("Direction", "NO_BIAS"),
    ("Score gate", "SCORE_GATE"),
    ("Timeframe conflict", "CONFLICT"),
    ("Session & spread filter", "SESSION_FILTER"),
    ("Basket cooldown", "BASKET_COOLDOWN"),
    ("Quote available", "NO_QUOTE"),
    ("Plan & sizing", "PLAN_OR_SIZING"),
    ("Min-lot risk", "MIN_LOT_RISK"),
    ("Reward:risk", "REWARD_RISK"),
    ("Entry location", "ENTRY_LOCATION"),
    ("Into trend", "INTO_TREND"),
    ("Regime gate", "REGIME_GATE"),
    ("Quality checklist", "QUALITY_CHECKLIST"),
    ("Duplicate setup", "DUPLICATE_SETUP"),
    ("Same-direction cap", "SAME_DIRECTION_MAX_OPEN"),
    ("Session time", "SESSION_TIME"),
]

_TRACE_SKIPPED_ALT = {
    "CONFLICT", "ENTRY_LOCATION", "INTO_TREND", "REGIME_GATE",
    "QUALITY_CHECKLIST",
}


def _strategy_hint(reason):
    text = str(reason or "")
    if "not above SMA" in text or "not above" in text and "SMA" in text:
        return ("Wait for a D1 close above the 200-bar SMA and "
                "above the prior-55 high.")
    if "expired" in text:
        return "Signal expired — the next D1 close may produce a fresh one."
    if "No Donchian breakout" in text or "has not broken" in text:
        return ("Wait for a D1 close beyond the prior-55 high "
                "(and above SMA200).")
    if "already traded through" in text:
        return "Setup is stale at the live quote — needs a fresh D1 close."
    if "closed D1 bars" in text:
        return "Broker D1 history must load (terminal connected, enough bars)."
    return "Wait for the strategy's next qualifying bar."


def _entry_trace_payload():
    """
    Per-symbol, per-path entry-gate trace (read-only).

    Auto path gates are taken from the scanner's latest decision
    (already evaluated this pass) plus live route/guard state —
    nothing here places, modifies or evaluates an order.
    """
    from core import entry_strategy

    symbols = {}
    try:
        from execution.mt5_autopilot import get_route, route_canonicals

        route = get_route()
        canonicals = list(route_canonicals())
    except Exception:
        route = None
        canonicals = ["XAUUSD", "BTCUSD"]

    try:
        rstatus = route.status() if route is not None else {}
    except Exception:
        rstatus = {}
    risk = (rstatus or {}).get("risk") or {}
    ledger_state = {}
    try:
        ledger_state = route.ledger.state or {}
    except Exception:
        ledger_state = {}

    selector_status = {}
    try:
        from execution import selector as _selector

        selector_status = _selector.status() or {}
    except Exception:
        selector_status = {}
    mt5_backend = (selector_status.get("backends") or {}).get("mt5") or {}

    guard_snap = {}
    try:
        from core.reliability import get_reliability

        guard_snap = get_reliability().guard.snapshot()
    except Exception:
        guard_snap = {}

    ticks = {}
    try:
        book = _mt5_readonly_book()
        if book.get("ok"):
            ticks = book.get("ticks") or {}
    except Exception:
        ticks = {}

    scanner = get_scanner()
    halted = bool(ledger_state.get("halted"))
    first_pending = bool(ledger_state.get("first_order")
                         and not ledger_state.get("first_order_confirmed"))
    dry_run = bool(getattr(config, "DRY_RUN", False))
    trading_on = bool(getattr(config, "TRADING_ENABLED", False))
    mt5_on = bool(getattr(config, "MT5_ENABLED", False))
    demo_verified = bool(mt5_backend.get("demo_verified"))

    for canonical in canonicals:
        gates = []

        def G(name, status, reason, hint=""):
            gates.append({"name": name, "status": status,
                          "reason": str(reason or ""), "hint": hint})

        analysis = ((scanner.results or {}).get(canonical) or {}) \
            if scanner is not None else {}
        signal = analysis.get("signal") or {}
        strat = (signal.get("entry_strategy")
                 or analysis.get("entry_strategy")
                 or signal.get("ema_cross")
                 or analysis.get("ema_cross") or {})
        strat_name = entry_strategy.active(canonical)

        # Practice Mode (gold only) replaces the strategy +
        # checklist decision gates for XAUUSD while enabled: its
        # own gates below mirror execution/practice_lane.evaluate
        # stage-for-stage, then the shared route gates follow.
        _practice_on = bool(
            getattr(config, "PRACTICE_MODE_ENABLED", False)
            and canonical == str(getattr(
                config, "PRACTICE_SYMBOL", "XAUUSD")).upper())
        _practice_verdict = None

        if _practice_on:
            try:
                from execution.practice_lane import evaluate as _practice_eval

                _bot_dicts = (risk.get("bot_positions") or [])
                _practice_verdict = _practice_eval(
                    analysis, ledger_state.get("opened") or [],
                    _bot_dicts)
            except Exception as _practice_error:
                _practice_verdict = {
                    "eligible": False, "stage": "detector",
                    "reason": "Practice Mode trace unavailable: %s"
                              % _practice_error,
                    "counts": {}, "plan": None,
                    "spread_pips": None, "spread_cap_pips": None,
                }
            _pv = _practice_verdict
            _pblock = analysis.get("practice") or {}
            _pstage = str(_pv.get("stage") or "")
            _pcounts = _pv.get("counts") or {}
            _confirmed = bool(getattr(
                config, "PRACTICE_PARAMS_CONFIRMED", False))
            G("Practice Mode enabled", "pass",
              "Practice Mode (gold H1-close rule) is the live auto "
              "entry source; tag 'practice', excluded from C3 "
              "evidence.", "")
            G("Owner confirmation of parameters",
              "pass" if _confirmed else "fail",
              "Owner has confirmed the practice parameters."
              if _confirmed else str(_pv.get("reason") or ""),
              "Show the owner the parameters (next report) and "
              "flip PRACTICE_PARAMS_CONFIRMED=True + restart "
              "only on their confirmation.")
            _weekend_blocked = False
            try:
                from execution.practice_manager import (
                    _is_weekend_flatten_time as _wk_fn)

                _weekend_blocked = bool(_wk_fn(time.time()))
            except Exception:
                _weekend_blocked = False
            G("Weekend rule (entries)",
              "fail" if _weekend_blocked else "pass",
              str(_pv.get("reason") or "")
              if _pstage == "weekend" else
              ("Friday %02d:00 UTC rule is blocking new practice "
               "entries." % int(getattr(
                   config, "PRACTICE_WEEKEND_HOUR_UTC", 20)))
              if _weekend_blocked else
              "Before Friday %02d:00 UTC - new practice entries "
              "allowed by the weekend rule."
              % int(getattr(config, "PRACTICE_WEEKEND_HOUR_UTC", 20)),
              "Entries resume after the weekend rule clears; "
              "open practice positions are flattened by the "
              "manager at/after Friday %02d:00 UTC."
              % int(getattr(config, "PRACTICE_WEEKEND_HOUR_UTC", 20)))
            _chosen = str(
                _pblock.get("bias")
                or (_pblock.get("overall_bias")
                    if str(getattr(config, "PRACTICE_BIAS_SOURCE",
                                   "overall")).lower() != "view"
                    else _pblock.get("view_bias"))
                or "").strip().lower()
            # Gate statuses derive from the detector block itself
            # (not the lane's first-failing stage), so each line
            # is honest even while an earlier gate (confirmation)
            # is the one refusing.
            _bstage = str(_pblock.get("stage") or "")
            _pwindow = int(getattr(
                config, "PRACTICE_ENTRY_WINDOW_SECONDS", 300))
            if _bstage == "window":
                G("H1 close entry window", "fail",
                  str(_pblock.get("reason") or "H1 window passed."),
                  "Wait for the next H1 close (window: first %ds)."
                  % _pwindow)
            else:
                _close_at = _pblock.get("h1_close_time")
                _age_txt = ""
                try:
                    _age_txt = " (%ds ago)" % int(
                        time.time() - float(_close_at))
                except Exception:
                    pass
                G("H1 close entry window", "pass",
                  "Inside the entry window after the H1 close at %s%s "
                  "(window %ds)."
                  % (_close_at, _age_txt, _pwindow), "")
            if _bstage == "bias":
                G("Analysis bias", "fail",
                  str(_pblock.get("reason") or "Bias is neutral."),
                  "Wait for an H1 close whose analysis bias "
                  "(%s) is bullish or bearish."
                  % getattr(config, "PRACTICE_BIAS_SOURCE", "overall"))
            elif _bstage == "window":
                G("Analysis bias", "not_reached",
                  "Not evaluated for trading - the H1-close window "
                  "already passed (bias at that close: overall=%s, "
                  "view=%s)."
                  % (_pblock.get("overall_bias"),
                     _pblock.get("view_bias")), "")
            else:
                G("Analysis bias", "pass",
                  ("Bias %s via NEUTRAL FALLBACK (source: %s; "
                   "overall=%s, view=%s; D1/H4 structure + 200-day "
                   "regime agree) -> %s. Logged as fallback entry."
                   % (_chosen or "directional",
                      getattr(config, "PRACTICE_BIAS_SOURCE",
                              "overall"),
                      _pblock.get("overall_bias"),
                      _pblock.get("view_bias"),
                      "BUY" if _chosen == "bullish" else "SELL"))
                  if _pblock.get("fallback") else
                  "Bias %s (source: %s; overall=%s, view=%s) -> %s."
                  % (_chosen or "directional",
                     getattr(config, "PRACTICE_BIAS_SOURCE",
                             "overall"),
                     _pblock.get("overall_bias"),
                     _pblock.get("view_bias"),
                     "BUY" if _chosen == "bullish" else "SELL"), "")
            if _bstage == "atr":
                G("ATR14 (H1) stop/target basis", "fail",
                  str(_pblock.get("reason") or "ATR not formed."),
                  "Wait for H1 history to form ATR14.")
            elif _bstage in ("window", "bias"):
                G("ATR14 (H1) stop/target basis", "not_reached",
                  "Not evaluated - an earlier practice gate refused.",
                  "")
            else:
                G("ATR14 (H1) stop/target basis", "pass",
                  ("ATR14(H1)=%s on the closed H1 series; stop "
                   "1.5x, target 2.0x, fixed 0.01 lot."
                   % _pblock.get("atr"))
                  if _pblock.get("atr") else
                  "ATR evaluated on the closed H1 series.", "")
            _sp_cap = _pv.get("spread_cap_pips")
            _sp_val = _pv.get("spread_pips")
            if _sp_val is None:
                try:
                    _q = analysis.get("quote") or {}
                    _pip_sz = float(
                        (config.INSTRUMENTS.get(canonical) or {})
                        .get("pip") or 0.1)
                    _sp_val = (float(_q.get("ask"))
                               - float(_q.get("bid"))) / _pip_sz
                    _sp_cap = float(
                        (getattr(config, "MAX_SPREAD_PIPS", {}) or {})
                        .get("metals", 6.0))
                except Exception:
                    _sp_val = None
            G("Spread gate (practice pre-check)",
              "fail" if (_pstage == "spread"
                         or (_sp_val is not None
                              and _sp_cap is not None
                              and _sp_val > _sp_cap))
              else "pass",
              str(_pv.get("reason") or "")
              if _pstage == "spread" else
              ("Spread cannot be measured from the live quote - "
               "the gate refuses rather than guessing.")
              if _sp_val is None else
              ("Spread %.2f pips %s the %.1f-pip ceiling "
               "(metals, MAX_SPREAD_PIPS); backend re-checks at "
               "send."
               % (_sp_val,
                  "above" if _sp_val > _sp_cap else "within",
                  _sp_cap)), "")
            G("Practice open-position cap",
              "fail" if _pstage == "open_cap" else "pass",
              str(_pv.get("reason") or "")
              if _pstage == "open_cap" else
              "%s of %s practice position(s) open."
              % (_pcounts.get("open"),
                 getattr(config, "PRACTICE_MAX_OPEN", 3)), "")
            G("Practice clock-hour cap",
              "fail" if _pstage == "hour_cap" else "pass",
              str(_pv.get("reason") or "")
              if _pstage == "hour_cap" else
              "%s of %s new practice order(s) this UTC hour."
              % (_pcounts.get("this_hour"),
                 getattr(config, "PRACTICE_MAX_PER_CLOCK_HOUR", 1)),
              "")
            G("Practice daily cap",
              "fail" if _pstage == "daily_cap" else "pass",
              str(_pv.get("reason") or "")
              if _pstage == "daily_cap" else
              "%s of %s practice trades today (UTC)."
              % (_pcounts.get("today"),
                 getattr(config, "PRACTICE_MAX_DAILY_TRADES", 10)),
              "Wait for the next UTC day.")
        elif not signal and not strat:
            G("Strategy setup (%s)" % strat_name, "na",
              "Scanner has not produced a decision for this symbol yet.",
              "Wait for the next scanner pass.")
        elif strat.get("ok"):
            G("Strategy setup (%s)" % strat_name, "pass",
              strat.get("reason") or "Setup qualifies.", "")
        else:
            _strat_hint = _strategy_hint(strat.get("reason"))
            if strat_name == "disabled":
                _strat_hint = (
                    "No live auto entry source for this symbol: "
                    "C3 is disabled by config and Practice Mode "
                    "is gold-only. Re-enable C3 only by config "
                    "flip + restart + fresh tag/clock amendment.")
            G("Strategy setup (%s)" % strat_name, "fail",
              strat.get("reason") or "No qualifying setup on the last closed bar.",
              _strat_hint)

        blocking = signal.get("blocking_rule")
        decision = signal.get("decision")
        filters = signal.get("filters") or {}
        order_rules = [rule for _name, rule in _TRACE_DECISION_ORDER]
        if blocking == "QUOTE_MISMATCH":
            blocking_idx = order_rules.index("PROVENANCE")
        elif blocking in order_rules:
            blocking_idx = order_rules.index(blocking)
        elif decision == "SIGNAL":
            blocking_idx = len(order_rules)
        else:
            blocking_idx = None

        for idx, (gate_name, rule) in enumerate(_TRACE_DECISION_ORDER):
            if _practice_on:
                # Practice Mode owns XAUUSD entries on its own
                # lane; the checklist decision gates do not run.
                continue
            if rule in _TRACE_SKIPPED_ALT and strat_name != "checklist":
                G(gate_name, "skip",
                  "Skipped — the alternate strategy owns this rule.",
                  "")
                continue
            if blocking_idx is None:
                G(gate_name, "na", "No decision recorded yet.",
                  "Wait for the next scanner pass.")
                continue
            if idx < blocking_idx:
                G(gate_name, "pass", "Passed on the latest scan.", "")
            elif idx == blocking_idx:
                reason = ""
                if rule == "SESSION_FILTER":
                    blocked_by = filters.get("blocked_by") or []
                    sub = [c for c in (filters.get("checks") or [])
                           if not c.get("pass")]
                    reason = ("Blocked by %s. %s" % (
                        ", ".join(blocked_by),
                        "; ".join(str(c.get("reason") or "")
                                  for c in sub[:2]))) \
                        if blocked_by else "Session/spread filter refused."
                    gates.append({
                        "name": gate_name, "status": "fail",
                        "reason": reason,
                        "hint": _TRACE_HINTS.get(rule, ""),
                        "checks": filters.get("checks") or [],
                    })
                    continue
                reasons = signal.get("reasons") or []
                reason = reasons[0] if reasons else (
                    _TRACE_HINTS.get(rule, "Refused by this gate."))
                G(gate_name, "fail", reason, _TRACE_HINTS.get(rule, ""))
            else:
                G(gate_name, "not_reached",
                  "Not evaluated — an earlier gate refused.",
                  _TRACE_HINTS.get(rule, ""))

        armed = bool((rstatus or {}).get("armed"))
        G("Auto route armed", "pass" if armed else "fail",
          "Route is ARMED." if armed else
          "Auto route is OFF — decisions are analysis/paper only.",
          "Start the route from the dashboard banner/Control screen.")
        G("MT5 enabled in process", "pass" if mt5_on else "fail",
          "MT5_ENABLED is True in the running process." if mt5_on else
          "MT5_ENABLED is False in the running process.",
          "Arm the route (START flips it in-process).")
        G("Demo account verified",
          "pass" if demo_verified else "fail",
          "Broker reports DEMO for the connected account."
          if demo_verified else
          "No verified demo account on the MT5 backend.",
          "Log the terminal into the Exness demo account and enable Algo Trading.")
        G("Dry run off", "fail" if dry_run else "pass",
          "DRY_RUN is ON — orders are logged, never sent."
          if dry_run else "Dry run is off.", "")
        G("Ledger halt", "fail" if halted else "pass",
          str(ledger_state.get("halt_reason") or "No halt recorded.")
          if halted else "No halt recorded.",
          "Clear the halt only after inspecting its reason (Control screen).")
        G("First-order hold",
          "fail" if first_pending else "pass",
          "First fill is held for operator confirmation — no second entry until confirmed."
          if first_pending else "No held first order.", 
          "Confirm the first ticket in the dashboard (CONFIRM FIRST ORDER).")
        loss_used = risk.get("loss_used")
        loss_limit = risk.get("loss_limit")
        if loss_used is None or loss_limit is None:
            G("Daily loss cap", "na", "Risk snapshot unavailable.",
              "Route status must be readable (terminal connected).")
        else:
            G("Daily loss cap",
              "pass" if float(loss_used) < float(loss_limit) else "fail",
              "Used $%s of $%s (4%% of day-start balance)."
              % (round(float(loss_used), 2), round(float(loss_limit), 2)),
              "Wait for the next UTC day (cap resets at midnight).")
        trades_today = risk.get("trades_today")
        trades_cap = int(getattr(config, "MT5_ROUTE_MAX_DAILY_TRADES", 40))
        if trades_today is None:
            G("Daily trades cap", "na", "Risk snapshot unavailable.", "")
        else:
            G("Daily trades cap",
              "pass" if int(trades_today) < trades_cap else "fail",
              "%s of %s trades today." % (trades_today, trades_cap),
              "Wait for the next UTC day.")
        streak = risk.get("consecutive_losses")
        streak_cap = int(getattr(config, "MAX_CONSECUTIVE_LOSSES", 4))
        if streak is None:
            G("Consecutive-loss streak", "na", "Risk snapshot unavailable.", "")
        else:
            G("Consecutive-loss streak",
              "pass" if int(streak) < streak_cap else "fail",
              "%s consecutive losses (cap %s)." % (streak, streak_cap),
              "Wait for the next UTC day.")
        open_count = risk.get("open_count")
        if open_count is None:
            open_count = risk.get("open_positions")
        pos_cap = int(getattr(config, "MT5_ROUTE_MAX_POSITIONS", 40))
        if open_count is None:
            G("Position cap", "na", "Risk snapshot unavailable.", "")
        else:
            G("Position cap",
              "pass" if int(open_count) < pos_cap else "fail",
              "%s bot position(s) open (cap %s)." % (open_count, pos_cap),
              "Close a bot position first.")
        dd_tier = guard_snap.get("tier") or "green"
        if guard_snap.get("red_paused"):
            G("Drawdown tier (entries)", "fail",
              "RED tier — new entries paused (exits/stops unaffected).",
              "Resume from the dashboard banner or Telegram /resume.")
        elif dd_tier == "orange":
            G("Drawdown tier (entries)", "pass",
              "ORANGE — new sizes halved (alternate entries withheld at min lot).",
              "No action needed; resume not required.")
        else:
            G("Drawdown tier (entries)", "pass",
              "Tier %s (realised DD %.2f%%)."
              % (dd_tier, float(guard_snap.get("dd_pct") or 0)), "")
        tick = ticks.get(canonical) or {}
        spread_pts = tick.get("spread_points")
        if tick.get("bid") is None and tick.get("ask") is None:
            G("Live spread (pre-send)", "na",
              "No live tick for this symbol right now.",
              "Terminal must be connected and the market open.")
        elif canonical == "BTCUSD" and not spread_pts:
            G("Live spread (pre-send)", "pass",
              "Broker spread 0 (trial feed bid==ask) — priced at the "
              "configured 5.0 floor; ceiling check still applies.", "")
        else:
            G("Live spread (pre-send)", "pass",
              "Spread %s pts at the live tick." % spread_pts, "")

        first_blocker = next((g for g in gates if g["status"] == "fail"),
                             None)
        manual_ready = bool(selector_status.get("current") == "mt5"
                            and demo_verified and trading_on
                            and not dry_run)
        chat_ready = True
        symbols[canonical] = {
            "auto": {
                "ready": first_blocker is None,
                "first_blocker": first_blocker,
                "gates": gates,
                "decision": decision or "no decision yet",
                "blocking_rule": blocking,
            },
            "paths": {
                "manual_panel": {
                    "ready": manual_ready,
                    "reason": (
                        "Trade view execution backend is MT5 Demo and demo-verified."
                        if manual_ready else
                        "Trade view backend is %s (paper after restart by design) — "
                        "select MT5 Demo there; the direct manual panel (/api/manual/order) "
                        "always targets MT5 demo through the same gates."
                        % (selector_status.get("current") or "paper")),
                },
                "chat": {
                    "ready": chat_ready,
                    "reason": ("Chat manual orders work via confirmation token "
                               "('sell 0.01 XAUUSD stop … target …' → confirm) "
                               "through the same manual gates."),
                },
                "lab": {
                    "ready": False,
                    "reason": ("Gold intraday lab disabled "
                               "(GOLD_INTRADAY_LAB_ENABLED=False); candidates "
                               "not preregistered/passed GATES."),
                },
                "practice": (
                    {
                        "ready": bool(
                            (_practice_verdict or {}).get("eligible")
                            and first_blocker is None),
                        "reason": str(
                            (_practice_verdict or {}).get("reason")
                            or ""),
                    }
                    if _practice_on else {
                        "ready": False,
                        "reason": (
                            "Practice Mode is gold-only "
                            "(XAUUSD); %s has no practice entry "
                            "source." % canonical),
                    }),
            },
        }

    _practice_enabled_top = bool(getattr(
        config, "PRACTICE_MODE_ENABLED", False))
    _c3_enabled_top = bool(getattr(
        config, "DONCHIAN_C3_ENABLED", True))
    _deadline_check = None
    try:
        _deadline_check = (
            (((scanner._decisions.get("XAUUSD") or {}).get("practice")
              or {}).get("deadline")))
    except Exception:
        _deadline_check = None
    if not isinstance(_deadline_check, dict):
        # Persisted fallback (survives restarts; seeded from the
        # live scanner counter when present).
        try:
            _live_dl = getattr(scanner, "_practice_deadline", None)
            if isinstance(_live_dl, dict) and _live_dl:
                _deadline_check = dict(_live_dl)
            else:
                import json as _json_dl3
                import os as _os_dl3

                _dl_path3 = _os_dl3.path.join(
                    str(getattr(config, "DATA_DIR", "data")),
                    "practice_deadline.json")
                with open(_dl_path3, encoding="utf-8") as _fh:
                    _saved_dl3 = _json_dl3.load(_fh)
                if isinstance(_saved_dl3, dict):
                    _deadline_check = _saved_dl3
        except Exception:
            _deadline_check = None
    if isinstance(_deadline_check, dict):
        _deadline_check = {
            "closes": int(_deadline_check.get("closes") or 0),
            "opened": bool(_deadline_check.get("opened")),
            "alerted": bool(_deadline_check.get("alerted")),
            "status": _deadline_check.get("status")
            or ("met (position opened)"
                if _deadline_check.get("opened")
                else "met (blocked reason alerted)"
                if _deadline_check.get("alerted")
                else "pending (%d/2 H1 closes)"
                % int(_deadline_check.get("closes") or 0)),
            "last_reason": str(
                _deadline_check.get("last_reason") or ""),
        }
    else:
        _deadline_check = {
            "closes": 0, "opened": False, "alerted": False,
            "status": "pending (0/2 H1 closes)", "last_reason": "",
        }

    return {
        "checked_at": time.time(),
        "symbols": symbols,
        "practice_deadline_check": _deadline_check,
        "active_entry_source": {
            "label": ("Practice Mode (gold)" if _practice_enabled_top
                      else "Donchian C3" if _c3_enabled_top
                      else "None (C3 disabled)"),
            "practice_enabled": _practice_enabled_top,
            "practice_params_confirmed": bool(getattr(
                config, "PRACTICE_PARAMS_CONFIRMED", False)),
            "practice_tag": str(getattr(
                config, "PRACTICE_TAG", "practice")),
            "practice_symbol": str(getattr(
                config, "PRACTICE_SYMBOL", "XAUUSD")),
            "donchian_c3_enabled": _c3_enabled_top,
            "strategy_tag": (
                str(getattr(config, "PRACTICE_TAG", "practice"))
                if _practice_enabled_top else getattr(
                    config, "STRATEGY_VERSION_TAG", "")),
            "frozen_strategy_tag": getattr(
                config, "STRATEGY_VERSION_TAG", ""),
            "live_logic_version": getattr(
                config, "LIVE_LOGIC_VERSION", ""),
        },
    }


def _reliability_payload():
    """Aggregated reliability snapshot for the dashboard (read-only)."""
    payload = {"checked_at": time.time()}

    try:
        paper_version = ""
        try:
            from paper.broker import STRATEGY_VERSION as _pv

            paper_version = _pv
        except Exception:
            paper_version = ""
        _practice_active = bool(getattr(
            config, "PRACTICE_MODE_ENABLED", False))
        payload["versions"] = {
            "strategy_version": (
                str(getattr(config, "PRACTICE_TAG", "practice"))
                if _practice_active else getattr(
                    config, "STRATEGY_VERSION_TAG", "")),
            "frozen_strategy_tag": getattr(
                config, "STRATEGY_VERSION_TAG", ""),
            "live_logic_version": getattr(
                config, "LIVE_LOGIC_VERSION", ""),
            "paper_strategy_version": paper_version,
        }
        from execution.exit_manager import symbol_mode as _symbol_mode
        from execution.mt5_autopilot import (
            route_canonicals as _route_canonicals)

        payload["symbol_modes"] = {
            _c: _symbol_mode(_c) for _c in _route_canonicals()}
        payload["symbol_modes"]["_default"] = _symbol_mode("UNLISTED")

        try:
            from execution.adopted_manager import AdoptedManager

            payload["adopted"] = AdoptedManager().snapshot()
        except Exception as error:
            payload["adopted"] = {"error": str(error)}

        try:
            from execution.practice_manager import PracticeManager

            payload["practice"] = {
                "enabled": bool(getattr(
                    config, "PRACTICE_MODE_ENABLED", False)),
                "params_confirmed": bool(getattr(
                    config, "PRACTICE_PARAMS_CONFIRMED", False)),
                "tag": str(getattr(
                    config, "PRACTICE_TAG", "practice")),
                "symbol": str(getattr(
                    config, "PRACTICE_SYMBOL", "XAUUSD")),
                "lot": float(getattr(config, "PRACTICE_LOT", 0.01)),
                "stop_atr_mult": float(getattr(
                    config, "PRACTICE_STOP_ATR_MULT", 1.5)),
                "target_atr_mult": float(getattr(
                    config, "PRACTICE_TARGET_ATR_MULT", 2.0)),
                "bias_source": str(getattr(
                    config, "PRACTICE_BIAS_SOURCE", "overall")),
                "max_open": int(getattr(
                    config, "PRACTICE_MAX_OPEN", 3)),
                "max_per_clock_hour": int(getattr(
                    config, "PRACTICE_MAX_PER_CLOCK_HOUR", 1)),
                "max_daily_trades": int(getattr(
                    config, "PRACTICE_MAX_DAILY_TRADES", 10)),
                "donchian_c3_enabled": bool(getattr(
                    config, "DONCHIAN_C3_ENABLED", True)),
                "manager": PracticeManager().snapshot(),
            }
        except Exception as error:
            payload["practice"] = {"error": str(error)}
    except Exception as error:
        payload["versions"] = {"error": str(error)}

    try:
        from core.reliability import get_reliability

        service = get_reliability()
    except Exception as error:
        payload["error"] = "reliability service unavailable: %s" % error
        return payload

    try:
        payload["drawdown_guard"] = service.guard.snapshot()
    except Exception as error:
        payload["drawdown_guard"] = {"error": str(error)}

    try:
        payload["reluctance"] = service.meter.snapshot()
    except Exception as error:
        payload["reluctance"] = {"error": str(error)}

    try:
        from core import uptime as _uptime
        from core.reliability import read_outages as _read_outages

        payload["uptime"] = _uptime.uptime_report(
            _read_outages(), days=7)
    except Exception as error:
        payload["uptime"] = {"error": str(error)}

    try:
        from execution.practice_shared import shared_caps as _shared_rel

        _opened_rel = []
        try:
            from execution.mt5_autopilot import get_route as _get_route_rel

            _opened_rel = (
                _get_route_rel().ledger.state.get("opened") or [])
        except Exception:
            _opened_rel = []
        _book_rel = _mt5_readonly_book()
        _pos_rel = (_book_rel.get("positions") or []) \
            if _book_rel.get("ok") else []
        _ok_rel, _why_rel, _counts_rel = _shared_rel(
            _opened_rel, _pos_rel)
        payload["practice_combined"] = {
            "counts": _counts_rel,
            "allowed": bool(_ok_rel),
            "reason": _why_rel,
            "v2_live_since": None,
            "v2_live_message": None,
        }
        try:
            import json as _json_v2live
            import os as _os_v2live

            _flip_p = _os_v2live.path.join(
                str(getattr(config, "DATA_DIR", "data")),
                "practice_v2_live.json")
            if _os_v2live.path.exists(_flip_p):
                with open(_flip_p, encoding="utf-8") as _fh:
                    _flip_data = _json_v2live.load(_fh)
                payload["practice_combined"]["v2_live_since"] = (
                    _flip_data.get("live_since"))
                payload["practice_combined"]["v2_live_message"] = (
                    _flip_data.get("message"))
                payload["practice_combined"]["v2_shadow_signals"] = (
                    _flip_data.get("shadow_signals"))
        except Exception:
            pass
        payload["practice_combined"]["v2_live_enabled"] = bool(
            getattr(config, "PRACTICE_V2_LIVE_ENABLED", False))
    except Exception as error:
        payload["practice_combined"] = {"error": str(error)}

    # v2 shadow status (2026-12-16 fix): last evaluated bar, bars
    # evaluated today, unique/resolved counts, errors, evidence
    # start. Log-derived (durable); resolved from live state when
    # the scanner process exposes it.
    try:
        from core import practice_decision_log as _pdl_v2s
        from execution.practice_v2_manager import (
            v2_shadow_status as _v2_shadow_status)

        _v2s_rows = _pdl_v2s.read_decisions(limit=5000)
        _v2s = _v2_shadow_status(_v2s_rows)
        _v2s["resolved"] = None
        _v2s["floor_avg_r"] = None
        try:
            from execution.practice_v2_manager import durable_counts as _dc_srv
            from execution.practice_v2_manager import (
                read_canary_state as _rcs_srv)

            _dc = _dc_srv()
            _v2s["durable_unique"] = _dc.get("unique")
            _v2s["resolved"] = _dc.get("resolved_m15")
            _v2s["resolved_h1"] = _dc.get("resolved_h1")
            _v2s["expired_m15"] = _dc.get("expired_m15")
            _v2s["expired_h1"] = _dc.get("expired_h1")
            _v2s["floor_avg_r"] = _dc.get("floor_avg_r_m15")
            _v2s["days"] = _dc.get("days")
            _v2s["sessions"] = _dc.get("sessions")
            _v2s["max_day_share"] = _dc.get("max_day_share")
            _v2s["canary"] = _rcs_srv()
        except Exception:
            pass
        try:
            _v2_state_live = getattr(
                get_scanner(), "_practice_v2_state", None)
            if _v2_state_live is not None:
                _v2s["last_eval_at"] = getattr(
                    _v2_state_live, "last_eval_at", None)
        except Exception:
            pass
        payload["practice_v2_shadow"] = _v2s
    except Exception as _v2s_error:
        payload["practice_v2_shadow"] = {"error": str(_v2s_error)}

    try:
        from core import practice_decision_log as _pdl3

        _recent_decisions = _pdl3.read_decisions(limit=500)
        payload["practice_decisions_recent"] = _recent_decisions[-50:]
        payload["practice_missed_recent"] = [
            r for r in _recent_decisions
            if r.get("decision") == "missed"][-10:]
        payload["practice_coverage_today"] = _pdl3.coverage_today(
            rows=_recent_decisions)
    except Exception as error:
        payload["practice_decisions_recent"] = {"error": str(error)}

    try:
        from core import power_guard as _power_guard

        payload["power"] = _power_guard.read_power_plan()
    except Exception as error:
        payload["power"] = {"error": str(error), "ok": False}

    try:
        from core.market_session import session_state as _sess_state

        _tick_ts = None
        try:
            _bt = ((scanner.results or {}).get("XAUUSD") or {})
            _tick_ts = ((_bt.get("quote") or {}).get("time"))
        except Exception:
            _tick_ts = None
        payload["market_session"] = _sess_state(
            tick_time=_tick_ts, now=time.time())
    except Exception as error:
        payload["market_session"] = {"error": str(error), "open": True}

    try:
        import os as _os_env

        _env_path = _os_env.path.join(
            _os_env.path.dirname(_os_env.path.abspath(__file__)), ".env")
        _env_exists = _os_env.path.exists(_env_path)
        payload["env_status"] = {
            "env_file_present": bool(_env_exists),
            "telegram_configured": bool(service.alerter.configured),
            "healthchecks_configured": bool(service.pinger.configured),
            "detail": (
                ".env present; Telegram %s; Healthchecks %s."
                % ("ON" if service.alerter.configured else "OFF",
                   "ON" if service.pinger.configured else "OFF"))
            if _env_exists else (
                ".env MISSING beside config.py — Telegram alerts "
                "OFF, Healthchecks dead-man OFF, MT5 credential "
                "fallback OFF. Create .env with "
                "TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, "
                "HEALTHCHECKS_PING_URL (secrets, never committed)."),
        }
    except Exception as error:
        payload["env_status"] = {"error": str(error)}

    try:
        payload["live_vs_backtest"] = service.live_stats()
    except Exception as error:
        payload["live_vs_backtest"] = {"error": str(error)}

    try:
        payload["slippage_weekly"] = service.slippage.weekly_summary()
    except Exception as error:
        payload["slippage_weekly"] = {"error": str(error)}

    try:
        from core import monitors as _monitors

        book = _mt5_readonly_book()
        if book.get("ok"):
            account = book.get("account") or {}
            contract_map = dict(_monitors.CONTRACT_SIZES)
            try:
                from execution.mt5_account import _binding
                from execution.mt5_autopilot import (
                    route_broker_symbol, route_canonicals)

                mt5 = _binding()
                if mt5 is not None:
                    for _canonical in route_canonicals():
                        _info = mt5.symbol_info(
                            route_broker_symbol(_canonical))
                        _size = getattr(
                            _info, "trade_contract_size", None)
                        if _size:
                            contract_map[_canonical] = float(_size)
            except Exception:
                pass
            payload["exposure"] = _monitors.exposure_report(
                book.get("positions") or [],
                account.get("balance"),
                contract_of=lambda c: contract_map.get(
                    str(c).upper()))
            from execution.mt5_autopilot import mask_login

            payload["exposure"]["account"] = {
                "login_masked": mask_login(account.get("login")),
                "server": account.get("server"),
                "demo": account.get("trade_mode") == 0,
                "balance": account.get("balance"),
                "equity": account.get("equity"),
            }
        else:
            payload["exposure"] = {
                "error": book.get("error") or "MT5 book unavailable"}
    except Exception as error:
        payload["exposure"] = {"error": str(error)}

    try:
        payload["heartbeat"] = {
            "healthchecks_configured": service.pinger.configured,
            "last_ping_at": service.pinger.last_ping_at,
            "pings_sent": service.pinger.pings_sent,
            "last_error": service.pinger.last_error,
            "monitor_last_at": service.last_monitor_at,
            "monitor_healthy": service.last_healthy,
            "monitor_error": service.last_monitor_error,
        }
        payload["telegram"] = {
            "configured": service.alerter.configured,
            "sent_count": service.alerter.sent_count,
            "last_error": service.alerter.last_error,
        }
    except Exception as error:
        payload["heartbeat"] = {"error": str(error)}

    try:
        payload["sync_state"] = (_sync_status() or {}).get("state")
    except Exception:
        payload["sync_state"] = None

    try:
        payload["scanner"] = _scanner_safe_status()
    except Exception as error:
        payload["scanner"] = {"error": str(error)}

    try:
        payload["selftest_last"] = service._state.get("selftest_last")
    except Exception:
        payload["selftest_last"] = None

    return payload


def _telegram_resume_text(service):
    result = _apply_drawdown_resume("telegram")
    guard = result.get("guard") or {}
    return service.format_status([
        ("Drawdown tier", guard.get("tier")),
        ("Realised DD", "%.2f%%" % float(guard.get("dd_pct") or 0)),
        ("Entries", "resumed by owner (Telegram /resume)"),
    ])


def _telegram_status_text(service):
    import datetime as _dt

    route_state = "unknown"
    try:
        route_state = (_mt5_route_status() or {}).get("state") or "unknown"
    except Exception:
        pass

    sync = {}
    try:
        sync = _sync_status() or {}
    except Exception:
        sync = {}
    mt5 = sync.get("mt5") or {}
    open_total = mt5.get("positions_total")

    day_start = _dt.datetime.now(_dt.timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0).timestamp()
    today_net = sum(
        float(r.get("net") or 0) for r in service.live_trades()
        if float(r.get("at") or 0) >= day_start)

    last_ping = service.pinger.last_ping_at
    heartbeat = ("never" if not last_ping
                 else "%.0fs ago" % (time.time() - float(last_ping)))
    guard = service.guard.snapshot()

    return service.format_status([
        ("Route mode", route_state),
        ("Open positions (MT5 book)", open_total if open_total is not None else "?"),
        ("Today realised (current version)", "%+.2f USD" % today_net),
        ("Drawdown tier", "%s (%.2f%%)" % (guard.get("tier"),
                                            float(guard.get("dd_pct") or 0))),
        ("Last heartbeat ping", heartbeat),
        ("Scanner last pass", "%.0fs ago" % (
            time.time() - float(_scanner_safe_status().get(
                "last_scan") or time.time()))
            if _scanner_safe_status().get("last_scan") else "never"),
    ])


def _start_telegram_poller(service):
    """Inbound /status + /resume handler thread (dormant if unconfigured)."""
    if not service.alerter.configured:
        print("  Telegram    command poller OFF "
              "(no TELEGRAM_BOT_TOKEN/CHAT_ID in env/.env)")
        return None

    from core.alerts import TelegramCommandPoller

    poller = TelegramCommandPoller(
        service.alerter,
        on_status=lambda: _telegram_status_text(service),
        on_resume=lambda: _telegram_resume_text(service))

    def _loop():
        while True:
            try:
                poller.poll_once()
            except Exception:
                pass
            time.sleep(5)

    thread = threading.Thread(
        target=_loop, daemon=True, name="algo-cortex-telegram-poller")
    thread.start()
    print("  Telegram    command poller ON (/status, /resume)")
    return thread


def _routed_analysis(canonical):
    """Scanner analysis for a routed symbol, with 60s on-demand cache."""
    scanner = get_scanner()
    analysis = (scanner.results or {}).get(canonical)
    if isinstance(analysis, dict) and not analysis.get("error"):
        return analysis

    cached = _VIEW_CACHE.get(canonical)
    if cached is not None and time.time() - cached[0] < 60:
        return cached[1]

    from analysis import analyse_instrument as _analyse

    analysis = _analyse(canonical)
    _VIEW_CACHE[canonical] = (time.time(), analysis)
    return analysis


_ANALYSIS_EVENT_STATE = {}
_ANALYSIS_EVENTS = []


def _analysis_events():
    """
    Poll-driven analysis events (pattern at level, structure break,
    grade/bias change) from the existing analysis - no new logic.

    State lives in server memory; each call compares the current
    scanner/on-demand analysis against the previous poll and
    appends genuinely new events to a bounded ring buffer.
    """
    from analysis.events import detect_events
    from analysis.view import build_view
    from execution.mt5_autopilot import route_canonicals

    generated = []

    for canonical in route_canonicals():
        try:
            analysis = _routed_analysis(canonical)
        except Exception:
            continue
        if not isinstance(analysis, dict) or analysis.get("error"):
            continue

        view = analysis.get("view")
        if not isinstance(view, dict):
            try:
                view = build_view(analysis)
            except Exception:
                continue

        events, new_state = detect_events(
            canonical, analysis, view,
            _ANALYSIS_EVENT_STATE.get(canonical))

        for event in events:
            stamped = {
                **event,
                "ts": time.time(),
                "ts_iso": datetime.fromtimestamp(
                    time.time(), tz=timezone.utc).strftime(
                        "%Y-%m-%dT%H:%M:%SZ"),
            }
            _ANALYSIS_EVENTS.append(stamped)
            generated.append(stamped)

        _ANALYSIS_EVENT_STATE[canonical] = new_state

    del _ANALYSIS_EVENTS[:-50]

    return {
        "events": list(reversed(_ANALYSIS_EVENTS)),
        "generated": generated,
        "generated_at": time.time(),
    }


def _chart_overlay(canonical, timeframe):
    """
    Chart overlays for one symbol/timeframe (read-only display data):
    structure pivots + breaks, scored level zones, ATR trigger
    pattern tags, and open/closed trade markers from the MT5 book
    (bot/manual/sampler tagged) and the paper book.
    """
    import bisect as _bisect

    from data import fetcher as _fetcher
    from data import history as _hist

    canonical = str(canonical or "").upper()
    timeframe = str(timeframe or "M15").upper()

    try:
        bars = _fetcher.candles(canonical, timeframe, 300) or []
    except Exception as error:
        return {"ok": False, "error": str(error)}

    if not bars:
        return {"ok": False, "error": f"No bars for {canonical} {timeframe}."}

    from analysis import levels as _levels
    from analysis import structure as _structure
    from indicators import atr as _atr

    atr_series = _atr(bars, 14)
    atr_last = None
    for value in reversed(atr_series):
        if value:
            atr_last = float(value)
            break

    swings = _structure.find_swings(bars, atr_multiple=1.0)
    pivots = sorted(
        swings["highs"] + swings["lows"], key=lambda p: p["index"])[-40:]
    breaks = _structure.scan_breaks(bars)[-20:]

    daily = bars if timeframe == "D1" else (
        _fetcher.candles(canonical, "D1", 120) or [])
    pip = float((config.INSTRUMENTS.get(canonical) or {})
                .get("pip", 0.0001) or 0.0001)
    comp = _levels.compute_levels(
        {timeframe: bars, "D1": daily}, timeframe, pip_size=pip,
        reference_price=float(bars[-1]["close"]),
        canonical=canonical, atr_value=atr_last)
    zones = [{
        "price": l.get("price"), "type": l.get("type"),
        "score": l.get("score"), "source": l.get("source"),
        "band": round(0.25 * atr_last, 10) if atr_last else 0,
    } for l in (comp.get("all_levels") or [])]

    from patterns.triggers import detect_trigger_patterns

    pattern_tags = []
    for i in range(len(bars)):
        atr_i = atr_series[i] if i < len(atr_series) else None
        for p in detect_trigger_patterns(bars, index=i, atr_value=atr_i):
            pattern_tags.append({
                "index": i, "name": p.get("name"), "bias": p.get("bias"),
            })
    # Display cap: the most recent 40 tags. Tagging every qualifying
    # bar on a 300-bar chart is unreadable clutter (measured live:
    # 163 tags on XAUUSD M15); the newest tags are the actionable ones.
    pattern_tags = pattern_tags[-40:]

    times = [int(b["time"]) for b in bars]

    def _index_at(epoch):
        if not epoch:
            return 0
        return min(_bisect.bisect_left(times, int(epoch)), len(bars) - 1)

    # MT5 book (read-only), tagged by magic class.
    open_trades = []
    closed_trades = []
    book = _mt5_readonly_book()
    if book.get("ok"):
        from execution.mt5_autopilot import canonical_for_broker_symbol

        bot_magic = int(getattr(config, "MT5_MAGIC", 20260001))
        sampler_magic = int(getattr(config, "COST_SAMPLER_MAGIC", 777001))
        for p in book.get("positions") or []:
            if canonical_for_broker_symbol(p.get("symbol")) != canonical:
                continue
            magic = int(p.get("magic") or 0)
            source = ("bot" if magic == bot_magic else
                      "sampler" if magic == sampler_magic else "manual")
            open_trades.append({
                "ticket": p.get("ticket"),
                "direction": "BUY" if int(p.get("type") or 0) == 0 else "SELL",
                "volume": p.get("volume"),
                "entry": p.get("price_open"),
                "stop_loss": p.get("sl") or None,
                "take_profit": p.get("tp") or None,
                "profit": p.get("profit"),
                "source": source,
                "entry_index": _index_at(p.get("time")),
                "opened_at": p.get("time"),
                "exit_plan": _exit_plan_for(
                    p, get_route().ledger.state.get("opened") or []),
            })

    # Closed markers: paper book (in-memory) for this symbol.
    try:
        broker = get_broker()
        for record in (broker.closed or [])[-30:]:
            if record.get("canonical") != canonical:
                continue
            closed_trades.append({
                "ticket": record.get("ticket"),
                "direction": record.get("direction"),
                "volume": record.get("lots"),
                "entry": record.get("entry"),
                "exit": record.get("current"),
                "stop_loss": record.get("stop_loss"),
                "take_profit": record.get("take_profit"),
                "profit": record.get("profit"),
                "source": "paper",
                "entry_index": _index_at(record.get("opened_at")),
                "exit_index": _index_at(record.get("closed_at")),
            })
    except Exception:
        pass

    # Route ledger closures (bot fills) for this symbol.
    try:
        from execution.mt5_autopilot import get_route

        ledger = get_route().ledger
        opened = {}
        for rec in (ledger.state.get("opened") or []):
            if isinstance(rec, dict):
                opened[rec.get("ticket")] = rec
        for closure in (ledger.state.get("closures") or [])[-30:]:
            if not isinstance(closure, dict):
                continue
            if canonical_for_broker_symbol(
                    closure.get("symbol")) != canonical:
                continue
            rec = opened.get(closure.get("position_id")) or {}
            _review_row = {}
            try:
                from core import trade_review as _tr_exit

                for _rr in _tr_exit.read_rows():
                    if int(_rr.get("ticket") or 0) == int(
                            closure.get("position_id") or 0):
                        _review_row = _rr
                        break
            except Exception:
                _review_row = {}
            _audit_reason_exit = None
            _peak_exit = None
            try:
                import glob as _glob_exit
                import re as _re_exit

                for _af in sorted(_glob_exit.glob(
                        "storage/orders/orders_*.jsonl")):
                    with open(_af, encoding="utf-8") as _fh:
                        for _line in _fh:
                            if str(closure.get("position_id")) not in _line:
                                continue
                            try:
                                _ev = json.loads(_line)
                            except Exception:
                                continue
                            if _ev.get("event") not in (
                                    "practice_action", "route_close_any"):
                                continue
                            _rsn = str(_ev.get("reason") or "")
                            if "EXIT" in _rsn.upper() or \
                                    "FLATTEN" in _rsn.upper():
                                _audit_reason_exit = _rsn
                                _pm = _re_exit.search(
                                    r"peak \$?([\-0-9.]+)", _rsn)
                                if _pm:
                                    try:
                                        _peak_exit = float(_pm.group(1))
                                    except Exception:
                                        _peak_exit = None
            except Exception:
                pass
            _exit_text = _exit_summary_for(
                {"exit": {"reason": "expert close (MiG)",
                          "net": closure.get("net"),
                          "price": closure.get("price"),
                          "time": closure.get("time")},
                 "entry_price": rec.get("entry"),
                 "stop": rec.get("stop_loss"),
                 "target": rec.get("take_profit"),
                 "direction": rec.get("direction"),
                 "tag": rec.get("strategy_version"),
                 "ticket": closure.get("position_id")},
                audit_reason=_audit_reason_exit,
                peak_usd=_peak_exit)
            closed_trades.append({
                "ticket": closure.get("position_id"),
                "direction": rec.get("direction"),
                "volume": rec.get("lots"),
                "entry": rec.get("entry"),
                "exit": closure.get("price"),
                "stop_loss": rec.get("stop_loss"),
                "take_profit": rec.get("take_profit"),
                "profit": closure.get("net"),
                "source": "mt5-bot",
                "tag": rec.get("strategy_version"),
                "exit_reason": (
                    (_review_row.get("exit") or {}).get("reason")
                    or "expert close (MiG)"),
                "exit_summary": _exit_text,
                "entry_index": _index_at(rec.get("opened_at")),
                "exit_index": _index_at(closure.get("time")),
            })
    except Exception:
        pass

    # Entry-model perception (Stage 1, display only): PDH/PDL always,
    # nearest scored levels, still-valid FVGs. Closed bars only.
    _perception = None
    try:
        from analysis import perception as _perception_mod

        _span_p = 900
        try:
            from data.history import bar_span as _bar_span_p

            _span_p = _bar_span_p(timeframe) or 900
        except Exception:
            pass
        _closed_bars = [b for b in bars
                        if int(b["time"]) + _span_p <= time.time()]
        if _closed_bars:
            _snap = _perception_mod.perception_snapshot(
                {timeframe: _closed_bars, "D1": daily},
                chart_tf=timeframe, span_seconds=_span_p)
            if _snap.get("available"):
                _perception = {
                    "pdh": (_snap.get("pdh") or {}).get("price"),
                    "pdl": (_snap.get("pdl") or {}).get("price"),
                    "nearest": {
                        side: [{
                            "price": l["price"], "score": l.get("score"),
                            "kind": l.get("kind"),
                            "session": l.get("session"),
                        } for l in (_snap.get("nearest") or {}).get(side) or []]
                        for side in ("above", "below")
                    },
                    "fvgs": [{
                        "top": z["top"], "bottom": z["bottom"],
                        "direction": z["direction"],
                        "mitigated": z["mitigated"],
                        "formed_index": z["formed_index"],
                    } for z in (_snap.get("fvgs") or [])],
                    "kill_zone_now": _snap.get("kill_zone_now"),
                }
    except Exception:
        _perception = None

    return {
        "ok": True,
        "canonical": canonical,
        "timeframe": timeframe,
        "perception": _perception,
        "bars": len(bars),
        "first_time": times[0] if times else None,
        "last_time": times[-1] if times else None,
        "atr": atr_last,
        "pivots": [{
            "index": p["index"], "kind": p.get("kind"),
            "label": p.get("label"), "price": p.get("price"),
            "time": p.get("time"),
        } for p in pivots],
        "breaks": breaks,
        "levels": zones,
        "patterns": pattern_tags,
        "trades": {"open": open_trades, "closed": closed_trades},
    }


def _mt5_route_status():
    """Route status for the health payload, without raising."""
    try:
        from execution.mt5_autopilot import get_route

        return get_route().status()

    except Exception as error:
        return {
            "enabled": False,
            "venue": "EXNESS DEMO",
            "paper_venue": "PAPER SIMULATOR",
            "label": "EXNESS DEMO: OFF",
            "error": str(error),
        }


def _apply_mt5_route(body):
    """
    The deliberate EXNESS DEMO start/stop control.

    Kept separate from `_apply_paper_trading` on purpose. The two
    venues have different books, different risk ledgers and different
    exit mechanisms, and one switch that chose between them would be a
    switch that could silently move money from one to the other.
    """
    from execution.mt5_autopilot import get_route

    route = get_route()
    action = str(body.get("action") or "status").strip().lower()

    if action == "status":
        return route.status()

    if action == "preflight":
        return route.preflight()

    if action == "start":
        result = route.start()

        if not result.get("ok"):
            return result

        # START means "trade", not "arm a flag while the scanner is
        # stopped". If the scanner cannot run, the route is disarmed
        # again so the screen cannot read ARMED with nothing behind it.
        scanner = get_scanner()

        if scanner.running:
            scanner_result = {
                "ok": True,
                "reason": "The scanner was already running.",
            }

        else:
            ok, reason = scanner.start()
            scanner_result = {"ok": ok, "reason": reason}

        if not scanner_result.get("ok"):
            route.stop()

            return {
                **result,
                "ok": False,
                "reason": (
                    "The route was disarmed again because the scanner "
                    f"could not start: {scanner_result.get('reason')}"
                ),
                "scanner": scanner_result,
            }

        return {**result, "scanner": scanner_result}

    if action == "stop":
        return route.stop()

    if action == "clear-halt":
        ok, reason = route.ledger.clear_halt(body.get("confirm"))

        return {
            "ok": ok,
            "reason": reason,
            **route.status(),
        }

    if action == "confirm-first":
        return route.confirm_first_order(body.get("confirm"))

    if action == "close-owned":
        ticket = body.get("ticket")

        if not ticket:
            return {
                "ok": False,
                "reason": "No ticket supplied.",
            }

        return route.close_owned(
            int(ticket), reason=body.get("reason") or "ROUTE EXIT",
        )

    if action == "close-any":
        ticket = body.get("ticket")

        if not ticket:
            return {
                "ok": False,
                "reason": "No ticket supplied.",
            }

        return route.close_any(
            int(ticket), reason=body.get("reason") or "OPERATOR CLOSE",
        )

    if action == "set-thresholds":
        from execution.mt5_autopilot import config as _config

        loss = body.get("close_loss_usd")
        profit = body.get("close_profit_usd")

        if loss is not None:
            _config.MT5_ROUTE_CLOSE_LOSS_USD = (
                float(loss) if loss != "" else None
            )
        if profit is not None:
            _config.MT5_ROUTE_CLOSE_PROFIT_USD = (
                float(profit) if profit != "" else None
            )

        return {
            "ok": True,
            "reason": (
                f"Close-loss threshold: ${_config.MT5_ROUTE_CLOSE_LOSS_USD}; "
                f"close-profit threshold: ${_config.MT5_ROUTE_CLOSE_PROFIT_USD}."
            ),
            "close_loss_usd": _config.MT5_ROUTE_CLOSE_LOSS_USD,
            "close_profit_usd": _config.MT5_ROUTE_CLOSE_PROFIT_USD,
        }

    return {
        "ok": False,
        "reason": (
            'Unknown action. Use "status", "preflight", "start", '
            '"stop", "clear-halt", "confirm-first", "close-owned", '
            '"close-any" or "set-thresholds".'
        ),
    }


def _apply_paper_trading(enabled):
    """
    The one implementation of the entries switch.

    Extracted from the POST handler so the dashboard's AUTO/MANUAL buttons
    and MiG's confirmed pause/resume cannot diverge: a second copy of the
    handover rule would eventually label the same position differently
    depending on which control was clicked.
    """
    autopilot = get_autopilot()

    handed_over = []

    if enabled:
        ok, reason = autopilot.enable()

    else:
        ok, reason = autopilot.disable()

        # Ownership transfer.
        #
        # Switching to MANUAL hands the open book to the person at the
        # dashboard. Positions stay open - closing them would be a decision
        # they did not make - but they stop being the bot's trades.
        #
        # Without this the attribution is a lie in both directions. The bot
        # chose the entry, but from the moment of takeover the human owns
        # the exit, and whatever that exit returns is a result of their
        # decision. Counting it under "autopilot" credits the strategy for a
        # trade it no longer managed; counting it under "manual" is honest
        # about where the remaining risk actually sat.
        #
        # Stops and targets still apply afterwards. A stop is risk control,
        # not a strategy opinion - handing a position over should not
        # quietly disarm the thing that stops it going against you.
        broker = get_broker()

        for position in broker.open_positions():
            if getattr(position, "origin", "bot") != "manual":
                position.origin = "manual"
                handed_over.append({
                    "ticket": position.ticket,
                    "canonical": position.canonical,
                    "direction": position.direction,
                    "lots": position.lots,
                    "entry": position.entry,
                })

        if handed_over:
            # Persist immediately. A handover recorded only in memory would
            # be undone by the next restart, silently re-labelling the
            # position as the bot's.
            try:
                from paper import persistence

                persistence.save(broker)
            except Exception:
                pass

    payload = {
        "ok": ok,
        "reason": reason,
        **autopilot.status(),
    }

    if handed_over:
        payload["handed_over"] = handed_over
        payload["handed_over_count"] = len(handed_over)

    return payload


# ============================================================
# HANDLER
# ============================================================

class Handler(BaseHTTPRequestHandler):
    server_version = f"AlgoCortex/{config.APP_VERSION}"

    # HTTP/1.1 with keep-alive.
    #
    # The stdlib default is HTTP/1.0, which closes the socket after
    # every response. Chrome's fetch() fails on a connection closed
    # underneath a reused socket while XMLHttpRequest tolerates it,
    # so the dashboard appeared to work in some requests and fail in
    # others with a bare "TypeError: Failed to fetch" at roughly the
    # same moment every time.
    #
    # Every response here sends an accurate Content-Length, which is
    # what makes keep-alive safe: the client always knows where the
    # body ends.
    protocol_version = "HTTP/1.1"

    # -------------------------------------------------------
    # HELPERS
    # -------------------------------------------------------

    def _json(self, data, status=200):
        body = json.dumps(data, default=str).encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, path):
        if not path.exists() or not path.is_file():
            self._json({"error": "Not found", "path": str(path)}, 404)
            return

        content = path.read_bytes()

        self.send_response(200)
        self.send_header(
            "Content-Type",
            CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream"),
        )
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def _serve_static(self, relative):
        """
        Serve from the built frontend, resolving the path and
        confirming it stays inside the build directory so a crafted
        URL cannot walk out and read arbitrary project files.
        """
        target = (FRONTEND / relative).resolve()

        try:
            target.relative_to(FRONTEND.resolve())
        except ValueError:
            self._json({"error": "Forbidden"}, 403)
            return

        if target.exists() and target.is_file():
            self._file(target)
            return

        # Single-page app: unknown paths fall back to index.html so
        # client-side routing works on a hard refresh.
        index = FRONTEND / "index.html"

        if index.exists():
            self._file(index)
            return

        self._json({
            "error": "Frontend not built",
            "hint": "Run: cd frontend && npm install && npm run build",
            "expected": str(FRONTEND),
        }, 404)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)

        if length <= 0:
            return {}

        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except Exception:
            return {}

    def _query(self):
        parsed = urlparse(self.path)
        return parsed.path, parse_qs(parsed.query)

    # -------------------------------------------------------
    # GET
    # -------------------------------------------------------

    def do_GET(self):
        path, query = self._query()

        try:
            # Anything not under /api is a frontend asset. The
            # earlier attempt at detecting this by looking for a dot
            # in the last path segment silently 404'd every hashed
            # bundle file, because /assets/index-abc.css does have a
            # dot but the check ran before the /api test and the
            # fallback ordering was inverted. The rule is simply:
            # not an API path means a static file.
            if not path.startswith("/api"):
                relative = path.lstrip("/") or "index.html"

                if path.startswith("/static/"):
                    relative = path[len("/static/"):]

                self._serve_static(relative)
                return

            if path == "/api/health":
                self._json(self._health())
                return

            if path == "/api/theme":
                self._json({
                    "theme": config.THEME,
                    "brand": config.BRAND,
                    "app": config.APP_NAME,
                    "version": config.APP_VERSION,
                })
                return

            if path == "/api/account":
                self._json(_account_payload())
                return

            if path == "/api/overview":
                self._json(_overview_payload())
                return

            if path == "/api/instruments":
                self._json(self._instruments())
                return

            if path == "/api/intelligence":
                self._json(_intelligence_payload())
                return

            if path == "/api/signals":
                self._json(_signals_payload())
                return

            # Alert-only candlestick feed. Read path only: it merges
            # two JSONL files and returns a dict. There is no POST
            # counterpart and no way to act on an event from here.
            if path == "/api/signal-feed":
                self._json(signal_feed_api.api_payload(
                    limit=query.get("limit", ["200"])[0],
                    tier=query.get("tier", [None])[0],
                    timeframe=query.get("timeframe", [None])[0],
                    pattern=query.get("pattern", [None])[0],
                ))
                return

            if path == "/api/positions":
                broker = get_broker()

                try:
                    signal_engine.refresh_positions()
                except Exception:
                    pass

                # Group counts travel with the positions so the screen
                # can show which exposure cap is close to binding.
                # Without them the dashboard shows six open trades and
                # no indication that four of them are the same bet.
                from scanner import MAX_POSITIONS_PER_GROUP  # noqa: F401

                groups = {}
                for position in broker.open_positions():
                    spec = config.INSTRUMENTS.get(
                        position.canonical, {}
                    )
                    group = spec.get("group") or "other"
                    groups.setdefault(group, []).append(
                        position.canonical
                    )

                internal_open = [
                    dict(p.to_dict(), source="internal",
                         origin="internal autopilot",
                         closable=True, is_real_broker=False)
                    for p in broker.open_positions()
                ]
                internal_closed = [
                    dict(r, source="internal",
                         origin="internal autopilot",
                         closable=True, is_real_broker=False)
                    for r in reversed(broker.closed[-100:])
                ]

                # The out-of-process paper session is merged in here.
                #
                # It runs with its own PaperBroker in its own process,
                # so reading only get_broker() left the Positions
                # screen saying "No open positions" while the session
                # was demonstrably holding one. An empty screen is
                # trusted in a way a wrong number is not, so the gap
                # was worse than the wrongness.
                external = {"open": [], "closed": []}
                try:
                    from external_positions_view import (
                        external_positions,
                    )
                    external = external_positions()
                except Exception as error:
                    external = {
                        "open": [], "closed": [],
                        "error": str(error),
                    }

                # ARCHIVED, NOT OPEN.
                #
                # The external session was stopped on 2026-10-12 with one
                # position live. The view reconstructs it from the event
                # log forever, marked `stranded`, because the ENTRY is
                # real and no EXIT will ever exist.
                #
                # It used to be merged into `open`, so the Positions
                # screen showed three open positions while the header
                # said two, and the group-exposure list counted a third
                # XAUUSD against a cap of two. Both were wrong: nobody
                # owns it, it cannot be closed, and its -0.39 mark will
                # never resolve into a result.
                #
                # It is NOT deleted. The row keeps its entry, stop,
                # target and mark, and is returned under `archived` where
                # it is visible and inert.
                archived = list(external.get("archived") or [])
                live_external = [r for r in (external.get("open") or [])
                                 if not r.get("stranded")]

                open_rows = internal_open + live_external
                closed_rows = external.get("closed", []) + \
                    internal_closed

                for row in open_rows:
                    if row.get("source") == "external":
                        canonical = row.get("canonical")
                        group = (config.INSTRUMENTS.get(canonical, {})
                                 .get("group") or "other")
                        groups.setdefault(group, []).append(canonical)

                account = broker.summary()

                # The tiles must read the LIVE book.
                #
                # This block used to overwrite `balance` and `equity`
                # with the external session's figures whenever that
                # session held any row at all. That session was killed
                # on 2026-10-12, but it still has one stranded position
                # reconstructed from its event log, so the condition
                # stayed true forever and the override never lifted.
                #
                # The result was a Positions screen showing the DEAD
                # session's 10,000.00 above live rows worth +14.75, and -
                # because the tile derives floating as equity - balance
                # and realised as balance - starting_balance - both of
                # which had been overwritten too - a FLOATING tile of
                # 0.00 and a REALISED tile of 0.00, directly above rows
                # carrying money.
                #
                # The internal book is the governing account and the only
                # one the risk controls can see, so its figures are the
                # ones on screen. The external session's numbers are
                # reported beside them, never in place of them.
                account = dict(account)
                account["balance_origin"] = "internal paper account"
                account["open_positions_live"] = len(internal_open)
                account["open_positions_displayed"] = len(open_rows)

                if external.get("balance") is not None:
                    account["external_balance"] = external["balance"]
                    account["external_equity"] = external.get("equity")
                    account["external_note"] = (
                        "The external paper session was stopped on "
                        "2026-10-12. Its figures are shown for reference "
                        "only and are NOT the account the bot trades on."
                    )

                # Every statistic, with and without the records that
                # cannot be believed.
                #
                # 19 of 23 closed records predate the ticket fix, and two
                # of them carry an exit price ~35 points from entry with
                # an R near 6 on a 1.5R target. Counting them produced an
                # 82.6% win rate and a 6.36 profit factor over wreckage.
                # Both figures are returned, and the one to quote is named
                # `excluding_untrusted`.
                try:
                    from paper import legacy as _legacy

                    account["figures"] = _legacy.figures(
                        list(broker.closed),
                        starting_balance=broker.starting_balance,
                    )
                    account["total_profit_untrusted"] = (
                        account["figures"]["including_untrusted"]
                        .get("net_profit")
                    )
                    account["untrusted_count"] = (
                        account["figures"]["counts"]["untrusted"]
                    )
                except Exception as error:
                    # A missing figure must not take the screen down, and
                    # it must not be reported as zero - that would look
                    # like a real result.
                    account["figures"] = {"error": str(error)}

                self._json({
                    "open": open_rows,
                    "closed": closed_rows,
                    "archived": archived,
                    "account": account,
                    "external": {
                        "running": external.get("running"),
                        "open": len(live_external),
                        "archived": len(archived),
                        "closed": len(external.get("closed", [])),
                        "last_pass_at": external.get("last_pass_at"),
                        "note": (
                            "External paper session rows are managed by "
                            "another process and cannot be closed from "
                            "this screen. They are NOT counted in the "
                            "tiles above, which read the live book."
                        ),
                    },
                    "exposure": {
                        "max_per_group": config.MAX_POSITIONS_PER_GROUP,
                        "max_open": config.MAX_OPEN_POSITIONS,
                        "groups": groups,
                    },
                })
                return

            if path == "/api/performance":
                db = get_db()
                from paper import performance as paper_performance

                closed = get_broker().closed

                self._json({
                    # The headline is the closed book: one record per
                    # trade. `database_*` is the raw outcomes event log,
                    # kept beside it so the difference stays visible.
                    "performance": paper_performance.headline(closed),
                    "by_pattern": paper_performance.by_pattern(closed),
                    "paper": _paper_performance(),
                    "database_performance": db.performance(),
                    "database_by_pattern": db.performance_by_pattern(),
                })
                return

            if path == "/api/patterns":
                self._json({
                    "catalogue": catalogue(),
                    "performance": get_db().performance_by_pattern(30),
                })
                return

            if path == "/api/sessions":
                self._json({
                    "clocks": session_filters.session_clocks(),
                    "instruments": {
                        canonical: session_filters.session_for(canonical)
                        for canonical in config.enabled_instruments()
                    },
                })
                return

            if path == "/api/settings":
                self._json(self._settings())
                return

            if path == "/api/control/paper-trading/status":
                # Readable over GET because the dashboard polls it to
                # decide what the switch label reads. A label driven by
                # the click handler rather than by the engine's actual
                # state would show ON after a start that failed.
                self._json(get_autopilot().status())
                return

            if path == "/api/control/mt5-route/status":
                # Same rule for the EXNESS DEMO route: the panel reads
                # the engine's state, never the click's local state.
                self._json(_apply_mt5_route({"action": "status"}))
                return

            if path == "/api/control/mt5-route/preflight":
                # Read-only. Refuses to send anything by construction:
                # the route's preflight has no order call in it.
                self._json(_apply_mt5_route({"action": "preflight"}))
                return

            # ---- MiG: read-only status, never a file -----------------
            #
            # All three read the snapshot the engine already holds. The
            # chat modules cannot reach data/ or storage/, and the only
            # POST MiG accepts is a message.
            if path == "/api/mig/status":
                self._json(_mig_snapshot())
                return

            if path == "/api/mig/heartbeat":
                snapshot = _mig_snapshot()
                self._json({
                    "heartbeat": mig_status.heartbeat(snapshot),
                    "status": snapshot,
                })
                return

            if path == "/api/mig/actions":
                self._json({
                    "actions": mig_audit.recent(20),
                    "allowed": list(mig_actions.ALLOWED_ACTIONS),
                })
                return

            if path == "/api/admin":
                self._json(self._admin())
                return

            if path == "/api/books":
                self._json(self._books())
                return

            if path == "/api/learning":
                self._json(self._learning())
                return

            if path == "/api/governor":
                broker = get_broker()
                self._json(get_governor().status(
                    broker.open_positions(), broker.balance
                ))
                return

            if path == "/api/journal":
                self._json(_journal())
                return

            if path == "/api/journal/summary":
                self._json(_journal_summary())
                return

            if path == "/api/paper/external-session":
                # The long-running paper session started from outside
                # this process (tools/paper_session.py).
                #
                # It runs in its own process, so it has its own
                # PaperBroker instance and CANNOT appear in
                # get_broker() - which is what _paper_activity() reads.
                # Its positions were therefore invisible on the
                # dashboard while very much existing, which is the
                # worst kind of gap: a session that looked idle.
                #
                # This reads its JSONL record instead. It is served
                # under its own path and carries `source: "external
                # paper session"` on every payload, so it can never be
                # mistaken for the in-process paper account or for a
                # real broker position.
                self._json(_external_paper_session())
                return

            if path == "/api/paper/activity":
                # Every position the bot has opened and every one it
                # has closed, in one place, newest first.
                #
                # The paper account only ever told you what was open
                # right now, and the performance report only told you
                # an aggregate. Between them there was no way to see
                # the individual decision: what the bot bought, at
                # what score, with which stop, and what happened to
                # it. That is the thing you watch to find out whether
                # a strategy works, so it is served directly rather
                # than assembled by the frontend from three calls.
                self._json(_paper_activity())
                return

            if path == "/api/ai/reports":
                self._json({"reports": get_db().recent_ai_reports(20)})
                return

            if path == "/api/ideas":
                self._json(self._ideas())
                return

            if path == "/api/news":
                self._json(self._news())
                return

            if path == "/api/news/v2":
                self._json(self._news_v2())
                return

            if path == "/api/platforms":
                self._json(self._platforms())
                return

            if path == "/api/tuning":
                self._json(self._tuning())
                return

            if path == "/api/execution":
                self._json(self._execution())
                return

            if path == "/api/manual":
                query = self._query()[1]
                canonical = (query.get("instrument") or [""])[0]

                if not canonical:
                    self._json({
                        "error": (
                            "Supply an instrument, "
                            "/api/manual?instrument=XAUUSD"
                        ),
                    }, 400)
                    return

                _panel = manual_engine.panel_state(canonical)

                if isinstance(_panel, dict):
                    _panel["pending_alerts"] = list(_MANUAL_ALERTS)

                self._json(_panel)
                return

            if path == "/api/chart-overlay":
                query = self._query()[1]
                canonical = (query.get("instrument")
                             or query.get("canonical") or [""])[0]
                timeframe = (query.get("timeframe")
                             or query.get("tf") or ["M15"])[0]
                self._json(_chart_overlay(canonical, timeframe))
                return

            if path == "/api/sync-status":
                self._json(_sync_status())
                return

            if path == "/api/reliability":
                self._json(_reliability_payload())
                return

            if path == "/api/entry-trace":
                self._json(_entry_trace_payload())
                return

            if path == "/api/news-context":
                self._json(_news_context_payload())
                return

            if path == "/api/selftest":
                self._json(_run_selftest())
                return

            if path == "/api/analysis-events":
                self._json(_analysis_events())
                return

            if path.startswith("/api/mql/"):
                self._json(self._mql(path.split("/")[-1]))
                return

            if path.startswith("/api/analyze/"):
                self._json(self._analyze(path.split("/")[-1]))
                return

            if path.startswith("/api/candles/"):
                # The timeframe param was read under the name
                # "timeframe" only, so a caller passing ?tf=H1 was
                # silently served M15 candles with the requested label
                # ignored. Three "different" timeframes then return
                # byte-identical series, which looks like the data is
                # broken when the query was.
                #
                # Both names are accepted now, and an unrecognised
                # value is an error rather than a quiet substitution.
                requested = (
                    query.get("timeframe", query.get("tf", [""]))[0]
                    or ""
                ).upper()

                try:
                    count = int(query.get("count", ["150"])[0])
                except (TypeError, ValueError):
                    self._json({
                        "error": "Bad count",
                        "message": (
                            f"count={requested!r} is not a number."
                        ),
                    }, 400)
                    return

                self._json(self._candles(
                    path.split("/")[-1], requested, count,
                ))
                return

            self._json({"error": "Unknown endpoint", "path": path}, 404)

        except Exception as error:
            self._json({
                "error": "INTERNAL",
                "message": str(error),
                "trace": traceback.format_exc(),
            }, 500)

    # -------------------------------------------------------
    # POST
    # -------------------------------------------------------

    def do_POST(self):
        path, _ = self._query()
        body = self._body()

        try:
            if path == "/api/scan":
                # A full scan analyses fourteen instruments across
                # four timeframes each. That takes minutes, not
                # seconds, so running it inline holds this request
                # open until the client gives up and the browser
                # reports a failure for work that is still in
                # progress.
                #
                # The background loop already does exactly this and
                # updates results as it goes, so the scan button
                # starts that loop and returns immediately. Progress
                # is then visible on the Navigator and Market
                # Intelligence screens as instruments land.
                scanner = get_scanner()

                if scanner.running:
                    self._json({
                        "ok": True,
                        "reason": (
                            "A scan is already running. Results are "
                            "appearing as each instrument completes."
                        ),
                        "scanner": scanner.status(),
                    })
                    return

                ok, reason = scanner.start()

                self._json({
                    "ok": ok,
                    "reason": reason,
                    "scanner": scanner.status(),
                    "note": (
                        "Scanning fourteen instruments across four "
                        "timeframes. This takes a few minutes. The "
                        "instruments populate as each one finishes."
                    ),
                })
                return

            if path == "/api/backtest":
                self._json(self._backtest(body))
                return

            if path == "/api/control/arm":
                result = guard.arm()
                self._json(result)
                return

            if path == "/api/control/disarm":
                result = guard.disarm(
                    body.get("reason", "Disarmed from the dashboard.")
                )
                get_scanner().stop()

                # The kill switch is one step for the whole process.
                # If the EXNESS DEMO route is armed, disarm it too;
                # leaving it "armed" while the master switch is off
                # would show a misleading status and leave the
                # armed-route lock behind.
                try:
                    from execution.mt5_autopilot import get_route

                    route = get_route()

                    if route.is_armed():
                        stopped = route.stop()
                        result = {
                            **result,
                            "mt5_route": {
                                "ok": stopped.get("ok"),
                                "reason": stopped.get("reason"),
                            },
                        }

                except Exception as error:
                    result = {**result, "mt5_route_error": str(error)}

                self._json(result)
                return

            if path == "/api/control/dry-run":
                value = body.get("enabled")

                if not isinstance(value, bool):
                    self._json({
                        "ok": False,
                        "reason": "Send {\"enabled\": true} or false.",
                    }, 400)
                    return

                config.DRY_RUN = value
                self._json({
                    "ok": True,
                    "dry_run": config.DRY_RUN,
                    "reason": (
                        "Dry run on. Orders are built and logged but "
                        "never opened."
                        if config.DRY_RUN
                        else "Dry run off. Positions will be opened."
                    ),
                })
                return

            if path == "/api/control/start":
                ok, reason = get_scanner().start(body.get("interval"))
                self._json({"ok": ok, "reason": reason})
                return

            # ---- Paper trading switch ----
            #
            # The only manual control the autonomous engine has.
            # Starting it is refused if the scanner cannot actually
            # start, so the switch never reads ON while nothing is
            # running.
            if path == "/api/control/paper-trading":
                enabled = body.get("enabled")

                if not isinstance(enabled, bool):
                    self._json({
                        "ok": False,
                        "reason": (
                            'Send {"enabled": true} or {"enabled": '
                            "false}."
                        ),
                    }, 400)
                    return

                self._json(_apply_paper_trading(enabled))
                return

            if path == "/api/control/paper-trading/status":
                self._json(get_autopilot().status())
                return

            # ---- Guarded Exness DEMO route ----
            #
            # A separate control from paper trading. START runs the
            # preflight and only arms when every check is green.
            if path == "/api/control/mt5-route":
                self._json(_apply_mt5_route(body))
                return

            # ---- Exit-manager master switch ----
            #
            # One switch for every automatic close the profit-exit
            # rule performs. Runtime only (this process); the boot
            # default is config.AUTO_CLOSE_ENABLED.
            if path == "/api/control/auto-close":
                enabled = body.get("enabled")

                if not isinstance(enabled, bool):
                    self._json({
                        "ok": False,
                        "reason": "Send {\"enabled\": true} or false.",
                    }, 400)
                    return

                config.AUTO_CLOSE_ENABLED = enabled

                try:
                    from execution import audit

                    audit.record(
                        "auto_close_toggle",
                        extra={"enabled": enabled})
                except Exception:
                    pass

                self._json({
                    "ok": True,
                    "enabled": enabled,
                    "reason": (
                        "Auto-close ON: the basket profit-exit rule "
                        "may close positions at a net profit."
                        if enabled else
                        "Auto-close OFF: no automatic closes. "
                        "Broker stops/targets still apply."),
                })
                return

            # ---- Drawdown-guard owner resume (one tap) ----
            #
            # Clears a RED tier pause on NEW entries only. Open
            # positions, broker stops and the exit manager are
            # never involved. Also available as Telegram /resume.
            if path == "/api/control/drawdown/resume":
                self._json(_apply_drawdown_resume("dashboard"))
                return

            # ---- News-context shadow refresh (Item 5) ----
            # Generates and logs one LLM summary. Shadow only:
            # the would_veto flag is recorded, never applied.
            if path == "/api/control/news-context/refresh":
                self._json(_refresh_news_context())
                return

            if path == "/api/control/stop":
                ok, reason = get_scanner().stop()
                self._json({"ok": ok, "reason": reason})
                return

            if path == "/api/control/close":
                ticket = body.get("ticket")

                if not ticket:
                    self._json({
                        "ok": False,
                        "reason": "No ticket supplied.",
                    }, 400)
                    return

                # A caller can ask for the raw market price with
                # {"respect_stop": false}. The default fills at the
                # stop when it is already breached.
                #
                # This endpoint is a person clicking Close, so it says
                # so. It used to pass neither a reason nor an initiator
                # and the engine hardcoded "MANUAL" - which is why a
                # dashboard close and an unattended routine were
                # indistinguishable in the ledger.
                self._json(signal_engine.close_position(
                    int(ticket),
                    respect_stop=bool(
                        body.get("respect_stop", True)
                    ),
                    reason=body.get("reason") or "HUMAN CLOSE",
                    closed_by=OPERATOR,
                ))
                return

            if path == "/api/control/close-all":
                # WHO asked for this, and from where.
                #
                # The ledger used to say only closed_by=operator, which
                # is true but not an audit: it cannot distinguish the
                # dashboard button from a script posting to the same
                # URL, and it records neither the address nor the time.
                # The request is written to an append-only log under
                # logs/ before anything is closed, and the outcome is
                # written after it, so a failed flatten is still
                # visible.
                requested_source = str(
                    body.get("source") or ""
                ).strip().lower()

                closed_via = (
                    "dashboard_button"
                    if requested_source in (
                        "dashboard", "dashboard_button", "button"
                    )
                    else "api_call"
                )

                # MICRO_20 HAS NO CLOSE ALL.
                #
                # Its book is deliberately small and every close is a
                # decision about a 20.00 account. The dashboard hides
                # the button, and this route refuses anyway: a control
                # that exists only in the UI is not a control, and a
                # script posting here would otherwise flatten the book
                # and be told it succeeded.
                try:
                    import micro20 as _micro20

                    _close_all_blocked = _micro20.close_all_blocked()
                except Exception:
                    _close_all_blocked = False

                if _close_all_blocked:
                    from paper import control_audit as _audit

                    _audit.record(
                        action="close_all",
                        source=closed_via,
                        client_address=(
                            self.client_address[0]
                            if self.client_address else None
                        ),
                        user_agent=self.headers.get("User-Agent"),
                        phase="refused",
                        detail={
                            "path": path,
                            "reason": "MICRO_20 has no CLOSE ALL.",
                        },
                    )

                    self._json({
                        "ok": False,
                        "code": "CLOSE_ALL_BLOCKED",
                        "reason": (
                            "MICRO_20 has no CLOSE ALL. Close individual "
                            "positions from the book instead."
                        ),
                    }, 409)
                    return

                from paper import control_audit

                detail = {
                    "path": path,
                    "respect_stop": bool(
                        body.get("respect_stop", True)
                    ),
                    "source_header": requested_source or None,
                }

                control_audit.record(
                    action="close_all",
                    source=closed_via,
                    client_address=(
                        self.client_address[0]
                        if self.client_address else None
                    ),
                    user_agent=self.headers.get("User-Agent"),
                    phase="request",
                    detail=detail,
                )

                result = signal_engine.close_all(
                    respect_stop=bool(body.get("respect_stop", True)),
                    closed_by=OPERATOR,
                    closed_via=closed_via,
                )

                control_audit.record(
                    action="close_all",
                    source=closed_via,
                    client_address=(
                        self.client_address[0]
                        if self.client_address else None
                    ),
                    user_agent=self.headers.get("User-Agent"),
                    phase="completed",
                    detail={
                        **detail,
                        "closed": result.get("closed"),
                        "stopped": result.get("stopped"),
                        "ok": result.get("ok"),
                    },
                )

                self._json(result)
                return

            if path == "/api/control/reset":
                if body.get("confirm") != "RESET":
                    self._json({
                        "ok": False,
                        "reason": (
                            "Send {\"confirm\": \"RESET\"} to confirm. "
                            "This clears positions and all history."
                        ),
                    }, 400)
                    return

                get_broker().reset()
                get_db().clear_all()
                self._json({
                    "ok": True,
                    "reason": "Account reset and history cleared.",
                })
                return

            if path == "/api/mig/chat":
                self._mig_chat(body)
                return

            if path == "/api/ai/review":
                canonical = body.get("canonical")

                if not canonical:
                    self._json({
                        "ok": False, "reason": "No canonical supplied.",
                    }, 400)
                    return

                self._json(self._ai_review(canonical))
                return

            if path == "/api/manual/order":
                self._json(self._manual_order(body))
                return

            if path == "/api/manual/close":
                ticket = body.get("ticket")

                if not ticket:
                    self._json({
                        "ok": False,
                        "reason": "No ticket supplied.",
                    }, 400)
                    return

                self._json(manual_engine.close_position(int(ticket)))
                return

            if path == "/api/execution/backend":
                result = self._select_backend(body)
                self._json(result, 200 if result.get("ok") else 400)
                return

            if path == "/api/execution/place":
                self._json(self._execution_place(body),
                           200)
                return

            if path == "/api/execution/close":
                self._json(self._execution_close(body))
                return

            if path == "/api/execution/close-all":
                result = self._execution_close_all(body)
                self._json(
                    result,
                    409 if result.get("code") == "CLOSE_ALL_BLOCKED" else 200,
                )
                return

            if path == "/api/tuning":
                name = body.get("name")
                value = body.get("value")

                if not name or value is None:
                    self._json({
                        "ok": False,
                        "reason": (
                            'Send {"name": "spread_forex", '
                            '"value": 0.3}.'
                        ),
                    }, 400)
                    return

                result = tuning_engine.set_value(name, value)

                # Pushed straight into config so the change is live
                # for the next signal without waiting for anything
                # else to happen.
                tuning_engine.apply_to_config()

                self._json(result, 200 if result.get("ok") else 400)
                return

            if path == "/api/tuning/reset":
                tuning_engine.reset()
                tuning_engine.apply_to_config()

                self._json({
                    "ok": True,
                    "reason": "Tunables reset to config values.",
                    "active": {
                        "MAX_SPREAD_PIPS": dict(config.MAX_SPREAD_PIPS),
                        "MIN_SIGNAL_SCORE": config.MIN_SIGNAL_SCORE,
                    },
                })
                return

            self._json({"error": "Unknown endpoint", "path": path}, 404)

        except guard.TradeNotPermitted as error:
            self._json({
                "ok": False,
                "error": "NOT_PERMITTED",
                "message": str(error),
            }, 403)

        except Exception as error:
            self._json({
                "error": "INTERNAL",
                "message": str(error),
                "trace": traceback.format_exc(),
            }, 500)

    # -------------------------------------------------------
    # ROUTES
    # -------------------------------------------------------

    def _health(self):
        scanner = get_scanner()
        broker = get_broker()

        return {
            # Derived from the feeds and the stored data rather than
            # asserted. A health page that always says "online" is
            # worse than none: it is the page a person trusts when
            # something else has gone wrong.
            "status": self._health_status(),
            "app": config.APP_NAME,
            "version": config.APP_VERSION,
            "scanner": scanner.status(),
            "safety": guard.full_report(),
            "account_mode": config.ACCOUNT_MODE,
            # The two venues are reported separately and by name, so a
            # screen can never show one book's state under the other's
            # label. When the route is off this reads no terminal.
            "mt5_route": _mt5_route_status(),
            "open_positions": len(broker.open_positions()),
            "feeds": _feeds_payload(),
            "data": _data_freshness_payload(),
            "calendar": _calendar_payload(),
            "time": time.time(),
        }

    def _health_status(self):
        """
        online / degraded / offline, derived from what is reachable.

        Degraded is the interesting state and the one a hardcoded
        string can never produce: the process is running, but a feed is
        dead or the stored gold data has gone stale, so any reading
        taken now is suspect.
        """
        feeds = _feeds_payload()
        data = _data_freshness_payload()

        if not feeds["providers"]:
            return "offline"

        if any(not p.get("available") for p in feeds["providers"].values()):
            return "degraded"

        # Stale data only counts against the system when the market is
        # supposed to be open. Gold sits shut from Friday evening to
        # Sunday evening, and calling that "degraded" would cry wolf
        # every single weekend - which is exactly how a health
        # indicator stops being read.
        if data["stale"] and data.get("market_open"):
            return "degraded"

        return "online"

    def _instruments(self):
        resolution = resolver.get_resolution()

        return {
            "instruments": [
                {
                    **spec,
                    "canonical": canonical,
                    "provider": resolution.get("resolved", {})
                    .get(canonical, None),
                    "reason": resolver.reason_for(canonical),
                    "session": session_filters.session_for(canonical),
                    "timeframes": resolver.available_timeframes(canonical),
                }
                for canonical, spec in config.INSTRUMENTS.items()
                if spec.get("enabled", True)
            ],
            "roles": config.TF_ROLES,
            "timeframes": config.TIMEFRAMES,
            "unresolved": resolver.unresolved(),
        }

    def _analyze(self, canonical):
        if canonical not in config.INSTRUMENTS:
            self._json({
                "error": "Unknown instrument", "canonical": canonical,
            }, 404)
            return

        # Cached briefly. The Analyzer screen polls this while also
        # polling the header, and re-analysing four timeframes per
        # poll is pure waste when the answer cannot have changed.
        key = ("analysis", canonical)
        cached = _analysis_cache.get(key)

        if cached and (time.time() - cached["time"]) < 15:
            self._json(cached["payload"])
            return

        try:
            analysis = _analysis_pool.submit(
                analyse_instrument, canonical
            ).result(timeout=90)
        except Exception as error:
            self._json({
                "error": "ANALYSIS_FAILED",
                "message": str(error),
                "canonical": canonical,
            }, 500)
            return

        if analysis.get("error"):
            self._json(analysis, 503)
            return

        signal = signal_engine.build_signal_plan(analysis)
        analysis["signal"] = signal

        broker = get_broker()

        analysis["filters"] = session_filters.run_all_filters(
            canonical,
            (analysis.get("quote") or {}).get("spread_points"),
            spread_trustworthy=(analysis.get("quote") or {})
            .get("spread_trustworthy"),
            spread_fault=(analysis.get("quote") or {}).get("spread_fault"),
            point=(analysis.get("quote") or {}).get("point"),
        )
        analysis["risk"] = get_governor().status(
            broker.open_positions(), broker.balance
        )
        analysis["gap_risk"] = session_filters.gap_risk(canonical)

        _analysis_cache[key] = {"time": time.time(), "payload": analysis}

        self._json(analysis)
        return

    def _candles(self, canonical, timeframe, count):
        """
        Candle series for the chart, plus the forming bar.

        The forming bar is interpolated from the last close and the
        current price because these providers have no tick feed. It
        is flagged as estimated so it is never mistaken for a
        confirmed pattern input.
        """
        from data import fetcher

        if canonical not in config.INSTRUMENTS:
            self._json({
                "error": "Unknown instrument", "canonical": canonical,
            }, 404)
            return

        if timeframe not in config.TIMEFRAMES:
            timeframe = "M15"

        available = fetcher.timeframes_for(canonical)

        if available and timeframe not in available:
            timeframe = available[-1] if available else "M15"

        key = (canonical, timeframe, count)

        # Serve from a short cache. The dashboard polls every few
        # seconds and the underlying series only changes when the
        # candle closes, so refetching on every poll spent most of
        # its time waiting on the provider.
        cached = _candle_cache.get(key)
        now = time.time()

        if cached and (now - cached["time"]) < 20:
            self._json(cached["payload"])
            return

        try:
            candles = serialised(
                fetcher.candles, canonical, timeframe, min(count, 500)
            )
            quote = serialised(fetcher.quote, canonical)

        except Exception as error:
            self._json({
                "error": "FETCH_FAILED", "message": str(error),
            }, 500)
            return

        payload = {
            "canonical": canonical,
            "label": config.INSTRUMENTS[canonical]["label"],
            "timeframe": timeframe,
            "quote": quote,
            "candles": [
                {
                    "time": c["time"],
                    "open": c["open"],
                    "high": c["high"],
                    "low": c["low"],
                    "close": c["close"],
                    "volume": c.get("volume"),
                }
                for c in candles
            ],
            # The forming bar is derived from the quote rather than
            # fetched, because the providers have no tick feed. It
            # is flagged as estimated so it is never mistaken for a
            # confirmed bar.
            "forming": _forming_from(candles, quote),
        }

        _candle_cache[key] = {"time": now, "payload": payload}

        self._json(payload)
        return

    def _ai_review(self, canonical):
        try:
            analysis = analyse_instrument(canonical)
        except Exception as error:
            return {
                "ok": False,
                "error": "ANALYSIS_FAILED",
                "message": str(error),
            }

        if analysis.get("error"):
            return analysis

        from ai import review

        result = review(analysis, analysis.get("quote"))

        # Which model answered is part of the answer. Reporting only
        # the model name made a fallback reply indistinguishable from
        # a primary one, so a primary that had been quietly failing
        # looked identical to a healthy setup.
        return {
            "ok": result.get("ok"),
            "canonical": canonical,
            "verdict": result.get("verdict"),
            "confidence": result.get("confidence"),
            "summary": result.get("summary"),
            "concerns": result.get("concerns"),
            "watch_for": result.get("watch_for"),
            "latency_seconds": result.get("latency_seconds"),
            "model": result.get("model"),
            "provider": result.get("provider"),
            "fell_back": result.get("fell_back"),
            "attempts": result.get("attempts"),
            "schema_mismatch": result.get("schema_mismatch"),
            "schema_note": result.get("schema_note"),
            "error": result.get("error"),
        }

    def _backtest(self, body):
        """
        Run a backtest over historical candles.

        Synchronous for now. A long sweep becomes a job with a
        progress endpoint rather than holding the request open.
        """
        from backtest import engine

        canonical = body.get("canonical") or "XAUUSD"
        timeframe = body.get("timeframe") or "H1"
        candles = body.get("candles") or 400

        try:
            result = engine.run(
                canonical, timeframe, int(candles),
                risk_percent=body.get("risk_percent"),
                score_threshold=body.get("score_threshold"),
            )
        except Exception as error:
            return {
                "ok": False,
                "error": "BACKTEST_FAILED",
                "message": str(error),
            }

        return {"ok": True, **result}

    def _books(self):
        """
        What the book extraction found, and how it compares to the
        code.

        Built lazily on first request: parsing a 168-page book takes
        seconds, and doing that on every dashboard poll would be
        absurd. After that it is served from the cached file.
        """
        try:
            from ai import books

            status = books.status()

            if not status["exists"]:
                # Build once on demand so the first visit to the
                # screen just works.
                books.build()

                status = books.status()

            return {
                "sources": status["sources"],
                "pattern_count": status["pattern_count"],
                "knowledge_path": status["knowledge_path"],
                "search_paths": status["search_paths"],
                "cross_check": books.cross_check(),
            }

        except Exception as error:
            return {
                "error": str(error),
                "hint": (
                    "Book extraction needs pypdf: "
                    "pip install pypdf"
                ),
            }

    def _learning(self):
        """
        What the bot has learned from its own trades.

        Reported plainly, including how little evidence there is
        yet. A weight table built from three trades would otherwise
        look authoritative and be noise.
        """
        try:
            from learning import patterns as learning_patterns
            from learning import regime as regime_module

            report = learning_patterns.report()
            report["regimes"] = self._regime_snapshot()

            return report

        except Exception as error:
            return {
                "error": str(error),
                "note": (
                    "The learning layer needs closed trades before it "
                    "has anything to learn from. Run the bot on paper, "
                    "or use the Backtest screen."
                ),
            }

    def _regime_snapshot(self):
        """Current regime for every instrument, from the last scan."""
        scanner = get_scanner()
        found = {}

        for canonical, analysis in (scanner.results or {}).items():
            if analysis.get("error"):
                continue

            regime = analysis.get("regime")

            if regime:
                found[canonical] = regime

        return found

    def _execution(self):
        """
        Execution state for the Trade screen.

        Reports the active backend, every backend's status, and the recent
        audit entries. All three, because a screen that shows only the
        active backend cannot answer "why is my order not going anywhere",
        which is the question the screen exists for.
        """
        from execution import selector

        state = selector.status()
        state["attempts"] = selector.recent_attempts(limit=40)
        state["audit_file"] = str(
            (__import__("pathlib").Path(__file__).resolve().parent
             / "storage" / "orders")
        )

        return state

    def _select_backend(self, body):
        """
        Switch the execution destination.

        Refused rather than warned about when the requested backend cannot
        be verified, so the dashboard never displays "MT5" while sitting
        on an account that cannot trade.
        """
        from execution import selector
        from execution.contract import ExecutionError, LiveTradingBlocked

        try:
            return selector.select(body.get("backend"))

        except LiveTradingBlocked as blocked:
            # 403 rather than 400: this is a refusal, not a malformed
            # request, and the client treats it differently.
            return {
                "ok": False,
                "error": "BLOCKED",
                "code": blocked.code,
                "reason": blocked.reason,
                "detail": blocked.detail,
                "backend": selector.current(),
            }

        except ExecutionError as error:
            return {
                "ok": False,
                "error": error.code,
                "reason": error.reason,
                "backend": selector.current(),
            }

    def _execution_place(self, body):
        """
        Place one order through the execution contract.

        Validation of the order itself lives in the backend, because that
        is where the broker's real limits are known. The arm gate lives
        here, because it governs whether the dashboard may trade at all,
        independently of which backend is selected.
        """
        from execution import selector
        from execution.contract import (
            OrderRequest, ExecutionError, LiveTradingBlocked,
        )

        canonical = body.get("instrument") or body.get("canonical")
        direction = body.get("direction")

        # Which backend the order would go to.
        #
        # A caller may name one explicitly. That used to be accepted
        # and then ignored - the order went wherever was currently
        # selected, so a request naming "mt5" while the dashboard sat
        # on paper was quietly filled on paper and the caller had no
        # way to tell. Passing it through to the selector means the
        # request either routes as asked or is refused by
        # selector.backend(), which raises for MT5 while MT5_ENABLED
        # is off. Either way the answer is truthful.
        backend = None
        try:
            backend = selector.current()
        except Exception:
            backend = None

        requested = body.get("backend")
        if requested:
            backend = str(requested).strip().lower()

        if not canonical:
            return {
                "ok": False,
                "backend": backend,
                "reason": "No instrument supplied.",
            }

        if not direction:
            return {
                "ok": False,
                "backend": backend,
                "reason": "No direction supplied. Use BUY or SELL.",
            }

        # TRADING_ENABLED governs the whole dashboard's ability to place
        # an order, on either backend. It is a separate decision from
        # MT5_ENABLED, which only governs whether MT5 is an option.
        if not config.TRADING_ENABLED:
            return {
                "ok": False,
                "backend": backend,
                "reason": (
                    "TRADING_ENABLED is False in config.py, so the "
                    "dashboard will not place any order. That is the "
                    "default, deliberately. Set it True and restart."
                ),
            }

        try:
            request = OrderRequest(
                canonical=canonical,
                direction=str(direction).upper(),
                lots=body.get("lots") or 0,
                stop_loss=body.get("stop_loss"),
                take_profit=body.get("take_profit"),
                comment=body.get("comment") or config.MT5_COMMENT,
                magic=config.MT5_MAGIC,
                idempotency_key=body.get("idempotency_key"),
            )

            result = selector.place(request, backend_name=backend)

        except ExecutionError as error:
            return {"ok": False, "reason": error.reason, "code": error.code}

        except LiveTradingBlocked as blocked:
            return {
                "ok": False, "reason": blocked.reason, "code": blocked.code,
            }

        payload = result.to_dict()

        # The account block travels with every order result. A screen
        # showing a filled order must be able to say where it filled.
        try:
            payload["account_state"] = selector.account()
        except Exception:
            payload["account_state"] = None

        return payload

    def _execution_close(self, body):
        from execution import selector
        from execution.contract import ExecutionError, LiveTradingBlocked

        ticket = body.get("ticket")

        if not ticket:
            return {"ok": False, "reason": "No ticket supplied."}

        # Deliberately NOT gated on TRADING_ENABLED.
        #
        # Arming controls OPENING risk. It must never control REDUCING
        # it. This gate used to sit here, which meant that pressing the
        # kill switch - the safest thing to do when something looks
        # wrong - locked the user out of closing the position that the
        # bot had already opened. Being unable to reduce exposure is
        # strictly more dangerous than being unable to increase it.
        #
        # The backend still refuses a live route when MT5_ENABLED is
        # off, so nothing here can reach a broker.

        try:
            result = selector.close(
                int(ticket), reason=body.get("reason", "MANUAL")
            )

        except ExecutionError as error:
            return {"ok": False, "reason": error.reason, "code": error.code}

        except LiveTradingBlocked as blocked:
            return {"ok": False, "reason": blocked.reason, "code": blocked.code}

        return result.to_dict()

    def _execution_close_all(self, body):
        from execution import selector
        from execution.contract import ExecutionError, LiveTradingBlocked

        # MICRO_20 has no CLOSE ALL, on either route. See the guard on
        # /api/control/close-all for why this is enforced here and not
        # only by hiding the button.
        try:
            import micro20 as _micro20

            blocked = _micro20.close_all_blocked()
        except Exception:
            blocked = False

        if blocked:
            return {
                "ok": False,
                "code": "CLOSE_ALL_BLOCKED",
                "reason": (
                    "MICRO_20 has no CLOSE ALL. Close individual "
                    "positions instead."
                ),
            }

        # Not gated on TRADING_ENABLED, for the same reason close() is not:
        # the kill switch must not be able to strand open exposure.
        # This gate existed only on the close-all route, which made the
        # behaviour inconsistent - close-all worked while disarmed and
        # close-one did not.

        try:
            return selector.close_all_by_symbol(
                reason=body.get("reason", "CLOSE ALL")
            )

        except ExecutionError as error:
            return {"ok": False, "reason": error.reason, "code": error.code}

        except LiveTradingBlocked as blocked:
            return {"ok": False, "reason": blocked.reason, "code": blocked.code}

    def _mig_chat(self, body):
        """
        Answer one message. The ONLY action this process will take on MiG's
        word is pause or resume, and only after an explicit confirmation.

        Order matters:
          1. build the snapshot the reply is derived from
          2. ask mig.chat for a reply - it has no I/O and no engine access
          3. if and only if that reply carries an `execute` from a valid,
             unused, unexpired token, call mig.actions.perform with exactly
             two callbacks
          4. log the action, then append what ACTUALLY happened, read back
             from the engine, rather than what was requested

        A message can never open, close or modify anything: there is no
        branch here that reaches a broker, config, a gate or a file other
        than the action log.
        """
        text = str(body.get("message") or "").strip()

        if not text:
            self._json({
                "ok": False,
                "say": "Say something and I will answer. I can't guess at an "
                       "empty message.",
                "intent": "unknown",
                "refused": True,
            }, 400)
            return

        status = _mig_snapshot()
        reply = mig_chat.respond(text, status, pending=_MIG_PENDING)

        execute = reply.get("execute")

        if execute:
            action = (execute or {}).get("action")
            before = {"entries_enabled": status.get("entries_enabled")}

            if action == "manual_order":
                # Chat manual order (owner-approved): delegates to
                # the SAME manual gates as the dashboard panel.
                # No confirmation token = never reaches here (the
                # execute dict only exists after a valid confirm).
                _params = (execute or {}).get("params") or {}

                def _place(p):
                    return manual_engine.place_order_mt5(
                        canonical=p.get("canonical"),
                        direction=p.get("direction"),
                        lots=p.get("lots"),
                        stop_loss=p.get("stop_loss"),
                        take_profit=p.get("take_profit"))

                outcome = mig_actions.perform(
                    action,
                    pause=lambda: _apply_paper_trading(False),
                    resume=lambda: _apply_paper_trading(True),
                    place=_place,
                    params=_params,
                )
                after_status = _mig_snapshot()
                result = outcome.get("result") or {}

                mig_audit.record(
                    action, result if isinstance(result, dict) else {},
                    before=before,
                    after={"entries_enabled":
                           after_status.get("entries_enabled")},
                )

                if isinstance(result, dict) and result.get("ok"):
                    reply["say"] = (
                        "%s Placed ticket %s: %s %s lot(s) at %s, "
                        "stop %s, target %s."
                        % (reply.get("say", "").strip(),
                           result.get("ticket"), result.get("direction"),
                           result.get("lots"), result.get("entry"),
                           result.get("stop_loss"),
                           result.get("take_profit")))
                    reply["ok"] = True
                elif isinstance(result, dict) and (
                        result.get("needs_confirmation")
                        or result.get("needs_stop_proposal")):
                    reply["say"] = (
                        "%s Manual gate needs confirmation in the "
                        "dashboard manual panel: %s"
                        % (reply.get("say", "").strip(),
                           result.get("reason") or "see panel"))
                    reply["ok"] = False
                else:
                    reply["say"] = "%s %s Fix: adjust the order "
                    "(explicit stop/target, valid lots) or use the "
                    "dashboard manual panel." % (
                        reply.get("say", "").strip(),
                        outcome.get("reason") or result.get("reason")
                        or "Nothing was sent.")
                    reply["ok"] = False
                reply["manual_result"] = result \
                    if isinstance(result, dict) else None
                reply["entries_enabled"] = after_status.get(
                    "entries_enabled")
                reply["state"] = after_status.get("state")
                status = after_status
            else:
                outcome = mig_actions.perform(
                    action,
                    pause=lambda: _apply_paper_trading(False),
                    resume=lambda: _apply_paper_trading(True),
                )

                after_status = _mig_snapshot()

                mig_audit.record(
                    action,
                    outcome.get("result") or {},
                    before=before,
                    after={"entries_enabled": after_status.get("entries_enabled")},
                )

                result = outcome.get("result") or {}

                if outcome.get("ok") and isinstance(result, dict):
                    reply["say"] = "%s Entries are now %s." % (
                        reply.get("say", "").strip(),
                        "ON" if result.get("enabled") else "OFF",
                    )
                    reply["ok"] = bool(result.get("ok"))
                    reply["entries_enabled"] = after_status.get(
                        "entries_enabled")
                    reply["state"] = after_status.get("state")
                    reply["handed_over_count"] = result.get(
                        "handed_over_count", 0)
                else:
                    # The action reached mig.actions and was refused there, or
                    # the switch failed. Say which, never assume success.
                    reply["say"] = "%s %s" % (
                        reply.get("say", "").strip(),
                        outcome.get("reason") or result.get("reason")
                        or "Nothing changed.",
                    )
                    reply["ok"] = False

                status = after_status

        reply["heartbeat"] = mig_status.heartbeat(status)
        reply["status"] = {
            "entries_enabled": status.get("entries_enabled"),
            "open_count": status.get("open_count"),
            "state": status.get("state"),
            "can_reach_broker": status.get("can_reach_broker"),
            "last_scan": status.get("last_scan"),
        }

        self._json(reply)

    def _manual_order(self, body):
            """
            Place a manual position from the dashboard.

            Every check lives in core/manual.py rather than here, because
            the same rules have to hold whether an order arrives over HTTP
            or from somewhere else in the process. This method only
            unpacks the request.
            """
            canonical = body.get("instrument") or body.get("canonical")

            if not canonical:
                return {
                    "ok": False,
                    "reason": "No instrument supplied.",
                }

            direction = body.get("direction")

            if not direction:
                return {
                    "ok": False,
                    "reason": "No direction supplied. Use BUY or SELL.",
                }

            direction = str(direction).upper()
            canonical = str(canonical).upper()

            # ---- Confirmation second pass (token redeem) ---------
            token = body.get("confirm_token")

            if token:
                params, error = _manual_pending_take(token)

                if error:
                    return {
                        "ok": False, "reason": error,
                        "expired": "expired" in error.lower(),
                    }

                if params.get("kind") == "market_closed_offer":
                    choice = str(body.get("choice") or "pending").lower()

                    if choice == "alert":
                        alert = {
                            "canonical": params.get("canonical"),
                            "direction": params.get("direction"),
                            "created_at": time.time(),
                        }
                        _MANUAL_ALERTS.append(alert)
                        return {
                            "ok": True, "alert": True,
                            "reason": (
                                "Alert stored. MiG will surface it "
                                "in the manual panel when the market "
                                "reopens; nothing was placed."),
                        }

                    return manual_engine.place_pending_mt5(
                        canonical=params.get("canonical"),
                        direction=params.get("direction"),
                        lots=params.get("lots"),
                        price=params.get("price_at_proposal"),
                        stop_loss=params.get("stop_loss"),
                        take_profit=params.get("take_profit"),
                    )

                view = ((get_scanner().results or {}).get(canonical) or {}).get("view")
                return manual_engine.place_order_mt5(
                    canonical=params.get("canonical") or canonical,
                    direction=params.get("direction") or direction,
                    lots=params.get("lots"),
                    stop_loss=params.get("stop_loss"),
                    take_profit=params.get("take_profit"),
                    confirmed=params,
                    view=view,
                )

            # ---- First pass: MT5 demo for routed symbols, paper --
            # ---- otherwise or when explicitly requested ------------
            venue = str(body.get("venue") or "").lower()

            try:
                from execution.mt5_autopilot import route_canonicals

                routed = canonical in route_canonicals()
            except Exception:
                routed = False

            if venue != "paper" and (venue == "mt5" or routed):
                analysis = (get_scanner().results or {}).get(canonical) or {}
                result = manual_engine.place_order_mt5(
                    canonical=canonical,
                    direction=direction,
                    lots=body.get("lots"),
                    stop_loss=body.get("stop_loss"),
                    take_profit=body.get("take_profit"),
                    view=analysis.get("view"),
                )

                if result.get("needs_confirmation"):
                    proposal = result.get("proposal") or {}
                    params = {
                        "kind": result.get("kind"),
                        "canonical": canonical,
                        "direction": direction,
                        "lots": proposal.get("lots", body.get("lots")),
                        "stop_loss": proposal.get(
                            "stop_loss", body.get("stop_loss")),
                        "take_profit": proposal.get(
                            "take_profit", body.get("take_profit")),
                        "price_at_proposal": proposal.get(
                            "price_at_proposal"),
                        "atr": proposal.get("atr"),
                        "soft_reasons": result.get("soft_reasons"),
                    }
                    result["confirm_token"] = _manual_pending_create(params)
                    result["expires_in_seconds"] = (
                        _MANUAL_CONFIRM_TTL_SECONDS)

                return result

            return manual_engine.place_order(
                canonical=canonical,
                direction=direction,
                lots=body.get("lots"),
                stop_loss=body.get("stop_loss"),
            take_profit=body.get("take_profit"),
            stop_pips=body.get("stop_pips"),
            note=body.get("note", "MANUAL"),
            use_risk_sizing=bool(body.get("risk_sizing", True)),
        )

    def _ideas(self):
            """
            The trade ideas shortlist, built from the last scan.

            Reuses the scanner's cached results rather than refetching. An
            ideas endpoint that triggered fourteen fresh analyses on every
            poll would hold the fetch lock long enough to break the chart,
            which is exactly what went wrong earlier in this project.
            """
            scanner = get_scanner()
            results = scanner.results or {}

            if not results:
                return {
                    "ideas": [],
                    "everything": [],
                    "note": (
                        "No analysis yet. Run a scan from the Bot Control "
                        "screen, or wait for the scanner loop to tick."
                    ),
                }

            analyses = [
                a for a in results.values() if a and not a.get("error")
            ]

            shortlist, everything = idea_engine.best(analyses, limit=6)

            return {
                "ideas": shortlist,
                "everything": everything,
                "scanned": len(analyses),
                "actionable": sum(1 for i in everything if i["actionable"]),
                "note": (
                    "Entries are stated as conditions, not promises. A buy "
                    "above a level means if price reaches it, and the stop is "
                    "where the idea is proven wrong."
                ),
            }

    def _news_v2(self):
            """
            Stage A news: structured records from official sources only.

            The refresh is non-blocking. `ensure_fresh` starts one
            background fetch if the snapshot is stale and returns the
            snapshot that exists now; polling this endpoint fills it in.
            A feed outage is reported, never raised, and never changes
            what the bot is allowed to do.
            """
            try:
                import news as news_layer

                news_layer.ensure_fresh()

                payload = news_layer.status()

                # This endpoint is for display, so it also carries the
                # inert published text. MiG and the gate do not read it
                # from the status summary.
                payload["headlines"] = news_layer.headlines(limit=12)

                try:
                    from data import calendar as economic_calendar

                    payload["calendar"] = economic_calendar.fomc_coverage()

                except Exception:
                    payload["calendar"] = None

                payload["paper_only"] = True
                payload["mt5_enabled"] = bool(
                    getattr(config, "MT5_ENABLED", False))
                payload["allow_live_account"] = bool(
                    getattr(config, "ALLOW_LIVE_ACCOUNT", False))

                return payload

            except Exception as error:
                return {
                    "status": "NEWS_FEED_DOWN",
                    "as_of": None,
                    "sources": {},
                    "next": [],
                    "headlines": [],
                    "would_block": None,
                    "warning": "The news layer could not be read: %s" % error,
                    "blocks_trading": False,
                    "paper_only": True,
                }

    def _news(self):
            """The economic calendar and whether it is gating anything."""
            from data import news

            report = news.report()

            # What is gating right now. USD is used because every default
            # instrument is dollar-quoted or dollar-linked, so a USD release
            # is the one that matters most broadly. The per-instrument
            # currency filter still applies where an individual idea is built.
            try:
                report["gate"] = news.risk_state(
                    ["USD"], tuning_engine.news_window()
                )

            except Exception:
                report["gate"] = None

            report["window_minutes"] = tuning_engine.news_window()

            return report

    def _platforms(self):
            """
            Every data source the bot can use, and what it is currently
            using.

            Answering "which platform am I on and why" in one place, because
            a delayed feed presented the same way as a live one is how a
            fifteen minute old price ends up being traded as if it were
            current.
            """
            from providers import resolver

            status = resolver.provider_status()

            available = [
                {
                    "key": "binance",
                    "name": "Binance",
                    "kind": "Exchange",
                    "key_required": False,
                    "realtime": True,
                    "covers": "BTC, ETH and other crypto",
                    "delay": "None. Public websocket and REST.",
                    "note": (
                        "Free, no account, no API key. The only genuinely "
                        "realtime source in the default setup."
                    ),
                },
                {
                    "key": "yahoo",
                    "name": "Yahoo Finance",
                    "kind": "Aggregator",
                    "key_required": False,
                    "realtime": False,
                    "covers": "FX, metals, indices, stocks",
                    "delay": "About 15 minutes on most instruments",
                    "note": (
                        "Free and keyless, but delayed. Adequate for analysis "
                        "and backtesting. Not adequate for live trading, "
                        "because you cannot trade a fifteen minute old price "
                        "and manage the risk that comes with it."
                    ),
                },
                {
                    "key": "mt5",
                    "name": "MetaTrader 5",
                    "kind": "Broker terminal",
                    "key_required": False,
                    "realtime": True,
                    "covers": "Whatever your broker offers",
                    "delay": "None. Tick data from the terminal.",
                    "note": (
                        "Broker-agnostic: the bot discovers symbols at runtime "
                        "rather than assuming any broker's naming. This is the "
                        "only source that should be used with real money, "
                        "because it is the only one that can actually place "
                        "and manage a real order."
                    ),
                },
                {
                    "key": "csv",
                    "name": "CSV files",
                    "kind": "File",
                    "key_required": False,
                    "realtime": False,
                    "covers": "Whatever you supply",
                    "delay": "None. As supplied.",
                    "note": "For backtesting against history you already hold.",
                },
            ]

            # provider_status() nests per-provider detail under
            # "providers" and has no top-level "mt5_connected" key,
            # so reading one reported "not connected" on an account
            # that was connected and actively trading.
            _providers = status.get("providers") or {}

            connected = bool(
                (_providers.get("mt5") or {}).get("available")
            )

            return {
                "available": available,
                "status": status,
                "active": status.get("active", status),
                "connected": connected,
                "recommendation": (
                    "Yahoo data is delayed about fifteen minutes. That is fine "
                    "for analysis and backtesting. Before trading real money, "
                    "connect a MetaTrader 5 terminal so orders are placed "
                    "against live prices by your own broker."
                    if not connected
                    else "MetaTrader 5 is connected. Orders can be placed "
                         "against live broker prices."
                ),
            }

    def _tuning(self):
            """
            Runtime tunables, and the values actually in force.

            Both are reported. The stored value is what you set; the active
            value is what the filters are using. If they ever disagree, that
            is a bug worth seeing immediately.
            """
            report = tuning_engine.report()

            report["active"] = {
                "MAX_SPREAD_PIPS": dict(config.MAX_SPREAD_PIPS),
                "MIN_SIGNAL_SCORE": config.MIN_SIGNAL_SCORE,
                "news_window_minutes": tuning_engine.news_window(),
            }

            return report

    def _mql(self, canonical):
            """Generated MQL5 source for one instrument."""
            from ai import mql

            if canonical not in config.INSTRUMENTS:
                return {
                    "error": (
                        f"{canonical} is not a configured instrument. "
                        f"Available: {', '.join(config.INSTRUMENTS)}."
                    ),
                }

            return mql.generate(canonical)

    def _settings(self):
            return {
                "account_mode": config.ACCOUNT_MODE,
                "trading_enabled": config.TRADING_ENABLED,
                "dry_run": config.DRY_RUN,
                "allow_live_account": config.ALLOW_LIVE_ACCOUNT,
                # Reported so the dashboard can state that contest
                # trading is blocked rather than leaving it to be
                # assumed. The setting exists in config and gates the
                # platform layer; it was simply never sent, so the page
                # could neither show it nor prove it.
                "allow_contest_account": config.ALLOW_CONTEST_ACCOUNT,
                "provider_mode": config.PROVIDER_MODE,
                "risk": {
                    "risk_per_trade_percent": config.RISK_PER_TRADE_PERCENT,
                    "max_daily_loss_percent": config.MAX_DAILY_LOSS_PERCENT,
                    "max_consecutive_losses": config.MAX_CONSECUTIVE_LOSSES,
                    "max_open_positions": config.MAX_OPEN_POSITIONS,
                    "min_reward_risk": config.MIN_REWARD_RISK,
                    "min_signal_score": config.MIN_SIGNAL_SCORE,
                },
                "filters": {
                    "max_spread_pips": config.MAX_SPREAD_PIPS,
                    "min_minutes_to_close": config.MIN_MINUTES_TO_SESSION_CLOSE,
                    "cooldown_minutes": config.COOLDOWN_MINUTES_AFTER_CLOSE,
                },
                "paper": {
                    "starting_balance": config.PAPER_STARTING_BALANCE,
                    "currency": config.PAPER_CURRENCY,
                    "slippage_pips": config.PAPER_SLIPPAGE_PIPS,
                },
                "scanner": {
                    # The heartbeat interval - what the market is
                    # CHECKED at.
                    "interval": config.SCAN_INTERVAL_SECONDS,
                    # The floor between full multi-timeframe passes.
                    # These are different numbers now, and reporting
                    # only the first would claim the bot re-analyses
                    # every instrument three seconds, which it does
                    # not and should not.
                    "heavy_min_interval": (
                        config.SCAN_HEAVY_MIN_INTERVAL_SECONDS
                    ),
                    "tick_move_pips": config.SCAN_TICK_MOVE_PIPS,
                    "in_scan": bool(
                        getattr(get_scanner(), "_in_scan", False)
                    ),
                    "missed_intervals": getattr(
                        get_scanner(), "missed_intervals", 0
                    ),
                    "last_tick": getattr(
                        get_scanner(), "last_tick", None
                    ),
                    "timeframes": config.SCAN_TIMEFRAMES,
                    "roles": config.TF_ROLES,
                },
                "ai": {
                    "enabled": config.AI_ENABLED,
                    "mode": config.AI_MODE,
                    "veto_weight": config.AI_VETO_WEIGHT,

                    # Provider detail comes from the analyst, which
                    # knows about both providers and the fallback
                    # order. Reporting only Gemini here said "no key"
                    # on a setup where OpenRouter was the one
                    # answering.
                    **analyst.provider_status(),
                },
            }

    def _admin(self):
            broker = get_broker()

            return {
                "app": config.APP_NAME,
                "version": config.APP_VERSION,
                "providers": resolver.provider_status(),
                "account": broker.summary(),
                "scanner": get_scanner().status(),
                "governor": get_governor().status(),
                "database": get_db().stats(),
                "database_path": str(config.DATABASE_PATH),
                "log_dir": str(config.LOG_DIR),
                "patterns_known": sum(
                    len(v) for v in catalogue().values()
                ),
                "instruments_enabled": len(config.enabled_instruments()),
                "frontend_built": (FRONTEND / "index.html").exists(),
                "python": _python_info(),

                # The Admin screen reads this endpoint, so provider
                # detail has to be here and not only in /api/settings.
                # A panel that silently reads as unconfigured is worse
                # than no panel: it looks like the AI is switched off
                # when it is answering every question.
                "ai": analyst.provider_status(),
            }

    def log_message(self, fmt, *args):
            # Per-request noise is suppressed. Errors surface in the UI.
            pass


def _forming_from(candles, quote):
    """
    The live bar, interpolated from the last close and the quote.

    There is no honest forming candle without a tick feed, so this is
    explicitly an estimate. Presenting it as real would be the same
    mistake as feeding it to the pattern engine as a confirmed bar.
    """
    if not candles:
        return None

    last = candles[-1]
    mid = (quote or {}).get("mid")

    if not mid:
        return None

    return {
        "time": last["time"],
        "open": last["close"],
        "high": max(last["close"], mid),
        "low": min(last["close"], mid),
        "close": mid,
        "estimated": True,
    }


def clear_candle_cache():
    """Drop the chart caches. Called after each scan."""
    with _cache_lock:
        _candle_cache.clear()
        _analysis_cache.clear()


def serialised(fn, *args, **kwargs):
    """
    Run an outbound provider call one at a time.

    The keyless public endpoints throttle per client rather than per
    key, so parallel requests from one dashboard queue behind each
    other and eventually fail. Serialising them costs a little
    latency and removes the failures entirely.

    The lock has a timeout on purpose. Held across a whole scanner
    pass this serialised every dashboard request behind a two-minute
    job, and the browser abandoned them after a few seconds. A
    request that cannot get the lock in time proceeds anyway rather
    than failing outright.
    """
    acquired = _fetch_lock.acquire(timeout=_FETCH_LOCK_TIMEOUT)

    try:
        return fn(*args, **kwargs)
    finally:
        if acquired:
            _fetch_lock.release()


def _journal():
    """
    The decision journal, for the dashboard and for review.

    Returns entries, exits and rejections, newest first, with the
    reason lists intact. The rejection records are the bulk of it and
    they are what make it reviewable: "EURUSD scored 12" is a fact
    about the engine, while a log of fills alone only records what
    happened.
    """
    from paper import journal
    from urllib.parse import parse_qs, urlparse

    query = parse_qs(urlparse(self.path).query)

    day = (query.get("day") or [None])[0]
    limit = (query.get("limit") or ["200"])[0]
    kind = (query.get("type") or [None])[0]

    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 200

    records = journal.read(day=day, limit=limit, kind=kind)

    records = list(reversed(records))

    return {
        "records": records,
        "summary": journal.summary(day),
    }


def _journal_summary():
    from paper import journal

    return journal.summary()


def _paper_performance():
    """Performance computed from the in-memory paper account."""
    from paper import metrics, simulator

    broker = get_broker()

    if not broker.closed:
        merged = simulator.report(None, None, [])

    else:
        merged = simulator.report(None, None, broker.closed)

    # Strategy results and hand closes are different populations. This
    # is reported beside the pooled figures, never folded into them.
    merged["by_close_cause"] = metrics.by_close_cause(broker.closed)

    return merged


def _external_session_stopped(events_path, interval=180):
    """
    Is the out-of-process session still writing?

    The heartbeat is the age of the log file, not the age of its last
    record, because a session that logged a refusal has just as much
    to say as one that traded. Compared against a fixed interval rather
    than the session's own setting, which the server cannot know.
    """
    # pathlib, because this module does not import os - it was written
    # against Path and adding an os import for two calls would have
    # left the file depending on both conventions at once.
    path = Path(events_path) if events_path else None

    if path is None or not path.exists():
        return True

    try:
        return (time.time() - path.stat().st_mtime) > interval
    except Exception:
        return True


def _external_paper_session():
    """
    State of the out-of-process paper session, from its own log.

    Read-only and self-contained: it touches no broker, no database and
    not get_broker().

    It exists because tools/paper_session.py runs in its own process
    with its own PaperBroker. _paper_activity() reads the singleton, so
    an external session's positions were invisible on the dashboard
    while very much existing - a session that looked idle when it was
    running, which is the kind of gap that gets trusted.

    Every payload carries `source` and `is_real_broker: False`, and
    reports `real_positions` as an explicit empty list. An absent field
    reads as "unknown"; an empty one reads as "none", and only the
    second is true.
    """
    log_dir = getattr(config, "LOG_DIR", None)

    events_path = trades_path = None
    if log_dir:
        events_path = Path(log_dir) / "paper_session_events.jsonl"
        trades_path = Path(log_dir) / "paper_session_trades.jsonl"

    def read_jsonl(path, limit=None):
        rows = []
        if path is None or not Path(path).exists():
            return rows
        try:
            with open(str(path), "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rows.append(json.loads(line))
                    except Exception:
                        # A half-written final line is expected when a
                        # session is stopped mid-write.
                        continue
        except Exception:
            return []
        return rows[-limit:] if limit else rows

    events = read_jsonl(events_path, 500)
    trades = read_jsonl(trades_path, 500)

    exits = {}
    for row in trades:
        if row.get("event") == "EXIT":
            exits[row.get("ticket")] = row

    entries = [t for t in trades if t.get("event") == "ENTRY"]
    open_positions = [e for e in entries if e.get("ticket") not in exits]
    closed = [
        {"entry": e, "exit": exits[e["ticket"]]}
        for e in entries if e.get("ticket") in exits
    ]

    last = events[-1] if events else {}

    return {
        "source": "external paper session",
        "is_real_broker": False,
        "real_positions": [],
        "running": bool(events) and not _external_session_stopped(events_path),
        "events_path": events_path,
        "trades_path": trades_path,
        "last_pass": last,
        "open_positions": open_positions,
        "closed": closed,
        "counts": {
            "passes_logged": len(events),
            "signals": len([e for e in events if e.get("ok")]),
            "entries": len(entries),
            "closed": len(closed),
            "open": len(open_positions),
            "halted_passes": len([e for e in events
                                  if e.get("entries_halted")]),
            "errors": len([e for e in events
                           if e.get("event") == "ERROR"]),
        },
        "balance": last.get("balance"),
        "equity": last.get("equity"),
        "first_pass": events[0].get("at") if events else None,
        "last_pass_at": last.get("at"),
    }


# ============================================================
# WHO CLOSED A PAPER TRADE
# ============================================================
#
# `source` on an activity row answers "may this be counted as a
# strategy result?" It used to be inferred from whether the pattern
# list contained a name with MANUAL in it. That is a property of how
# the trade was OPENED, not how it was CLOSED, and the ledger has
# carried the real answer since `closed_by` was added to the broker:
# a CLOSE ALL writes `closed_by=operator` while every pattern name
# stays a strategy pattern.
#
# On 2026-10-27 the old inference counted 38 operator closes as bot
# trades, `manual_closed` read 0, and the activity panel showed a 67%
# win rate for a book a person had flattened 38 times.
#
# The classifier reads the closer first, keeps a reason list for rows
# that carry no closer at all, and only falls back to the old
# pattern-name test for rows that predate both.

_OPERATOR_CLOSE_REASONS = (
    "CLOSE ALL",
    "HUMAN CLOSE",
    "MANUAL",
    "MANUAL_CLOSE",
)

_STRATEGY_CLOSE_REASONS = ("STOP", "TARGET", "BASKET_PROFIT")

# Read at call time so a test can point it at a temp file. This is the
# same marker tools/autopilot_watch.py uses for the 50-trade count, so
# the dashboard and the watcher cannot disagree about where a run began.
_PAPER_RUN_MARKER = Path("storage/session_run.json")


def _paper_close_source(record):
    """'bot', 'manual' or 'unknown' for one closed-record dict."""

    closer = str(record.get("closed_by") or "").strip().lower()
    kind = str(record.get("close_kind") or "").strip().upper()
    reason = str(record.get("close_reason") or "").strip().upper()

    if closer == "operator" or kind == "MANUAL_CLOSE":
        return "manual"

    if reason in _OPERATOR_CLOSE_REASONS or reason.startswith("OPERATOR "):
        return "manual"

    if reason in _STRATEGY_CLOSE_REASONS:
        # `unknown` here is a stop restored while the server was down,
        # or a row written before the closer field existed. The fill
        # is still the strategy's exit.
        return "bot"

    if closer == "bot":
        return "bot"

    # Rows written before `closed_by` and `close_kind` existed. The
    # old test was wrong far more often than right, but it is the only
    # signal left for these, and an unknown row is reported as unknown
    # rather than silently counted as a bot trade.
    if any(
        "MANUAL" in str(name or "").upper()
        for name in (record.get("pattern_names") or [])
    ):
        return "manual"

    return "unknown"


def _paper_run_marker():
    """The run boundary tools/autopilot_watch.py wrote, or {}."""
    try:
        marker = json.loads(
            _PAPER_RUN_MARKER.read_text(encoding="utf-8")
        )
    except Exception:
        return {}
    return marker if isinstance(marker, dict) else {}


def _in_paper_run(record, marker):
    """
    Is this close part of the run the marker describes?

    Tickets are monotonic, so the first ticket of the run is the
    boundary the operator can see in the list. `started_at` is the
    fallback for a marker written before any ticket existed.
    """
    first_ticket = marker.get("first_ticket")
    if first_ticket is not None:
        try:
            return int(record.get("ticket") or 0) >= int(first_ticket)
        except (TypeError, ValueError):
            pass

    started_at = marker.get("started_at")
    if started_at is not None:
        try:
            return float(record.get("closed_at") or 0) >= float(started_at)
        except (TypeError, ValueError):
            pass

    return False


def _paper_activity():
    """
    The bot's trading record: what it opened, and what it closed.

    Sourced from the broker rather than the database, deliberately.
    The database rows are written after a position opens and after it
    closes, but they carry the signal metadata only for the open, and
    they are written by a path that swallows its own errors. The
    broker holds both in one structure and is the thing the dashboard
    is already reading for the account header, so this cannot
    disagree with the balance on screen.

    `autopilot` decides whether a position was the bot's own doing or
    one placed by hand from the Trade screen. Both are listed, and the
    source is named on each row, because a manual EURJPY sell sitting
    in the same list as the bot's trades will otherwise look like a
    strategy result when it is not one.

    For a closed trade the closer matters more than the opener: a bot
    trade flattened with CLOSE ALL is an operator exit, not a strategy
    result. `_paper_close_source` reads `closed_by`/`close_kind` and
    the summary keeps operator closes out of the win rate, net and
    profit factor. `run_manual_closed` counts them inside the current
    run so a contaminated run is visible on the dashboard instead of
    having to be reconstructed from the ledger later.
    """
    broker = get_broker()
    autopilot = get_autopilot()

    opened = []

    for position in broker.open_positions():
        spec = config.INSTRUMENTS.get(position.canonical, {})

        # unrealised(), not position.profit. The latter is only ever
        # written when a position closes, so it reads 0.00 for every
        # open position. Showing "+0.00" next to a live position that
        # is down $38 is worse than showing nothing: it reads as
        # "not yet", when the money is already gone. The header's
        # floating figure is the truth and this column has to agree
        # with it.
        floating = position.unrealised()

        opened.append({
            "ticket": position.ticket,
            "canonical": position.canonical,
            "label": spec.get("label", position.canonical),
            "group": spec.get("group"),
            "direction": position.direction,
            "lots": position.lots,
            "entry": position.entry,
            "current": position.current,
            "stop_loss": position.stop_loss,
            "take_profit": position.take_profit,
            "profit": round(floating, 2),
            "profit_pips": round(position.pips(), 1),
            "r_multiple": position.r_multiple(),
            "mfe": round(position.max_favourable, 1),
            "mae": round(position.max_adverse, 1),
            "patterns": position.pattern_names or [],
            "opened_at": position.opened_at,
            "state": "OPEN",
            # An open position has not been closed, so there is no
            # `closed_by` yet. `origin` is the field the broker and the
            # handover path actually maintain; the pattern-name test is
            # kept only for records restored from before it existed.
            "source": (
                "manual"
                if getattr(position, "origin", "bot") == "manual"
                or any(
                    "MANUAL" in str(name or "").upper()
                    for name in (position.pattern_names or [])
                )
                else "bot"
            ),
        })

    closed = []

    for record in reversed(broker.closed):
        spec = config.INSTRUMENTS.get(record.get("canonical"), {})

        closed.append({
            "ticket": record.get("ticket"),
            "canonical": record.get("canonical"),
            "label": spec.get("label", record.get("canonical")),
            "group": spec.get("group"),
            "direction": record.get("direction"),
            "lots": record.get("lots"),
            "entry": record.get("entry"),
            "exit": record.get("current"),
            "stop_loss": record.get("stop_loss"),
            "take_profit": record.get("take_profit"),
            "profit": record.get("profit"),
            "profit_pips": record.get("profit_pips"),
            "r_multiple": record.get("r_multiple"),
            "mfe": record.get("mfe"),
            "mae": record.get("mae"),
            "patterns": record.get("pattern_names") or [],
            "opened_at": record.get("opened_at"),
            "closed_at": record.get("closed_at"),
            "duration_seconds": record.get("duration_seconds"),
            "reason": record.get("close_reason"),
            "state": "CLOSED",
            # WHO ended it, carried through so the row explains itself
            # without re-deriving the rule from the free-text reason.
            "closed_by": record.get("closed_by"),
            "close_kind": record.get("close_kind"),
            "source": _paper_close_source(record),
        })

    bot_closed = [r for r in closed if r["source"] == "bot"]
    manual_closed = [r for r in closed if r["source"] == "manual"]
    unknown_closed = [r for r in closed if r["source"] == "unknown"]
    wins = [r for r in bot_closed if (r["profit"] or 0) > 0]
    losses = [r for r in bot_closed if (r["profit"] or 0) < 0]

    # The run boundary. One counter per run, because a lifetime total
    # cannot answer "is THIS sample contaminated?" - 34 pre-run closes
    # would swamp a run that took ten trades.
    marker = _paper_run_marker()
    run_closed = [r for r in closed if _in_paper_run(r, marker)]
    run_bot = [r for r in run_closed if r["source"] == "bot"]
    run_manual = [r for r in run_closed if r["source"] == "manual"]

    return {
        "open": opened,
        "closed": closed,
        "summary": {
            "open_count": len(opened),
            "closed_count": len(closed),
            "bot_closed": len(bot_closed),
            "manual_closed": len(manual_closed),
            "unknown_closed": len(unknown_closed),
            # Per-run contamination, beside the lifetime counts.
            "run_label": marker.get("run_label"),
            "run_first_ticket": marker.get("first_ticket"),
            "run_started_at": marker.get("started_at"),
            "run_closed": len(run_closed),
            "run_bot_closed": len(run_bot),
            "run_manual_closed": len(run_manual),
            "contaminated": bool(run_manual),
            "wins": len(wins),
            "losses": len(losses),
            "breakeven": len(bot_closed) - len(wins) - len(losses),
            "win_rate": (
                round(100.0 * len(wins) / len(bot_closed), 1)
                if bot_closed else None
            ),
            "net": round(sum(r["profit"] or 0 for r in bot_closed), 2),
            "gross_win": round(
                sum(r["profit"] for r in wins), 2
            ),
            "gross_loss": round(
                sum(r["profit"] for r in losses), 2
            ),
            "balance": round(broker.balance, 2),
            "equity": broker.equity(),
            "floating": broker.floating_profit(),
        },
        "note": (
            "Bot rows are trades the autopilot opened and resolved "
            "itself. Manual rows were ended by a person - a close "
            "button, CLOSE ALL, or a hand-placed order - and are kept "
            "out of the win rate, net and profit factor, because an "
            "operator exit is a decision about the trade, not a result "
            "of the strategy. summary.run_manual_closed counts those "
            "closes inside the current run."
        ),
        "autopilot": {
            "enabled": autopilot.enabled,
            "state": autopilot.state,
            "label": autopilot.paper_trading_label(),
            "detail": autopilot.status_detail,
            # None means the gate is disabled. Passing the raw value
            # through made the frontend print "20.0" against a config
            # that no longer held a threshold at all, because this
            # process had resurrected a persisted value at import.
            "threshold": config.MIN_SIGNAL_SCORE,
            "threshold_label": (
                "DISABLED"
                if config.MIN_SIGNAL_SCORE is None
                else str(config.MIN_SIGNAL_SCORE)
            ),
            # Named explicitly so this panel cannot be mistaken for the
            # external paper session, which is a separate process with
            # its own positions.
            "scope": "internal autopilot only",
        },
    }


def _python_info():
    import sys

    return {
        "version": sys.version.split()[0],
        "executable": sys.executable,
    }


# ============================================================
# SERVER
# ============================================================

class ThreadedServer(socketserver.ThreadingMixIn, HTTPServer):
    """
    Threaded HTTP server.

    The stdlib default is single-threaded: one slow request blocks
    every other connection until it finishes. Analysis of fourteen
    instruments takes several seconds, so opening the Analyzer while
    the dashboard polled the header produced ERR_EMPTY_RESPONSE and
    an empty page, because the browser gave up waiting.

    daemon_threads means a hung request cannot keep the process
    alive on shutdown.
    """

    daemon_threads = True
    allow_reuse_address = True


def serve(host=None, port=None):
    """
    Start the API and dashboard. Blocking.
    """
    host = host or config.API_HOST
    port = port or config.API_PORT

    print()
    print("=" * 64)
    print(f"              {config.APP_NAME}  v{config.APP_VERSION}")
    print("=" * 64)
    print()
    # ARMED only when a broker order is genuinely possible. Printing it
    # whenever the in-process switch was on made a paper-only setup
    # look armed, which is the opposite of what the reader needs.
    _can_reach_broker = bool(
        config.MT5_ENABLED and config.ALLOW_LIVE_ACCOUNT
    )

    if _can_reach_broker:
        _trading_state = "ARMED"
    elif not config.MT5_ENABLED:
        _trading_state = "SAFE - MT5 DISABLED"
    else:
        _trading_state = "DISARMED - live not permitted"

    print(f"  Dashboard   http://{host}:{port}")
    print(f"  Account     {config.ACCOUNT_MODE}")
    print(f"  Trading     {_trading_state}")
    print(f"  Dry run     {'ON' if config.DRY_RUN else 'OFF'}")
    if not config.MT5_ENABLED:
        print("  Mode        PAPER MODE - MT5 DISABLED - "
              "No real orders possible")
    print(f"  Risk/trade  {config.RISK_PER_TRADE_PERCENT}%")
    print(f"  Providers   {config.PROVIDER_MODE}")
    # Name the provider that will actually answer. Reporting Gemini
    # alone printed "no key" on a working setup where OpenRouter was
    # the one being called.
    _ai = analyst.provider_status()

    if not (_ai["openrouter"]["configured"] or _ai["gemini"]["configured"]):
        print("  AI          no key (bot works without it)")
    else:
        print(f"  AI          {_ai['primary']}"
              f" -> {_ai['openrouter']['model']}"
              f"{'' if _ai['gemini']['configured'] else '  (no fallback)'}")
        print(f"  AI power    veto {_ai.get('veto_weight')} (0 = commentary only)")
    print()
    print("=" * 64)
    print()

    if not (FRONTEND / "index.html").exists():
        print("  Frontend is not built. Run:")
        print("    cd frontend")
        print("    npm install")
        print("    npm run build")
        print()
        print("  The API will still respond, but no dashboard will load.")
        print()

    # Stage A news: one daemon thread, fetch-and-log only. It cannot
    # refuse, open or close anything. Owned by no gate.
    try:
        import news as news_layer

        news_layer.start_background()
        print("  News        background refresh ON (read-only, logs/news)")
    except Exception as error:
        print("  News        background refresh OFF (%s)" % error)

    # Signal feed: one daemon thread, read-only. It logs candlestick
    # events and may send Telegram for Strong M15/H1/H4 setups. It has
    # no route, no gate and no order path.
    try:
        if start_signal_feed():
            print("  Signals     candle feed ON (read-only, logs/signal_feed.jsonl)")
        else:
            print("  Signals     candle feed OFF (disabled or already running)")
    except Exception as error:
        print("  Signals     candle feed OFF (%s)" % error)

    # Tick/spread logger: one daemon thread, read-only quotes only.
    # Builds MiG's own spread history (by hour/weekday) for the
    # spread gate; zero-spread rows are flagged as anomalies.
    try:
        from data import tick_logger

        if tick_logger.start_background():
            print("  Ticks       spread logger ON (read-only, data/ticks/)")
        else:
            print("  Ticks       spread logger OFF (disabled or already running)")
    except Exception as error:
        print("  Ticks       spread logger OFF (%s)" % error)

    # Binance BTC futures extras (funding/OI/depth polls, research
    # data only - nothing gates or trades on these yet).
    try:
        from data import binance_extras

        if binance_extras.start_background():
            print("  BTC extras  funding/OI/depth polling ON "
                  "(read-only, data/btc_extras/)")
        else:
            print("  BTC extras  polling OFF (disabled or already running)")
    except Exception as error:
        print("  BTC extras  polling OFF (%s)" % error)

    # Reliability layer: startup self-test (report-only), the
    # external heartbeat monitor (dead-man's switch driver) and
    # the Telegram /status + /resume poller. All observe-first:
    # failures here are printed and the server still starts.
    try:
        from core.reliability import get_reliability

        _rel = get_reliability()
        _report = _run_selftest()
        print("  Self-test   %d passed, %d failed"
              % (_report.get("passed", 0), _report.get("failed", 0)))
        for _check in _report.get("checks") or []:
            print("    [%s] %-24s %s" % (
                "PASS" if _check["ok"] else "FAIL",
                _check["name"], _check["detail"]))

        def _scanner_status_fn():
            try:
                _st = _scanner_safe_status()
                return {"running": _st.get("running"),
                        "last_scan": _st.get("last_scan")}
            except Exception:
                return {}

        def _balance_fn():
            _book = _mt5_readonly_book()
            if _book.get("ok"):
                return (_book.get("account") or {}).get("balance")
            return None

        _rel.start_background(
            _scanner_status_fn, _sync_status, _balance_fn,
            live_pf_fn=_rel.live_pf)
        try:
            import os as _os_start

            _env_present = _os_start.path.exists(_os_start.path.join(
                _os_start.path.dirname(_os_start.path.abspath(__file__)),
                ".env"))
            if not _env_present:
                print("  .env       MISSING beside config.py — "
                      "Telegram OFF, Healthchecks OFF, MT5 "
                      "credential fallback OFF. Create .env "
                      "with TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID, "
                      "HEALTHCHECKS_PING_URL (gitignored secret).")
            else:
                print("  .env       present (Telegram %s, "
                      "Healthchecks %s)"
                      % ("ON" if _rel.alerter.configured else "OFF",
                         "ON" if _rel.pinger.configured else "OFF"))
            from core import power_guard as _power_start

            _power_now = _power_start.read_power_plan()
            if _power_now.get("warnings"):
                print("  Power      WARNING: %s"
                      % "; ".join(_power_now["warnings"]))
                print("             Fix: %s" % _power_now.get("steps"))
            else:
                print("  Power      OK (sleep Never; lid not "
                      "Sleep/Hibernate in active plan)")
        except Exception:
            pass
        print("  Reliability heartbeat monitor ON "
              "(dead-man's switch, %ss cycle%s)"
              % (getattr(config, "HEARTBEAT_INTERVAL_SECONDS", 60),
                 "" if _rel.pinger.configured
                 else "; Healthchecks URL not set - dormant"))
        _start_telegram_poller(_rel)
    except Exception as error:
        print("  Reliability OFF (%s)" % error)

    server = ThreadedServer((host, port), Handler)

    try:
        server.serve_forever()

    except KeyboardInterrupt:
        print("\nShutting down.")

    finally:
        server.server_close()
        get_db().close()
