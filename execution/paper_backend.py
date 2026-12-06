"""
Paper backend
=============

Adapts the existing `PaperBroker` to the execution contract.

This exists so that the MT5 backend can be compared against
something real. The two are interchangeable behind the same
interface, which is the property that makes demo validation worth
anything: the dashboard, the validation, the risk checks and the
positions table run identical code against either one.

The stop loss is mandatory here too, and for the same reason it is
mandatory in the MT5 backend. Two independent implementations of the
most important rule in the project is not redundancy to be cleaned
up; it is the reason the rule holds when one of them is wrong.
"""

import time

from execution.contract import OrderRequest, OrderResult, ExecutionError
from execution import audit
from paper.broker import ORDER_PATH


# Fingerprint -> when it was last submitted. Module level so it
# survives for the life of the process, which is what makes a
# double-click recognisable as one.
_RECENT_ORDERS = {}

# How long a fingerprint stays "recent". Ten seconds is long enough to
# cover a double click and a client retry, and short enough that a
# genuine second decision on the same instrument is never caught.
DUPLICATE_WINDOW_SECONDS = 10.0


class PaperBackend:
    """Simulated execution. Virtual money, always available."""

    name = "paper"

    def available(self):
        return True

    # ---- placing -----------------------------------------------

    def place(self, request: OrderRequest) -> OrderResult:
        request = request.normalised()

        audit.record("place_attempt", request=request,
                     extra={"backend": self.name})

        if request.direction not in ("BUY", "SELL"):
            return OrderResult(
                ok=False, backend=self.name,
                reason=f"Direction must be BUY or SELL, "
                       f"not {request.direction!r}.",
            )

        if request.stop_loss is None:
            return OrderResult(
                ok=False, backend=self.name,
                reason="A stop loss is required. No order is sent "
                       "without one.",
            )

        if request.take_profit is None:
            return OrderResult(
                ok=False, backend=self.name,
                reason="A take profit is required. No order is sent "
                       "without one.",
            )

        if request.lots <= 0:
            return OrderResult(
                ok=False, backend=self.name,
                reason="Lot size must be greater than zero.",
            )

        if request.lots > config_max_lots():
            return OrderResult(
                ok=False, backend=self.name,
                reason=(
                    f"Lots capped at {config_max_lots()} for paper "
                    f"execution. You asked for {request.lots}."
                ),
            )

        import config
        from paper.broker import get_broker

        broker = get_broker()
        spec = config.INSTRUMENTS.get(request.canonical)

        if spec is None:
            return OrderResult(
                ok=False, backend=self.name,
                reason=f"{request.canonical} is not a configured "
                       "instrument.",
            )

        if not spec.get("enabled", True):
            return OrderResult(
                ok=False, backend=self.name,
                reason=f"{spec.get('label')} is disabled in config.",
            )

        from providers import resolver

        try:
            quote = resolver.quote(request.canonical)

        except Exception as error:
            return OrderResult(
                ok=False, backend=self.name,
                reason=f"Could not read a price: {error}",
            )

        if not quote or not quote.get("mid"):
            return OrderResult(
                ok=False, backend=self.name,
                reason=(
                    f"No price available for {request.canonical}. "
                    "No data source is configured for it."
                ),
            )

        mid = quote["mid"]
        digits = int(quote.get("digits", spec.get("digits", 2)))

        # The stop must be on the losing side of the market, not
        # merely non-null.
        if request.direction == "BUY" and request.stop_loss >= mid:
            return OrderResult(
                ok=False, backend=self.name,
                reason=f"A BUY stop must sit below the market. Mid is "
                       f"{mid:.{digits}f} and the stop is "
                       f"{request.stop_loss:.{digits}f}.",
            )

        if request.direction == "SELL" and request.stop_loss <= mid:
            return OrderResult(
                ok=False, backend=self.name,
                reason=f"A SELL stop must sit above the market. Mid is "
                       f"{mid:.{digits}f} and the stop is "
                       f"{request.stop_loss:.{digits}f}.",
            )

        if request.direction == "BUY" and request.take_profit <= mid:
            return OrderResult(
                ok=False, backend=self.name,
                reason="A BUY take profit must sit above the market.",
            )

        if request.direction == "SELL" and request.take_profit >= mid:
            return OrderResult(
                ok=False, backend=self.name,
                reason="A SELL take profit must sit below the "
                       "market.",
            )

        # Duplicate submission guard.
        #
        # OrderRequest.signature() exists and its docstring says it is
        # "used to detect a duplicate submission", but nothing called
        # it - so a double-click on the Trade screen's order button,
        # or a client retrying a request it thought had failed, opened
        # two positions with one stop between them.
        #
        # The window is deliberately short. Two identical orders on the
        # same instrument, direction and size seconds apart is a double
        # click; the same order minutes apart is a decision. Ignoring
        # the stop and target, as signature() does, matters for the
        # second case: correcting a typo in the stop and resubmitting
        # is a different order and must still be allowed.
        fingerprint = request.normalised().signature()
        recent = _RECENT_ORDERS.get(fingerprint)

        now = time.time()

        if recent is not None and (now - recent) < DUPLICATE_WINDOW_SECONDS:
            return OrderResult(
                ok=False,
                backend=self.name,
                reason=(
                    "Identical order refused: a "
                    f"{request.canonical} {request.direction} of "
                    f"{request.lots} was submitted "
                    f"{now - recent:.1f}s ago. That is a double "
                    "submission, not a second decision. Change the "
                    "size or wait."
                ),
            )

        _RECENT_ORDERS[fingerprint] = now

        # Only recent entries are kept, so this cannot grow without
        # bound over a long-running process.
        for key, stamp in list(_RECENT_ORDERS.items()):
            if now - stamp > DUPLICATE_WINDOW_SECONDS:
                _RECENT_ORDERS.pop(key, None)

        position = broker.open_position(
            canonical=request.canonical,
            direction=request.direction,
            lots=request.lots,
            mid_price=mid,
            stop_loss=request.stop_loss,
            take_profit=request.take_profit,
            pattern_names=["MANUAL"],
            signal_id=request.idempotency_key,
            # Every order that reaches this backend came from a person
            # through the dashboard's order endpoint: the scanner and
            # autopilot call paper.broker directly and never route
            # through the selector. Without this the position inherited
            # the broker's default origin="bot", so a manual trade was
            # counted as evidence about the strategy and shown as a bot
            # trade for its whole life, including after it closed.
            #
            # `core.manual` already tags its own fills this way; this is
            # the same rule at the order-path entry point, and it is
            # stamped at open so the closed record inherits it.
            origin="manual",
        )

        result = OrderResult(
            ok=True,
            backend=self.name,
            ticket=int(position.ticket),
            broker_symbol=request.canonical,
            direction=request.direction,
            lots=float(position.lots),
            entry=float(position.entry),
            stop_loss=position.stop_loss,
            take_profit=position.take_profit,
            reason="Filled at the modelled spread and slippage.",
            account="paper",
        )

        audit.record("place_filled", request=request, result=result,
                     account="paper")

        return result

    # ---- closing -----------------------------------------------

    def close(self, ticket: int, reason: str = "ORDER CLOSE") -> OrderResult:
        audit.record("close_attempt", extra={"ticket": ticket,
                                             "backend": self.name})

        from core import signals as signal_engine

        # The reason is PASSED THROUGH, and closed_by says this is the
        # execution layer rather than a person. This method has always
        # accepted a `reason` and discarded it, and the engine below
        # hardcoded "MANUAL" in any case - so every close through the
        # order path was recorded as though a human had clicked it. That
        # is the specific confusion this pair of fields exists to remove.
        closed = signal_engine.close_position(
            int(ticket), reason=reason, closed_by=ORDER_PATH,
        )

        ok = bool(closed.get("ok"))

        result = OrderResult(
            ok=ok,
            backend=self.name,
            ticket=int(ticket),
            reason=closed.get("reason") or (
                "Closed." if ok else None
            ),
            account="paper",
            raw=closed,
        )

        audit.record(
            "close_done" if ok else "close_failed",
            result=result, account="paper",
        )

        return result

    def close_all(self, reason: str = "CLOSE ALL") -> list:
        from core import signals as signal_engine

        # core.signals.close_all() returns a SUMMARY DICT
        # ({"ok", "closed", "stopped", "results", "reason"}), not a
        # list. This iterated the dict directly, which yields its KEYS
        # as strings, and then called .get() on each one - so it raised
        # AttributeError every time and the endpoint returned HTTP 500.
        #
        # It failed even with nothing open, so this was not an edge
        # case: "Close all" was simply broken on this backend.
        outcome = signal_engine.close_all() or {}

        records = outcome.get("results") or []

        audit.record("close_all", extra={"backend": self.name,
                                         "count": outcome.get("closed", 0)},
                     account="paper")

        return [
            OrderResult(
                ok=True,
                backend=self.name,
                ticket=record.get("ticket"),
                # Each record says how it closed; a position that
                # filled at its stop did not close at the market, and
                # saying otherwise would misreport the exit.
                reason=record.get("close_reason") or reason,
                account="paper",
            )
            for record in records
            if isinstance(record, dict)
        ]

    # ---- reading -----------------------------------------------

    def positions(self):
        """Paper positions in the shared shape. No mapping needed."""
        from paper.broker import get_broker

        rows = []

        for position in get_broker().open_positions():
            data = position.to_dict()

            # The MT5 backend reports whether it owns a position.
            # Set here too so the dashboard does not branch on which
            # backend answered.
            data["managed"] = True
            data["source"] = "paper"

            rows.append(data)

        return rows

    def account(self):
        from paper.broker import get_broker

        broker = get_broker()
        summary = broker.summary()

        return {
            "broker": "Paper",
            "connected": True,
            "is_demo": True,
            "mode": "PAPER",
            "balance": broker.balance,
            "equity": broker.equity(),
            "floating_profit": summary.get("floating_profit", 0.0),
            "margin_free": summary.get("free_margin", 0.0),
            "margin": summary.get("used_margin", 0.0),
            "leverage": summary.get("leverage", 100),
            "currency": summary.get("currency", "USD"),
            "login": None,
            "server": None,
            "name": "Virtual",
            "open_positions": len(broker.open_positions()),
            "source": "paper",
        }

    def status(self):
        from paper.broker import get_broker

        return {
            "backend": self.name,
            "enabled": True,
            "demo_only": False,
            "connected": True,
            "demo_verified": False,
            "reason": None,
            "blocked_code": None,
            "account": None,
            "limits": {},
            "note": (
                "Simulated. Virtual money, modelled spread and "
                "slippage, pessimistic fills. Safe to trade without "
                "consequences."
            ),
        }


def config_max_lots():
    import config

    return config.FALLBACK_MAX_LOT