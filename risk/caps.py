"""
Risk - Instrument Lot Caps
=========================

A hard ceiling on position size for named instruments, applied after
position sizing has done its work.

Why a cap applied after sizing
------------------------------

Position sizing answers "how much can I afford to lose at this stop".
A cap answers "how much of this instrument do I want to hold at all".
They are different questions and both have to be asked, in that order:

  Sizing first, then cap.

Capping first would change the risk: 0.20 lots of gold with a 200-pip
stop is a $400 risk, not $50, and sizing has no way to know that. Capping
after means the cap only ever makes a position smaller, so risk can
never increase because of it. That ordering is the whole point.

A real example of why this is not theoretical. The recorded paper
account contains a GBP/JPY sell of 0.72 lots on a twelve-pip stop —
$15,033,816 of notional and $150,338 of margin on a $10,000 account.
Risk sizing was satisfied with that: twelve pips of stop meant the
dollar risk looked small, so the lot size came out large. Nothing
asked how much of the instrument was appropriate. A cap is a different
kind of question and catches a different kind of mistake.

Config, not hardcoded
---------------------

The caps live in config.INSTRUMENTS so each instrument carries its own
limit and adding an instrument does not mean editing this module. The
cap is applied by the broker on fill as well as here at plan time, so
the two cannot disagree about what was actually opened.
"""

import config


# ============================================================
# LOOKUP
# ============================================================

def cap_for(canonical):
    """
    The configured lot ceiling for an instrument, or None.

    None means no instrument-specific cap, and the sizing result
    stands. That is the default for the 14 instruments that were here
    before caps existed, so adding this module changed no behaviour
    anywhere except where a cap was explicitly configured.
    """
    spec = config.INSTRUMENTS.get(canonical)

    if not spec:
        return None

    value = spec.get("max_lots")

    if value is None:
        return None

    try:
        value = float(value)
    except (TypeError, ValueError):
        return None

    return value if value > 0 else None


def apply(canonical, lots):
    """
    Clamp a lot size to the instrument's cap.

    Returns a dict rather than a bare number, because the caller needs
    to know whether the cap bound. A silently clamped position is how a
    limit quietly stops being enforced, and the same reasoning
    calculate_lots() uses for the broker's own volume limits.
    """
    cap = cap_for(canonical)

    if cap is None or lots is None:
        return {
            "lots": lots,
            "cap": cap,
            "capped": False,
            "reason": "No instrument cap configured.",
        }

    try:
        lots = float(lots)
    except (TypeError, ValueError):
        return {
            "lots": lots,
            "cap": cap,
            "capped": False,
            "reason": "Lot size was not a number.",
        }

    if lots <= cap:
        return {
            "lots": lots,
            "cap": cap,
            "capped": False,
            "reason": f"{lots} is within the {cap} cap.",
        }

    return {
        "lots": cap,
        "cap": cap,
        "capped": True,
        "reason": (
            f"{lots} lots reduced to {cap}, the configured maximum "
            f"for {canonical}."
        ),
    }


def describe():
    """
    Every cap in force, for the dashboard and for the audit log.
    """
    rows = []

    for canonical in sorted(config.INSTRUMENTS):
        cap = cap_for(canonical)

        if cap is not None:
            rows.append({
                "canonical": canonical,
                "label": config.INSTRUMENTS[canonical].get("label"),
                "max_lots": cap,
            })

    return rows