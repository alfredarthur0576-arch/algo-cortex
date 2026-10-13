"""
Opinion against the broker
=========================

Comparing what channels say with what MetaTrader 5 actually quotes.

Why this is the only part of the module that can be checked
------------------------------------------------------------

Everything else here is unverifiable by construction. A channel's
claim that gold is heading to 4200 is a claim, and there is nothing
in a Telegram post that can be right or wrong.

This is the part that can be. The broker's bid and ask are facts
about the market right now, and a channel calling a level that
already passed is making a checkable statement. So every level in
every signal is compared against the live price, and the comparison
is reported whichever way it comes out.

Three outcomes, and the awkward one is the interesting one
-----------------------------------------------------------

    AGREES       the level is where price is, or was reached
    CONTRADICTS   price is elsewhere and the call does not fit
    UNREACHABLE  the level cannot be compared at all

Contradiction is the finding. A channel calling a short at 4100
while the broker quotes 4150 has told you something, and a report
that quietly dropped it would have been useless.

Unreachable matters just as much. A level 4% from spot is not
comparable to a live trade, and treating it as agreement would
inflate the apparent quality of a source.

Price source priority
---------------------

The broker first, always. If MetaTrader 5 is unavailable, this
module reports that and refuses to substitute another source: a
Telegram report whose whole value is being checked against the
broker has no meaning without the broker, and quietly comparing
Telegram against Yahoo would make the comparison look fine while
measuring something else.

Everything degrades safely. No terminal means no comparison, and the
report says so rather than omitting the section.
"""

from datetime import datetime, timezone


# ============================================================
# PRICE REFERENCE
# ============================================================

class PriceReference:
    """
    The broker's current quote, with its provenance.

    Every number in a comparison traces back to one of these, so a
    reader can see which terminal, which account, and how old the
    quote was at the moment of comparison.
    """

    def __init__(self, symbol, bid, ask, spread_points=None,
                 digits=None, point=None, age_ms=None, source=None,
                 trustworthy=True, fault=None):
        self.symbol = symbol
        self.bid = bid
        self.ask = ask
        self.spread_points = spread_points
        self.digits = digits
        self.point = point
        self.age_ms = age_ms
        self.source = source or "MetaTrader 5"
        self.trustworthy = trustworthy
        self.fault = fault

    @property
    def mid(self):
        if self.bid is None or self.ask is None:
            return None

        return (self.bid + self.ask) / 2.0

    @classmethod
    def from_provider(cls, canonical, provider=None):
        """
        Read the quote from MetaTrader 5.

        Returns (reference, reason). A reason rather than an
        exception, because "no terminal" is a state this module
        reports rather than an error it raises - and because
        substituting another source here would defeat the entire
        point of the comparison.
        """
        try:
            if provider is None:
                from providers import resolver

                resolver.resolve()
                provider = resolver.get_provider_for(canonical)

            if provider is None:
                return None, (
                    "No provider serves "
                    f"{canonical}. The broker quote is the reference "
                    f"for every comparison here, and there is no "
                    f"substitute for it."
                )

            if not provider.is_available():
                return None, (
                    "MetaTrader 5 is not attached, so there is no "
                    "broker price to compare against. Nothing else is "
                    "used in its place: comparing Telegram against "
                    "another feed would answer a different question."
                )

            import time

            received = time.time()
            quote = provider.quote(canonical)

            if not quote:
                return None, (
                    f"The terminal returned no quote for {canonical}."
                )

            msc = quote.get("time_msc") or 0

            age_ms = (
                (received - msc / 1000.0) * 1000.0 if msc else None
            )

            return cls(
                symbol=quote.get("symbol") or canonical,
                bid=quote.get("bid"),
                ask=quote.get("ask"),
                spread_points=quote.get("spread_points"),
                digits=quote.get("digits"),
                point=quote.get("point"),
                age_ms=age_ms,
                source="MetaTrader 5",
                trustworthy=quote.get("spread_trustworthy", True),
                fault=quote.get("spread_fault"),
            ), None

        except Exception as error:
            return None, f"Could not read the broker quote: {error}"

    def describe(self):
        return {
            "symbol": self.symbol,
            "bid": self.bid,
            "ask": self.ask,
            "mid": round(self.mid, 3) if self.mid else None,
            "spread_points": self.spread_points,
            "digits": self.digits,
            "age_ms": round(self.age_ms, 1) if self.age_ms else None,
            "source": self.source,
            "spread_trustworthy": self.trustworthy,
            "spread_fault": self.fault,
        }


# ============================================================
# LEVEL COMPARISON
# ============================================================

# How close to the current price a level must be to be comparable.
#
# Tight enough that "agrees" means something, loose enough to
# include a level a trade might reasonably be taken from. A level
# outside this is not wrong, it is simply about a different price
# and cannot be used to judge a source.
COMPARABLE_BAND = 0.01

# Ticks of price movement that count as "at" the level.
# Gold on this account quotes to 0.001, so a couple of points is
# noise rather than a difference.
LEVEL_EPSILON = 0.5


def compare_level(label, price, reference):
    """
    One claimed level against the broker's price.

    Returns a dict with a verdict and the arithmetic, so the
    comparison can be checked rather than believed.
    """
    if price is None:
        return {
            "level": label,
            "price": None,
            "verdict": "UNREACHABLE",
            "detail": "No price was stated for this level.",
        }

    if reference is None or reference.mid is None:
        return {
            "level": label,
            "price": price,
            "verdict": "UNREACHABLE",
            "detail": (
                "No broker price available, so this level cannot be "
                "checked."
            ),
        }

    mid = reference.mid
    distance = float(price) - mid
    relative = abs(distance) / mid

    if relative > COMPARABLE_BAND:
        return {
            "level": label,
            "price": price,
            "verdict": "UNREACHABLE",
            "distance": round(distance, 3),
            "distance_pct": round(relative * 100, 3),
            "detail": (
                f"{relative * 100:.2f}% from the broker's "
                f"{mid:.3f}. Too far to be a level this account "
                f"could trade, so it neither agrees nor contradicts."
            ),
        }

    if abs(distance) <= LEVEL_EPSILON:
        return {
            "level": label,
            "price": price,
            "verdict": "AGREES",
            "distance": round(distance, 3),
            "distance_pct": round(relative * 100, 3),
            "detail": (
                f"At the broker's {mid:.3f}, within "
                f"{abs(distance):.3f}."
            ),
        }

    return {
        "level": label,
        "price": price,
        "verdict": "CONTRADICTS",
        "distance": round(distance, 3),
        "distance_pct": round(relative * 100, 3),
        "detail": (
            f"{abs(distance):.3f} "
            f"({'above' if distance > 0 else 'below'}) the broker's "
            f"{mid:.3f}."
        ),
    }


def compare_signal(signal, reference):
    """
    Every level in one signal, against the broker.

    A signal with no level that can be compared is reported as such.
    It is not quietly counted as agreement, which is how a source
    with untestable calls ends up looking reliable.
    """
    parsed = signal.get("parsed") or {}
    orders = parsed.get("orders") or []
    order = orders[0] if orders else {}

    levels = parsed.get("levels") or {}

    results = []

    for label in ("entry", "stop_loss", "take_profit",
                  "support", "resistance"):
        entry = levels.get(label)

        if not entry:
            continue

        results.append(
            compare_level(label, entry.get("price"), reference)
        )

    # Every rung of a partial-exit ladder, so the whole plan is
    # checked rather than its first target alone.
    ladder = []

    for target in order.get("targets") or []:
        checked = compare_level(
            f"TP{target.get('step')}", target.get("price"), reference
        )

        checked["step"] = target.get("step")

        ladder.append(checked)

    verdicts = [r["verdict"] for r in results]

    if not results:
        summary = "UNREACHABLE"

    elif "CONTRADICTS" in verdicts:
        summary = "CONTRADICTS"

    elif all(v == "AGREES" for v in verdicts):
        summary = "AGREES"

    else:
        summary = "PARTIAL"

    direction = parsed.get("direction")

    entry_state = _entry_state(
        direction,
        order.get("entry"),
        order.get("entry_low"),
        order.get("entry_high"),
        reference,
    )

    base = {
        "levels": results,
        "target_ladder": ladder,
        "summary": summary,
        "direction": direction,
        "entry_state": entry_state,
        "entry_side_of_market": None,
        "direction_consistent_with_price": None,
    }

    if order.get("entry_low") and order.get("entry_high"):
        base["entry_zone"] = {
            "low": order["entry_low"],
            "high": order["entry_high"],
        }

        return base

    if direction and reference and reference.mid:
        entry = (levels.get("entry") or {}).get("price")

        if entry is not None:
            base["entry_side_of_market"] = (
                "above" if float(entry) > reference.mid else "below"
            )

            base["direction_consistent_with_price"] = (
                (direction == "BUY"
                 and base["entry_side_of_market"] == "below")
                or (direction == "SELL"
                    and base["entry_side_of_market"] == "above")
            )

            base["note"] = (
                "A buy above the market is chasing and a sell below it "
                "is fading. That is a statement about where the level "
                "sits relative to spot, not about whether the call is "
                "any good."
            )

    return base


def _entry_state(direction, entry, entry_low, entry_high, reference):
    """
    Has the market already passed this entry?

    A channel calling a buy at 4200 while gold trades at 4186 has
    said something specific: the entry is behind price and the
    opportunity, if there ever was one, has gone. Folding that into a
    general "CONTRADICTS" alongside a stop that also disagrees would
    bury it, so it is named.

    For a zone the test runs on the whole zone, because price
    outside it means the entry has been missed whichever edge a
    follower would have acted on.
    """
    if reference is None or reference.mid is None:
        return {
            "state": "UNKNOWN",
            "detail": (
                "No broker price, so the entry cannot be checked "
                "against where the market is."
            ),
        }

    spot = reference.mid

    if entry_low is not None and entry_high is not None:
        if entry_low <= spot <= entry_high:
            return {
                "state": "IN_ZONE",
                "detail": (
                    f"Price {spot:.3f} is inside the posted zone "
                    f"{entry_low:.3f}-{entry_high:.3f}."
                ),
            }

        if spot > entry_high:
            return {
                "state": "PASSED_ABOVE",
                "detail": (
                    f"Price {spot:.3f} is already above the whole "
                    f"zone {entry_low:.3f}-{entry_high:.3f}, past it "
                    f"by {spot - entry_high:.3f}."
                ),
            }

        return {
            "state": "BELOW_ZONE",
            "detail": (
                f"Price {spot:.3f} is below the whole zone "
                f"{entry_low:.3f}-{entry_high:.3f}."
            ),
        }

    if entry is None:
        return {
            "state": "UNKNOWN",
            "detail": "No entry level was stated.",
        }

    if abs(spot - float(entry)) <= LEVEL_EPSILON:
        return {
            "state": "AT_MARKET",
            "detail": f"Entry {entry:.3f} is the live price.",
        }

    if direction == "BUY":
        if spot > float(entry):
            return {
                "state": "PASSED",
                "detail": (
                    f"Buy entry {entry:.3f} was below the market and "
                    f"price is now {spot:.3f}. It went "
                    f"{spot - float(entry):.3f} unfilled."
                ),
            }

        return {
            "state": "AHEAD",
            "detail": (
                f"Buy entry {entry:.3f} is above the market at "
                f"{spot:.3f}, so it is a pending order rather than an "
                f"entry that already passed."
            ),
        }

    if direction == "SELL":
        if spot < float(entry):
            return {
                "state": "PASSED",
                "detail": (
                    f"Sell entry {entry:.3f} was above the market and "
                    f"price is now {spot:.3f}. It went "
                    f"{float(entry) - spot:.3f} unfilled."
                ),
            }

        return {
            "state": "AHEAD",
            "detail": (
                f"Sell entry {entry:.3f} is below the market at "
                f"{spot:.3f}, so it is a pending order rather than an "
                f"entry that already passed."
            ),
        }

    return {
        "state": "UNKNOWN",
        "detail": "No direction, so the entry cannot be judged.",
    }


# ============================================================
# AGAINST ALgO's OWN ANALYSIS
# ============================================================

def compare_with_analysis(signals, analysis, reference=None):
    """
    What channels say against what ALgO's own indicators say.

    This is a disagreement report and nothing more. ALgO's analysis
    is a rule-based read of the same market; a channel's opinion is
    an opinion. Where they differ, both are reported, because
    resolving it is not something either side is entitled to.

    The one thing that is stated plainly is which is checkable:
    ALgO's side is derived from the broker's own candles, and the
    channel's is not derived from anything.
    """
    if not analysis:
        return {
            "available": False,
            "reason": "ALgO's analysis is unavailable.",
        }

    overall = analysis.get("overall") or {}

    our_bias = overall.get("bias")
    our_score = overall.get("score")
    our_agreement = overall.get("agreement")

    theirs = consensus_of(signals)

    agrees = None

    if our_bias in ("BULLISH", "BEARISH") and theirs in (
        "bullish", "bearish"
    ):
        agrees = our_bias.lower() == theirs

    return {
        "available": True,
        "algo": {
            "bias": our_bias,
            "score": round(our_score, 2) if our_score else None,
            "agreement": our_agreement,
            "conflicting": overall.get("conflicting"),
            "regime": (analysis.get("regime") or {}).get("regime"),
            "basis": (
                "Derived from the broker's own candles by this "
                "project's indicators."
            ),
        },
        "telegram": {
            "bias": theirs,
            "basis": (
                "Stated opinion from selected channels. Not derived "
                "from price data."
            ),
        },
        "agrees": agrees,
        "disagreement": (
            (agrees is False)
            or (our_bias in ("BULLISH", "BEARISH")
                and theirs not in ("bullish", "bearish"))
        ),
        "note": (
            "A disagreement is reported, not resolved. Neither side "
            "is evidence about the other: one is a rule-based read "
            "of broker data and the other is someone's opinion. "
            "The trade decision remains with the existing signal "
            "path, which does not read this module."
        ),
    }


def consensus_of(signals):
    """Directional summary, for comparison against the analysis."""
    votes = {"BUY": 0, "SELL": 0}

    for signal in signals:
        parsed = signal.get("parsed") or {}
        lifecycle = signal.get("lifecycle") or {}
        age = signal.get("age") or {}

        if not parsed.get("is_signal"):
            continue

        if lifecycle.get("cancelled") or lifecycle.get("state") == "CANCELLED":
            continue

        # Instruction-shaped text is not market opinion, however
        # much price data it is wrapped around.
        if signal.get("classification") == "ADVERSARIAL":
            continue

        if age.get("timestamp_known") and not age.get("is_fresh"):
            continue

        # No echo check here either, for the same reason as in
        # reliability.consensus: de-duplication happens before this
        # is called, and doing it twice removes a source's opinion
        # altogether rather than weighing it once.

        direction = parsed.get("direction")

        if direction in votes:
            votes[direction] += 1

    if votes["BUY"] > votes["SELL"]:
        return "bullish"

    if votes["SELL"] > votes["BUY"]:
        return "bearish"

    return "neutral"


# ============================================================
# OVERALL ASSESSMENT
# ============================================================

def assess(telegram_consensus, analysis_comparison, conflicts,
           price_reference):
    """
    The one-paragraph verdict.

    Written to be honest about a weak result. A report that has one
    live call from one unknown source has nothing to conclude, and
    saying so is more useful than producing a sentiment score with
    one decimal place.

    Nothing here changes, blocks or permits a trade. The existing
    signal path does not read this module, and that is checked by
    test rather than promised here.
    """
    bias = telegram_consensus.get("bias", "unknown")
    confidence = telegram_consensus.get("confidence", 0.0)
    calls = telegram_consensus.get("unique_calls", 0)

    parts = []

    # ---- what the channels say --------------------------------
    if bias == "no current signal":
        parts.append(
            "No live signal from any selected channel, so there is "
            "no sentiment to report."
        )

    elif calls < 2:
        parts.append(
            f"One current call, pointing {bias}, from one source. "
            f"That is a single opinion and supports no conclusion."
        )

    elif confidence < 0.3:
        parts.append(
            f"Channels lean {bias} but the weight behind them is "
            f"small and the split is close ({confidence:.2f} "
            f"confidence)."
        )

    else:
        parts.append(
            f"Channels lean {bias} with {confidence:.2f} confidence "
            f"across {calls} distinct current calls."
        )

    # ---- contradictions ---------------------------------------
    if conflicts:
        parts.append(
            f"{len(conflicts)} contradiction"
            f"{'s' if len(conflicts) > 1 else ''} between current "
            f"calls, which is the ordinary state of a market rather "
            f"than an error."
        )

    # ---- agreement with our own read -------------------------
    if analysis_comparison.get("available"):
        if analysis_comparison.get("agrees") is True:
            parts.append(
                "That happens to agree with ALgO's own read, which "
                "is independent of it."
            )

        elif analysis_comparison.get("agrees") is False:
            parts.append(
                "That disagrees with ALgO's own read. Both are "
                "reported; neither is adjusted because of the other."
            )

    # ---- the price check --------------------------------------
    if price_reference is None:
        parts.append(
            "No broker quote was available, so none of these claims "
            "could be checked against price."
        )

    elif not price_reference.trustworthy:
        parts.append(
            "The broker's own spread is not measurable on this "
            "account, so even the comparison is on shakier ground "
            "than usual."
        )

    verdict = _verdict_band(calls, confidence, conflicts)

    return {
        "summary": " ".join(parts),
        "verdict": verdict,
        "actionable": False,
        "note": (
            "Advisory only. Nothing in this report reaches the signal "
            "path, and no trade is opened, blocked or sized from it."
        ),
    }


def _verdict_band(calls, confidence, conflicts):
    if calls == 0:
        return "nothing to assess"

    if calls == 1:
        return "a single opinion"

    if confidence < 0.25:
        return "weak and divided"

    if confidence >= 0.6 and not conflicts:
        return "clear and unopposed"

    return "leaning, with dissent"
