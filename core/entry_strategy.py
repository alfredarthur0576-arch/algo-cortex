"""
ENTRY STRATEGY - where the trade idea comes from
================================================

`config.ENTRY_STRATEGY` selects the rule that produces a trade idea:

    "checklist"   the shipped profile. Timeframe confluence, the
                  nine-point quality checklist and the confidence bar.
                  This is the default and the profile that must stay
                  unchanged when another strategy is selected.

    "ema_cross"   EMA 20/50 cross on CLOSED M15 bars, taken only in
                  the direction of the H1 EMA200. The stop is 1.5 x
                  ATR(14) and the target is 3.0 x ATR(14); both are
                  mandatory.

Every SAFETY gate still runs for either strategy: data provenance,
spread / news / session filters, the basket cooldown, position sizing
and margin, mandatory stop and target, the duplicate-setup rule, the
same-direction cap, the daily loss ceiling and the route's own caps.
Only the STRATEGY gates that belong to the checklist (bias, conflict,
entry location, regime, quality and confidence) are replaced by the
selected strategy's own rule.

Why the check is per closed bar
-------------------------------
The scanner runs every few seconds. A cross that is computed on the
bar currently forming would change its mind several times before the
bar closed, and every change would be a new decision on the same
unfinished evidence. So the detector drops the forming bar, computes
the cross on the newest CLOSED bar, and only signals during the bar
that follows it. That is the "next bar's open" window: the first
scan after the signal bar closes.

The history feed deliberately skips the forming bar, so the next
bar's open is not in the candle list yet. The first live quote after
the close IS that open, and it is what this module uses when no next
candle has printed. If a next candle has printed (a replay, or a feed
that does include it), its real open is used instead.
"""

import time

import config
from data.history import bar_span
from indicators import atr, ema

CHECKLIST = "checklist"
EMA_CROSS = "ema_cross"

# The cross, the trend filter and the risk multiples. These are the
# strategy's own constants; none of them can change a safety rule.
FAST_EMA = 20
SLOW_EMA = 50
TREND_EMA = 200
ATR_PERIOD = 14
STOP_ATR = 1.5
TARGET_ATR = 3.0

# How long after the signal bar closes an entry is still "the next
# bar's open". The scanner runs every few seconds, so this is generous
# for a live feed and deliberately short enough that a late scan does
# not chase a bar that has already run.
ENTRY_WINDOW_SECONDS = 180

_KNOWN = (CHECKLIST, EMA_CROSS)


def active(canonical=None):
    """
    The strategy in force for one instrument, normalised.

    Per-instrument selection comes first: ENTRY_STRATEGY_BY_INSTRUMENT
    names each traded instrument's own brain. An instrument absent
    from the map - or no instrument named at all - falls back to the
    global ENTRY_STRATEGY.

    An unknown setting falls back to "checklist" - the shipped
    profile - rather than being treated as an alternate strategy. A
    typo must not silently change how the bot trades.
    """
    raw = None

    if canonical:
        by_instrument = (
            getattr(config, "ENTRY_STRATEGY_BY_INSTRUMENT", None) or {}
        )
        raw = by_instrument.get(str(canonical).upper())

    if raw is None:
        raw = getattr(config, "ENTRY_STRATEGY", CHECKLIST)

    raw = str(raw or CHECKLIST)
    raw = raw.strip().lower()

    return raw if raw in _KNOWN else CHECKLIST


def _no(reason, **extra):
    result = {"ok": False, "reason": reason, "name": EMA_CROSS}
    result.update(extra)
    return result


def _closed(candles, span, now):
    """Candles whose close is at or before `now`, oldest first."""
    out = []

    for candle in candles or []:
        try:
            stamp = int(candle.get("time"))
        except (TypeError, ValueError, AttributeError):
            continue

        if stamp + span <= now:
            out.append(candle)

    return out


def _first_at_or_after(candles, stamp):
    """The first candle whose open time is at or after `stamp`."""
    for candle in candles or []:
        try:
            candle_time = int(candle.get("time"))
        except (TypeError, ValueError, AttributeError):
            continue

        if candle_time >= stamp:
            return candle

    return None


def _series_at(series, index):
    if series is None or index < 0 or index >= len(series):
        return None

    return series[index]


def observe(candles_by_timeframe, quote=None, now=None):
    """
    Evaluate the EMA cross on the newest closed M15 bar.

    Returns a plan-shaped verdict with `ok` True only when all of the
    following hold:

      * the last CLOSED M15 bar has an EMA 20/50 cross,
      * the H1 close is on the trade's side of its EMA200,
      * ATR(14) is available on the closed M15 series,
      * the scan is inside the next bar's opening window.

    The result carries `direction`, `entry`, `stop_loss`,
    `take_profit`, `atr`, `bar_time` and a human `reason`. Anything
    that fails returns `ok` False with the reason; nothing is
    defaulted.
    """
    now = int(now if now is not None else time.time())
    candles_by_timeframe = candles_by_timeframe or {}

    m15_span = bar_span("M15") or 900
    h1_span = bar_span("H1") or 3600

    raw_m15 = candles_by_timeframe.get("M15") or []
    m15 = _closed(raw_m15, m15_span, now)
    h1 = _closed(candles_by_timeframe.get("H1") or [], h1_span, now)

    # The cross needs the slow EMA on two consecutive closed bars, and
    # the EMA itself needs `period` bars to seed.
    if len(m15) < SLOW_EMA + 2:
        return _no(
            f"Only {len(m15)} closed M15 bars are available; at least "
            f"{SLOW_EMA + 2} are needed for the EMA {FAST_EMA}/{SLOW_EMA} "
            "cross."
        )

    if len(h1) < TREND_EMA + 1:
        return _no(
            f"Only {len(h1)} closed H1 bars are available; at least "
            f"{TREND_EMA + 1} are needed for the H1 EMA{TREND_EMA} trend "
            "filter."
        )

    fast = ema(m15, FAST_EMA)
    slow = ema(m15, SLOW_EMA)

    index = len(m15) - 1
    fast_now = _series_at(fast, index)
    slow_now = _series_at(slow, index)
    fast_prev = _series_at(fast, index - 1)
    slow_prev = _series_at(slow, index - 1)

    if None in (fast_now, slow_now, fast_prev, slow_prev):
        return _no("The M15 EMA series is not fully formed.")

    cross = None

    # A cross is a strict change of side. The epsilon absorbs the float
    # tail on an equality that is exact in the data (a flat series),
    # without allowing a same-value bar to register as a cross: the
    # "now" side is still strict.
    epsilon = 1e-9

    if fast_prev <= slow_prev + epsilon and fast_now > slow_now + epsilon:
        cross = "BULLISH"

    elif fast_prev >= slow_prev - epsilon and fast_now < slow_now - epsilon:
        cross = "BEARISH"

    if cross is None:
        return _no(
            "No EMA %d/%d cross on the last closed M15 bar."
            % (FAST_EMA, SLOW_EMA),
            ema_fast=fast_now,
            ema_slow=slow_now,
        )

    h1_ema = ema(h1, TREND_EMA)
    h1_trend = _series_at(h1_ema, len(h1) - 1)
    h1_close = (h1[-1] or {}).get("close")

    if h1_trend is None or h1_close is None:
        return _no("The H1 EMA%d is not available." % TREND_EMA)

    if cross == "BULLISH" and not (float(h1_close) > float(h1_trend)):
        return _no(
            "EMA %d/%d crossed up on M15, but the H1 close %.5f is not "
            "above its EMA%d %.5f. The higher-timeframe trend filter "
            "refused a counter-trend long."
            % (FAST_EMA, SLOW_EMA, float(h1_close), TREND_EMA,
               float(h1_trend)),
            h1_close=h1_close,
            h1_ema200=h1_trend,
        )

    if cross == "BEARISH" and not (float(h1_close) < float(h1_trend)):
        return _no(
            "EMA %d/%d crossed down on M15, but the H1 close %.5f is not "
            "below its EMA%d %.5f. The higher-timeframe trend filter "
            "refused a counter-trend short."
            % (FAST_EMA, SLOW_EMA, float(h1_close), TREND_EMA,
               float(h1_trend)),
            h1_close=h1_close,
            h1_ema200=h1_trend,
        )

    atr_series = atr(m15, ATR_PERIOD)
    atr_value = _series_at(atr_series, len(m15) - 1)

    if atr_value is None or float(atr_value) <= 0:
        return _no(
            "ATR(%d) is not available on the closed M15 bars, so a stop "
            "cannot be placed." % ATR_PERIOD
        )

    signal_bar = m15[-1]

    try:
        signal_time = int(signal_bar.get("time"))
    except (TypeError, ValueError):
        return _no("The signal bar has no readable open time.")

    entry_bar_open = signal_time + m15_span

    # The feed skips the forming bar, so a real next candle is often
    # absent. It is used when present (replay, or a feed that includes
    # it), and the live quote is the next bar's open when it is not.
    next_bar = _first_at_or_after(raw_m15, entry_bar_open)

    if next_bar is not None:
        entry = next_bar.get("open")
        entry_source = "next_bar_open"
        entry_bar_open = int(next_bar.get("time") or entry_bar_open)

    else:
        source_quote = quote or {}
        entry = (
            source_quote.get("mid")
            or source_quote.get("bid")
            or source_quote.get("ask")
            or signal_bar.get("close")
        )
        entry_source = "first_quote_after_close"

    if entry is None:
        return _no("No entry price is available for the next bar.")

    age = now - entry_bar_open

    if age < 0:
        return _no(
            "The bar after the signal bar has not opened yet; waiting "
            "for the next bar's open."
        )

    if age > ENTRY_WINDOW_SECONDS:
        return _no(
            "The next-bar entry window closed %d seconds ago. The rule "
            "enters at the next bar's open and does not chase a bar "
            "that has already run."
            % (age - ENTRY_WINDOW_SECONDS)
        )

    entry = float(entry)
    atr_value = float(atr_value)

    reward_distance = atr_value * TARGET_ATR
    risk_distance = atr_value * STOP_ATR

    if cross == "BULLISH":
        direction = "BUY"
        stop_loss = entry - risk_distance
        take_profit = entry + reward_distance
        side_text = "above"

    else:
        direction = "SELL"
        stop_loss = entry + risk_distance
        take_profit = entry - reward_distance
        side_text = "below"

    return {
        "ok": True,
        "name": EMA_CROSS,
        "direction": direction,
        "entry": entry,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "atr": atr_value,
        "risk_distance": risk_distance,
        "reward_distance": reward_distance,
        "reward_risk": TARGET_ATR / STOP_ATR,
        "bar_time": signal_time,
        "entry_bar_time": entry_bar_open,
        "entry_source": entry_source,
        "cross": cross,
        "ema_fast": fast_now,
        "ema_slow": slow_now,
        "h1_ema200": h1_trend,
        "h1_close": h1_close,
        "reason": (
            "EMA %d/%d crossed %s on the last closed M15 bar; the H1 "
            "close is %s its EMA%d. Entry %s at %.5f, stop %.5f "
            "(%.1fx ATR), target %.5f (%.1fx ATR)."
            % (
                FAST_EMA, SLOW_EMA, cross.lower(), side_text, TREND_EMA,
                direction, entry, stop_loss, STOP_ATR, take_profit,
                TARGET_ATR,
            )
        ),
    }


def verdict(analysis, quote=None, now=None):
    """
    The strategy verdict for an analysis.

    Prefers the pre-computed block that `analysis.analyse_instrument`
    attaches, so the same closed bars are used by the analysis and by
    the plan. Falls back to raw `analysis["candles"]` for callers that
    carry them, and refuses - never guesses - when neither is present.
    """
    block = (analysis or {}).get("ema_cross")

    if isinstance(block, dict):
        return block

    candles = (analysis or {}).get("candles")

    if candles:
        return observe(
            candles,
            quote=quote or (analysis or {}).get("quote"),
            now=now,
        )

    return _no(
        "The EMA cross strategy has no closed M15/H1 candles to "
        "evaluate. Refusing rather than falling back to another "
        "strategy."
    )
