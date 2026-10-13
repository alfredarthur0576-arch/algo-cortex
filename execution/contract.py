"""
The execution contract.

Broker-agnostic by construction: nothing here names a broker, a
symbol or an account type. An instrument is referenced by its
canonical name, because canonical names are this project's names and
translating them to a broker's naming is the backend's job.

The position shape
------------------
`positions()` must return dictionaries with exactly the keys the
paper broker's `to_dict()` already produces. That is not tidiness,
it is the reason the dashboard needs no changes to run against MT5:
the positions table, the P/L arithmetic and the learning layer's
outcome recording all already read that shape, and if the MT5 backend
invented its own they would silently read None from a live account
while working fine on paper.
"""

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


# ============================================================
# ERRORS
# ============================================================

class ExecutionError(Exception):
    """
    Anything that stopped an order.

    Carries a `reason` string written for a human, because every
    consumer of this is a screen and "order failed" with no
    explanation is indistinguishable from a broken button.
    """

    def __init__(self, reason, code=None, detail=None):
        super().__init__(reason)

        self.reason = reason
        self.code = code
        self.detail = detail or {}


from providers.platform_gate import LiveTradingBlocked


# ============================================================
# REQUESTS AND RESULTS
# ============================================================

@dataclass
class OrderRequest:
    """
    One order, in broker-neutral terms.

    A stop loss is required by the caller, not by this class, so
    that the reason for the refusal is raised in one place with a
    message about stop loss rather than a generic validation error
    here. The backends still refuse to build a request without one,
    because a second independent check on the most important rule is
    worth the small duplication.
    """

    canonical: str
    direction: str              # BUY or SELL
    lots: float
    stop_loss: float | None = None
    take_profit: float | None = None

    comment: str = "ALgO"
    magic: int = 0

    # Deduplication. Set by the caller when it is retrying, so a
    # backend can refuse a second identical order rather than
    # opening two.
    idempotency_key: str | None = None

    def normalised(self):
        """A copy with direction upper-cased and floats coerced."""
        return OrderRequest(
            canonical=self.canonical,
            direction=str(self.direction).strip().upper(),
            lots=float(self.lots),
            stop_loss=(
                float(self.stop_loss)
                if self.stop_loss not in (None, "", 0, 0.0) else None
            ),
            take_profit=(
                float(self.take_profit)
                if self.take_profit not in (None, "", 0, 0.0) else None
            ),
            comment=str(self.comment)[:31],
            magic=int(self.magic or 0),
            idempotency_key=self.idempotency_key,
        )

    def signature(self):
        """
        A stable fingerprint of the order's intent.

        Used to detect a duplicate submission. Deliberately excludes
        the stop and target, because a user correcting a typo in the
        stop and resubmitting means a different order, whereas the
        same instrument, direction and size submitted twice within a
        few seconds is a double click.

        Normalises internally rather than relying on the caller to do
        it first. `direction` is a plain string field, so a raw
        signature() on an un-normalised request produced "XAUUSD|buy"
        while the same order normalised produced "XAUUSD|BUY" - two
        fingerprints for one order, and the duplicate check silently
        failing to match. The backends already called normalised() but
        nothing forced them to.
        """
        clean = self.normalised()

        return "|".join([
            str(clean.canonical).strip().upper(),
            clean.direction,
            f"{float(clean.lots):.2f}",
        ])


@dataclass
class OrderResult:
    """
    The outcome of one attempt.

    `ok` means the position exists at the broker, not that the
    request was sent successfully. MT5 will happily return
    ORDER_RETCODE_DONE and the position will not be in the book for
    another moment, and a partial fill is not a fill. The backend
    therefore confirms the fill before setting ok.
    """

    ok: bool
    backend: str = "unknown"
    ticket: int | None = None
    broker_symbol: str | None = None

    direction: str | None = None
    lots: float | None = None
    entry: float | None = None
    stop_loss: float | None = None
    take_profit: float | None = None

    # Server-side detail. `retcode_comment` is the broker's own
    # explanation and is frequently more useful than `reason`,
    # because it is written by the rejection system rather than by
    # this code guessing what went wrong.
    retcode: int | None = None
    retcode_comment: str | None = None
    reason: str | None = None

    # RETCODE_RETRY means the price moved and the request may be
    # re-sent with a fresh quote.
    retryable: bool = False

    account: str | None = None
    raw: dict = field(default_factory=dict)

    def to_dict(self):
        return {
            "ok": self.ok,
            "backend": self.backend,
            "ticket": self.ticket,
            "broker_symbol": self.broker_symbol,
            "direction": self.direction,
            "lots": self.lots,
            "entry": self.entry,
            "stop_loss": self.stop_loss,
            "take_profit": self.take_profit,
            "retcode": self.retcode,
            "retcode_comment": self.retcode_comment,
            "reason": self.reason,
            "retryable": self.retryable,
            "account": self.account,
            "raw": self.raw,
        }


# ============================================================
# THE PROTOCOL
# ============================================================

@runtime_checkable
class ExecutionBackend(Protocol):
    """
    What every execution destination must provide.

    Deliberately small. A bigger interface looks tidier and would
    force the paper broker to implement methods that mean nothing
    without a real broker behind them.
    """

    name: str

    def available(self) -> bool:
        """Can this backend accept an order right now?"""

    def place(self, request: OrderRequest) -> OrderResult:
        """Open one position with a stop loss."""

    def close(self, ticket: int, reason: str = "MANUAL") -> OrderResult:
        """Close one position at market."""

    def close_all(self, reason: str = "CLOSE ALL") -> list:
        """Close everything this backend owns."""

    def positions(self) -> list:
        """Open positions, in the paper broker's dictionary shape."""

    def account(self) -> dict:
        """
        Balance, equity and mode.

        Must include `is_demo` and `mode`, because the dashboard
        displays them and a screen that cannot say whether it is
        talking to simulated money is a screen that will eventually
        be wrong about it.
        """

    def status(self) -> dict:
        """Everything the Admin and Trade screens need to explain state."""