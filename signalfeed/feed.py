"""
Signal feed - observer
======================

One pass over the last closed M5, M15, H1 and H4 candle:

  1. fetch candles through the normal read-only data layer
  2. detect the feed patterns on the last closed bar
  3. read the top-down context from completed higher timeframes
  4. label the event Info / Watch / Strong
  5. append it to logs/signal_feed.jsonl
  6. measure any follow-through that has since become due

Nothing here can open, close, size or refuse a trade. The package does
not import execution, risk, paper or the scanner, and a test proves
that by walking the import graph.

The observer is safe to call every minute. An event id includes the
instrument, timeframe, bar time, pattern and direction, and the store
remembers what it has already written, so the same closed bar is not
logged twice.
"""

import datetime as dt
import threading
import time

import config
from signalfeed import store, telegram
from signalfeed.context import (
    Context,
    TF_SECONDS,
    session_name,
    tier_for,
)
from signalfeed.detector import detect_closed_bar, talib_vote
from signalfeed.indicators import atr


_STATE = {}
_LOCK = threading.RLock()
_THREAD = None
_STOP = threading.Event()


def _fresh_state():
    return {
        "loaded": False,
        "seen": set(),
        "recent": [],
        "outcomes_seen": set(),
        "last_key": {},
        "last_any": None,
        "sent_today": 0,
        "sent_day": None,
        "last_run": None,
        "last_error": None,
    }


_STATE.update(_fresh_state())


def reset_state():
    """Clear in-memory state. Used by tests; does not touch the logs."""
    with _LOCK:
        _STATE.clear()
        _STATE.update(_fresh_state())


def _iso(epoch):
    return dt.datetime.fromtimestamp(
        float(epoch), dt.UTC
    ).isoformat().replace("+00:00", "Z")


def _parse_iso(value):
    if not value:
        return None

    try:
        return dt.datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )
    except Exception:
        return None


def _epoch(value):
    parsed = _parse_iso(value)
    return parsed.timestamp() if parsed else None


def _direction_name(direction):
    if direction > 0:
        return "BULL"
    if direction < 0:
        return "BEAR"
    return "NEUTRAL"


def _event_id(symbol, timeframe, bar_epoch, pattern, direction):
    return "%s:%s:%s:%s:%+d" % (
        symbol,
        timeframe,
        _iso(bar_epoch),
        pattern,
        int(direction),
    )


def _closed(bars, seconds, now_epoch):
    out = []

    for bar in bars or []:
        try:
            bar_time = int(bar["time"])
        except (KeyError, TypeError, ValueError):
            continue

        if bar_time + seconds <= float(now_epoch) + 1:
            out.append(bar)

    return out


def _default_fetcher(symbol, timeframe, count):
    from data import fetcher

    return fetcher.candles(symbol, timeframe, count)


def _load_state():
    if _STATE["loaded"]:
        return

    events = store.read_events(limit=5000)
    outcomes = store.read_outcomes()

    for event in events:
        event_id = event.get("event_id")

        if event_id:
            _STATE["seen"].add(event_id)

        _STATE["recent"].append(event)

        alert = event.get("alert") or {}

        if alert.get("sent"):
            key = (
                event.get("timeframe"),
                event.get("pattern"),
                event.get("direction_sign"),
            )
            bar_epoch = _epoch(event.get("bar_time"))

            if bar_epoch is not None:
                _STATE["last_key"][key] = max(
                    _STATE["last_key"].get(key, bar_epoch),
                    bar_epoch,
                )
                _STATE["last_any"] = max(
                    _STATE["last_any"] or bar_epoch,
                    bar_epoch,
                )

    for outcome in outcomes:
        event_id = outcome.get("event_id")
        horizon = outcome.get("horizon")

        if event_id is not None and horizon is not None:
            _STATE["outcomes_seen"].add((event_id, int(horizon)))

    _STATE["loaded"] = True


def _roll_day(now_dt):
    today = now_dt.date()

    if _STATE.get("sent_day") == today:
        return

    _STATE["sent_day"] = today
    _STATE["sent_today"] = sum(
        1 for event in _STATE["recent"]
        if (event.get("alert") or {}).get("sent") is True
        and (event.get("detected_at") or "")[:10] == today.isoformat()
    )


def _alert_decision(event):
    """
    (eligible, reason) for one event.

    Eligibility is about the event, not the sender. A configured token
    is the sender's problem; the event is still labelled with the
    reason it was not sent when the sender has nothing to send with.
    """
    if not bool(getattr(config, "SIGNAL_FEED_TELEGRAM_ENABLED", True)):
        return False, "telegram_disabled"

    if event.get("tier") not in tuple(
        getattr(config, "SIGNAL_FEED_ALERT_TIERS", ("Strong",))
    ):
        return False, "tier"

    if event.get("timeframe") not in tuple(
        getattr(config, "SIGNAL_FEED_ALERT_TIMEFRAMES", ("M15", "H1", "H4"))
    ):
        return False, "timeframe"

    if int(event.get("direction_sign") or 0) == 0:
        return False, "neutral"

    cap = int(getattr(config, "SIGNAL_FEED_DAILY_ALERT_CAP", 3))

    if _STATE["sent_today"] >= cap:
        return False, "daily_cap"

    bar_epoch = _epoch(event.get("bar_time"))

    if bar_epoch is None:
        return False, "bad_time"

    key = (
        event.get("timeframe"),
        event.get("pattern"),
        event.get("direction_sign"),
    )
    per_key_bars = int(getattr(config, "SIGNAL_FEED_PER_KEY_BARS", 4))
    cooldown_minutes = int(
        getattr(config, "SIGNAL_FEED_ALERT_COOLDOWN_MINUTES", 15)
    )
    seconds = TF_SECONDS.get(event.get("timeframe"), 0)

    previous = _STATE["last_key"].get(key)

    if previous is not None and bar_epoch - previous < per_key_bars * seconds:
        return False, "dedupe"

    if (
        _STATE["last_any"] is not None
        and bar_epoch - _STATE["last_any"] < cooldown_minutes * 60
    ):
        return False, "cooldown"

    return True, "eligible"


def _confluence(events, recent):
    """One extra point when another timeframe agrees inside the window."""
    for event in events:
        if int(event.get("direction_sign") or 0) == 0:
            continue

        event_epoch = _epoch(event.get("bar_time"))

        if event_epoch is None:
            continue

        window = 8 * 3600 if event.get("timeframe") == "H4" else 4 * 3600

        others = set()

        for other in list(recent) + list(events):
            if other is event:
                continue

            if other.get("timeframe") == event.get("timeframe"):
                continue

            if (
                int(other.get("direction_sign") or 0)
                != int(event.get("direction_sign") or 0)
            ):
                continue

            other_epoch = _epoch(other.get("bar_time"))

            if other_epoch is None:
                continue

            if abs(other_epoch - event_epoch) <= window:
                others.add(other.get("timeframe"))

        event["score"]["confluence"] = 1 if others else 0
        event["score"]["total"] += event["score"]["confluence"]


def _measure_outcomes(series, now_epoch):
    index_by_timeframe = {}

    for timeframe, bars in series.items():
        if timeframe == "D1":
            continue

        index_by_timeframe[timeframe] = {
            int(bar["time"]): i for i, bar in enumerate(bars or [])
        }

    measured = 0
    horizons = tuple(
        getattr(config, "SIGNAL_FEED_OUTCOME_HORIZONS", (4, 8, 16))
    )

    for event in list(_STATE["recent"]):
        timeframe = event.get("timeframe")
        bars = series.get(timeframe) or []
        bar_epoch = _epoch(event.get("bar_time"))
        index = index_by_timeframe.get(timeframe, {}).get(bar_epoch)

        if index is None or index + 1 >= len(bars):
            continue

        entry = float(bars[index + 1]["open"])
        atr_value = float(event.get("atr") or 0.0)
        direction = int(event.get("direction_sign") or 0)
        event_close = float((event.get("prices") or {}).get("c") or entry)

        for horizon in horizons:
            key = (event.get("event_id"), int(horizon))

            if key in _STATE["outcomes_seen"]:
                continue

            if index + int(horizon) >= len(bars):
                continue

            price = float(bars[index + int(horizon)]["close"])
            move = price - entry
            signed = direction * move if direction else move
            due = int(bars[index + int(horizon)]["time"]) + TF_SECONDS[timeframe]

            row = {
                "event_id": event.get("event_id"),
                "timeframe": timeframe,
                "pattern": event.get("pattern"),
                "direction_sign": direction,
                "horizon": int(horizon),
                "due_bar_time": _iso(due),
                "measured_at": _iso(now_epoch),
                "bars_elapsed": int(horizon),
                "entry": entry,
                "event_close": event_close,
                "price": price,
                "move": move,
                "move_from_event_close": price - event_close,
                "move_atr": (
                    signed / atr_value if atr_value > 0 else None
                ),
                "hit": (signed > 0) if direction else None,
                "up": price > entry,
            }

            if store.append_outcome(row):
                _STATE["outcomes_seen"].add(key)
                event.setdefault("outcomes", {})[str(horizon)] = row
                measured += 1

    return measured


def _observe(now=None, fetcher=None, notifier=None, symbol=None):
    now_dt = now or dt.datetime.now(dt.UTC)

    if now_dt.tzinfo is None:
        now_dt = now_dt.replace(tzinfo=dt.UTC)

    now_epoch = now_dt.timestamp()
    symbol = symbol or getattr(config, "SIGNAL_FEED_SYMBOL", "XAUUSD")
    fetcher = fetcher or _default_fetcher
    notifier = notifier or telegram.send
    timeframes = tuple(
        getattr(config, "SIGNAL_FEED_TIMEFRAMES", store.TIMEFRAMES)
    )
    count = int(getattr(config, "SIGNAL_FEED_HISTORY_BARS", 400))

    with _LOCK:
        _load_state()
        _roll_day(now_dt)

    series = {}

    for timeframe in list(dict.fromkeys(list(timeframes) + ["D1"])):
        fetch_count = max(count, 260) if timeframe == "D1" else count
        raw = fetcher(symbol, timeframe, fetch_count) or []
        series[timeframe] = _closed(
            raw, TF_SECONDS[timeframe], now_epoch
        )

    context = Context(series)
    new_events = []

    for timeframe in timeframes:
        bars = series.get(timeframe) or []

        if len(bars) < 5:
            continue

        atr_series = atr(bars, 14)
        atr_value = atr_series[-1] if atr_series else None

        if not atr_value or atr_value <= 0:
            continue

        bar = bars[-1]
        bar_epoch = int(bar["time"])
        close_epoch = bar_epoch + TF_SECONDS[timeframe]
        close_dt = dt.datetime.fromtimestamp(close_epoch, dt.UTC)
        close_price = float(bar["close"])

        for pattern in detect_closed_bar(bars):
            direction = int(pattern.get("direction") or 0)
            d1_trend = context.trend("D1", close_epoch)
            h4_trend = context.trend("H4", close_epoch)
            h1_trend = context.trend("H1", close_epoch)

            if direction:
                wanted = "UP" if direction > 0 else "DOWN"
                agree = sum(
                    1 for trend in (d1_trend, h4_trend, h1_trend)
                    if trend == wanted
                )
                level = context.nearest_level(
                    close_epoch, close_price, float(atr_value)
                )
            else:
                agree = 0
                level = None

            near_level = bool(
                level
                and float(level.get("distance_atr") or 0)
                <= float(getattr(config, "SIGNAL_FEED_LEVEL_ATR", 0.5))
            )
            session = session_name(close_dt)
            session_open = session is not None
            news_clear, news_event = context.news(close_dt)
            tier = tier_for(
                direction, agree, near_level, session_open, news_clear
            )
            event_id = _event_id(
                symbol, timeframe, bar_epoch,
                pattern["pattern"], direction,
            )

            new_events.append({
                "event_id": event_id,
                "detected_at": _iso(now_epoch),
                "symbol": symbol,
                "timeframe": timeframe,
                "bar_time": _iso(bar_epoch),
                "close_time": _iso(close_epoch),
                "pattern": pattern["pattern"],
                "pattern_name": pattern.get("raw_name"),
                "family": str(pattern.get("category") or "").lower() or None,
                "direction": _direction_name(direction),
                "direction_sign": direction,
                "shape_quality": pattern.get("shape_quality"),
                "prices": {
                    "o": float(bar["open"]),
                    "h": float(bar["high"]),
                    "l": float(bar["low"]),
                    "c": close_price,
                },
                "atr": round(float(atr_value), 5),
                "pattern_context": {
                    "trend": pattern.get("trend"),
                    "position": pattern.get("position"),
                },
                "context": {
                    "d1": d1_trend,
                    "h4": h4_trend,
                    "h1": h1_trend,
                    "agree": agree,
                    "nearest_level": level,
                    "near_level": near_level,
                    "session": session,
                    "session_open": session_open,
                    "news_clear": news_clear,
                    "news_event": news_event,
                },
                "tier": tier,
                "score": {
                    "agree": agree,
                    "level": int(near_level),
                    "session": int(session_open),
                    "news": int(news_clear),
                    "confluence": 0,
                    "total": (
                        agree + int(near_level)
                        + int(session_open) + int(news_clear)
                    ),
                },
                "talib": talib_vote(
                    pattern["pattern"], direction, bars
                ),
                "alert": {
                    "eligible": False,
                    "sent": False,
                    "reason": "pending",
                    "channel": None,
                },
            })

    with _LOCK:
        unique = [
            event for event in new_events
            if event["event_id"] not in _STATE["seen"]
        ]
        recent = list(_STATE["recent"])

    _confluence(unique, recent)

    alerts = 0

    for event in unique:
        with _LOCK:
            eligible, reason = _alert_decision(event)

        if eligible:
            try:
                sent, detail = notifier(telegram.format_alert(event))
            except Exception as error:
                sent = False
                detail = "%s: %s" % (type(error).__name__, error)

            event["alert"] = {
                "eligible": True,
                "sent": bool(sent),
                "reason": "sent" if sent else detail,
                "channel": "telegram" if sent else None,
            }

            if sent:
                alerts += 1
                bar_epoch = _epoch(event.get("bar_time"))

                with _LOCK:
                    _STATE["sent_today"] += 1
                    _STATE["last_key"][(
                        event.get("timeframe"),
                        event.get("pattern"),
                        event.get("direction_sign"),
                    )] = bar_epoch
                    _STATE["last_any"] = bar_epoch
        else:
            event["alert"] = {
                "eligible": False,
                "sent": False,
                "reason": reason,
                "channel": None,
            }

    written = 0

    with _LOCK:
        for event in unique:
            if store.append_event(event):
                _STATE["seen"].add(event["event_id"])
                _STATE["recent"].append(event)
                written += 1

        if len(_STATE["recent"]) > 5000:
            _STATE["recent"] = _STATE["recent"][-5000:]

    measured = _measure_outcomes(series, now_epoch)

    with _LOCK:
        _STATE["last_run"] = now_epoch
        _STATE["last_error"] = None

    return {
        "ok": True,
        "checked_at": _iso(now_epoch),
        "events": written,
        "alerts": alerts,
        "outcomes": measured,
        "timeframes": {
            timeframe: len(series.get(timeframe) or [])
            for timeframe in timeframes
        },
    }


def observe(now=None, fetcher=None, notifier=None, symbol=None):
    """One read-only pass. Never raises; a failure is reported, not thrown."""
    try:
        return _observe(
            now=now, fetcher=fetcher,
            notifier=notifier, symbol=symbol,
        )

    except Exception as error:
        message = "%s: %s" % (type(error).__name__, error)

        with _LOCK:
            _STATE["last_error"] = message
            _STATE["last_run"] = time.time()

        return {"ok": False, "error": message}


def running():
    return bool(_THREAD is not None and _THREAD.is_alive())


def start_background(interval=None):
    """Start the single daemon observer. Safe to call twice."""
    global _THREAD

    if not bool(getattr(config, "SIGNAL_FEED_ENABLED", False)):
        return False

    if _THREAD is not None and _THREAD.is_alive():
        return False

    _STOP.clear()
    seconds = float(
        interval or getattr(config, "SIGNAL_FEED_POLL_SECONDS", 60)
    )

    _THREAD = threading.Thread(
        target=_background_loop,
        args=(seconds,),
        name="signal-feed",
        daemon=True,
    )
    _THREAD.start()

    return True


def stop_background():
    _STOP.set()


def _background_loop(interval):
    while not _STOP.is_set():
        try:
            observe()
        except Exception as error:
            with _LOCK:
                _STATE["last_error"] = "%s: %s" % (
                    type(error).__name__, error
                )

        _STOP.wait(max(15.0, float(interval)))


def status():
    with _LOCK:
        recent = list(_STATE["recent"])

        return {
            "enabled": bool(getattr(config, "SIGNAL_FEED_ENABLED", False)),
            "running": running(),
            "loaded": bool(_STATE["loaded"]),
            "last_run": _STATE["last_run"],
            "last_run_iso": (
                _iso(_STATE["last_run"]) if _STATE["last_run"] else None
            ),
            "last_error": _STATE["last_error"],
            "events_loaded": len(_STATE["seen"]),
            "alerts_sent_recent": sum(
                1 for event in recent
                if (event.get("alert") or {}).get("sent") is True
            ),
            "sent_today": _STATE["sent_today"],
            "telegram": {
                "configured": telegram.configured(),
                "chat_set": bool(telegram.chat_id()),
            },
            "paths": {
                "events": str(store.events_path()),
                "outcomes": str(store.outcomes_path()),
            },
            "timeframes": list(
                getattr(config, "SIGNAL_FEED_TIMEFRAMES", store.TIMEFRAMES)
            ),
            "alert_timeframes": list(
                getattr(
                    config, "SIGNAL_FEED_ALERT_TIMEFRAMES",
                    ("M15", "H1", "H4"),
                )
            ),
            "daily_alert_cap": int(
                getattr(config, "SIGNAL_FEED_DAILY_ALERT_CAP", 3)
            ),
        }
