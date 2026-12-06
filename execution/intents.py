"""
Order intents and the unresolved-order halt
===========================================

Why this exists
---------------
`order_send` can return certainty, a definite rejection, or nothing at
all. The third case is the one that loses money: the terminal times out,
the connection drops, or the binding raises after the request has already
reached the broker. The order may be live. Retrying can open a second
position; assuming failure can leave an untracked one open.

The rule here is:

    write the intent before sending
    never resend an ambiguous attempt
    reconcile against the broker
    halt new entries if it cannot be reconciled

The intent row is written through `execution.audit`, which is append-only
and day-dated. It is therefore present before `order_send` is called and
survives a crash. This is deliberately not a new database table: Stage 0a
must not write the live ledger or database, and the order journal already
is the durable record of what this project tried to do.

The halt
--------
`halt()` is process-local. It stops new entries immediately; it does not
close anything and it does not stop a close (reducing exposure must always
be allowed). A restart clears it, which is why the unresolved order is
also left in the journal for the operator. Stage 0b's durable broker
reconciliation will replace this with a persisted halt; Stage 0a only
needs the in-process guarantee for one manual order.
"""

import threading
import uuid

from execution import audit


_halt = None
_lock = threading.Lock()


def new_intent_id():
    return uuid.uuid4().hex[:12]


def begin(request=None, symbol=None, payload=None, report=None,
          kind="open"):
    """
    Write the intent row BEFORE anything is sent. Returns its id.

    The payload is reduced to the fields that identify the order at the
    broker. A full MqlTradeRequest is not reproduced here; the audit
    already records the request, and duplicating every field would make
    the row harder, not easier, to read.
    """
    intent_id = new_intent_id()

    summary = None

    if payload:
        summary = {
            key: payload.get(key)
            for key in (
                "symbol", "volume", "price", "sl", "tp",
                "magic", "comment", "type",
            )
            if key in payload
        }

    audit.record(
        "order_intent",
        request=request,
        extra={
            "intent_id": intent_id,
            "kind": kind,
            "symbol": symbol,
            "idempotency_key": getattr(request, "idempotency_key", None),
            "status": "PENDING",
            "payload": summary,
            "report": report,
        },
    )

    return intent_id


def resolve(intent_id, ticket=None, detail=None):
    audit.record(
        "order_resolved",
        extra={
            "intent_id": intent_id,
            "status": "RESOLVED",
            "ticket": ticket,
            "detail": detail,
        },
    )


def reject(intent_id, retcode=None, detail=None):
    audit.record(
        "order_rejected",
        extra={
            "intent_id": intent_id,
            "status": "REJECTED",
            "retcode": retcode,
            "detail": detail,
        },
    )


def unknown(intent_id, reason, detail=None):
    audit.record(
        "order_unknown",
        extra={
            "intent_id": intent_id,
            "status": "UNKNOWN",
            "reason": reason,
            "detail": detail,
        },
    )


def halt_reason():
    with _lock:
        return _halt


def halt(code, reason):
    """
    Halt new entries with a named code. Idempotent: the first reason wins.

    The first reason is kept rather than overwritten because two
    unresolved orders are one condition, and replacing the text loses the
    first one.
    """
    global _halt

    with _lock:
        if _halt is None:
            _halt = f"{code}: {reason}"

        current = _halt

    audit.record(
        "order_halt",
        extra={"code": code, "reason": reason, "halt": current},
    )

    return current


def clear_halt():
    """Deliberate operator action, or test isolation. Never automatic."""
    global _halt

    with _lock:
        _halt = None
