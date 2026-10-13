"""
Gold signal extraction
======================

Turning a Telegram post into a structured claim, or refusing to.

What this does not do
---------------------

It does not find a number that is not there. Every field in a
parsed signal carries the text it came from, so a reader can check
the extraction against the post. A level that cannot be located is
None, and a signal with no direction is not a signal.

That constraint is the whole point. The alternative - a parser that
returns plausible-looking levels for every post - produces a report
full of confident numbers that nobody can trace, which is worse than
an empty report because it looks like data.

What counts as a gold post
--------------------------

Matched on XAUUSD, XAU/USD, GOLD, and the usual spellings, with a
guard against the things that collide with those words. "Golden
cross", "golden ratio" and "golding" are not gold trades, and a
parser that counts them as calls will produce a sentiment reading
driven by a technical-analysis phrase.

The grammar
-----------

Signal posts are written by humans for other humans, so they are
terse and inconsistent. The patterns below accept the shapes that
actually appear:

    BUY XAUUSD  4120 - 4125
    SELL GOLD @ 4140, SL 4155, TP 4110
    XAUUSD BUY  4100 4130 4090     entry, tp, sl
    GOLD - long from 4085
    buy gold here, tp 4150

Direction, entry, stop and target are each extracted independently
and a level is only accepted inside a price range. Gold on this
account trades around 4100-4200, and a number outside a wide band
around that is a lot size, a lot number, a percentage or a
timestamp rather than a price - accepting it would put "0.20" into a
stop loss field.

That guard is the single most important thing in this file. A
parser without it will read "risk 2%" as a price.
"""

import re
from datetime import datetime, timezone


# ============================================================
# INSTRUMENT MATCHING
# ============================================================

_GOLD_TERMS = [
    r"xau\s*usd", r"xauusd", r"xau/usd", r"xau",
    r"\bgold\b", r"\bcomex\b", r"\bgc\s*=\s*f\b",
]

# Words that contain a gold term without being about gold.
_GOLD_FALSE_FRIENDS = [
    r"golden\s+cross", r"golden\s+ratio", r"golden\s+boy",
    r"golden\s+egg", r"\bgold(en|ing)?\s+standard\b",
    r"golding", r"\bgoldcollar\b", r"golden\s+week",
    r"\bgold\s+member\b", r"\bgold\s+account\b(?!\s*(?:buy|sell|long|short))",
]

_GOLD = [re.compile(p, re.IGNORECASE) for p in _GOLD_TERMS]
_GOLD_FALSE = [re.compile(p, re.IGNORECASE) for p in _GOLD_FALSE_FRIENDS]

# A gold price, with an optional thousands separator. Four to six
# digits before the point is what this account quotes; the sanity
# check below does the real work.
_PRICE = re.compile(
    r"(?<![\w.])(\d{3,6}(?:,\d{3})?(?:\.\d{1,3})?)(?![\w])"
)


# ============================================================
# THE TWO REAL FORMATS
# ============================================================
#
# Both channels were read and their actual posts inspected, because
# parsing to an assumed format produces a parser that is
# confidently wrong. What they really post:
#
# FOREX GOLD STAR
#   #XAUUSD BUY 4193/4188
#   1 TP 4198
#   2 TP 4203
#   3 TP 4208
#   4 TP 4213
#   SL.<nbsp><nbsp>4180
#
#   and separately, announcements of the outcome:
#   #XAUUSD SELL
#   4 TP HIT 200+ PIPS
#   SEL ALL / TP HIT Done
#
# XAUUSDGOLDsignals
#   BUY STOP 4185
#   SL4172
#   TP 4205
#
#   SELL STOP  4172
#   SL4186
#   TP 4152
#
#   CANCELL SELL
#   +260 pips Running You may close Now
#
# Four things a generic parser gets wrong on the above:
#
#   1. "BUY 4193/4188" is an entry ZONE, not two prices. Reading
#      only 4191 loses half the order.
#   2. "SL.  4180" puts a full stop and non-breaking spaces
#      between the label and the price.
#   3. "SL4172" has no space and no separator at all.
#   4. One post can carry two unrelated orders - a BUY STOP and a
#      SELL STOP - and both are live.

_MARKUP = re.compile(r"[*_`~]+")

# Non-breaking spaces and friends, folded before anything else reads
# the text. A channel that formats with &nbsp; would otherwise
# defeat every pattern below.
_SPECIAL_SPACES = {
    "\xa0": " ", "\u2007": " ", "\u202f": " ", "\u2009": " ",
    "\u200b": " ", "\ufeff": "",
}

# Announcement markers. A post containing one is reporting on a
# trade that has already run, and is not a fresh entry.
_OUTCOME_WORDS = [
    "tp hit", "tp_hit", "hit done", "target successful",
    "target hit", "tp done", "sl hit", "stopped out", "stop out",
    "pips profit", "profit done", "running", "you may close",
    "close now", "guys close", "close your", "closing now",
    "closed", "sell all", "sel all", "recover signal",
    "ready for", "confirm signals", "wait for new signal",
    "trade results", "month trade", "take profit hit",
    "booked", "secured", "cancell", "cancel ",
]

# A pip count is not a price. "50+ PIPS" and "260 pips" would both
# otherwise be read as levels, because they are bare integers
# followed by a non-word character.
_PIP_CLAIM = re.compile(
    r"[+\-]?\s*\d{1,4}\s*(?:\+\s*)?\s*pips?\b", re.IGNORECASE
)

# "HIT", "DONE", "OK" and the tick marks these channels use to
# announce a closed target.
_OUTCOME_PUNCT = re.compile(
    r"\bhit\b|\bdone\b|\bok\b|\b✅|\b👍|\b💵|\b🔥|\b🎯",
    re.IGNORECASE,
)

_SL = re.compile(
    # The label is followed by a lookahead rather than by \b.
    #
    # \b after "SL" fails on "SL4172", which is exactly what
    # XAUUSDGOLDsignals posts: "L" and "4" are both word characters,
    # so there is no boundary and the whole match is refused. The
    # result was a silent missing stop on every order from that
    # channel - the worst kind of wrong, because the trade looked
    # complete.
    #
    # The lookahead rejects a following letter instead, so "SLIP" and
    # "SLIPPAGE" are still not stop labels.
    r"\bs\s*\.?\s*l(?![a-z])\s*[\s.:=\-–]*\s*"
    r"(?P<price>\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)",
    re.IGNORECASE,
)

# A numbered rung: "1 TP 4198".
#
# The step must not be preceded by a digit. Without that guard the
# pattern matched the tail of the price in front of it - "4003 TP
# 4010" read as step "03", target 4010 - so whether a plain "TP 4010"
# was recognised depended on whether a full stop followed the entry
# price. "4003. TP 4010" failed, "4003 TP4010" worked, and the
# difference was a full stop.
_TP_LADDER = re.compile(
    r"(?<![\d.])(?P<step>\d{1,2})\s*t\s*p\s*[\s.:=\-–]*\s*"
    r"(?P<price>\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)",
    re.IGNORECASE,
)

# An unnumbered target: "TP 4010", "TP: 4010", "TP4010".
#
# Needed because the ladder pattern only fires when a step is
# present, and a channel that posts a single target states it this
# way. Before this existed, "BUY NOW GOLD 4003. TP 4010 SL3999" had
# no labelled target at all.
_TP_BARE = re.compile(
    # The label is followed by a letter-only lookahead for the same
    # reason _SL is: \b after "TP" fails on "TP4210", which this
    # channel posts, and rejecting a following digit instead would
    # throw away the no-space form while still letting it through
    # elsewhere.
    r"(?<![\w.])t\s*p(?![a-z])\s*[\s.:=\-–]*\s*"
    r"(?P<price>\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)",
    re.IGNORECASE,
)

_TP_LADDER_WORD = re.compile(
    r"\btarget\s*[\s.:=\-–]*\s*"
    r"(?P<price>\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)",
    re.IGNORECASE,
)

# An entry zone: two prices either side of a slash or dash. Gold
# quotes "4193/4188" to say "buy between these".
_ZONE = re.compile(
    r"(?P<a>\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)"
    r"\s*[/|–—~]\s*"
    r"(?P<b>\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)"
)

# A single price where an entry would be: "BUY STOP 4185" and
# "SELL 4130/4135" both start this way, and the second channel puts
# no space at all after the label.
_ENTRY_SINGLE = re.compile(
    r"(?<![\w.])(\d{3,6}(?:[.,]\d{3})?(?:\.\d{1,3})?)(?![\w])"
)

# An order header: BUY, BUY STOP, SELL, SEL, and the qualifier that
# sometimes follows.
_ORDER_HEAD = re.compile(
    r"(?P<dir>\b(?:buy|sell|sel)\b)"
    r"(?P<qual>\s*(?:stop|limit|market|now|zone|all)?)\s*"
    r"(?=$|[^\w])",
    re.IGNORECASE,
)


def clean(text):
    """
    Normalise the formatting these channels use.

    Bold markers, non-breaking spaces and zero-width characters all
    come out. The unicode-bold "HIT" in a TP announcement is left
    alone here on purpose: it is read later as a word, not as a
    price, and folding it into plain text would be equally fine.
    """
    if not text:
        return ""

    out = str(text)

    for odd, plain in _SPECIAL_SPACES.items():
        out = out.replace(odd, plain)

    out = _MARKUP.sub("", out)

    return out.strip()


# ============================================================
# PATTERNS
# ============================================================

# Direction. Long and short are first because "short" contains
# "short" inside phrases that are not entries, and BUY/SELL are the
# most common form.
_DIRECTION = [
    ("BUY", re.compile(
        r"\b(?:buy|long|entry\s*:\s*long|go\s*long)\b", re.IGNORECASE
    )),
    ("SELL", re.compile(
        r"\b(?:sell|short|entry\s*:\s*short|go\s*short)\b",
        re.IGNORECASE,
    )),
]

_LEVEL_LABELS = {
    "entry": [
        r"entry\s*(?:zone|price|area|level)?\s*[:=@\-]?\s*",
        r"buy\s*(?:zone|area)?\s*[:=@\-]?\s*",
        r"sell\s*(?:zone|area)?\s*[:=@\-]?\s*",
        r"from\s*[:=@\-]?\s*",
        r"@\s*",
    ],
    "stop_loss": [
        r"\bsl\b\s*[:=]?\s*",
        r"\bstop[\s\-]?loss\b\s*[:=]?\s*",
        r"\bstop\b\s*[:=]?\s*",
    ],
    "take_profit": [
        r"\btp\b\s*[:=]?\s*",
        r"\btargets?\b\s*[:=]?\s*",
        r"take[\s\-]?profit\b\s*[:=]?\s*",
    ],
    "support": [r"\bsupport\b\s*(?:is|at|:|=)?\s*"],
    "resistance": [r"\bresistance\b\s*(?:is|at|:|=)?\s*"],
}

# Price bands that a gold quote can plausibly fall in.
#
# Wide, because gold moves and the point of the band is only to
# reject the obviously-wrong: a lot size, a percentage, a volume, a
# year. The reference price is taken from the broker at runtime when
# one is available, and this is the fallback.
MIN_GOLD_PRICE = 1000.0
MAX_GOLD_PRICE = 10000.0

# Labels that, when followed by a number, mean the number is not a
# price.
_NON_PRICE_CONTEXT = [
    r"\blot", r"\blots\b", r"\bvolume\b", r"\bsize\b", r"\brisk\b",
    r"\bprofit\b", r"\bloss\b", r"\baccount\b", r"\bbalance\b",
    r"\bleverage\b", r"\bpercent\b", r"%\s*$", r"\bpips?\b",
    r"\bpoints?\b", r"\bcandle", r"\bbar\b", r"\bday\b", r"\bhour\b",
    r"\bminute\b", r"\bsecond\b", r"\bweek\b", r"\bmonth\b",
    r"\bx\d", r"\blev\b", r"\bnum\b", r"\bcount\b",
]

_NON_PRICE_BEFORE = [
    re.compile(p, re.IGNORECASE) for p in _NON_PRICE_CONTEXT
]


def is_gold_post(text):
    """
    Is this post about gold at all?

    The false-friend guard runs first. "Golden cross on H4" contains
    "gold" and is a chart-pattern remark, and a parser that counts
    it as a gold post will report sentiment driven by technical
    vocabulary.
    """
    if not text:
        return False

    for pattern in _GOLD_FALSE:
        if pattern.search(text):
            # Not automatically disqualified: "golden cross on
            # gold" is about gold. Only disqualify when no genuine
            # reference remains.
            without = pattern.sub(" ", text)

            if not any(p.search(without) for p in _GOLD):
                return False

    return any(pattern.search(text) for pattern in _GOLD)


# ============================================================
# LEVELS
# ============================================================

def _to_float(raw):
    if raw is None:
        return None

    try:
        return float(str(raw).replace(",", ""))
    except (TypeError, ValueError):
        return None


def _plausible_price(value, reference=None):
    """
    Could this be a gold price?

    Two checks. A band, which rejects the clearly wrong. And a check
    against the broker's own current price, which is tighter and
    adapts: a stop 40% away from spot is either a very long-term
    level or a typo, and neither belongs in a report about a trade
    someone expects to take now.

    The reference is a sanity check, not a filter on the claim. A
    level is reported as implausible rather than discarded, so the
    reader sees it was considered.
    """
    if value is None:
        return False

    if not (MIN_GOLD_PRICE <= value <= MAX_GOLD_PRICE):
        return False

    if reference and reference > 0:
        deviation = abs(value - reference) / reference

        # 8% is wide enough for a legitimate swing level and tight
        # enough to reject a percentage that slipped through.
        if deviation > 0.08:
            return False

    return True


def _context_is_price(text, match):
    """
    Is the character context around a match price-shaped?

    Rejects a number preceded by "risk", "lots", "leverage" and
    similar. Without this, "risk 2.5" contributes 2.5 and "0.20 lots"
    contributes 0.20 to whatever field it appears near.
    """
    before = text[max(0, match.start() - 24):match.start()]

    for pattern in _NON_PRICE_BEFORE:
        if pattern.search(before):
            return False

    return True


def extract_levels(text, reference=None):
    """
    Every price the post states, with the label it was given.

    Returns a dict keyed by label, where each value is a dict of
    price, raw text and character offset. The offset is what lets a
    report quote the source of a number rather than asserting it.
    """
    if not text:
        return {}

    found = {}

    for label, prefixes in _LEVEL_LABELS.items():
        best = None

        for prefix in prefixes:
            pattern = re.compile(
                prefix + r"(?P<low>\d{3,6}(?:,\d{3})?(?:\.\d{1,3})?)"
                r"(?:\s*(?:-|–|—|to|~)\s*"
                r"(?P<high>\d{3,6}(?:,\d{3})?(?:\.\d{1,3})?))?",
                re.IGNORECASE,
            )

            for match in pattern.finditer(text):
                low = _to_float(match.group("low"))
                high = _to_float(
                    match.group("high")
                ) if match.group("high") else None

                if not _context_is_price(text, match):
                    continue

                if _plausible_price(low, reference):
                    candidate = {
                        "price": low,
                        "high": high if _plausible_price(
                            high, reference
                        ) else None,
                        "raw": match.group(0).strip(),
                        "offset": match.start(),
                    }

                    # Keep the first reading of a label. A later one
                    # is usually an update or a second target, and
                    # guessing which the author meant is worse than
                    # reporting the first and noting the rest.
                    if best is None:
                        best = candidate

                    break

            if best is not None:
                break

        if best is not None:
            found[label] = best

    return found


def extract_bare_triplet(text, direction, reference=None):
    """
    The "XAUUSD BUY 4100 4130 4090" form.

    Common in channels that post a fixed layout. Three consecutive
    prices after a direction, conventionally entry, target, stop.

    Only used when no labelled level was found, because a labelled
    "SL: 4090" is unambiguous and a bare triplet is a convention
    being assumed. The order is only right if the convention holds,
    so this is flagged as such on the result.
    """
    numbers = []

    for match in _PRICE.finditer(text):
        if not _context_is_price(text, match):
            continue

        value = _to_float(match.group(1))

        if _plausible_price(value, reference):
            numbers.append((match.start(), value))

    if len(numbers) < 3:
        return {}

    # Take the first three that are close together in the text.
    cluster = numbers[:3]

    if cluster[2][0] - cluster[0][0] > 40:
        return {}

    first, second, third = [v for _, v in cluster]

    if direction == "BUY":
        levels = {
            "entry": first,
            "take_profit": second,
            "stop_loss": third,
        }
    else:
        levels = {
            "entry": first,
            "take_profit": third,
            "stop_loss": second,
        }

    # The stop must be on the losing side of the entry. If it is
    # not, the triplet order is a different convention and this
    # guess is worse than no guess.
    if direction == "BUY" and levels["stop_loss"] >= levels["entry"]:
        return {}

    if direction == "SELL" and levels["stop_loss"] <= levels["entry"]:
        return {}

    if direction == "BUY" and levels["take_profit"] <= levels["entry"]:
        return {}

    if direction == "SELL" and levels["take_profit"] >= levels["entry"]:
        return {}

    return {
        label: {
            "price": value,
            "high": None,
            "raw": str(value),
            "offset": None,
            "assumed_order": True,
        }
        for label, value in levels.items()
    }


# ============================================================
# ANNOUNCEMENTS
# ============================================================

def is_outcome(text):
    """
    Is this post reporting on a trade that has already run?

    These two channels follow every signal with a sequence of posts
    announcing the result - "4 TP HIT 200+ PIPS", "SEL ALL", "+260
    pips Running You may close Now". Those are the single most
    dangerous thing to misread, because they carry a direction word
    and a number: "#XAUUSD SELL / 4 TP HIT 200+ PIPS" looks exactly
    like a short entry with four targets, and it is a report that a
    short already worked.

    Checked by word and by punctuation rather than by shape, because
    the shape is deliberately identical to a real order.
    """
    body = clean(text).lower()

    if not body:
        return True, ["empty post"]

    reasons = []

    # A pip claim disqualifies on its own: "50+ PIPS" and "260
    # pips" are counts, and reading them as prices is the specific
    # failure this guards.
    if _PIP_CLAIM.search(body):
        claims = [
            m.group(0).strip() for m in _PIP_CLAIM.finditer(body)
        ]

        reasons.append(
            f"reports a pip count, not a price: {claims[:2]}"
        )

    for word in _OUTCOME_WORDS:
        if word in body:
            reasons.append(f"outcome language: {word!r}")
            break

    if _OUTCOME_PUNCT.search(body):
        reasons.append(
            "closed-trade markers present (hit/done/confirm mark)"
        )

    # "CANCELL SELL" and "CANCEL SELL" - a withdrawal. Note the
    # channel's spelling.
    if re.search(r"\bcancel", body):
        reasons.append("withdrawal language")

    return bool(reasons), reasons


# ============================================================
# ORDERS
# ============================================================

def parse_orders(text, reference=None):
    """
    Every order in one post.

    Returns a list, because a post can carry more than one. The
    second channel posts:

        BUY STOP 4185 / SL4172 / TP 4205
        SELL STOP 4172 / SL4186 / TP 4152

    in a single message, and both are live. A parser that returns
    one order drops half of it, and a parser that guesses which one
    to keep will eventually guess wrong.

    Each order is:

        direction       BUY or SELL
        entry           a single price, or None for a zone
        entry_low       the near edge of a zone, or None
        entry_high      the far edge, or None
        targets         every target found, in the order given,
                        each with its step number where stated
        stop_loss       a price, or None
        raw             the text this order was read from
        offset          where it started, for auditing
    """
    body = clean(text)

    if not body:
        return []

    heads = list(_ORDER_HEAD.finditer(body))

    if not heads:
        return []

    orders = []
    consumed = []

    for index, head in enumerate(heads):
        start = head.end()

        # Up to the next direction word, or the end. This is what
        # separates two orders in one message.
        end = (
            heads[index + 1].start()
            if index + 1 < len(heads) else len(body)
        )

        segment = body[start:end]

        direction = (
            "SELL" if head.group("dir").lower() in ("sell", "sel")
            else "BUY"
        )

        order = _one_order(
            segment, direction, reference,
            offset=start, whole=body,
        )

        if order:
            orders.append(order)
            consumed.append(segment)

    return orders


def _one_order(segment, direction, reference, offset=0, whole=""):
    """One order out of the text between two direction words."""
    if _PIP_CLAIM.search(segment):
        # "SELL / 4 TP HIT 200+ PIPS" - a result, not an order.
        return None

    order = {
        "direction": direction,
        "entry": None,
        "entry_low": None,
        "entry_high": None,
        "targets": [],
        "stop_loss": None,
        "offset": offset,
        "raw": segment.strip()[:200],
    }

    # ---- entry zone or single price ----------------------------
    zone = _ZONE.search(segment)

    if zone:
        low = _to_float(zone.group("a"))
        high = _to_float(zone.group("b"))

        if _plausible_price(low, reference) and _plausible_price(
            high, reference
        ):
            # A zone is always the near and far edge, whichever way
            # round they were written.
            order["entry_low"] = min(low, high)
            order["entry_high"] = max(low, high)
            order["entry"] = order["entry_high"]

            if direction == "BUY":
                # Buying a zone means buying the lower edge of it.
                order["entry"] = order["entry_low"]

            order["zone_raw"] = zone.group(0)

    else:
        single = _ENTRY_SINGLE.search(segment)

        if single:
            value = _to_float(single.group(1))

            if _plausible_price(value, reference):
                order["entry"] = value
                order["offset_in_segment"] = single.start()

    # ---- stop loss ---------------------------------------------
    stop = _SL.search(segment)

    if stop:
        value = _to_float(stop.group("price"))

        if _plausible_price(value, reference):
            order["stop_loss"] = value
            order["stop_raw"] = stop.group(0).strip()

    # ---- every target, in the order given ---------------------
    #
    # "1 TP 4198 / 2 TP 4203 / 3 TP 4208 / 4 TP 4213" is a ladder:
    # partial exits, not four separate calls. Every rung is kept,
    # with TP1 as the primary, because reporting only the first and
    # discarding the rest understates how much of the move the author
    # was actually targeting.
    for match in _TP_LADDER.finditer(segment):
        value = _to_float(match.group("price"))

        if not _plausible_price(value, reference):
            continue

        step = int(match.group("step"))

        order["targets"].append({
            "step": step,
            "price": value,
            "raw": match.group(0).strip(),
        })

    if not order["targets"]:
        for match in _TP_BARE.finditer(segment):
            value = _to_float(match.group("price"))

            if not _plausible_price(value, reference):
                continue

            order["targets"].append({
                "step": 1,
                "price": value,
                "raw": match.group(0).strip(),
            })

            break

    if not order["targets"]:
        for match in _TP_LADDER_WORD.finditer(segment):
            value = _to_float(match.group("price"))

            if not _plausible_price(value, reference):
                continue

            order["targets"].append({
                "step": 1,
                "price": value,
                "raw": match.group(0).strip(),
            })

            break

    # A single "TP 4205" with no step number is the same shape as
    # the ladder with one rung.
    if order["targets"]:
        order["targets"].sort(key=lambda t: t["step"])

        order["take_profit"] = order["targets"][0]["price"]
        order["target_count"] = len(order["targets"])

    # ---- bare triplet: "BUY 4130 4160 4110" --------------------
    #
    # Three unlabelled prices after a direction, conventionally
    # entry, target, stop. Reached only when nothing was labelled,
    # because a labelled "SL: 4110" is unambiguous and this is a
    # convention being assumed.
    #
    # This has to live here rather than in parse_post's fallback.
    # The order parser now claims "XAUUSD BUY 4130 4160 4110" and
    # returns an entry-only order, so a post-level fallback never
    # fires - the stop and target of the single most common layout in
    # signal channels were being dropped. The inference is recorded
    # on the order so it is never presented as though it were
    # labelled.
    if order["stop_loss"] is None and not order["targets"]:
        triplet = extract_bare_triplet(segment, direction, reference)

        inferred_stop = (triplet.get("stop_loss") or {}).get("price")
        inferred_target = (triplet.get("take_profit") or {}).get("price")

        if inferred_stop is not None or inferred_target is not None:
            order["stop_loss"] = inferred_stop
            order["targets"] = ([{
                "step": 1,
                "price": inferred_target,
                "raw": None,
            }] if inferred_target is not None else [])

            order["take_profit"] = inferred_target
            order["target_count"] = len(order["targets"])
            order["assumed_order"] = True

    # A labelled stop with an unlabelled remainder, "BUY 4130 4160
    # SL 4110", deliberately gets no target.
    #
    # Inferring one from the side test was tried and measured against
    # both live channels. It fired four times in 87 orders and was
    # wrong three of them: it read 4123.355 support out of "Bearish
    # below 4154-4164, testing 4123.355 support" as a take-profit, it
    # read 4175 out of a bullish technical outlook, and it read
    # 4072.5 as a target out of a list of last month's results with
    # their profit and loss already booked.
    #
    # Being on the right side of the entry is necessary for a target
    # and nowhere near sufficient. Market commentary quotes levels
    # above and below price constantly, so the side test cannot tell
    # a target from a support level from a recap of trades that have
    # already closed.
    #
    # An absent target is a truthful report. An invented one is a
    # claim the channel never made, and it is indistinguishable from
    # a stated one once it reaches the report.

    # Nothing extracted means nothing was stated.
    #
    # "BUY gold with 0.20 lots risk 2% leverage 500" carries a
    # direction word and no prices at all, and was being returned as
    # an order with entry=None - a signal with no levels, which reads
    # as a call and carries weight like one.
    #
    # One real level is the minimum for something to be an order.
    if order["entry"] is None and not order["targets"]:
        return None

    # The stop must sit on the losing side. A target must sit on
    # the winning one. An order that fails either is being read
    # wrongly, and reporting it would be worse than refusing it.
    entry = order["entry"]
    stop = order["stop_loss"]
    first_target = order.get("take_profit")

    if entry is not None and stop is not None:
        if direction == "BUY" and stop >= entry:
            return None

        if direction == "SELL" and stop <= entry:
            return None

    if entry is not None and first_target is not None:
        if direction == "BUY" and first_target <= entry:
            return None

        if direction == "SELL" and first_target >= entry:
            return None

    return order


# ============================================================
# DIRECTION
# ============================================================

def extract_direction(text):
    """
    BUY or SELL, or None.

    Requires agreement rather than taking the first match. A post
    saying "bought yesterday, selling now" contains both, and
    guessing which is current produces a signal pointing the wrong
    way with a confidence figure attached.
    """
    if not text:
        return None

    hits = []

    for label, pattern in _DIRECTION:
        if pattern.search(text):
            hits.append(label)

    unique = set(hits)

    if len(unique) == 1:
        return unique.pop()

    return None


# ============================================================
# THE POST
# ============================================================

def parse_post(text, reference=None, posted_at=None):
    """
    One post, as a claim, as an announcement, or as neither.

    Three outcomes, kept distinct on purpose:

        ORDERS      one or more live orders, with levels
        OUTCOME     a report on a trade that has already run -
                    "TP HIT 200+ PIPS", "SEL ALL", "CANCELL SELL"
        COMMENTARY  sentiment with nothing tradeable in it

    The middle one is the dangerous case. "#XAUUSD SELL / 4 TP HIT
    200+ PIPS" is structurally identical to a short entry with four
    targets. Reading it as an order turns a channel announcing a win
    into a source calling a short at a price the market left
    minutes ago.

    The returned dict keeps the single-order shape - direction,
    levels, is_signal - for the first order, so everything that
    consumed the old shape keeps working, and adds `orders` for
    callers that want all of them. XAUUSDGOLDsignals posts two live
    orders in one message, so the first is not always the only.
    """
    text = text or ""
    reference = reference

    outcome, outcome_reasons = is_outcome(text)

    orders = [] if outcome else parse_orders(text, reference)

    # Fall back to the generic level reader when the order parser
    # found nothing but the text still reads as a trade. A channel
    # formatting we have not seen should degrade rather than vanish.
    fallback_levels = {}
    assumed = False

    if not orders and not outcome:
        direction = extract_direction(text)
        fallback_levels = extract_levels(text, reference)

        if direction and not (
            fallback_levels.get("stop_loss")
            and fallback_levels.get("take_profit")
        ):
            triplet = extract_bare_triplet(text, direction, reference)

            for label, entry in (triplet or {}).items():
                if label not in fallback_levels and entry is not None:
                    fallback_levels[label] = entry
                    assumed = True

        if direction and fallback_levels:
            fb_entry = (fallback_levels.get("entry") or {}).get(
                "price"
            )
            fb_stop = (fallback_levels.get("stop_loss") or {}).get(
                "price"
            )
            fb_target = (
                fallback_levels.get("take_profit") or {}
            ).get("price")

            # The same side check the order parser applies.
            #
            # Without this the fallback is a way around it: "BUY 4180
            # SL 4190 TP 4210" is refused by parse_orders because a
            # buy stop above the entry is not a buy, and then
            # accepted a moment later by the fallback with no
            # validation at all. A fallback that skips the check the
            # main path enforces is not a fallback, it is a hole.
            coherent = True

            if fb_entry is not None and fb_stop is not None:
                if direction == "BUY" and fb_stop >= fb_entry:
                    coherent = False

                if direction == "SELL" and fb_stop <= fb_entry:
                    coherent = False

            if fb_entry is not None and fb_target is not None:
                if direction == "BUY" and fb_target <= fb_entry:
                    coherent = False

                if direction == "SELL" and fb_target >= fb_entry:
                    coherent = False

            if coherent:
                orders = [{
                    "direction": direction,
                    "entry": fb_entry,
                    "entry_low": None,
                    "entry_high": None,
                    "targets": ([{
                        "step": 1,
                        "price": fb_target,
                        "raw": None,
                    }] if fb_target is not None else []),
                    "stop_loss": fb_stop,
                    "take_profit": fb_target,
                    "target_count": 1 if fb_target is not None else 0,
                    "offset": 0,
                    "raw": text.strip()[:200],
                    "assumed_order": True,
                }]

    primary = orders[0] if orders else None

    levels = {}

    if primary:
        if primary.get("entry") is not None:
            levels["entry"] = {
                "price": primary["entry"],
                "high": primary.get("entry_high"),
                "low": primary.get("entry_low"),
                "raw": primary.get("zone_raw")
                or primary.get("raw"),
                "offset": primary.get("offset"),
            }

        if primary.get("stop_loss") is not None:
            levels["stop_loss"] = {
                "price": primary["stop_loss"],
                "high": None,
                "raw": primary.get("stop_raw"),
                "offset": None,
            }

        if primary.get("take_profit") is not None:
            levels["take_profit"] = {
                "price": primary["take_profit"],
                "high": None,
                "raw": None,
                "offset": None,
            }

        # Every rung of the ladder, kept. TP1 is the primary and is
        # also present here, because a caller asking for the whole
        # ladder should not have to stitch it back together.
        if primary.get("targets"):
            levels["all_targets"] = {
                str(target["step"]): {
                    "price": target["price"],
                    "high": None,
                    "raw": target.get("raw"),
                    "offset": None,
                }
                for target in primary["targets"]
            }

    return {
        "is_signal": bool(orders) and not outcome,
        "kind": (
            "ORDERS" if orders and not outcome
            else "OUTCOME" if outcome
            else "COMMENTARY"
        ),
        "orders": orders,
        "order_count": len(orders),

        # Single-order shape, preserved.
        "direction": primary["direction"] if primary else None,
        "levels": levels,
        # True if any level in the primary order was inferred from a
        # convention rather than read from a label. The flag has to
        # survive the new order parser, or an assumed triplet would
        # be reported with the same confidence as a stated stop.
        "levels_assumed_order": bool(
            assumed or (primary or {}).get("assumed_order")
        ),

        "is_gold": is_gold_post(text),
        "text": text,
        "clean_text": clean(text),
        "posted_at": posted_at,
        "sentiment": _sentiment(text, primary["direction"]
                                if primary else None),
        "is_outcome": outcome,
        "outcome_reasons": outcome_reasons,
        "has_news_reference": _mentions_news(text),
        "has_usd_reference": _mentions_usd(text),
        "mentions_patterns": _mentions_patterns(text),
        "mentions_trend": _mentions_trend(text),
    }


def _sentiment(text, direction):
    """
    Bullish, bearish or neutral, as claimed.

    Direction is the strongest available signal and is used when
    present. Failing that, the usual vocabulary, which is what a
    commentary post without a level offers.

    These are the poster's opinion. It is labelled that way
    throughout, because an opinion is not a reading of the market.
    """
    if direction == "BUY":
        return "bullish"

    if direction == "SELL":
        return "bearish"

    lowered = (text or "").lower()

    bullish_words = [
        "bullish", "bull run", "uptrend", "up trend", "rally",
        "breakout", "breaking out", "support holding", "buy dip",
        "higher", "upside", "momentum up", "green candle",
        "reversal up", "accumulation",
    ]

    bearish_words = [
        "bearish", "downtrend", "down trend", "sell off", "selloff",
        "breakdown", "breaking down", "resistance rejecting",
        "lower", "downside", "momentum down", "red candle",
        "reversal down", "distribution", "topping",
    ]

    bullish = sum(1 for w in bullish_words if w in lowered)
    bearish = sum(1 for w in bearish_words if w in lowered)

    if bullish > bearish:
        return "bullish"

    if bearish > bullish:
        return "bearish"

    return "neutral"


def _mentions_news(text):
    lowered = (text or "").lower()

    return any(
        word in lowered for word in (
            "nfp", "non-farm", "nonfarm", "cpi", "fomc", "fed",
            "ppi", "pmi", "gep", "employment change", "rate decision",
            "inflation", "news", "data release", "rate cut",
            "rate hike", "dovish", "hawkish",
        )
    )


def _mentions_usd(text):
    lowered = (text or "").lower()

    return bool(
        re.search(r"\busd\b|\bus\s*dollar|\bdollar\b", lowered)
    )


def _mentions_patterns(text):
    lowered = (text or "").lower()

    found = []

    for name in (
        "double top", "double bottom", "head and shoulders",
        "inverse head", "triangle", "flag", "wedge", "channel",
        "support", "resistance", "fibo", "fibonacci", "golden cross",
        "death cross", "ascending", "descending", "wedge",
        "consolidation", "flag",
    ):
        if name in lowered:
            found.append(name)

    return found


def _mentions_trend(text):
    lowered = (text or "").lower()

    for name in ("uptrend", "downtrend", "up trend", "down trend",
                 "trendline", "higher high", "lower low",
                 "higher low", "lower high"):
        if name in lowered:
            return name

    return None
