"""
Collecting and assembling
=========================

The pipeline that ties the pieces together:

    read posts  ->  classify  ->  parse  ->  assess age
                ->  group duplicates  ->  detect lifecycle
                ->  weight sources  ->  compare with the broker
                ->  report

Every stage tolerates the one before it having produced nothing.
No credentials, no terminal, no messages, an unreadable channel -
each produces a report that says which of those happened, and none
of them raises. A tool that crashes when a source is unavailable is
a tool that cannot be used to check whether it is available.

What is deliberately absent
---------------------------

Nothing here writes a trade, adjusts a weight, or reaches the signal
path. The output is a report and a JSONL log line. The strongest
form of that is structural: none of the modules under intelligence/
is imported by anything on the trading path, which
tests/test_telegram_intel.py walks the import graph to confirm.

Classification counts are kept because an injection attempt is a
finding about a source, not noise to be discarded. A channel that
posts instructions aimed at an assistant is a channel whose posts
should be read with more suspicion, and that belongs in the report.
"""

from datetime import datetime, timedelta, timezone

import config

from intelligence import compare, gold_signals, reliability, report
from intelligence.telegram import sanitize
from intelligence.telegram.client import ChatRef


# ============================================================
# INPUT NORMALISATION
# ============================================================

def chats_from_config(entries=None, extra=None):
    """
    Build chat references from config and from the command line.

    Accepts the shapes a user is likely to type - a bare username, a
    dict from config, an @name - and normalises them once, so that
    nothing downstream has to guess whether "example" or "@example"
    was meant.
    """
    refs = []

    for entry in (entries if entries is not None
                  else config.TELEGRAM_CHANNELS):
        if not entry:
            continue

        if isinstance(entry, dict):
            ref = ChatRef(
                raw=entry.get("input") or entry.get("channel") or "",
                enabled=entry.get("enabled", True),
                label=entry.get("label"),
                trusted=entry.get("trusted"),
                notes=entry.get("notes", ""),
            )

        else:
            ref = ChatRef(raw=str(entry))

        if ref.raw:
            refs.append(ref)

    for raw in (extra or []):
        text = str(raw).strip()

        if not text:
            continue

        # A bare word is almost always a username someone typed
        # without the @. Adding it here means "@example" and
        # "example" both work, which is the least surprising thing.
        if not text.startswith(("@", "-", "http")) and text.isidentifier():
            text = f"@{text}"

        refs.append(ChatRef(raw=text))

    return refs


# ============================================================
# COLLECTION
# ============================================================

def collect(client, refs, lookback_hours=None, limit=None,
            instrument=None):
    """
    Read and parse every enabled chat.

    Returns (posts, per_chat_status). The status list is as
    important as the posts: a channel that returned nothing is
    reported as unreadable rather than as silent, because "no
    signals today" and "I could not read that channel" are very
    different findings and only one of them is about gold.
    """
    instrument = instrument or config.TELEGRAM_INSTRUMENT

    lookback_hours = (
        lookback_hours if lookback_hours is not None
        else config.TELEGRAM_LOOKBACK_HOURS
    )

    limit = limit or config.TELEGRAM_MESSAGE_LIMIT

    since = (
        datetime.now(timezone.utc)
        - timedelta(hours=float(lookback_hours))
    )

    # The broker's price, read once, so every comparison in the
    # report is against the same quote and the levels are judged
    # against one consistent number.
    reference, reference_error = compare.PriceReference.from_provider(
        instrument
    )

    reference_price = reference.mid if reference else None

    posts = []
    status = []

    for ref in refs:
        if not ref.enabled:
            status.append({
                "source": ref.raw,
                "status": "disabled",
                "read": 0,
            })

            continue

        messages = client.messages(ref, limit=limit, since=since)

        if not messages:
            reason = (
                client.last_error
                or "no messages in the lookback window, or the chat "
                   "could not be resolved"
            )

            status.append({
                "source": ref.raw,
                "status": "unreadable",
                "read": 0,
                "reason": reason,
            })

            continue

        for message in messages:
            text = message.get("text") or ""

            parsed = gold_signals.parse_post(
                text,
                reference=reference_price,
                posted_at=message.get("date_iso"),
            )

            classification, reasons = sanitize.classify(
                text, has_structured_claim=parsed.get("is_signal")
            )

            parsed["text"] = text

            # One message can carry several live orders.
            #
            # XAUUSDGOLDsignals posts a BUY STOP and a SELL STOP in
            # the same message, each with its own stop and target,
            # and says "PLACE BOTH IMMEDIATE". Collapsing that to one
            # order would either discard half the post or guess which
            # half was meant, so each order becomes its own record.
            #
            # An announcement produces none. Making an order out of
            # "TP HIT 200+ PIPS" is the exact failure this
            # classification exists to prevent.
            orders = parsed.get("orders") or []

            base = {
                "source": ref.raw,
                "source_label": ref.label,
                "message_id": message.get("id"),
                "posted_at": message.get("date_iso"),
                "edited": message.get("edited"),
                "forwarded": message.get("forwarded"),
                "views": message.get("views"),
                "classification": classification,
                "classification_reasons": reasons,
                "urls": sanitize.find_urls(text),
                "order_total": len(orders),
                # The original text, kept verbatim.
                #
                # A parsed number cannot be checked by anyone if the
                # text it came from is not preserved, and these
                # channels edit posts after the fact - every single
                # one in both does. The parsed form is a reading of
                # this; this is what was read.
                "original_text": text,
                "message_author": message.get("sender_name"),
                "message_link": _message_link(
                    ref.raw, message.get("id")
                ),
            }

            if orders:
                for index, order in enumerate(orders):
                    record = dict(base)
                    record["parsed"] = dict(parsed, orders=[order])
                    record["order_index"] = index
                    posts.append(record)

            else:
                record = dict(base)
                record["parsed"] = parsed
                record["order_index"] = None
                posts.append(record)

        status.append({
            "source": ref.raw,
            "status": "read",
            "read": len(messages),
        })

    # Lifecycle needs the later messages in the same chat, so it
    # runs after everything is collected and has something to
    # compare against.
    _apply_lifecycle(posts)

    return posts, status, reference, reference_error


def _message_link(source, message_id):
    """
    A t.me link back to the exact post.

    Returned so a finding can be checked against the original rather
    than taken on trust. Only built for chats whose reference is
    already a public @username: a numeric id or an invite link does
    not produce a resolvable t.me path, and inventing one would give
    a link that looks verifiable and is not.
    """
    if not source or not message_id:
        return None

    if not str(source).startswith("@"):
        return None

    return f"https://t.me/{str(source)[1:]}/{message_id}"


def _apply_lifecycle(posts):
    """
    Mark each post ACTIVE, REVISED or CANCELLED.

    Grouped by chat first: a cancellation in one channel says
    nothing about a call in another, and pairing them across chats
    would invent cancellations that nobody published.

    Each channel's edit rate is measured and passed in, so a habit of
    editing everything is recognised as a habit rather than applied
    as forty separate accusations.
    """
    by_source = {}

    for post in posts:
        by_source.setdefault(post["source"], []).append(post)

    for source, source_posts in by_source.items():
        # Distinct messages, not orders: one message with two orders
        # must not make the edit rate look twice what it is.
        seen_messages = set()

        for post in source_posts:
            key = post.get("message_id")

            if key in seen_messages:
                continue

            seen_messages.add(key)

        edited = sum(
            1 for post in source_posts
            if post.get("edited")
        )

        total = max(len(seen_messages), 1)

        edit_rate = edited / total

        for post in source_posts:
            seen_messages_key = post.get("message_id")

            # Count the channel habit once, on the first record.
            post["source_edit_rate"] = round(edit_rate, 3)
            post["source_posts_edited"] = f"{edited}/{total}"

        source_posts.sort(key=lambda p: str(p.get("posted_at") or ""))

        for index, post in enumerate(source_posts):
            newer = source_posts[index + 1:]

            post["lifecycle"] = reliability.detect_lifecycle(
                (post.get("parsed") or {}).get("text"),
                edited=post.get("edited"),
                reply_to=post.get("reply_to"),
                newer=newer,
                edit_rate=edit_rate,
            )

            post["age"] = reliability.assess_age(
                post.get("posted_at"),
                ttl_minutes=config.TELEGRAM_SIGNAL_TTL_MINUTES,
            )


# ============================================================
# ASSEMBLY
# ============================================================

def build_report(posts, status, reference, reference_error, refs,
                 analysis=None, instrument=None):
    """
    Turn collected posts into a report state.

    Reads only posts about the instrument, and counts what it
    discarded rather than discarding silently.
    """
    instrument = instrument or config.TELEGRAM_INSTRUMENT

    gold_posts = [
        p for p in posts
        if (p.get("parsed") or {}).get("is_gold")
    ]

    candidates = [
        p for p in gold_posts
        if (p.get("parsed") or {}).get("is_signal")
    ]

    # Duplicate grouping marks echoes, which the weighting then
    # counts once.
    unique, duplicate_groups = reliability.group_duplicates(candidates)

    # The grouped entries carry the original post plus repost counts;
    # unwrap through the named helper rather than inline, because
    # passing the wrappers straight to consensus silently weights
    # nothing.
    signals = reliability.unique_calls(unique)

    for signal in signals:
        signal["comparison"] = compare.compare_signal(
            signal, reference
        )

    conflicts = reliability.find_conflicts(signals)

    sources = {}

    for ref in refs:
        source_posts = [
            p for p in posts if p["source"] == ref.raw
        ]

        sources[ref.raw] = reliability.score_source(
            ref.raw, ref, source_posts
        )

    consensus = reliability.consensus(signals, sources)

    analysis_comparison = compare.compare_with_analysis(
        signals, analysis, reference
    )

    assessment = compare.assess(
        consensus, analysis_comparison, conflicts, reference
    )

    # ---- security counts -------------------------------------
    counts = {
        "DATA": 0, "OPERATIONAL": 0, "NOISE": 0, "ADVERSARIAL": 0,
    }

    examples = []

    for post in posts:
        label = post.get("classification")

        if label in counts:
            counts[label] += 1

        if label == sanitize.ADVERSARIAL and len(examples) < 3:
            examples.append({
                "source": post["source"],
                "message_id": post.get("message_id"),
                "reasons": post.get("classification_reasons"),
                "preview": sanitize.sanitised_preview(
                    (post.get("parsed") or {}).get("text"), 120
                ),
            })

    security = {
        "posts_read": len(posts),
        "adversarial": counts[sanitize.ADVERSARIAL],
        "noise": counts[sanitize.NOISE],
        "data": counts[sanitize.DATA],
        "operational": counts[sanitize.OPERATIONAL],
        "instruction_shaped_examples": examples,
        "links_found_not_followed": sum(
            len(p.get("urls") or []) for p in posts
        ),
        "duplicate_groups": len(duplicate_groups),
        "note": (
            "Posts carrying instruction-shaped text are reported, not "
            "deleted: an attempt is a finding about the source. They "
            "are never executed, and they never reach a language "
            "model outside a data fence."
        ),
    }

    state = report.build(
        instrument=instrument,
        posts=posts,
        signals=signals,
        sources=sources,
        consensus=consensus,
        conflicts=conflicts,
        price_reference=reference,
        price_reference_error=reference_error,
        analysis_comparison=analysis_comparison,
        assessment=assessment,
        security=security,
        channels_read=len(
            [s for s in status if s.get("status") == "read"]
        ),
        mt5_enabled=config.MT5_ENABLED,
    )

    state["chat_status"] = status
    state["duplicate_groups"] = [
        {
            "fingerprint": group["fingerprint"],
            "post_count": group["post_count"],
            "source_count": group["source_count"],
            "sources": group["sources"],
        }
        for group in duplicate_groups
    ]

    return state
