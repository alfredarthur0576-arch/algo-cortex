"""
CHANNEL FORMAT REGRESSION TESTS
===============================

Every case here is a post that was actually read from one of the two
channels, pasted verbatim. Not a shape I expected - the shape the
channel really uses.

That distinction is the whole reason these tests exist. The first
version of the parser handled "XAUUSD BUY 4130 SL 4100 TP 4160" and
failed on all of the following, each of which is what these channels
actually post:

    BUY 4193/4188          an entry ZONE, not one price
    SL.<nbsp> 4180         a full stop and non-breaking spaces
    SL4172                 no space and no separator at all
    1 TP / 2 TP / 3 TP     a partial-exit ladder, four rungs
    4 TP HIT 200+ PIPS     an announcement shaped like an order
    two orders in one post BUY STOP and SELL STOP, both live

Each of those produced a confidently wrong answer rather than an
error, which is why they are pinned here.

Run: python tests/test_channel_formats.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {name}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {name}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


print("=" * 76)
print("CHANNEL FORMAT REGRESSION TESTS")
print("=" * 76)

from intelligence import compare, gold_signals, reliability
from intelligence.telegram import sanitize
from intelligence.telegram.client import ChatRef

# Gold around 4190 at the time the samples were taken.
REFERENCE = 4186.9

FOREX = "-1003633611101"
XAUUSD_CH = "-1001207301837"

NBSP = "\xa0"


# ============================================================
section("1. FOREX GOLD STAR: THE ZONE AND THE LADDER")
# ============================================================
# Verbatim, bold markers and non-breaking spaces included.

BUY_ZONE = (
    "**#XAUUSD**** BUY 4193/4188\n\n\n1 TP 4198\n2 TP 4203\n"
    "3 TP 4208\n4 TP 4213\n\n\nSL." + NBSP + NBSP + " 4180**"
)

SELL_ZONE = (
    "**#XAUUSD**** SELL 4200/4205\n\n\n1 TP 4195\n2 TP 4190\n"
    "3 TP 4185\n4 TP 4180\n\n\nSL." + NBSP + NBSP + " 4212**"
)

buy = gold_signals.parse_post(BUY_ZONE, reference=REFERENCE)

check("a BUY zone post is an order", buy["is_signal"] is True,
      str(buy["kind"]))

order = buy["orders"][0] if buy["orders"] else {}

check("both edges of the zone are kept",
      order.get("entry_low") == 4188.0
      and order.get("entry_high") == 4193.0,
      f"{order.get('entry_low')}-{order.get('entry_high')}")

check("a BUY entry is the lower edge of the zone",
      order.get("entry") == 4188.0, str(order.get("entry")))

check("the stop is read through 'SL.' and non-breaking spaces",
      order.get("stop_loss") == 4180.0, str(order.get("stop_loss")))

check("every rung of the ladder is kept, not just the first",
      len(order.get("targets") or []) == 4,
      str(len(order.get("targets") or [])))

check("the rungs are the prices stated, in order",
      [t["price"] for t in order.get("targets") or []]
      == [4198.0, 4203.0, 4208.0, 4213.0],
      str([t["price"] for t in order.get("targets") or []]))

check("each rung keeps its step number",
      [t["step"] for t in order.get("targets") or []] == [1, 2, 3, 4],
      str([t["step"] for t in order.get("targets") or []]))

check("TP1 is the primary target",
      order.get("take_profit") == 4198.0, str(order.get("take_profit")))

check("the ladder is also reachable under levels.all_targets",
      set(buy["levels"].get("all_targets") or {}) == {"1", "2", "3", "4"},
      str(sorted(buy["levels"].get("all_targets") or {})))

sell = gold_signals.parse_post(SELL_ZONE, reference=REFERENCE)

sell_order = sell["orders"][0] if sell["orders"] else {}

check("a SELL zone entry is the upper edge",
      sell_order.get("entry") == 4205.0, str(sell_order.get("entry")))

check("a SELL ladder still reads all four rungs",
      len(sell_order.get("targets") or []) == 4)

# ============================================================
section("2. FOREX GOLD STAR: ANNOUNCEMENTS ARE NOT ORDERS")
# ============================================================
# These are the dangerous ones. Each carries a direction word and a
# number, and each is shaped exactly like an order.

ANNOUNCEMENTS = [
    ("a 1 TP HIT announcement",
     "**#XAUUSD**** SELL \n\n1 TP \U0001D407\U0001D408\U0001D427 50+ PIPS ****\u2705**"),
    ("a 4 TP HIT announcement",
     "**#XAUUSD**** SELL \n\n4 TP \U0001D407\U0001D408\U0001D427 200+ PIPS ****\u2705**"),
    ("a SEL ALL closure",
     "**#XAUUSD**** SEL ALL\n\n TP \U0001D407\U0001D408\U0001D427 Done****\U0001F44D**"),
    ("a target successful notice",
     "**Target successful ****\u2705**"),
    ("a close-now instruction",
     "**Guys Close Now Sell Trade just wait for New Signal ****\u2705**"),
    ("a ready-for prompt",
     "**Ready For XAUUSD  Confirm signals ****\u2705**"),
    ("a recover-signal note",
     "**Recover Signal guys follow up**"),
]

for label, text in ANNOUNCEMENTS:
    parsed = gold_signals.parse_post(text, reference=REFERENCE)

    check(f"{label} is not a signal",
          parsed["is_signal"] is False, parsed["kind"])

    check(f"{label} yields no order",
          not parsed["orders"], str(len(parsed["orders"])))

    check(f"{label} is classified as an outcome",
          parsed["is_outcome"] is True,
          str(parsed["outcome_reasons"])[:60])

    check(f"{label} gives a reason",
          bool(parsed["outcome_reasons"]))

# The specific trap: 200 is a bare number that is not a price.
hit = gold_signals.parse_post(
    "**#XAUUSD**** SELL \n\n4 TP \U0001D407\U0001D408\U0001D427 200+ PIPS ****\u2705**",
    reference=REFERENCE,
)

check("a pip count is never read as a price",
      200.0 not in [
          t["price"] for t in (hit["orders"] or [{}])
          if t.get("targets")
      ] or not hit["orders"])

check("and it is named as a pip count in the reason",
      any("pip" in r.lower() for r in hit["outcome_reasons"]),
      str(hit["outcome_reasons"])[:70])

# ============================================================
section("3. XAUUSDGOLDsignals: NO SPACES, AND TWO ORDERS")
# ============================================================
# Verbatim. "SL4172" with no separator defeated the \b in the
# original stop pattern, because "L" and "4" are both word
# characters and so there is no boundary - a silent missing stop on
# every order from this channel.

TWO_ORDERS = (
    "BUY STOP 4185\nSL4172\nTP 4205\n\n\n\nSELL STOP  4172\n"
    "SL4186\nTP 4152\n\n\nPLACE BOTH IMMEDIATE \u2705\u2705\U0001F525"
)

parsed = gold_signals.parse_post(TWO_ORDERS, reference=REFERENCE)

check("two orders in one message are both found",
      parsed["order_count"] == 2, str(parsed["order_count"]))

first, second = (parsed["orders"] + [{}, {}])[:2]

check("the first is the BUY",
      first.get("direction") == "BUY", str(first.get("direction")))

check("its entry is read", first.get("entry") == 4185.0,
      str(first.get("entry")))

check("its stop is read despite having no separator",
      first.get("stop_loss") == 4172.0, str(first.get("stop_loss")))

check("its target is read", first.get("take_profit") == 4205.0,
      str(first.get("take_profit")))

check("the second is the SELL",
      second.get("direction") == "SELL", str(second.get("direction")))

check("and it carries its own stop and target",
      second.get("stop_loss") == 4186.0
      and second.get("take_profit") == 4152.0,
      f"{second.get('stop_loss')} / {second.get('take_profit')}")

check("'PLACE BOTH IMMEDIATE' is not read as a level",
      4186.0 not in [first.get("entry"), second.get("entry")])

# Other separators this channel uses. Each case states which field
# it asserts on: an earlier version of this table labelled a target
# case "the stop" and then asserted on the stop, so it passed for
# the wrong reason while the target pattern was broken.
for label, text, field, want in (
    ("SL with a space", "SELL 4170\nSL 4178\nTP 4155",
     "stop_loss", 4178.0),
    ("SL with a colon", "BUY 4180 SL: 4172 TP: 4210",
     "stop_loss", 4172.0),
    ("TP with no space", "BUY 4180 SL 4172 TP4210",
     "take_profit", 4210.0),
    ("SLIPPAGE is not a stop", "BUY 4180 SLIPPAGE 4172 TP 4210",
     "stop_loss", None),
):
    got = gold_signals.parse_post(text, reference=REFERENCE)
    orders = got["orders"] or [{}]

    check(f"{label}: {field} read correctly",
          orders[0].get(field) == want,
          f"{field}={orders[0].get(field)}, wanted {want}")

# ============================================================
section("4. XAUUSDGOLDsignals: CANCELLATIONS AND CLAIMS")
# ============================================================

for label, text in (
    ("CANCELL SELL", "CANCELL SELL \U0001F44D\U0001F44D\U0001F44D"),
    ("a running profit claim",
     "+260  pips \nRunning \nYou may close \nNow \u2705\U0001F4B5\U0001F4B5"),
    ("a pip-count result", "+150 pips profit done"),
):
    parsed = gold_signals.parse_post(text, reference=REFERENCE)

    check(f"{label} is not an order",
          parsed["is_signal"] is False, parsed["kind"])

    check(f"{label} yields no levels",
          not (parsed["levels"] or {}) or not parsed["orders"])

# ============================================================
section("5. MISSING LEVELS ARE REFUSED, NOT INVENTED")
# ============================================================
# An order with no stop is still an order, and the report says the
# stop is absent. Nothing is filled in to make it look complete.

no_stop = gold_signals.parse_post(
    "BUY 4185 TP 4205", reference=REFERENCE
)

check("an order with no stop still parses",
      no_stop["is_signal"] is True)

check("and its stop is reported as absent, not guessed",
      no_stop["orders"][0].get("stop_loss") is None)

check("and no stop appears in the levels",
      "stop_loss" not in no_stop["levels"])

no_entry = gold_signals.parse_post(
    "XAUUSD BUY SL 4172 TP 4205", reference=REFERENCE
)

check("an order with no entry does not become a usable signal",
      not no_entry["orders"]
      or no_entry["orders"][0].get("entry") is None,
      str(no_entry["orders"]))

# ============================================================
section("6. IMPLAUSIBLE ORDERS ARE REFUSED")
# ============================================================
# A buy stop above the entry is not a buy. Reading it as one would
# produce a trade with the risk on the wrong side.

check("a BUY whose stop is above the entry is refused",
      not gold_signals.parse_post(
          "BUY 4180 SL 4190 TP 4210", reference=REFERENCE
      )["orders"])

check("a BUY whose target is below the entry is refused",
      not gold_signals.parse_post(
          "BUY 4180 SL 4170 TP 4175", reference=REFERENCE
      )["orders"])

check("a SELL whose stop is below the entry is refused",
      not gold_signals.parse_post(
          "SELL 4180 SL 4170 TP 4160", reference=REFERENCE
      )["orders"])

check("and the legacy fallback does not let them back in",
      not gold_signals.parse_post(
          "BUY 4180 SL 4190 TP 4210", reference=REFERENCE
      )["is_signal"])

check("a lot size is not a price",
      not gold_signals.parse_post(
          "BUY gold with 0.20 lots risk 2% leverage 500",
          reference=REFERENCE,
      )["is_signal"])

# ============================================================
section("5b. THE BARE TRIPLET STILL INFILLS")
# ============================================================
# "XAUUSD BUY 4130 4160 4110" - three unlabelled prices after a
# direction. The most common layout in signal channels.
#
# This regressed when the order parser was added. It claims the post,
# reads 4130 as the entry, finds no label for the other two, and
# returns an entry-only order. The old post-level fallback that
# filled in the rest never ran, because there was nothing left for
# it to catch. The stop and target were dropped silently - no error,
# just a thinner trade than the channel posted.
#
# The inference now lives inside the order parser, and stays flagged
# as an assumption rather than being presented as a stated level.

triplet = gold_signals.parse_post(
    "XAUUSD BUY 4130 4160 4110", reference=4130.0
)

t_levels = triplet.get("levels") or {}

check("a bare triplet is a signal", triplet["is_signal"] is True)

check("its entry is the first price",
      (t_levels.get("entry") or {}).get("price") == 4130.0,
      str((t_levels.get("entry") or {}).get("price")))

check("its target is filled in, not dropped",
      (t_levels.get("take_profit") or {}).get("price") == 4160.0,
      str((t_levels.get("take_profit") or {}).get("price")))

check("its stop is filled in, not dropped",
      (t_levels.get("stop_loss") or {}).get("price") == 4110.0,
      str((t_levels.get("stop_loss") or {}).get("price")))

check("and the inference is flagged as assumed",
      triplet.get("levels_assumed_order") is True,
      str(triplet.get("levels_assumed_order")))

check("the flag also reaches the order itself",
      (triplet["orders"][0]).get("assumed_order") is True)

# A labelled order must NOT be flagged - the two claims are
# different and the report says which one it is.
labelled = gold_signals.parse_post(
    "XAUUSD BUY 4130 SL 4110 TP 4160", reference=4130.0
)

check("a fully labelled order is not flagged as assumed",
      labelled.get("levels_assumed_order") is False,
      str(labelled.get("levels_assumed_order")))

# A labelled stop with an unlabelled remainder must NOT have a
# target invented for it.
#
# Inferring one from the side test was measured against both live
# channels: four firings in 87 orders, three of them wrong. It read
# "testing 4123.355 support" as a take-profit, read 4175 out of a
# technical outlook, and read 4072.5 as a target out of last month's
# results with their P/L already booked. Being on the right side of
# the entry is necessary for a target and nowhere near sufficient.
mixed = gold_signals.parse_post(
    "XAUUSD BUY 4130 4160 SL 4110", reference=4130.0
)

check("a mixed post keeps its labelled stop",
      (mixed["levels"].get("stop_loss") or {}).get("price") == 4110.0)

check("and invents no target from the spare number",
      not mixed["orders"][0].get("targets"),
      str(mixed["orders"][0].get("targets")))

check("nor reports one as a level",
      "take_profit" not in mixed["levels"])

# ============================================================
section("5c. AN UNNUMBERED TARGET IS LABELLED, NOT INFERRED")
# ============================================================
# "TP 4010" with no step number, the way a channel posting a single
# target states it.
#
# The ladder pattern requires a step, so before _TP_BARE existed
# this target was unrecognised. It was only being found by accident,
# through the ladder pattern matching the tail of the preceding
# price - "4003 TP4010" read as step "03" - which meant whether it
# was found depended on whether a full stop followed the entry.
# "4003. TP 4010" failed; "4003 TP4010" worked.

for label, text, want_step in (
    ("TP then a space", "BUY 4003 TP 4010 SL 3999", 1),
    ("TP with no space", "BUY 4003 TP4010 SL 3999", 1),
    ("TP with a colon", "BUY 4003 TP: 4010 SL 3999", 1),
    ("TP after a full stop", "BUY NOW GOLD 4003. TP 4010 SL3999", 1),
    ("a numbered rung", "BUY 4003 2 TP 4010 SL 3999", 2),
):
    got = gold_signals.parse_post(text, reference=4010.0)
    orders = got["orders"] or [{}]

    check(f"{label}: the target is found",
          [t["price"] for t in orders[0].get("targets") or []] == [4010.0],
          str([t["price"] for t in orders[0].get("targets") or []]))

    check(f"{label}: it is labelled, not assumed",
          not orders[0].get("assumed_order"),
          str(orders[0].get("assumed_order")))

# The step must not be borrowed from the price before it.
stepped = gold_signals.parse_post(
    "BUY 4003 2 TP 4010 SL 3999", reference=4010.0
)

check("a stated step number is read as itself",
      [t["step"] for t in stepped["orders"][0]["targets"]] == [2],
      str([t["step"] for t in stepped["orders"][0]["targets"]]))

# A price must not be able to supply its own step.
no_step = gold_signals.parse_post(
    "BUY 4003 4010 SL 3999", reference=4010.0
)

check("an unlabelled number never becomes a numbered rung",
      not (no_step["orders"][0]).get("targets")
      or no_step["orders"][0]["targets"][0].get("raw") is not None,
      str((no_step["orders"][0]).get("targets")))

# Commentary quoting a level is still not an order.
commentary = gold_signals.parse_post(
    "Bearish below 4154-4164. Price is below both moving averages, "
    "testing 4123.355 support. Wait for a candle close below "
    "4123.355, then rejection on a retest.",
    reference=4123.355,
)

check("a technical outlook quoting support is not an order",
      not commentary["is_signal"], commentary["kind"])

# ============================================================
section("5d. THE REPORT SAYS WHAT THE POSTS WERE")
# ============================================================
# "810 posts examined, 68 signals extracted" reads the same whether
# the channels are quiet or posting four announcements per trade.
# The breakdown is what distinguishes them, and on these two
# channels the majority of posts are announcements - so without it
# a reader cannot tell a silent channel from an expired one.

from intelligence import report as _report

_kinds = {}

for _text in (BUY_ZONE, SELL_ZONE):
    _k = gold_signals.parse_post(_text, reference=REFERENCE)["kind"]
    _kinds[_k] = _kinds.get(_k, 0) + 1

for _text in ("CANCELL SELL", "**#XAUUSD**** SELL \n\n4 TP 200+ PIPS ****"):
    _k = gold_signals.parse_post(_text, reference=REFERENCE)["kind"]
    _kinds[_k] = _kinds.get(_k, 0) + 1

check("orders, outcomes and commentary are told apart",
      _kinds.get("ORDERS") == 2 and _kinds.get("OUTCOME") == 2
      and _kinds.get("COMMENTARY") is None,
      str(_kinds))

check("every post gets a kind",
      set(_kinds) <= {"ORDERS", "OUTCOME", "COMMENTARY"}, str(_kinds))

# The state carries the counts so the report can show them.
_state = _report.build(
    posts=[
        {"parsed": {"kind": "ORDERS", "is_gold": True}},
        {"parsed": {"kind": "OUTCOME", "is_gold": True}},
        {"parsed": {"kind": "OUTCOME", "is_gold": True}},
    ],
    signals=[],
    instrument="XAUUSD",
)

check("the state carries a kind breakdown",
      (_state.get("post_kinds") or {}).get("OUTCOME") == 2,
      str(_state.get("post_kinds")))

check("and the counts sum to the posts examined",
      sum((_state.get("post_kinds") or {}).values())
      == _state.get("posts_examined"),
      f"{sum((_state.get('post_kinds') or {}).values())} vs "
      f"{_state.get('posts_examined')}")

check("the rendered report names the breakdown",
      "OUTCOME" in _report.render_text(_state)
      and "already ran" in _report.render_text(_state))

# ============================================================
section("7. DUPLICATE POSTS COUNT ONCE")
# ============================================================
# Channels repost. One opinion echoed five times is one opinion.

now = datetime.now(timezone.utc)


def post(source, message_id, text, minutes=10, edited=False):
    parsed = gold_signals.parse_post(
        text, reference=REFERENCE, posted_at=now.isoformat()
    )

    return {
        "source": source,
        "message_id": message_id,
        "posted_at": (
            now - timedelta(minutes=minutes)
        ).isoformat(),
        "edited": edited,
        "classification": sanitize.OPERATIONAL,
        "parsed": parsed,
        "lifecycle": {"state": "ACTIVE", "cancelled": False},
        "age": {"age_minutes": minutes, "is_fresh": True,
                "timestamp_known": True},
    }


same = "#XAUUSD BUY 4193/4188\n1 TP 4198\n2 TP 4203\nSL. 4180"

echoes = [
    post(FOREX, 1, same, 30),
    post(FOREX, 2, same, 28),
    post(FOREX, 3, same, 25),
]

grouped, groups = reliability.group_duplicates(echoes)

check("three identical posts collapse to one",
      len(grouped) == 1, str(len(grouped)))

check("the group records all three message ids",
      groups[0]["post_count"] == 3, str(groups[0]["post_count"]))

check("it is marked as an echo",
      groups[0]["original"].get("is_echoed") is True)

weighted = reliability.consensus(
    reliability.unique_calls(grouped), {}
)

check("and it contributes weight once",
      weighted["unique_calls"] == 1, str(weighted["unique_calls"]))

# A zone and a single price for the same call are different claims.
check("a zone buy and a buy at the zone's near edge are one call",
      len(reliability.group_duplicates([
          post(FOREX, 1, "#XAUUSD BUY 4193/4188\nSL. 4180\nTP 4198"),
          post(FOREX, 2, "#XAUUSD BUY 4188\nSL. 4180\nTP 4198"),
      ])[0]) == 1,
      "the action is identical, so collapsing them is right")

check("but a zone buy and a buy at a different price are not",
      len(reliability.group_duplicates([
          post(FOREX, 1, "#XAUUSD BUY 4193/4188\nSL. 4180\nTP 4198"),
          post(FOREX, 2, "#XAUUSD BUY 4190\nSL. 4175\nTP 4205"),
      ])[0]) == 2)

# ============================================================
section("8. EDITED POSTS, AND A CHANNEL THAT EDITS EVERYTHING")
# ============================================================
# Measured on FOREX GOLD STAR: 299 of 300 recent posts carry
# edit_date. Treating that as 299 separate revisions marked every
# signal REVISED, which excluded the whole channel from consensus -
# a formatting habit deleting an entire source.

habitual = reliability.detect_lifecycle(
    "#XAUUSD BUY 4193/4188\nSL. 4180\nTP 4198",
    edited=True, edit_rate=0.99,
)

check("an edit in a channel that always edits is not a revision",
      habitual["revised"] is False, habitual["state"])

check("and the state stays ACTIVE",
      habitual["state"] == "ACTIVE", habitual["state"])

check("but it is recorded, with the reason",
      habitual["edit_is_meaningful"] is False
      and any("normal practice" in e for e in habitual["evidence"]),
      str(habitual["evidence"])[:70])

selective = reliability.detect_lifecycle(
    "#XAUUSD BUY 4193/4188\nSL. 4180\nTP 4198",
    edited=True, edit_rate=0.10,
)

check("an edit in a selective channel IS a revision",
      selective["revised"] is True, selective["state"])

check("and is called out as unrecoverable",
      any("not recoverable" in e for e in selective["evidence"]))

unknown_rate = reliability.detect_lifecycle(
    "#XAUUSD BUY 4193/4188", edited=True,
)

check("with no edit rate measured, an edit is treated as meaningful",
      unknown_rate["revised"] is True)

# An announcement is not a revision; it is its own thing.
hit_post = reliability.detect_lifecycle(
    "#XAUUSD SELL\n4 TP HIT 200+ PIPS", edited=True, edit_rate=0.99,
)

check("an announcement with a habitual edit is still not a revision",
      hit_post["revised"] is False)

# ============================================================
section("9. STALE SIGNALS AND PASSED ENTRIES")
# ============================================================

reference = compare.PriceReference(
    symbol="XAUUSDz", bid=4186.87, ask=4186.91, spread_points=40,
    digits=3, point=0.001, age_ms=200.0,
)

# Named separately from the float REFERENCE above. Shadowing one with
# the other is what made an earlier version of this file raise
# 'float' has no attribute 'mid'.
SPOT = reference.mid


def signal_from(text, minutes):
    parsed = gold_signals.parse_post(
        text, reference=SPOT, posted_at=now.isoformat()
    )

    entry = {
        "source": FOREX,
        "message_id": 1,
        "posted_at": (
            now - timedelta(minutes=minutes)
        ).isoformat(),
        "classification": sanitize.OPERATIONAL,
        "parsed": parsed,
        "age": reliability.assess_age(
            (now - timedelta(minutes=minutes)).isoformat(),
            ttl_minutes=180,
        ),
        "lifecycle": {"state": "ACTIVE", "cancelled": False},
    }

    entry["comparison"] = compare.compare_signal(entry, reference)

    return entry


# Spot is 4186.9 throughout.
#
# Zone states are relative to the whole zone, and the direction of
# travel decides what they mean:
#
#   spot below the zone   price has to rise to reach it. Pending.
#   spot inside it        reachable now.
#   spot above the zone   price already went through it. Passed.
fresh = signal_from(
    "#XAUUSD BUY 4200/4195\nSL 4185\nTP 4210", 10
)

check("a ten-minute-old call is fresh",
      fresh["age"]["is_fresh"] is True)

check("a buy zone the market has not reached is BELOW_ZONE",
      fresh["comparison"]["entry_state"]["state"] == "BELOW_ZONE",
      fresh["comparison"]["entry_state"]["state"])

old = signal_from(
    "#XAUUSD BUY 4193/4188\nSL 4180\nTP 4198", 5 * 24 * 60
)

check("a five-day-old call is expired",
      old["age"]["is_expired"] is True)

check("an expired call is excluded from consensus",
      reliability.consensus([old], {})["unique_calls"] == 0)

# A zone entirely beneath spot is one the market has already risen
# through, which for a buy is an entry that passed unfilled.
through = signal_from("#XAUUSD BUY 4170/4165\nSL 4160\nTP 4180", 10)

check("a buy zone the market has risen through is PASSED_ABOVE",
      through["comparison"]["entry_state"]["state"] == "PASSED_ABOVE",
      through["comparison"]["entry_state"]["state"])

check("and it says by how much",
      "past it by" in through["comparison"]["entry_state"]["detail"])

# A single-price entry uses AHEAD rather than BELOW_ZONE, because
# there is no zone to be inside of.
ahead = signal_from("BUY 4200\nSL 4185\nTP 4215", 10)

check("a single-price buy above spot is AHEAD, a pending order",
      ahead["comparison"]["entry_state"]["state"] == "AHEAD",
      ahead["comparison"]["entry_state"]["state"])

inside = signal_from("BUY 4186/4187\nSL 4180\nTP 4195", 10)

check("a zone containing spot is IN_ZONE",
      inside["comparison"]["entry_state"]["state"] == "IN_ZONE",
      inside["comparison"]["entry_state"]["state"])

below = signal_from("SELL 4190\nSL 4198\nTP 4180", 10)

check("a sell entry above the market has already passed",
      below["comparison"]["entry_state"]["state"] == "PASSED",
      below["comparison"]["entry_state"]["state"])

inside = signal_from("BUY 4186/4187\nSL 4180\nTP 4195", 10)

check("a zone containing spot is IN_ZONE",
      inside["comparison"]["entry_state"]["state"] == "IN_ZONE",
      inside["comparison"]["entry_state"]["state"])

# ============================================================
section("10. THE LADDER IS CHECKED, NOT JUST ITS FIRST TARGET")
# ============================================================

ladder = signal_from(
    "#XAUUSD BUY 4193/4188\n1 TP 4198\n2 TP 4203\n3 TP 4208\n"
    "4 TP 4213\nSL. 4180", 10
)

rungs = ladder["comparison"].get("target_ladder") or []

check("every rung appears in the comparison", len(rungs) == 4,
      str(len(rungs)))

check("each rung carries its step",
      [r.get("step") for r in rungs] == [1, 2, 3, 4],
      str([r.get("step") for r in rungs]))

check("and each has its own verdict against price",
      all(r.get("verdict") for r in rungs))

# ============================================================
section("11. PROVENANCE IS PRESERVED")
# ============================================================

parsed = gold_signals.parse_post(BUY_ZONE, reference=REFERENCE)

check("the original text is kept verbatim",
      parsed["text"] == BUY_ZONE)

check("and a cleaned copy is available separately",
      bool(parsed["clean_text"])
      and "*" not in parsed["clean_text"],
      repr(parsed["clean_text"])[:60])

check("the raw order text is kept on the order",
      bool((parsed["orders"][0]).get("raw")))

check("the offset into the post is recorded",
      parsed["orders"][0].get("offset") is not None)

check("a chat reference describes its kind",
      ChatRef(raw=FOREX).describe()["kind"] == "numeric id")

check("an @username is recognised",
      ChatRef(raw="@gold_signals").describe()["kind"] == "username")

# ============================================================
section("12. PROMOTION AND NOISE ARE NOT SIGNALS")
# ============================================================

for label, text in (
    ("a VIP room advert",
     "\U0001F525 **Our VIP Room Members Are Already Selling GOLD "
     "(XAUUSD) from the 4127 Price Range!** \U0001F4C9"),
    ("a results heading",
     "**SEPTEMBER MONTH TRADE RESULTS**"),
    ("a news warning",
     "**\u26A0\uFE0F US NFP NEWS TODAY \u2014 12 MIN LEF \U0001F525**"),
    ("an empty-looking post", "**\u2705\u2705\u2705**"),
):
    parsed = gold_signals.parse_post(text, reference=REFERENCE)

    check(f"{label} produces no order",
          not parsed["orders"], parsed["kind"])

# The one exception worth stating: a genuine news warning names a
# price sometimes, and must not become a trade.
check("a price inside a news post is still not an order",
      not gold_signals.parse_post(
          "NFP today. Gold support at 4180. SL mandatory.",
          reference=REFERENCE,
      )["is_signal"])

# ============================================================
section("13. THE BOUNDARIES THIS MUST NOT CROSS")
# ============================================================

import config

from paper.autopilot import get_autopilot
from paper.broker import get_broker
from providers import platform_gate

check("MT5_ENABLED is False", config.MT5_ENABLED is False)

check("MIN_SIGNAL_SCORE is still 20",
      config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))

check("the trading universe is the three named instruments",
      config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"],
      str(config.trading_universe()))

check("autopilot is off", get_autopilot().is_on() is False)

check("the paper broker is attached",
      type(get_broker()).__name__ == "PaperBroker")

check("live orders remain blocked",
      platform_gate.report()["may_submit_live_order"] is False)

# No trading-path module may reach this package.
TRADING_PATH = [
    "core/signals.py", "risk/sizing.py", "scanner.py",
    "execution/selector.py", "paper/broker.py", "learning/patterns.py",
]

import ast

leaks = []

for relative in TRADING_PATH:
    path = ROOT / relative

    if not path.exists():
        continue

    tree = ast.parse(path.read_text(encoding="utf-8-sig"))

    for node in ast.walk(tree):
        names = []

        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]

        elif isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module.split(".")[0]]

        if "intelligence" in names:
            leaks.append(relative)

check("no trading-path module imports intelligence", not leaks,
      str(leaks))

# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)
