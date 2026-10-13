"""
Intelligence sources
=====================

Advisory material that is read, summarised and reported. Nothing in
this package influences a trade.

The distinction is structural rather than a matter of discipline.
Nothing here is imported by core/signals.py, risk/, scanner.py or
execution/, so a signal cannot be produced from it and a position
cannot be sized by it. There is no import path from intelligence to
a broker, and that is checked by test_telegram_intel.py rather than
promised here.

Why the separation matters
--------------------------

Telegram channels are written to persuade, not to be audited. They
routinely omit the losing calls, quote entry prices they never got,
and update a "target" the moment price moves. Feeding that into a
scoring engine imports hindsight as though it were evidence, and the
result looks exactly like a system that works.

So this material is read as opinion. Where it can be checked -
against the broker's own prices and against ALgO's own indicators -
it is checked. Where it cannot, it is reported as unverified rather
than believed.

What is in here
---------------

    telegram/credentials.py   where an API id and hash come from
    telegram/client.py        read-only access to selected chats
    telegram/sanitize.py      treating post text as data, not orders
    gold_signals.py           extracting structured claims from posts
    reliability.py            trust, staleness, duplication, conflict
    compare.py                opinion against broker price and analysis
    report.py                 the written assessment

The gold reports elsewhere in this project are about plumbing: is
the price real, is it fresh, is the precision right. This is about
something different and less verifiable - what other people believe
is happening, and how that lines up with what the broker is
actually quoting.
"""

ADVISORY_ONLY = True

__all__ = ["ADVISORY_ONLY"]
