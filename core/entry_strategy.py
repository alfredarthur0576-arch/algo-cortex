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

    "donchian_c3" Frozen forward-test candidate (Item 4): close
                  beyond the prior-55 D1 high on the last CLOSED
                  D1 bar, long only, only when that close is above
                  its 200-bar SMA. Stop 1.5 x ATR14(D1), target
                  3.0 x. Entry reference is the signal-bar close;
                  the signal stays valid until the next D1 close.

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
DONCHIAN_C3 = "donchian_c3"
PRACTICE = "practice"
DISABLED = "disabled"

DONCHIAN_LOOKBACK = 55
DONCHIAN_SMA_PERIOD = 200
# A D1 signal stays live while its bar is the newest closed D1
# bar, plus one extra day of grace for session-blocked entries.
DONCHIAN_VALID_SPANS = 2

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

_KNOWN = (CHECKLIST, EMA_CROSS, DONCHIAN_C3, PRACTICE, DISABLED)

# Practice Mode constants (owner instruction 2026-12-14; config
# PRACTICE_* wins when present so the lane can be tuned without
# code edits). Stop 1.5x / target 2.0x ATR14 on CLOSED H1 bars.
PRACTICE_STOP_ATR = 1.5
PRACTICE_TARGET_ATR = 2.0
PRACTICE_ENTRY_WINDOW_SECONDS = 300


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

    if raw not in _KNOWN:
        return CHECKLIST

    # Owner stop switch (2026-12-14): donchian_c3 stays the
    # configured selection for both routed symbols, but while
    # DONCHIAN_C3_ENABLED is False the live source is DISABLED
    # - never a silent fallback to another strategy. The C3
    # detector code below is untouched and reachable again by
    # flipping the switch (fresh tag/clock per FORWARD_TEST).
    if raw == DONCHIAN_C3 and not getattr(
            config, "DONCHIAN_C3_ENABLED", True):
        return DISABLED

    return raw


def _no(reason, name=EMA_CROSS, **extra):
    result = {"ok": False, "reason": reason, "name": name}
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


def _sma_last(closes, period):
    if len(closes) < period:
        return None
    window = closes[-period:]
    return sum(window) / float(period)


def observe_donchian_c3(candles_by_timeframe, quote=None, now=None):
    """
    Frozen C3 on the last CLOSED D1 bar (Track A rules verbatim):
    close > prior-55-bar high (signal bar excluded) and close >
    SMA200. Long only. Entry reference = signal-bar close (stable
    identity all day; the live fill happens at the first
    gate-passing scan and the slippage tracker measures the gap).
    Valid until the next D1 close (+1 day grace for sessions).
    """
    now = int(now if now is not None else time.time())
    candles_by_timeframe = candles_by_timeframe or {}
    d1_span = bar_span("D1") or 86400
    d1 = _closed(candles_by_timeframe.get("D1") or [], d1_span, now)

    needed = DONCHIAN_SMA_PERIOD + DONCHIAN_LOOKBACK + 1
    if len(d1) < needed:
        return _no(
            "Only %d closed D1 bars are available; Donchian C3 needs "
            "at least %d (55-bar channel + 200-bar SMA)."
            % (len(d1), needed),
            name=DONCHIAN_C3,
        )

    last = d1[-1]
    try:
        signal_time = int(last.get("time"))
        close = float(last.get("close"))
    except (TypeError, ValueError, AttributeError):
        return _no("The last closed D1 bar is unreadable.",
                   name=DONCHIAN_C3)

    if now >= signal_time + DONCHIAN_VALID_SPANS * d1_span:
        return _no(
            "Donchian C3 signal from the D1 bar that opened at %s "
            "has expired (a fresher closed D1 bar supersedes it)."
            % signal_time,
            name=DONCHIAN_C3, bar_time=signal_time,
        )

    closes = []
    for candle in d1:
        try:
            closes.append(float(candle.get("close")))
        except (TypeError, ValueError, AttributeError):
            return _no("A closed D1 bar has no readable close.",
                       name=DONCHIAN_C3)

    sma200 = _sma_last(closes, DONCHIAN_SMA_PERIOD)
    if sma200 is None:
        return _no("The D1 SMA%d is not formed." % DONCHIAN_SMA_PERIOD,
                   name=DONCHIAN_C3)

    if close <= sma200:
        return _no(
            "Donchian C3 is long-only above the %d-bar SMA: last "
            "closed D1 close %.5f is not above SMA%d %.5f."
            % (DONCHIAN_SMA_PERIOD, close, DONCHIAN_SMA_PERIOD, sma200),
            name=DONCHIAN_C3, bar_time=signal_time,
            sma200=sma200, close=close,
        )

    prior = d1[-(DONCHIAN_LOOKBACK + 1):-1]
    channel_high = max(float(b.get("high")) for b in prior)

    if close <= channel_high:
        return _no(
            "No Donchian breakout: last closed D1 close %.5f has not "
            "broken the prior-%d high %.5f."
            % (close, DONCHIAN_LOOKBACK, channel_high),
            name=DONCHIAN_C3, bar_time=signal_time,
            channel_high=channel_high, sma200=sma200, close=close,
        )

    atr_series = atr(d1, ATR_PERIOD)
    atr_value = _series_at(atr_series, len(d1) - 1)
    if atr_value is None or float(atr_value) <= 0:
        return _no(
            "ATR(%d) is not available on closed D1 bars, so a stop "
            "cannot be placed." % ATR_PERIOD,
            name=DONCHIAN_C3, bar_time=signal_time,
        )
    atr_value = float(atr_value)

    entry = close
    stop_loss = entry - STOP_ATR * atr_value
    take_profit = entry + TARGET_ATR * atr_value

    # If the live quote has already traded through the planned
    # stop, the reference is stale: refuse rather than send a
    # doomed order (recorded as this setup's no-trade reason).
    live = quote or {}
    live_price = live.get("mid") or live.get("bid") or live.get("ask")
    if live_price:
        try:
            if float(live_price) <= stop_loss:
                return _no(
                    "Donchian C3 breakout (close %.5f > prior-%d high "
                    "%.5f) but the live quote %.5f has already traded "
                    "through the planned stop %.5f. No chase."
                    % (close, DONCHIAN_LOOKBACK, channel_high,
                       float(live_price), stop_loss),
                    name=DONCHIAN_C3, bar_time=signal_time,
                    channel_high=channel_high, sma200=sma200,
                    close=close,
                )
        except (TypeError, ValueError):
            pass

    return {
        "ok": True,
        "name": DONCHIAN_C3,
        "direction": "BUY",
        "entry": entry,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "atr": atr_value,
        "risk_distance": STOP_ATR * atr_value,
        "reward_distance": TARGET_ATR * atr_value,
        "reward_risk": TARGET_ATR / STOP_ATR,
        "bar_time": signal_time,
        "entry_bar_time": signal_time + d1_span,
        "entry_source": "signal_bar_close_reference",
        "channel_high": channel_high,
        "sma200": sma200,
        "close": close,
        "reason": (
            "Donchian C3: last closed D1 close %.5f broke the "
            "prior-%d high %.5f and is above SMA%d %.5f. Entry ref "
            "%.5f, stop %.5f (%.1fx ATR), target %.5f (%.1fx ATR)."
            % (close, DONCHIAN_LOOKBACK, channel_high,
               DONCHIAN_SMA_PERIOD, sma200, entry, stop_loss, STOP_ATR,
               take_profit, TARGET_ATR)
        ),
    }


def _disabled_verdict():
    return _no(
        "Donchian C3 is disabled by config (DONCHIAN_C3_ENABLED="
        "False): the owner stopped the C3 forward test at 0 "
        "trades on 2026-12-14 and replaced the live entry source. "
        "The C3 code and tag are retained; re-enabling takes a "
        "config flip + restart + a fresh tag/clock amendment "
        "(docs/FORWARD_TEST.md), never a silent resume.",
        name=DISABLED,
    )


def observe_practice(candles_by_timeframe, quote=None,
                     overall_bias=None, view_bias=None, now=None,
                     htf_trends=None, regime200=None):
    """
    Practice Mode detector (gold H1-close rule, owner 2026-12-14).

    ok=True only inside the entry window after the last CLOSED
    H1 bar, with a directional analysis bias and a formed
    ATR14 on the closed H1 series. The bias source is
    config.PRACTICE_BIAS_SOURCE ("overall" default: the
    analyse_instrument overall vote; "view": the build_view
    alignment bias). Both readings are carried on the result
    either way, so the dashboard and trade review can show
    exactly what each gauge said. Every refusal carries a
    `stage` (window|bias|atr) so the entry trace can name the
    exact gate that refused.
    """
    now = int(now if now is not None else time.time())
    candles_by_timeframe = candles_by_timeframe or {}
    h1_span = bar_span("H1") or 3600
    h1 = _closed(candles_by_timeframe.get("H1") or [], h1_span, now)

    stop_mult = float(getattr(
        config, "PRACTICE_STOP_ATR_MULT", PRACTICE_STOP_ATR))
    target_mult = float(getattr(
        config, "PRACTICE_TARGET_ATR_MULT", PRACTICE_TARGET_ATR))
    window = int(getattr(
        config, "PRACTICE_ENTRY_WINDOW_SECONDS",
        PRACTICE_ENTRY_WINDOW_SECONDS))
    bias_source = str(getattr(
        config, "PRACTICE_BIAS_SOURCE", "overall") or "overall"
        ).strip().lower()

    def _no_stage(stage, reason, **extra):
        result = _no(reason, name=PRACTICE, stage=stage,
                     bias_source=bias_source,
                     overall_bias=overall_bias,
                     view_bias=view_bias)
        result.update(extra)
        return result

    if not h1:
        return _no_stage(
            "window",
            "Practice Mode: no closed H1 bar is available yet, so "
            "there is no H1 close to trade from.")

    bar = h1[-1]
    try:
        bar_time = int(bar.get("time"))
        bar_close = float(bar.get("close"))
    except (TypeError, ValueError, AttributeError):
        return _no_stage(
            "window",
            "Practice Mode: the last closed H1 bar is unreadable.")

    close_time = bar_time + h1_span
    age = now - close_time

    if age > window:
        return _no_stage(
            "window",
            "Practice Mode: the H1 close at %d is %ds old, past the "
            "%ds entry window. No chasing - the next chance is the "
            "next H1 close." % (close_time, age, window),
            bar_time=bar_time, h1_close_time=close_time)

    if bias_source == "view":
        chosen = str(view_bias or "").strip().lower()
    else:
        chosen = str(overall_bias or "").strip().lower()

    fallback = False
    fallback_info = None

    if chosen not in ("bullish", "bearish"):
        # Neutral fallback (owner 2026-12-14): overall-neutral
        # only, direction from D1+H4 structure AND the 200-day
        # regime agreeing. Anything else skips with the exact
        # readings + fix.
        overall_text = str(overall_bias or "").strip().lower()
        fb_on = bool(getattr(
            config, "PRACTICE_NEUTRAL_FALLBACK", True))
        trends = htf_trends or {}
        d1_trend = str(trends.get("D1") or "UNREAD").upper()
        h4_trend = str(trends.get("H4") or "UNREAD").upper()
        regime_above = None
        if isinstance(regime200, dict):
            regime_above = regime200.get("above")
        fallback_info = {
            "d1_trend": d1_trend, "h4_trend": h4_trend,
            "regime200_above": regime_above,
            "regime200": regime200,
        }

        if fb_on and overall_text == "neutral":
            if d1_trend == "UPTREND" and h4_trend == "UPTREND" \
                    and regime_above is True:
                chosen = "bullish"
                fallback = True
            elif d1_trend == "DOWNTREND" and h4_trend == "DOWNTREND" \
                    and regime_above is False:
                chosen = "bearish"
                fallback = True

        if chosen not in ("bullish", "bearish"):
            return _no_stage(
                "bias",
                "Practice Mode: analysis bias is %s (overall=%s, "
                "view=%s; source in force: %s); neutral fallback "
                "(%s) unavailable - D1 structure %s, H4 structure "
                "%s, 200-day regime %s. Neutral bias skips - no "
                "trade at this H1 close. Fix: wait for a bullish/"
                "bearish overall bias, or aligned fallback "
                "(D1+H4 both UPTREND above SMA200 for BUY, both "
                "DOWNTREND below for SELL)."
                % (chosen or "unread", overall_bias, view_bias,
                   bias_source,
                   "ON" if fb_on else "OFF",
                   d1_trend, h4_trend,
                   "unavailable" if regime_above is None
                   else "above" if regime_above else "below"),
                bar_time=bar_time, h1_close_time=close_time,
                htf_trends=trends, regime200=regime200,
                fallback_info=fallback_info)

    atr_series = atr(h1, ATR_PERIOD)
    atr_value = _series_at(atr_series, len(h1) - 1)

    if atr_value is None or float(atr_value) <= 0:
        return _no_stage(
            "atr",
            "Practice Mode: ATR(%d) is not formed on the closed H1 "
            "bars, so a stop cannot be placed. Fix: wait for H1 "
            "history to form ATR14 (terminal connected, enough "
            "bars loaded)." % ATR_PERIOD,
            bar_time=bar_time, h1_close_time=close_time)

    atr_value = float(atr_value)
    live = quote or {}
    entry = (live.get("mid") or live.get("bid") or live.get("ask")
             or bar_close)

    if entry is None:
        return _no_stage(
            "atr",
            "Practice Mode: no live quote is available to price "
            "the entry.",
            bar_time=bar_time, h1_close_time=close_time,
            atr=atr_value)

    entry = float(entry)
    buy = chosen == "bullish"
    direction = "BUY" if buy else "SELL"
    stop_loss = entry - stop_mult * atr_value if buy \
        else entry + stop_mult * atr_value
    take_profit = entry + target_mult * atr_value if buy \
        else entry - target_mult * atr_value

    return {
        "ok": True,
        "name": PRACTICE,
        "stage": "ready",
        "direction": direction,
        "entry": entry,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "atr": atr_value,
        "risk_distance": stop_mult * atr_value,
        "reward_distance": target_mult * atr_value,
        "reward_risk": target_mult / stop_mult if stop_mult else None,
        "bar_time": bar_time,
        "h1_close_time": close_time,
        "entry_bar_time": close_time,
        "entry_source": "first_quote_after_h1_close",
        "bias": chosen,
        "bias_source": bias_source,
        "overall_bias": overall_bias,
        "view_bias": view_bias,
        "fallback": fallback,
        "entry_kind": "fallback" if fallback else "standard",
        "fallback_info": fallback_info,
        "htf_trends": (fallback_info or {}).get("d1_trend")
        and {
            "D1": fallback_info["d1_trend"],
            "H4": fallback_info["h4_trend"],
        },
        "regime200": regime200,
        "h1_close": bar_close,
        "reason": (
            (
                "Practice Mode FALLBACK entry: overall bias neutral; "
                "D1 %s + H4 %s structure and 200-day regime %s agree. "
                % ((fallback_info or {}).get("d1_trend"),
                   (fallback_info or {}).get("h4_trend"),
                   "above" if (fallback_info or {}).get(
                       "regime200_above") else "below")
            ) if fallback else ""
        ) + (
            "Practice Mode: H1 close at %d, analysis bias %s "
            "(source: %s; overall=%s, view=%s). %s at %.5f, stop "
            "%.5f (%.1fx ATR14 H1=%.5f), target %.5f (%.1fx)."
            % (close_time, chosen, bias_source, overall_bias,
               view_bias, direction, entry, stop_loss, stop_mult,
               atr_value, take_profit, target_mult)
        ),
    }


def observe_practice_v2(candles_by_timeframe, quote=None,
                        key_levels=None, h1_trend=None, now=None):
    """Practice v2 Opportunity Engine detector (design-only
    preregistration docs/PRACTICE_V2.md). M5-close triggers:
    trend pullback to scored level / post-squeeze breakout /
    sweep-and-reclaim. Returns plan with BOTH stop variants
    (M15-ATR and H1-ATR units) for shadow comparison."""
    now = int(now if now is not None else time.time())
    candles_by_timeframe = candles_by_timeframe or {}

    # FIX 2026-12-16 (audit): the nested helpers below shadowed the
    # module-level _closed/_no and recursed into themselves, raising
    # TypeError on EVERY call since the v2 build (12ffe38) - the
    # detector never evaluated live. Capture the module functions
    # before defining the nested wrappers.
    _closed_mod = _closed
    _no_mod = _no

    def _closed_tf(tf, span):
        return _closed_mod(candles_by_timeframe.get(tf) or [], span, now)

    from data.history import bar_span as _span

    m5 = _closed_tf("M5", _span("M5") or 300)
    m15 = _closed_tf("M15", _span("M15") or 900)
    h1 = _closed_tf("H1", _span("H1") or 3600)

    _last_m5_time = None
    if m5:
        try:
            _last_m5_time = int(m5[-1].get("time"))
        except Exception:
            _last_m5_time = None

    def _no_v2(stage, reason, **extra):
        # Every return carries bar_time (last closed M5 bar) so the
        # scanner logs/heartbeats EVERY evaluation, not only bars
        # where a trigger fired.
        extra.setdefault("bar_time", _last_m5_time)
        r = _no_mod(reason, name=PRACTICE + "_v2", stage=stage)
        r.update(extra)
        return r

    if len(m5) < 3 or len(m15) < 25 or len(h1) < 15:
        return _no_v2("detector",
                      "Practice v2: insufficient closed M5/M15/H1 "
                      "bars (%d/%d/%d)." % (len(m5), len(m15), len(h1)))

    atr_m15_s = atr(m15, ATR_PERIOD)
    atr_h1_s = atr(h1, ATR_PERIOD)
    atr_m15 = _series_at(atr_m15_s, len(m15) - 1)
    atr_h1 = _series_at(atr_h1_s, len(h1) - 1)
    if not atr_m15 or not atr_h1:
        return _no_v2("atr", "Practice v2: ATR not formed (M15/H1).")

    from execution.practice_v2 import regime_state as _regime

    regime = _regime([float(x) for x in atr_h1_s if x], m15,
                     [float(x) if x else 0 for x in atr_m15_s])

    last = m5[-1]
    try:
        bar_time = int(last.get("time"))
        close = float(last.get("close"))
        high = float(last.get("high")); low = float(last.get("low"))
        body = close - float(last.get("open"))
    except Exception:
        return _no_v2("detector", "Practice v2: last M5 bar unreadable.")
    live = quote or {}
    entry = (live.get("mid") or live.get("bid") or live.get("ask")
             or close)
    entry = float(entry)

    kl = key_levels or {}
    sup = (kl.get("support") or {}); res = (kl.get("resistance") or {})
    trigger = None; direction = None

    # A) trend pullback to scored level
    if h1_trend in ("UPTREND", "DOWNTREND"):
        buy_trend = h1_trend == "UPTREND"
        lvl = sup if buy_trend else res
        lvl_price = lvl.get("price")
        lvl_score = float(lvl.get("score") or 0)
        if lvl_price is not None and lvl_score >= 3.0:
            dist = abs(entry - float(lvl_price))
            reclaim = (close > float(lvl_price)) if buy_trend \
                else (close < float(lvl_price))
            if dist <= 0.25 * atr_m15 and reclaim:
                trigger = "pullback_to_level"
                direction = "BUY" if buy_trend else "SELL"

    # B) post-squeeze breakout
    if trigger is None and regime.get("squeezed"):
        hi20 = max(float(b["high"]) for b in m15[-20:])
        lo20 = min(float(b["low"]) for b in m15[-20:])
        rng = high - low
        if rng >= 1.2 * atr_m15:
            if close >= hi20:
                trigger = "post_squeeze_breakout"; direction = "BUY"
            elif close <= lo20:
                trigger = "post_squeeze_breakout"; direction = "SELL"

    # C) sweep-and-reclaim
    if trigger is None:
        for lvl, side in ((sup, "BUY"), (res, "SELL")):
            lp = lvl.get("price")
            if lp is None:
                continue
            lp = float(lp)
            swept = (low < lp - 0.10 * atr_m15) if side == "BUY" \
                else (high > lp + 0.10 * atr_m15)
            reclaimed = (close > lp) if side == "BUY" \
                else (close < lp)
            if swept and reclaimed:
                trigger = "sweep_reclaim"; direction = side
                break

    if trigger is None:
        return _no_v2("trigger",
                      "Practice v2: no M5 trigger (pullback/breakout/"
                   "sweep) at this close. Fix: wait for a fresh "
                   "M5 trigger; grade/regime recorded.",
                   regime=regime, atr_m15=float(atr_m15),
                   atr_h1=float(atr_h1))

    buy = direction == "BUY"
    return {
        "ok": True, "name": PRACTICE + "_v2", "stage": "ready",
        "trigger": trigger, "direction": direction,
        "entry": entry, "bar_time": bar_time,
        "atr_m15": float(atr_m15), "atr_h1": float(atr_h1),
        "regime": regime,
        "stop_m15": entry - 1.5 * atr_m15 if buy
        else entry + 1.5 * atr_m15,
        "target_m15": entry + 3.0 * atr_m15 if buy
        else entry - 3.0 * atr_m15,
        "stop_h1": entry - 1.5 * atr_h1 if buy
        else entry + 1.5 * atr_h1,
        "target_h1": entry + 3.0 * atr_h1 if buy
        else entry - 3.0 * atr_h1,
        "reason": (
            "Practice v2 %s: %s %s at %.5f (ATR M15 %.3f / H1 %.3f; "
            "regime pct %s, squeeze %s)."
            % (trigger, direction, "trigger", entry,
               float(atr_m15), float(atr_h1),
               regime.get("atr_pct"), regime.get("squeeze_pct"))),
    }


def observe_active(canonical, candles_by_timeframe, quote=None, now=None,
                   overall_bias=None, view_bias=None,
                   htf_trends=None, regime200=None):
    """Dispatch to the configured strategy's detector."""
    name = active(canonical)
    if name == DISABLED:
        return _disabled_verdict()
    if name == DONCHIAN_C3:
        return observe_donchian_c3(
            candles_by_timeframe, quote=quote, now=now)
    if name == EMA_CROSS:
        return observe(candles_by_timeframe, quote=quote, now=now)
    if name == PRACTICE:
        return observe_practice(
            candles_by_timeframe, quote=quote,
            overall_bias=overall_bias, view_bias=view_bias, now=now,
            htf_trends=htf_trends, regime200=regime200)
    return None


def verdict(analysis, quote=None, now=None):
    """
    The strategy verdict for an analysis.

    Prefers the pre-computed block that `analysis.analyse_instrument`
    attaches, so the same closed bars are used by the analysis and by
    the plan. Falls back to raw `analysis["candles"]` for callers that
    carry them, and refuses - never guesses - when neither is present.
    """
    canonical = (analysis or {}).get("canonical")
    name = active(canonical)

    if name == DISABLED:
        block = (analysis or {}).get("entry_strategy")
        if isinstance(block, dict) and block.get("name") == DISABLED:
            return block
        return _disabled_verdict()

    block_key = {
        DONCHIAN_C3: DONCHIAN_C3,
        PRACTICE: PRACTICE,
        EMA_CROSS: "ema_cross",
    }.get(name, "ema_cross")
    block = (analysis or {}).get(block_key)

    if isinstance(block, dict):
        return block

    candles = (analysis or {}).get("candles")

    if candles:
        return observe_active(
            canonical,
            candles,
            quote=quote or (analysis or {}).get("quote"),
            now=now,
            overall_bias=((analysis.get("overall") or {}).get("bias")
                          if isinstance(analysis, dict) else None),
            view_bias=((analysis.get("view") or {}).get("bias")
                       if isinstance(analysis, dict) else None),
            htf_trends={
                _tf: (entry.get("trend") if isinstance(entry, dict)
                      else None)
                for _tf, entry in (
                    (analysis.get("structure_multi") or {}).items())
            } if isinstance(analysis, dict) else None,
            regime200=(analysis.get("regime200")
                       if isinstance(analysis, dict) else None),
        )

    return _no(
        "The %s strategy has no closed candles to evaluate. "
        "Refusing rather than falling back to another strategy."
        % name,
        name=name,
    )
