"""
Exit manager - the basket profit-exit rule (config-driven).

Preregistered in docs/TRIAL_LOG.md (2026-12-12) before testing:

  Basket (>= BASKET_MIN_POSITIONS open on one symbol):
    close ALL when combined NET profit >= $1.00 per 0.01 lot of
    total basket volume; or accept $0.70 per 0.01 lot once the
    observed peak has reached $0.70 and profit has fallen back
    from that peak (still >= $0.70). Never at a net loss.
  Single position:
    arm at NET >= $2.00 per 0.01 lot; close on a 30% giveback
    from the observed peak; hard close at NET >= $8.00 per 0.01.
  Exactly 2 positions: neither rule applies (hold to SL/TP).

NET profit = terminal position profit (fills at ask/bid, swap
included by MT5) minus measured commission
(config.COMMISSION_PER_LOT_USD x lots).

One book: EVERY position on the account is treated the same -
bot, manual-phone and sampler magics alike. Magic numbers are
reporting tags only, never permissions. The broker-side stop
loss on every position is never removed or widened here: this
module only ever closes whole positions, at a profit, and only
when its master switch (config.AUTO_CLOSE_ENABLED) is on.

Strategy-mode separation (Master Brief Item 2): symbols in
"trend" mode (config.SYMBOL_STRATEGY_MODE) are skipped
entirely - trend positions exit via broker stops/targets
and trend exits only, because the profit-exit rule would
cut the rare large winners trend following earns from.
"""

import config


def net_profit(position, commission_per_lot):
    try:
        profit = float(position.get("profit") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    try:
        lots = float(position.get("volume") or position.get("lots") or 0)
    except (TypeError, ValueError):
        lots = 0.0
    return profit - float(commission_per_lot or 0.0) * lots


def _commission_for(canonical):
    table = getattr(config, "COMMISSION_PER_LOT_USD", {}) or {}
    return float(table.get(canonical, 0.0) or 0.0)


def _lots_of(position):
    try:
        return float(position.get("volume")
                     or position.get("lots") or 0)
    except (TypeError, ValueError):
        return 0.0


def symbol_mode(canonical):
    """
    Strategy mode for a symbol (Master Brief Item 2):
    "fast_basket" (profit-exit rule applies) or "trend"
    (stops/trend exits only; the rule never touches it).
    Per-symbol config, never magic numbers. Broker names
    (XAUUSDz) resolve by canonical prefix; unlisted symbols
    use config.SYMBOL_MODE_DEFAULT.
    """
    table = getattr(config, "SYMBOL_STRATEGY_MODE", {}) or {}
    default = str(getattr(config, "SYMBOL_MODE_DEFAULT",
                          "fast_basket") or "fast_basket").lower()
    name = str(canonical or "").upper()
    if name in table:
        return str(table[name] or default).lower()
    for known, mode in table.items():
        if name.startswith(str(known).upper()):
            return str(mode or default).lower()
    return default


class ExitManager:
    """
    Stateful evaluator: peaks are tracked per basket (by symbol and
    ticket set) and per single ticket, across passes. Stateless
    callers get correct single-pass behaviour; the scanner owns one
    instance for the process lifetime.
    """

    def __init__(self):
        self._basket_peak = {}   # canonical -> (frozenset tickets, peak)
        self._single_peak = {}   # ticket -> peak net

    def reset(self):
        self._basket_peak.clear()
        self._single_peak.clear()

    def evaluate(self, positions, close_fn, canonical_of=None,
                 enabled=None, mode_of=None):
        """
        Evaluate the rule over one book snapshot.

        positions: iterable of dicts with ticket, symbol/canonical,
        volume (or lots) and profit - the MT5 position shape.
        close_fn(ticket, reason) performs ONE close and returns a
        dict-like result (route.close_any shape).
        canonical_of(position) -> canonical name; defaults to the
        position's own "canonical" key, falling back to "symbol".
        mode_of(canonical) -> "fast_basket" | "trend"; defaults to
        symbol_mode() (per-symbol config). Trend-mode groups are
        skipped entirely: no basket close, no single close, no
        peak tracking - their exits are stops/targets only.

        Returns the list of action dicts taken (closes attempted),
        each with ticket, reason, net and rule. When the master
        switch is off this is a no-op returning [].
        """
        enabled = (getattr(config, "AUTO_CLOSE_ENABLED", True)
                   if enabled is None else enabled)
        if not enabled:
            return []

        basket_min = int(getattr(config, "BASKET_MIN_POSITIONS", 3))
        actions = []

        grouped = {}
        seen_tickets = set()
        for position in positions or []:
            if not isinstance(position, dict):
                continue
            ticket = position.get("ticket")
            if ticket is None:
                continue
            seen_tickets.add(ticket)
            canonical = None
            if canonical_of is not None:
                try:
                    canonical = canonical_of(position)
                except Exception:
                    canonical = None
            canonical = canonical or position.get("canonical") \
                or position.get("symbol") or "?"
            grouped.setdefault(str(canonical).upper(), []).append(position)

        # Forget peaks for positions that are gone.
        for ticket in list(self._single_peak):
            if ticket not in seen_tickets:
                self._single_peak.pop(ticket, None)
        for canonical in list(self._basket_peak):
            tickets, _peak = self._basket_peak[canonical]
            if not tickets or not tickets.issubset(seen_tickets):
                self._basket_peak.pop(canonical, None)

        for canonical, group in grouped.items():
            # Strategy-mode separation (Item 2): trend symbols are
            # never touched by the profit-exit rule.
            _mode = None
            if mode_of is not None:
                try:
                    _mode = mode_of(canonical)
                except Exception:
                    _mode = None
            _mode = str(_mode or symbol_mode(canonical)).lower()

            if _mode != "fast_basket":
                self._basket_peak.pop(canonical, None)
                continue

            commission = _commission_for(canonical)
            nets = {
                p["ticket"]: net_profit(p, commission) for p in group
            }
            total_net = sum(nets.values())
            total_lots = sum(_lots_of(p) for p in group)
            scale = total_lots / 0.01 if total_lots > 0 else 0.0

            if len(group) >= basket_min:
                tickets = frozenset(nets)
                peak = self._basket_peak.get(canonical, (tickets, None))[1]
                if peak is None or self._basket_peak.get(
                        canonical, (None,))[0] != tickets:
                    peak = total_net
                peak = max(peak, total_net)
                self._basket_peak[canonical] = (tickets, peak)

                target = float(getattr(
                    config, "BASKET_CLOSE_PROFIT_USD_PER_001", 1.00)) * scale
                accept = float(getattr(
                    config, "BASKET_TRAILING_ACCEPT_USD_PER_001", 0.70)) * scale

                trigger = None
                if total_net >= target and total_net > 0:
                    trigger = "basket profit target"
                elif peak >= accept and total_net < peak \
                        and total_net >= accept:
                    trigger = "basket trailing accept"

                if trigger:
                    for position in group:
                        ticket = position["ticket"]
                        reason = (
                            "BASKET EXIT (%s): combined net $%.2f "
                            "on %s (%d positions)"
                            % (trigger, total_net, canonical, len(group)))
                        result = self._close(close_fn, ticket, reason)
                        actions.append({
                            "ticket": ticket, "canonical": canonical,
                            "reason": reason, "net": nets[ticket],
                            "rule": trigger, "ok": result,
                            "mode": _mode,
                        })
                    self._basket_peak.pop(canonical, None)
                continue

            if len(group) != 1:
                continue

            position = group[0]
            ticket = position["ticket"]
            net = nets[ticket]
            lots = _lots_of(position)
            single_scale = lots / 0.01 if lots > 0 else 0.0

            peak = max(self._single_peak.get(ticket, net), net)
            self._single_peak[ticket] = peak

            arm = float(getattr(
                config, "SINGLE_ARM_PROFIT_USD_PER_001", 2.00)) * single_scale
            hard = float(getattr(
                config, "SINGLE_HARD_CLOSE_USD_PER_001", 8.00)) * single_scale
            giveback = float(getattr(
                config, "SINGLE_TRAILING_GIVEBACK_PCT", 30.0)) / 100.0

            trigger = None
            if net >= hard and net > 0:
                trigger = "single hard close"
            elif peak >= arm and net > 0 \
                    and net <= peak * (1.0 - giveback):
                trigger = "single trailing giveback"

            if trigger:
                reason = (
                    "SINGLE EXIT (%s): net $%.2f, peak $%.2f on %s"
                    % (trigger, net, peak, canonical))
                result = self._close(close_fn, ticket, reason)
                actions.append({
                    "ticket": ticket, "canonical": canonical,
                    "reason": reason, "net": net,
                    "rule": trigger, "ok": result,
                    "mode": _mode,
                })
                self._single_peak.pop(ticket, None)

        return actions

    @staticmethod
    def _close(close_fn, ticket, reason):
        try:
            result = close_fn(ticket, reason)
        except Exception:
            return False
        if isinstance(result, dict):
            return bool(result.get("ok", True))
        return bool(getattr(result, "ok", True))
