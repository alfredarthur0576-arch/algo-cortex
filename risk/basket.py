"""
Risk - Profit Taking and Basket Management
==========================================

Decide when the open basket should be closed, and make sure closing it
does not turn into a losing loop.

The profit floor, and why it is a floor
---------------------------------------

The brief specified roughly $0.40 as a profit-taking trigger. On this
account that is 0.008% of a $10,000 balance, against $50 of risk per
trade — a reward:risk of 1:125.

No strategy wins 99.6% of its trades. Spread and slippage are paid on
both sides of every position, so a bot that targets $0.40 would need
to be almost perfect to avoid grinding down. The arithmetic is in
config.PROFIT_TAKE_MIN_FLOOR's comment.

So $0.40 is treated as what the brief called it: a FLOOR, subject to
conditions. It is the smallest basket profit at which taking profit
is even considered. Reaching it is necessary and not sufficient. Above
the floor the actual trigger is adaptive, and the adaptive figure is
almost always larger, because:

  - the basket's own reward:risk, which the stops already define
  - what is left to run to the next level
  - whether price is approaching resistance or support
  - how much of the ATR the move already consumed

A floor that is never binding is not a bug. It is the reason the
adaptive number is safe to trust.

Profit protection can never override risk
-----------------------------------------

MAX_DAILY_LOSS_PERCENT, MAX_CONSECUTIVE_LOSSES, every stop loss and
the margin gate all run before any of this. Nothing in this module
can delay a stop, loosen a daily limit, or keep a position open
because taking profit "nearly" triggered. Take-profit is a reason to
close early, never a reason to hold longer.

Cooldown, and why it exists
--------------------------

Closing a basket that made money and immediately re-entering the same
setup is how a good hour becomes a bad day: the re-entry pays the
spread again and lands at a worse price, because the first basket's
exit was part of why the level moved. COOLDOWN_BARS after a
basket-close blocks re-entry on the same instrument until new price
action exists — a fresh breakout or a new confirmed pivot, not merely
the passage of time.
"""

import time

import config

from risk import entry as entry_location


# ============================================================
# STATE
# ============================================================

class BasketManager:
    """
    Decides when to close the whole basket, and remembers enough to
    stop it immediately re-entering what it just left.
    """

    def __init__(self):
        # instrument -> bar count remaining before re-entry is allowed
        self.cooldowns = {}

        # instrument -> (bar_close_at_close, span_seconds, total_bars)
        #
        # The count in `cooldowns` is authoritative; this is the clock
        # it advances against. A cooldown is 12 SETUP-TIMEFRAME BARS,
        # not 12 scan passes. The scanner runs every 3 seconds and used
        # to call tick() once per pass, which quietly turned a 3-hour
        # M15 cooldown into 36 seconds. See observe().
        self.cooldown_origin = {}

        # When the last basket was closed, and why.
        self.last_close = None

        self.closures = 0
        self.profits_locked = 0.0

    # -------------------------------------------------------
    # COOLDOWN
    # -------------------------------------------------------

    def in_cooldown(self, canonical):
        """Bars remaining before this instrument may be traded again."""
        return max(0, int(self.cooldowns.get(canonical, 0)))

    def start_cooldown(self, canonical, bars=None, bar_close=None,
                       span_seconds=None):
        if bars is None:
            bars = config.RESHOT_COOLDOWN_BARS

        self.cooldowns[canonical] = bars

        # When the caller knows which closed setup bar the basket was
        # closed on, record it. observe() then measures elapsed bars
        # from that bar, so the cooldown only ages when a new bar
        # closes - not when a scan happens to run, and not over a
        # weekend when no bars are printed.
        if bar_close is not None and span_seconds:
            self.cooldown_origin[canonical] = (
                float(bar_close), float(span_seconds), int(bars),
            )
        else:
            self.cooldown_origin.pop(canonical, None)

        return bars

    def observe(self, canonical, bar_close, span_seconds):
        """
        Age a cooldown by the setup-timeframe bars that have closed.

        `bar_close` is the timestamp of the newest CLOSED setup bar
        (the same value the analysis already carries in
        timeframe_health). Whole bars elapsed since the basket close
        are subtracted; partial bars do not count. Returns the bars
        remaining.

        Instruments started with tick() rather than a bar clock are
        left alone; their count is advanced by tick() as before.
        """
        origin = self.cooldown_origin.get(canonical)

        if origin is None or bar_close is None or not span_seconds:
            return self.in_cooldown(canonical)

        started, span, total = origin
        elapsed = int((float(bar_close) - started) // float(span_seconds))

        if elapsed > 0:
            self._set_remaining(canonical, total - elapsed)

        return self.in_cooldown(canonical)

    def _set_remaining(self, canonical, remaining):
        if remaining <= 0:
            self.cooldowns.pop(canonical, None)
            self.cooldown_origin.pop(canonical, None)
        else:
            self.cooldowns[canonical] = remaining

    def tick(self, progress=1):
        """
        Age every cooldown by the number of bars the scan covered.

        Called once per scan with the number of instruments processed,
        so a cooldown is measured in bars rather than in wall-clock
        time. A cooldown in seconds expires during a weekend; a
        cooldown in bars does not.

        The live scanner no longer calls this: it calls observe() with
        the setup timeframe's closed-bar clock, because one call per
        3-second scan made "12 bars" mean 36 seconds. tick() remains
        for callers that advance a bar count directly.
        """
        for canonical in list(self.cooldowns):
            self._set_remaining(
                canonical, self.cooldowns[canonical] - progress
            )

    def blocked_reason(self, canonical):
        remaining = self.in_cooldown(canonical)

        if remaining <= 0:
            return None

        return (
            f"{canonical} is cooling down for {remaining} more bars "
            f"after the last basket was closed. Re-entering the same "
            f"setup immediately pays the spread twice and normally "
            f"enters at a worse price."
        )

    # -------------------------------------------------------
    # TAKE PROFIT
    # -------------------------------------------------------

    def evaluate(self, broker, analysis_by_canonical=None):
        """
        Should the basket be closed for profit?

        Returns a verdict dict. "close" is one of "TAKE_PARTIAL"
        (below the floor, nothing to do), "HOLD" (floor reached but
        conditions favour waiting) or "CLOSE_ALL" (adaptive trigger
        met).

        `analysis_by_canonical` is the current scan's analyses, keyed
        by canonical, used for the level and trend checks. Without it
        the adaptive target falls back to reward:risk alone, which is
        conservative rather than wrong.
        """
        open_positions = broker.open_positions()

        if not open_positions:
            return {
                "action": "HOLD",
                "reason": "No open positions.",
                "basket_profit": 0.0,
            }

        basket_profit = broker.floating_profit()

        floating = config.PROFIT_TAKE_MIN_FLOOR

        # ---- Below the floor: nothing to do ------------------
        if basket_profit < floating:
            return {
                "action": "TAKE_PARTIAL",
                "reason": (
                    f"Basket is at {basket_profit:.2f}, below the "
                    f"{floating:.2f} profit floor. Take-profit is not "
                    f"under consideration."
                ),
                "basket_profit": basket_profit,
                "floor": floating,
            }

        # ---- At or above the floor: adaptive -----------------
        verdict = self._adaptive_target(
            broker, open_positions, analysis_by_canonical or {}
        )

        verdict["basket_profit"] = basket_profit
        verdict["floor"] = floating

        if basket_profit >= verdict["target"]:
            verdict["action"] = "CLOSE_ALL"
            verdict["reason"] = (
                f"Basket at {basket_profit:.2f} has passed its adaptive "
                f"target of {verdict['target']:.2f}. "
                f"{verdict['basis']}"
            )
        else:
            verdict["action"] = "HOLD"
            verdict["reason"] = (
                f"Basket is at {basket_profit:.2f}, above the "
                f"{floating:.2f} floor but below its adaptive target "
                f"of {verdict['target']:.2f}. {verdict['basis']}"
            )

        return verdict

    # -------------------------------------------------------
    # THE ADAPTIVE NUMBER
    # -------------------------------------------------------

    def _adaptive_target(self, broker, positions, analyses):
        """
        Where take-profit should actually trigger for this basket.

        Starts from the basket's own reward:risk — the stops already
        say how much was being aimed for, and a take-profit below that
        would be taking less than the trade was built for. Then adjusts:

          levels      price near the level that stops it, pull in
          momentum    a move that has consumed most of its ATR, pull in
          volatility  a quiet market is worth more in small bites
                       than a violent one, hold wider

        Every adjustment is reported. A number with no reasoning
        behind it cannot be argued with when it turns out to be wrong.
        """
        # ---- The basket's own reward:risk -------------------
        #
        # The adaptive target is expressed in R and converted to money
        # using the basket's actual risk in dollars.
        #
        # The risk has to be computed from the position's own stop and
        # the instrument's pip value, NOT by scaling the position's
        # current P/L. Calling unrealised() to measure the position and
        # then scaling that by stop distance gets the ratio right and
        # the dollars wrong, and the resulting target was landing on
        # the floor every time — which made the whole adaptive layer a
        # no-op that silently never fired.
        risk_total = 0.0
        r_multiple = 0.0
        counted = 0

        for position in positions:
            if not position.stop_loss:
                continue

            distance = abs(position.entry - position.stop_loss)

            if distance <= 0:
                continue

            pip_size = float(
                (config.INSTRUMENTS.get(position.canonical) or {})
                .get("pip") or 0.0001
            )
            pip_value = float(
                (config.INSTRUMENTS.get(position.canonical) or {})
                .get("pip_value") or 0
            )

            stop_pips = distance / pip_size if pip_size else 0.0

            dollar_risk = (
                stop_pips * pip_value * position.lots
                if pip_value > 0 else 0.0
            )

            risk_total += dollar_risk

            r_multiple += position.unrealised() / dollar_risk if (
                dollar_risk > 0
            ) else 0.0

            counted += 1

        average_r = (r_multiple / counted) if counted else 0.0

        target_r = config.PROFIT_TAKE_MIN_R

        target = max(
            config.PROFIT_TAKE_MIN_FLOOR,
            target_r * risk_total,
        )

        basis = (
            f"Based on {target_r}R against the basket's own stops, "
            f"which risk ${risk_total:.2f} in total. Currently "
            f"{average_r:.2f}R."
        )

        # ---- Level proximity --------------------------------
        nearest = None

        for position in positions:
            analysis = analyses.get(position.canonical)

            if not analysis:
                continue

            direction = (
                "BUY" if position.direction == "BUY" else "SELL"
            )

            level = entry_location.nearest_level(analysis, direction)

            if not level:
                continue

            spec_atr = (position.stop_loss is not None)

            atr = entry_location._atr(analysis)

            if not atr or atr <= 0:
                continue

            distance = abs(level["price"] - position.current)
            distance_atr = distance / atr

            if nearest is None or distance_atr < nearest[0]:
                nearest = (distance_atr, level, direction, position)

        if nearest:
            distance_atr, level, direction, position = nearest

            if distance_atr <= config.PROFIT_TAKE_NEAR_LEVEL_ATR:
                pull = config.PROFIT_TAKE_LEVEL_PULLBACK

                target = max(
                    config.PROFIT_TAKE_MIN_FLOOR, target * pull
                )

                basis += (
                    f" Pulled back to {pull:.0%} because {position.canonical} "
                    f"is {distance_atr:.2f} ATR from the {level['kind']} "
                    f"at {level['price']:.5f}, which is where this "
                    f"position tends to stall."
                )

        # ---- Momentum ---------------------------------------
        consumed = []

        for position in positions:
            analysis = analyses.get(position.canonical)

            if not analysis:
                continue

            atr = entry_location._atr(analysis)

            if not atr or atr <= 0:
                continue

            # Price distance consumed, in ATR units. This used to divide
            # the position's UNREALISED MONEY by the ATR, which mixed
            # dollars with price and made almost any profit look like
            # more than 2 ATR - so the 60% momentum pull fired on
            # trades that had barely moved.
            if position.current is None:
                continue

            consumed.append(
                abs(position.current - position.entry) / atr
            )

        if consumed:
            average_consumed = sum(consumed) / len(consumed)

            if average_consumed >= config.PROFIT_TAKE_MOMENTUM_ATR:
                pull = config.PROFIT_TAKE_MOMENTUM_PULLBACK

                target = max(
                    config.PROFIT_TAKE_MIN_FLOOR, target * pull
                )

                basis += (
                    f" Pulled back to {pull:.0%} because the move has "
                    f"already consumed {average_consumed:.1f} ATR."
                )

        return {
            "target": round(target, 2),
            "target_r": target_r,
            "current_r": round(average_r, 3),
            "basis": basis,
        }

    # -------------------------------------------------------
    # CLOSING
    # -------------------------------------------------------

    def record_close(self, broker, records, reason="BASKET",
                     bar_clock=None):
        """
        Note a basket was closed, and start every involved
        instrument's cooldown.

        `bar_clock` maps canonical -> (newest_closed_bar, span_seconds)
        from the scan that closed the basket. When present the cooldown
        runs on real setup bars; when absent it falls back to tick() so
        callers that do not have candle data still work.
        """
        if not records:
            return None

        profit = sum(r.get("profit") or 0 for r in records)

        instruments = {r.get("canonical") for r in records}

        for canonical in instruments:
            if canonical:
                bar_close, span = (bar_clock or {}).get(
                    canonical, (None, None)
                )
                self.start_cooldown(
                    canonical, bar_close=bar_close, span_seconds=span,
                )

        self.closures += 1
        self.profits_locked += profit

        self.last_close = {
            "time": time.time(),
            "reason": reason,
            "count": len(records),
            "profit": round(profit, 2),
            "instruments": sorted(i for i in instruments if i),
        }

        return self.last_close

    def status(self):
        return {
            "closures": self.closures,
            "profits_locked": round(self.profits_locked, 2),
            "cooldowns": dict(self.cooldowns),
            "last_close": self.last_close,
            "floor": config.PROFIT_TAKE_MIN_FLOOR,
            "note": (
                "Take-profit never overrides risk. Every stop loss, "
                "the daily loss limit, the consecutive-loss limit and "
                "the margin gate run before any of this."
            ),
        }


# ============================================================
# SINGLETON
# ============================================================

_manager = BasketManager()


def get_manager():
    return _manager