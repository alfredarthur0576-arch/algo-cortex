"""
SHADOW LEDGER - hypothetical trades for refused setups
=======================================================

What this is for
----------------

A gate that refuses 1,824 setups tells you nothing about whether those
setups were worth taking. The refusal count is a statement about the
gate's rule, not about the market. The only way to know what a gate
costs is to trade what it refused and compare, which is what this does.

The rules it follows are deliberately identical to the baseline's:

  * same entry timing  - the same bar the refusal happened on
  * same stop and target - taken from the verdict, which computed them
    at PLAN_OR_SIZING, BEFORE ENTRY_LOCATION runs. They are not
    re-derived, so a shadow trade cannot accidentally get a better
    stop than the trade that was actually taken.
  * same sizing        - likewise, from the verdict
  * same costs         - same spread, same slippage, same legs
  * same exit rules    - same ordering, including the pessimism:
    a bar that touches both stop and target is booked as the TARGET,
    because the baseline books the high before the low, and a shadow
    ledger that resolves ambiguity the other way would flatter itself.

What it must never do
---------------------

A shadow trade is not a trade. It must not:

  * touch a broker - this module imports none, and creates none
  * touch the filesystem - no account file, no position file, no log
  * change a decision - it is called AFTER the refusal is returned
  * reach the report - every figure it produces is prefixed SHADOW and
    is written to its own structure, never merged into trade results

It is pure arithmetic over floats. If deleting this file could change
a trade, this file is wrong.

The broker's singleton persists to disk on every mutation via
`on_change`, so a shadow ledger built on a PaperBroker would have been
the single most dangerous thing in this project. It is deliberately
not built on one.
"""

import config


SHADOW = "SHADOW"

# Filled in at report time, never mid-flight.
_OBSERVED = "OBSERVED"
_MODELLED = "MODELLED"
_CONFIG_FALLBACK = "CONFIG_FALLBACK"


def _economics(canonical):
    spec = config.INSTRUMENTS.get(canonical) or {}
    return (
        float(spec.get("pip") or 0.0001),
        float(spec.get("pip_value") or 1.0),
        int(spec.get("digits") or 3),
    )


class ShadowTrade(object):
    """One hypothetical trade. A bag of numbers; it does nothing."""

    __slots__ = (
        "canonical", "direction", "blocker", "lot_size", "entry_ref",
        "stop_loss", "take_profit", "opened_at", "spread_pips",
        "spread_source", "slip_pips", "risk_pips", "target_pips",
        "exit_ref", "exit_reason", "closed_at", "mfe_pips",
        "mae_pips", "r", "net_pips", "gross_pips",
    )

    def __init__(self, **kw):
        for slot in self.__slots__:
            setattr(self, slot, kw.get(slot))
        # Excursion counters default to zero rather than None. They are
        # compared with max()/min() on the first bar, and a trade built
        # by hand rather than by consider() would otherwise raise on the
        # first update.
        self.mfe_pips = self.mfe_pips or 0.0
        self.mae_pips = self.mae_pips or 0.0

    @property
    def is_win(self):
        return (self.r or 0.0) > 0

    @property
    def net_profit(self):
        """
        Money, on the same arithmetic the broker uses.

        move in pips x pip_value x lots. Costs are already inside
        entry_ref and exit_ref, so nothing is deducted twice - exactly
        as paper/broker.py::_close does it.
        """
        pip_size, pip_value, _ = _economics(self.canonical)
        if not pip_size:
            return 0.0
        return (self.net_pips or 0.0) * pip_value * (self.lot_size or 0.0)

    def as_dict(self):
        row = {"label": SHADOW}
        for slot in self.__slots__:
            value = getattr(self, slot)
            if isinstance(value, float):
                value = round(value, 4)
            row[slot] = value
        row["is_win"] = self.is_win
        row["net_profit"] = round(self.net_profit, 2)
        return row


class ShadowLedger(object):
    """
    Collects hypothetical trades. Holds no money and no positions in
    any account - only this list.
    """

    def __init__(self, canonical):
        self.canonical = canonical
        self.opened = []
        self.closed = []
        self.skipped = {"no_plan": 0, "no_sizing": 0, "cap": 0}

    # ---- opening -------------------------------------------------

    def consider(self, verdict, bar, spread_points, spread_source,
                 max_concurrent=1):
        """
        Record a hypothetical trade for a refused setup.

        Called with a verdict that ALREADY refused. Returns the
        ShadowTrade, or None if it could not be constructed - and a
        None is counted rather than silently dropped, so a shadow
        ledger that quietly refused to represent half the blocks
        cannot masquerade as a clean result.
        """
        blockers = (verdict.get("entry_location") or {}).get("blockers") or []
        code = None
        for blocker in blockers:
            candidate = blocker.get("code")
            if candidate in ("AT_SUPPORT", "AT_RESISTANCE"):
                code = candidate
                break

        if code is None:
            return None

        if len(self.opened) >= max_concurrent:
            self.skipped["cap"] += 1
            return None

        lots = verdict.get("lot_size") or verdict.get("lots")
        stop = verdict.get("stop_loss")
        target = verdict.get("take_profit")

        if not lots or not stop:
            self.skipped["no_plan"] += 1
            return None

        if lots <= 0:
            self.skipped["no_sizing"] += 1
            return None

        direction = verdict.get("direction")
        if direction not in ("BUY", "SELL"):
            return None

        pip_size, _, _ = _economics(self.canonical)
        point = float(
            (config.INSTRUMENTS.get(self.canonical) or {}).get("point")
            or 0.001
        ) or 0.001
        slip_pips = float(config.PAPER_SLIPPAGE_PIPS)
        spread_pips = (float(spread_points or 0.0) * point) / (pip_size or 1)

        # The same fill the broker would have made.
        half = spread_pips / 2.0
        close = float(bar["close"])
        entry_ref = (
            close + half + slip_pips if direction == "BUY"
            else close - half - slip_pips
        )

        # PIPS, not price. This was left in price units, which on gold
        # made every R ten times too large: a stop defined as 50 pips
        # read as 50 "pips" of price, so a stopped trade reported
        # -12R instead of -1.2R and the whole expectancy was fiction.
        # Anything computed from here on divides by pip_size.

        risk_pips = abs(entry_ref - stop) / (pip_size or 1.0)
        target_pips = (
            abs(target - entry_ref) / (pip_size or 1.0) if target else 0.0
        )

        if risk_pips <= 0:
            self.skipped["no_plan"] += 1
            return None

        trade = ShadowTrade(
            canonical=self.canonical,
            direction=direction,
            blocker=code,
            lot_size=lots,
            entry_ref=round(entry_ref, 6),
            stop_loss=stop,
            take_profit=target,
            opened_at=bar.get("time"),
            spread_pips=round(spread_pips, 4),
            spread_source=spread_source,
            slip_pips=slip_pips,
            risk_pips=round(risk_pips, 4),
            target_pips=round(target_pips, 4),
            mfe_pips=0.0,
            mae_pips=0.0,
        )

        self.opened.append(trade)
        return trade

    # ---- closing -------------------------------------------------

    def update(self, bar, spread_points, position=None):
        """
        Resolve open shadow trades against one bar.

        Mirrors the baseline's exit order exactly, including its
        optimism in the baseline's favour being mirrored in ours
        against us: high is examined before low, so a bar that spans
        both the stop and the target books the TARGET, the same as
        paper/simulator.py.
        """
        pip_size, _, _ = _economics(self.canonical)
        point = float(
            (config.INSTRUMENTS.get(self.canonical) or {}).get("point")
            or 0.001
        ) or 0.001
        spread_pips = (float(spread_points or 0.0) * point) / (pip_size or 1)
        half = spread_pips / 2.0
        slip = float(config.PAPER_SLIPPAGE_PIPS)

        still_open = []

        for trade in self.opened:
            if position is not None and trade is not position:
                still_open.append(trade)
                continue

            high = float(bar["high"])
            low = float(bar["low"])
            opened = float(bar.get("open", bar["close"]))

            if trade.direction == "BUY":
                trade.mfe_pips = max(
                    trade.mfe_pips, (high - trade.entry_ref) / pip_size
                )
                trade.mae_pips = min(
                    trade.mae_pips or 0.0,
                    (low - trade.entry_ref) / pip_size,
                )
            else:
                trade.mfe_pips = max(
                    trade.mfe_pips, (trade.entry_ref - low) / pip_size
                )
                trade.mae_pips = min(
                    trade.mae_pips or 0.0,
                    (trade.entry_ref - high) / pip_size,
                )

            reason, level = self._exit_for(trade, opened, high, low)

            if reason is None:
                still_open.append(trade)
                continue

            if trade.direction == "BUY":
                exit_ref = level - half - slip
                gross = exit_ref - trade.entry_ref
            else:
                exit_ref = level + half + slip
                gross = trade.entry_ref - exit_ref

            trade.gross_pips = gross / pip_size
            trade.net_pips = (gross / pip_size) - 2 * slip
            trade.r = (gross / pip_size) / trade.risk_pips if trade.risk_pips else 0.0
            trade.exit_ref = round(exit_ref, 6)
            trade.exit_reason = reason
            trade.closed_at = bar.get("time")
            self.closed.append(trade)

        self.opened = still_open
        return len(still_open)

    @staticmethod
    def _exit_for(trade, opened, high, low):
        """(reason, level) or (None, None). Order matches the baseline."""
        stop = trade.stop_loss
        target = trade.take_profit

        # 1. Gap straight through the stop, filled at the stop.
        if trade.direction == "BUY" and opened <= stop:
            return "STOP", stop
        if trade.direction == "SELL" and opened >= stop:
            return "STOP", stop

        # 2. High before low, exactly as the baseline books it.
        if target is not None:
            if trade.direction == "BUY" and high >= target:
                return "TARGET", target
            if trade.direction == "SELL" and low <= target:
                return "TARGET", target

        # 3. The stop, intrabar.
        if trade.direction == "BUY" and low <= stop:
            return "STOP", stop
        if trade.direction == "SELL" and high >= stop:
            return "STOP", stop

        return None, None

    def close_all(self, bar, reason="END OF DATA"):
        """Close whatever is left, at the last close. Never invents a win."""
        pip_size, _, _ = _economics(self.canonical)
        last = float(bar["close"])

        for trade in list(self.opened):
            if trade.direction == "BUY":
                gross = last - trade.entry_ref
            else:
                gross = trade.entry_ref - last
            trade.gross_pips = gross / pip_size
            trade.net_pips = trade.gross_pips
            trade.r = trade.gross_pips / trade.risk_pips if trade.risk_pips else 0.0
            trade.exit_ref = round(last, 6)
            trade.exit_reason = reason
            trade.closed_at = bar.get("time")
            self.closed.append(trade)

        self.opened = []


# ============================================================
# REPORTING
# ============================================================

def summarise(trades):
    """
    Per-blocker-code statistics. Pure function of a list.

    Expectancy is in R and costs are already inside entry/exit, so it
    is the figure comparable with the baseline's expectancy.
    """
    groups = {}

    for trade in trades:
        code = trade.blocker or "UNCLASSIFIED"
        groups.setdefault(code, []).append(trade)

    rows = []

    for code in sorted(groups):
        items = groups[code]
        n = len(items)
        wins = [t for t in items if t.is_win]

        net = sum(t.net_profit for t in items)
        r_total = sum((t.r or 0.0) for t in items)

        gross_win = sum(t.net_profit for t in wins)
        gross_loss = abs(sum(
            t.net_profit for t in items if not t.is_win
        ))

        equity = 0.0
        peak = 0.0
        max_dd = 0.0
        for trade in items:
            equity += trade.net_profit
            peak = max(peak, equity)
            max_dd = max(max_dd, peak - equity)

        observed = [t for t in items if t.spread_source == _OBSERVED]
        modelled = [t for t in items if t.spread_source == _MODELLED]
        fallback = [
            t for t in items if t.spread_source == _CONFIG_FALLBACK
        ]

        rows.append({
            "label": SHADOW,
            "blocker": code,
            "n": n,
            "wins": len(wins),
            "win_rate": round(100.0 * len(wins) / n, 1) if n else 0.0,
            "net_profit": round(net, 2),
            "expectancy_r": round(r_total / n, 4) if n else 0.0,
            "expectancy_money": round(net / n, 2) if n else 0.0,
            "profit_factor": (
                round(gross_win / gross_loss, 3) if gross_loss else None
            ),
            "max_drawdown": round(max_dd, 2),
            "spread_sources": {
                _OBSERVED: len(observed),
                _MODELLED: len(modelled),
                _CONFIG_FALLBACK: len(fallback),
            },
            "mean_spread_pips": round(
                sum(t.spread_pips or 0 for t in items) / n, 4
            ) if n else 0.0,
            "slip_pips_per_side": config.PAPER_SLIPPAGE_PIPS,
            "exits": _exits(items),
        })

    return rows


def _exits(items):
    counts = {}
    for trade in items:
        key = trade.exit_reason or "OPEN"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))