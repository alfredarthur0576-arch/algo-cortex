"""
Signal feed - top-down context
==============================

The event's tier is decided from completed higher-timeframe bars only:
daily and four-hour trend, the nearest confirmed H1 swing level, the
London/New York session, and the economic calendar.

The tier rules are deliberately simple and inspectable:

    Strong  D1 + H4 + H1 all agree, price is at an H1 level, the session
            is London or New York, and no high-impact release is inside
            the blackout.
    Watch   at least two of the three agree, news is clear, and either
            the level or the session condition is met.
    Info    everything else, every doji, and anything in a news blackout.

A doji has no direction. It can be logged and displayed but cannot be
Strong, because "no opinion" is not an opinion.
"""

import datetime as dt
from bisect import bisect_right

import config
from data import calendar
from signalfeed.indicators import ema, pivots


TF_SECONDS = {
    "M5": 300,
    "M15": 900,
    "H1": 3600,
    "H4": 14400,
    "D1": 86400,
}


def _config_float(name, default):
    try:
        return float(getattr(config, name, default))
    except (TypeError, ValueError):
        return float(default)


def session_name(when):
    """London, New York, their overlap, or None. All hours are UTC."""
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)

    hour = when.hour + when.minute / 60.0

    london = 8.0 <= hour < 17.0
    new_york = 13.0 <= hour < 22.0

    if london and new_york:
        return "overlap"
    if london:
        return "london"
    if new_york:
        return "newyork"
    return None


def tier_for(direction, agree, near_level, session_open, news_clear):
    """Return the tier for one event. See the module docstring."""
    if direction == 0:
        return "Info"

    if agree == 3 and near_level and session_open and news_clear:
        return "Strong"

    if agree >= 2 and news_clear and (near_level or session_open):
        return "Watch"

    return "Info"


class Context:
    """
    A read-only view of the higher timeframes at one moment.

    Built once per feed pass. EMAs and pivots are precomputed over the
    fetched series, then indexed at the event's close time, so every
    event in the pass is judged on the same data the market had then.
    """

    def __init__(self, series):
        self.series = series or {}

        self._times = {
            tf: [int(bar["time"]) for bar in bars]
            for tf, bars in self.series.items()
            if bars
        }

        self._ema = {}

        for timeframe, period in (("D1", 200), ("H4", 200), ("H1", 50)):
            bars = self.series.get(timeframe) or []
            self._ema[timeframe] = (
                ema([float(bar["close"]) for bar in bars], period)
                if bars else []
            )

        self._pivots = pivots(
            self.series.get("H1") or [],
            left=3,
            right=3,
            bar_seconds=TF_SECONDS["H1"],
        )
        self._pivot_times = [pivot["time"] for pivot in self._pivots]

    def _completed_index(self, timeframe, when_epoch):
        times = self._times.get(timeframe) or []

        if not times:
            return -1

        seconds = TF_SECONDS[timeframe]
        return bisect_right(times, float(when_epoch) - seconds) - 1

    def trend(self, timeframe, when_epoch):
        """UP when the last completed close is above its EMA, else DOWN."""
        index = self._completed_index(timeframe, when_epoch)

        if index < 0:
            return None

        values = self._ema.get(timeframe) or []

        if index >= len(values) or values[index] is None:
            return None

        close = float(self.series[timeframe][index]["close"])

        return "UP" if close > values[index] else "DOWN"

    def nearest_level(self, when_epoch, price, atr_value):
        """
        The closest confirmed H1 pivot among the most recent 40.

        Distance is returned both in price and in the event timeframe's
        ATR, because 1.00 on gold means something very different on M5
        and H4.
        """
        if not self._pivots:
            return None

        end = bisect_right(self._pivot_times, float(when_epoch)) - 1

        if end < 0:
            return None

        start = max(0, end - 39)
        best = None

        for pivot in self._pivots[start:end + 1]:
            distance = abs(float(price) - float(pivot["price"]))

            if best is None or distance < best["distance"]:
                best = {
                    "price": round(float(pivot["price"]), 3),
                    "kind": pivot["kind"],
                    "distance": round(distance, 3),
                    "distance_atr": (
                        round(distance / float(atr_value), 3)
                        if atr_value else None
                    ),
                }

        return best

    def news(self, when):
        """
        (clear, event_name) for the high-impact calendar.

        A failure to read the calendar is treated as clear for the feed.
        This is an alert observer, not a trading gate: refusing to label
        an event because a schedule could not be read would hide real
        price action without protecting anything.
        """
        try:
            result = calendar.check(
                when=when,
                blackout_minutes=int(
                    _config_float("SIGNAL_FEED_NEWS_BLACKOUT_MINUTES", 60)
                ),
                cooldown_minutes=int(
                    _config_float("SIGNAL_FEED_NEWS_BLACKOUT_MINUTES", 60)
                ),
            )
        except Exception:
            return True, None

        event = result.get("event") or {}

        return bool(result.get("pass")), event.get("name")
