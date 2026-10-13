"""
The intelligence report
========================

Assembling what was read, what it means, and what it does not mean.

Structure
---------

The report is ordered so that the checkable comes first and the
unverifiable last. A reader who stops after the first section has
seen everything that can be established. The sentiment summary that
follows is opinion, labelled as such, and it is the section most
likely to be quoted out of context.

Every claim carries its provenance
----------------------------------

Source, message id, posted time, edited or not. A level that cannot
be traced to a message cannot be checked by the person reading it,
and a report of other people's opinions that will not show its
working is not worth much.

What the report will not do
---------------------------

It will not produce a recommendation, a probability, or a number
that looks like an edge. It reports what channels believe and how
that compares with what the broker is quoting. Whether to trade on
any of it is a separate question that the existing signal path
answers without reference to this module.

Silence about the market is reported as silence. No live calls
produces "nothing to assess" rather than a neutral sentiment, because
"neutral" implies someone looked and found balance, which is a
different thing from nobody saying anything.
"""

import io
import json
import time
from datetime import datetime, timezone
from pathlib import Path


VERSION = "1.0"


def say(*parts):
    print(*parts, flush=True)


def _fmt(value, digits=3):
    if value is None:
        return "-"

    try:
        return f"{float(value):.{digits}f}"

    except (TypeError, ValueError):
        return str(value)


def _pct(value):
    if value is None:
        return "-"

    try:
        return f"{float(value) * 100:.0f}%"

    except (TypeError, ValueError):
        return str(value)


def _one_line(text, limit=110):
    """
    Post text flattened to one line for the report.

    The full text is stored in the record and written to the log; this
    is only so a multi-line post does not break the column layout.
    """
    cleaned = " ".join(str(text or "").split())

    if len(cleaned) > limit:
        return cleaned[:limit] + "..."

    return cleaned


# ============================================================
# TEXT REPORT
# ============================================================

def render_text(state):
    """
    The human report.

    Written to be readable in a terminal and pasteable into a chat
    without losing its caveats. Every claim is attributed.
    """
    out = io.StringIO()

    def w(*parts):
        out.write(" ".join(str(p) for p in parts) + "\n")

    w("=" * 84)
    w("TELEGRAM GOLD INTELLIGENCE")
    w("=" * 84)
    w()
    w(f"  generated            {state['generated_at']}")
    w(f"  instrument           {state['instrument']}")
    w(f"  channels read        {state['channels_read']}")
    w(f"  posts examined       {state['posts_examined']}")
    w(f"  posts about gold     {state['gold_posts']}")
    w(f"  signals extracted    {state['signals_found']}")

    kinds = state.get("post_kinds") or {}

    if kinds:
        w()
        w("  what those posts were:")
        w("    ORDERS       %-5d live orders, levels extracted"
          % kinds.get("ORDERS", 0))
        w("    OUTCOME      %-5d reports on a trade that already ran"
          % kinds.get("OUTCOME", 0))
        w("    COMMENTARY   %-5d sentiment, nothing tradeable"
          % kinds.get("COMMENTARY", 0))
        w("    UNCLASSIFIED %-5d no decision reached"
          % kinds.get("UNCLASSIFIED", 0))

        if kinds.get("OUTCOME"):
            w()
            w("    Most of what these channels post is not a new call.")
            w("    An OUTCOME post carries a direction word and a")
            w("    number - '#XAUUSD SELL / 4 TP HIT 200+ PIPS' reads")
            w("    exactly like a short with four targets - and it is a")
            w("    report that a short already worked. None of these")
            w("    reach the levels above or the consensus.")
    w(f"  MT5_ENABLED          {state['mt5_enabled']}")
    w()
    w("  ADVISORY ONLY. This report does not reach the signal path,")
    w("  and no trade is opened, blocked or sized from anything here.")

    # ---- 1. the broker ----------------------------------------
    w()
    w("=" * 84)
    w("1. BROKER REFERENCE  (the only part that can be verified)")
    w("=" * 84)

    reference = state.get("price_reference")

    if reference is None:
        w()
        w("  UNAVAILABLE: %s" % state.get("price_reference_error"))
        w()
        w("  Nothing in this report could be checked against price.")

    else:
        info = reference.describe()

        w()
        w("  symbol               %s" % info["symbol"])
        w("  bid / ask            %s / %s" % (
            _fmt(info["bid"]), _fmt(info["ask"])))
        w("  mid                  %s" % _fmt(info["mid"]))
        w("  spread               %s points%s" % (
            info["spread_points"],
            "" if info["spread_trustworthy"] else "  (NOT trustworthy)",
        ))
        w("  quote age            %s ms" % (
            _fmt(info["age_ms"], 0)))
        w("  source               %s" % info["source"])

        if not info["spread_trustworthy"]:
            w()
            w("  SPREAD FAULT         %s" % info["spread_fault"])

    # ---- 2. sentiment -----------------------------------------
    consensus = state.get("consensus", {})

    w()
    w("=" * 84)
    w("2. STATED SENTIMENT  (opinion, weighted by source trust)")
    w("=" * 84)
    w()
    w("  bias                 %s" % consensus.get("bias"))
    w("  confidence           %s" % consensus.get("confidence"))
    w("  bullish weight       %s" % consensus.get("bullish_weight"))
    w("  bearish weight       %s" % consensus.get("bearish_weight"))
    w("  distinct calls       %s" % consensus.get("unique_calls"))

    if consensus.get("excluded_adversarial"):
        w("  excluded            %s post(s) carrying "
          "instruction-shaped text, contributing no weight"
          % consensus["excluded_adversarial"])
    w()
    w("  contributors:")

    contributors = consensus.get("contributors") or []

    if not contributors:
        w("    none")

    for item in contributors:
        w("    %-8s %-14s weight %s  msg %s"
          % (item.get("source"), item.get("direction"),
             item.get("weight"), item.get("message_id")))

    w()
    w("  %s" % consensus.get("note"))

    # ---- 3. levels --------------------------------------------
    w()
    w("=" * 84)
    w("3. CLAIMED LEVELS AGAINST THE BROKER")
    w("=" * 84)

    signals = state.get("signals") or []

    if not signals:
        w()
        w("  No current signals to check.")

    for signal in signals:
        parsed = signal.get("parsed") or {}
        comparison = signal.get("comparison") or {}
        age = signal.get("age") or {}

        w()
        w("  %s  %s  msg %s  source %s"
          % (signal.get("source"), parsed.get("direction"),
             signal.get("message_id"), signal.get("source")))
        w("    posted            %s" % signal.get("posted_at"))
        w("    age               %s min%s" % (
            age.get("age_minutes"),
            "" if age.get("is_fresh") else "  EXPIRED"))
        w("    verdict           %s" % comparison.get("summary"))

        if signal.get("classification") == "ADVERSARIAL":
            # Shown, not hidden, and not counted. An attempt is a
            # finding about the source and belongs in the report.
            w("    *** EXCLUDED: this post carries instruction-shaped")
            w("        text aimed at an assistant. It contributes")
            w("        nothing to sentiment, conflict or consensus.")

            for reason in signal.get("classification_reasons") or []:
                w("          %s" % reason)

        if parsed.get("levels_assumed_order"):
            w("    note              level order was inferred from a "
              "bare number triplet, not labelled")

        lifecycle = signal.get("lifecycle") or {}

        if lifecycle.get("state") != "ACTIVE":
            w("    state             %s" % lifecycle.get("state"))

            for evidence in lifecycle.get("evidence") or []:
                w("                      %s" % evidence)

        if signal.get("duplicate_count"):
            w("    reposted          %d time(s) across %d source(s); "
              "counted once"
              % (signal["duplicate_count"], signal.get("source_count", 1)))

        for entry in comparison.get("levels") or []:
            w("      %-12s %-10s %-13s %s"
              % (entry.get("level"), _fmt(entry.get("price")),
                 entry.get("verdict"), entry.get("detail")))

        ladder = comparison.get("target_ladder") or []

        if len(ladder) > 1:
            w("    partial-exit ladder, every rung checked:")

            for rung in ladder:
                w("      %-12s %-10s %-13s %s"
                  % (f"TP{rung.get('step')}",
                     _fmt(rung.get("price")),
                     rung.get("verdict"), rung.get("detail")))

        state = comparison.get("entry_state") or {}

        if state.get("state"):
            w("    entry state       %s" % state.get("state"))
            w("                     %s" % state.get("detail"))

        zone = comparison.get("entry_zone")

        if zone:
            w("    entry zone        %s - %s"
              % (_fmt(zone.get("low")), _fmt(zone.get("high"))))

        if signal.get("source_edit_rate") is not None:
            w("    channel edits     %s of this channel's posts"
              % signal.get("source_posts_edited"))

        if signal.get("original_text"):
            w("    original post     %s"
              % _one_line(signal["original_text"]))

        if signal.get("message_link"):
            w("    message link      %s" % signal["message_link"])

    # ---- 4. conflicts -----------------------------------------
    conflicts = state.get("conflicts") or []

    w()
    w("=" * 84)
    w("4. CONTRADICTIONS")
    w("=" * 84)

    if not conflicts:
        w()
        w("  None among current calls.")

    for conflict in conflicts:
        w()
        w("  - %s" % conflict.get("detail"))

    # ---- 5. sources -------------------------------------------
    sources = state.get("sources") or {}

    w()
    w("=" * 84)
    w("5. SOURCE RELIABILITY")
    w("=" * 84)
    w()
    w("  %-18s %-10s %-8s %s"
      % ("source", "band", "score", "why"))
    w("  " + "-" * 80)

    if not sources:
        w("  no sources read")

    for name, entry in sorted(
        sources.items(), key=lambda kv: -(kv[1].get("score") or 0)
    ):
        w("  %-18s %-10s %-8s %s"
          % (name[:18], entry.get("band"), entry.get("score"),
             "; ".join(entry.get("reasons") or [])[:40]))

    # ---- 6. against our own read ------------------------------
    analysis = state.get("analysis_comparison") or {}

    w()
    w("=" * 84)
    w("6. AGAINST ALgO's OWN ANALYSIS")
    w("=" * 84)

    if not analysis.get("available"):
        w()
        w("  %s" % analysis.get("reason"))

    else:
        algo = analysis.get("algo") or {}
        theirs = analysis.get("telegram") or {}

        w()
        w("  ALgO                 bias %s, score %s, %s"
          % (algo.get("bias"), algo.get("score"), algo.get("regime")))
        w("                      %s" % algo.get("basis"))
        w()
        w("  Telegram             bias %s" % theirs.get("bias"))
        w("                      %s" % theirs.get("basis"))
        w()
        w("  agree                %s" % analysis.get("agrees"))

        if analysis.get("disagreement"):
            w()
            w("  DISAGREEMENT. Reported, not resolved.")

        w()
        w("  %s" % analysis.get("note"))

    # ---- 7. security ------------------------------------------
    security = state.get("security") or {}

    w()
    w("=" * 84)
    w("7. HANDLING")
    w("=" * 84)
    w()

    for key in (
        "posts_read", "adversarial", "noise", "data", "operational",
        "instruction_shaped_examples",
    ):
        if key in security:
            w("  %-32s %s" % (key.replace("_", " "), security[key]))

    w()
    w("  %s" % security.get("note"))

    # ---- verdict ----------------------------------------------
    assessment = state.get("assessment") or {}

    w()
    w("=" * 84)
    w("ASSESSMENT")
    w("=" * 84)
    w()
    w("  %s" % assessment.get("summary"))
    w()
    w("  verdict               %s" % assessment.get("verdict"))
    w()
    w("  %s" % assessment.get("note"))
    w("=" * 84)

    return out.getvalue()


# ============================================================
# BUILD
# ============================================================

def build(instrument="XAUUSD", posts=None, signals=None, sources=None,
          consensus=None, conflicts=None, price_reference=None,
          price_reference_error=None, analysis_comparison=None,
          assessment=None, security=None, channels_read=0,
          mt5_enabled=False):
    """
    Assemble the report state.

    Everything is a parameter with a safe default, so a partial
    failure - no Telegram, no terminal, no credentials - still
    produces a report that says so rather than raising.
    """
    posts = posts or []

    gold_posts = [
        p for p in posts if (p.get("parsed") or {}).get("is_gold")
    ]

    # What the posts actually were, as opposed to how many there
    # were.
    #
    # On these two channels the answer is that the overwhelming
    # majority are announcements - "TP HIT 200+ PIPS", "SEL ALL",
    # "CANCELL SELL" - reporting on trades that already ran. A reader
    # given only "810 posts examined, 68 signals extracted" has no
    # way to tell a quiet channel from one that has said nothing for
    # three days, and the two look identical from those numbers.
    #
    # Counted per post rather than per order, so a message carrying
    # two orders is not double-counted as two posts.
    post_kinds = {}

    for post in posts:
        kind = (post.get("parsed") or {}).get("kind") or "UNCLASSIFIED"

        post_kinds[kind] = post_kinds.get(kind, 0) + 1

    return {
        "version": VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "instrument": instrument,
        "channels_read": channels_read,
        "posts_examined": len(posts),
        "gold_posts": len(gold_posts),
        "post_kinds": post_kinds,
        "signals_found": len(signals or []),
        "posts": posts,
        "signals": signals or [],
        "sources": sources or {},
        "consensus": consensus or {},
        "conflicts": conflicts or [],
        "price_reference": price_reference,
        "price_reference_error": price_reference_error,
        "analysis_comparison": analysis_comparison or {},
        "assessment": assessment or {},
        "security": security or {},
        "mt5_enabled": mt5_enabled,
    }


# ============================================================
# LOGGING
# ============================================================

def log_report(state, directory="logs", name="telegram_intel"):
    """
    Append-only JSONL, one object per report.

    Written to disk with no credentials in it. The sanitised preview
    is stored rather than the raw post text: the raw text is
    somebody else's writing, it may contain an injection attempt, and
    a log file is exactly the sort of thing that gets pasted into a
    bug report.

    Returns the path written, or None on failure. A report that
    cannot be logged is still a report that printed.
    """
    try:
        from intelligence.telegram.sanitize import sanitised_preview

        folder = Path(directory)

        folder.mkdir(parents=True, exist_ok=True)

        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")

        path = folder / f"{name}_{stamp}.jsonl"

        record = {
            "generated_at": state.get("generated_at"),
            "instrument": state.get("instrument"),
            "channels_read": state.get("channels_read"),
            "posts_examined": state.get("posts_examined"),
            "post_kinds": state.get("post_kinds"),
            "gold_posts": state.get("gold_posts"),
            "signals_found": state.get("signals_found"),
            "consensus": state.get("consensus"),
            "assessment": state.get("assessment"),
            "security_counts": {
                key: value for key, value in
                (state.get("security") or {}).items()
                if isinstance(value, int)
            },
            "price_reference": (
                state.get("price_reference").describe()
                if state.get("price_reference") else None
            ),
            "sources": {
                name: {
                    "band": entry.get("band"),
                    "score": entry.get("score"),
                }
                for name, entry in (state.get("sources") or {}).items()
            },
            # Preview only. The full text is not persisted.
            "post_previews": [
                {
                    "source": post.get("source"),
                    "message_id": post.get("message_id"),
                    "posted_at": post.get("posted_at"),
                    "class": post.get("classification"),
                    "preview": sanitised_preview(
                        (post.get("parsed") or {}).get("text") or ""
                    ),
                }
                for post in (state.get("posts") or [])
            ],
        }

        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")

        return str(path)

    except Exception as error:
        return None
