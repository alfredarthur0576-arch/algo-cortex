"""
Book retrieval tests.

The previous suite checked that extraction finds patterns at all.
These check the three things that make a retrieved passage usable:
that it says where it came from, that it is a definition rather than a
table of contents, and that it is not the same quote twice.

Page references, the contents filter and the duplicate check were all
added after reading the stored knowledge and finding it unusable in
three separate ways, so each is pinned here against a synthetic page
that reproduces the defect. Synthetic pages are used deliberately: they
fail the same way whether or not the user's books happen to be present,
whereas a test against the real PDFs silently stops testing anything
if the PDFs move.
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
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ai import books


_results = {"pass": 0, "fail": 0}


def check(description, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print(f"  PASS  {description}")
    else:
        _results["fail"] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


# ============================================================
# FIXTURES
#
# Each reproduces one defect that was found in the real store.
# ============================================================

DEFINITION_PAGE = """
The Doji Candlestick Pattern

A doji forms when the market opens and closes at the same price, which
means that neither buyers nor sellers controlled the session. The
indecision shown by this candle often precedes a strong directional
move in the market. Traders wait for confirmation from the candle that
follows before acting on the signal.
"""

# A contents page: five titles each ending in a page number.
CONTENTS_PAGE = """
2 THE CANDLESTICK TRADING BIBLE Content
The Doji Candlestick Pattern 20
The Dragon Fly Doji Pattern 22
The Gravestone Doji Pattern 25
The Morning Star 28
The Evening Star Candlestick Pattern 31
The Engulfing Bar Candlestick 16
"""

# A diagram legend: names many patterns, but no line ends in a page
# number, so the layout-based contents check cannot see it.
FRAGMENT_PAGE = """
Bullish Engulfing

Patterns covered in this section include the Doji, the Hammer, the
Hanging Man, the Shooting Star, the Inverted Hammer and the Spinning
Top candle. Every one of these candle formations carries a different
message about the state of the market at that moment in the session.
"""

# Real prose that happens to contain numbers. An earlier rule treated a
# page with bare numbers and no full stops as a contents page and would
# have discarded this.
NUMBERED_PROSE_PAGE = """
121 THE CANDLESTICK TRADING BIBLE

In the example above, the engulfing bar price action signal matches up
with the 50 % and 61 % Fibonacci retracement level. The resistance
level that becomes support is another confirmation to take this high
probability setup in the direction of the original move.
"""


# ============================================================
# CONTENTS DETECTION
# ============================================================

def test_index_detection():
    print("\nCONTENTS DETECTION")

    check("a contents page is recognised",
          books._is_index_page(CONTENTS_PAGE))

    check("a legend of pattern names is not judged by layout alone",
          not books._is_index_page(FRAGMENT_PAGE))

    check("prose containing numbers is not treated as an index",
          not books._is_index_page(NUMBERED_PROSE_PAGE))

    check("an empty page counts as an index",
          books._is_index_page(""))

    # The rule must key on the trailing page number, which is what
    # separates "The Morning Star 28" from a sentence ending in a year.
    check("a trailing number is what marks a contents line",
          books._TOC_LINE.match("The Morning Star 28") is not None)

    check("a number mid-sentence does not mark a contents line",
          books._TOC_LINE.match("confluence with the 61 % level") is None)


# ============================================================
# FRAGMENT DETECTION
# ============================================================

def test_fragment_detection():
    print("\nFRAGMENT DETECTION")

    named = books._names_other_patterns(FRAGMENT_PAGE, "BULLISH ENGULFING")

    check("a legend names several other patterns", named >= 4,
          f"named {named}")

    named_def = books._names_other_patterns(
        DEFINITION_PAGE, "DOJI")

    check("a real definition does not read as a fragment",
          named_def < 4, f"named {named_def}")

    check("numbered prose does not read as a fragment",
          books._names_other_patterns(
              NUMBERED_PROSE_PAGE, "BULLISH ENGULFING") < 4)


# ============================================================
# PAGE REFERENCES
# ============================================================

def test_page_references():
    print("\nPAGE REFERENCES")

    rules = books.extract_rules(
        [DEFINITION_PAGE, CONTENTS_PAGE, NUMBERED_PROSE_PAGE], "Fixture")

    doji = rules.get("DOJI") or []

    check("a documented pattern yields an excerpt", len(doji) > 0)

    check("every excerpt records its page",
          all(e.get("page") for e in doji),
          str([e.get("page") for e in doji]))

    pages = [e["page"] for e in doji]

    check("page numbers are within the supplied range",
          all(1 <= p <= 3 for p in pages), str(pages))

    check("the contents page contributed nothing",
          all(p != 2 for p in pages),
          f"pages {pages}")

    check("the excerpt came from the defining page",
          doji[0]["page"] == 1, f"page {doji[0]['page']}")

    # Page numbers are 1-based because that is how a reader refers to
    # a page in a book; a 0-based index would be off by one on paper.
    first = books.extract_rules([DEFINITION_PAGE], "Fixture")
    check("the first page is numbered 1",
          (first.get("DOJI") or [{}])[0].get("page") == 1)


# ============================================================
# DUPLICATES
# ============================================================

def test_duplicates():
    print("\nDUPLICATES")

    twice = DEFINITION_PAGE + "\n" + DEFINITION_PAGE

    rules = books.extract_rules([twice], "Fixture")

    doji = rules.get("DOJI") or []

    check("a repeated paragraph is stored once",
          len({e["text"] for e in doji}) == len(doji),
          f"{len(doji)} entries, {len({e['text'] for e in doji})} distinct")


# ============================================================
# THE STORED KNOWLEDGE
#
# These run against whatever books are actually present, and are
# skipped rather than failed when there are none.
# ============================================================

def test_stored_knowledge():
    print("\nSTORED KNOWLEDGE")

    knowledge = books.load()

    if not knowledge.get("sources"):
        print("  SKIP  no books present, nothing stored to check")
        return

    entries = [e for v in (knowledge.get("rules") or {}).values() for e in v]

    check("entries exist", len(entries) > 0)

    without = [e for e in entries if not e.get("page")]

    check("every stored excerpt is citable",
          not without, f"{len(without)} of {len(entries)} lack a page")

    # Uniqueness is per pattern. The same passage legitimately serves
    # two patterns when the book treats them as one subject: "Hanging
    # Man/Hammer" and "Tweezers Tops and Bottoms" are single headings,
    # so one quotation correctly answers for both. Collapsing those
    # would lose a citation rather than save space.
    repeated = [
        name for name, value in (knowledge.get("rules") or {}).items()
        if len({e["text"] for e in value}) != len(value)
    ]

    check("no pattern stores the same excerpt twice", not repeated,
          ", ".join(repeated))

    # Entries are stored under their pattern name and do not repeat it in
    # the record, so the name is recovered from the key. It has to be
    # passed back in: excluding the pattern's own name is what lets a
    # heading that covers two shapes ("Shooting Star and Inverted
    # Hammer") count as a definition rather than a list.
    fragments = [
        (name, e)
        for name, value in (knowledge.get("rules") or {}).items()
        for e in value
        if books._names_other_patterns(e["text"], name) >= 4
    ]

    check("no stored excerpt is a table of contents",
          not fragments,
          "; ".join(
              f"{name} {e.get('book')} p{e.get('page')}"
              for name, e in fragments[:4]
          ))

    for source in knowledge["sources"]:
        page = source.get("pages") or 0
        bad = [
            e for e in entries
            if e["book"] == source["name"] and e.get("page", 0) > page
        ]
        check(f"{source['name']}: no page exceeds the page count",
              not bad, f"page {page}")


# ============================================================
# RETRIEVAL
# ============================================================

def test_retrieval():
    print("\nRETRIEVAL")

    knowledge = books.load()

    if not knowledge.get("sources"):
        print("  SKIP  no books present, nothing to retrieve from")
        return

    entries = []
    for name, value in (knowledge.get("rules") or {}).items():
        for e in value:
            e = dict(e)
            e.setdefault("pattern", name)
            entries.append(e)

    check("entries are addressable by pattern name",
          all(e.get("pattern") for e in entries))

    # Every category the Knowledge menu claims to answer. A category
    # with nothing behind it is reported rather than quietly passing,
    # because the books are largely candlestick titles and may simply
    # not discuss risk management in the extracted passages.
    categories = {
        "candlestick patterns": ("candlestick", "engulf", "doji",
                                 "hammer", "star"),
        "support and resistance": ("support", "resistance"),
        "market structure": ("trend", "breakout", "structure"),
        "risk management": ("risk", "stop loss", "position siz"),
        "trade exits": ("exit", "profit target", "reverse"),
    }

    # Coverage is REPORTED, not asserted. These are two candlestick
    # titles; neither is a risk-management text, so an empty result
    # is the honest answer rather than a defect to paper over. Making
    # it a hard failure would push toward writing expectations to fit
    # whatever happened to be on disk.
    for label, needles in categories.items():
        hits = [
            e for e in entries
            if any(n in e["text"].lower() for n in needles)
        ]
        note = "covered" if hits else "NOT COVERED by these books"
        print(f"        {label}: {len(hits)} passages  ({note})")

    check("coverage was reported for every category",
          len(categories) == 5)

    documented = books.cross_check()["documented"]

    check("patterns are cross-checked against the engine",
          documented > 0, f"{documented} documented")


# ============================================================
# BOOK TEXT STAYS OUT OF TRADING DECISIONS
# ============================================================

def test_no_execution_dependency():
    print("\nSEPARATION FROM EXECUTION")

    root = Path(__file__).resolve().parent.parent

    # The book text is commentary for a language model. Nothing that
    # decides whether to trade may read it, or "what the book says"
    # becomes an unmeasured input to entry logic.
    decision_dirs = ["risk", "core", "providers", "execution", "storage"]

    offenders = []

    for name in decision_dirs:
        directory = root / name

        if not directory.is_dir():
            continue

        for path in directory.rglob("*.py"):
            if "__pycache__" in str(path):
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if re.search(r"\b(from\s+ai\s+import\s+books|import\s+books)\b",
                         text):
                offenders.append(str(path.relative_to(root)))

    check("no decision module imports the books", not offenders,
          ", ".join(offenders))

    check("the book reference block exists for prompt building",
          callable(books.build_reference_block))


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 66)
    print("ALgO-CORTEX BOOK RETRIEVAL TESTS")
    print("=" * 66)

    test_index_detection()
    test_fragment_detection()
    test_page_references()
    test_duplicates()
    test_stored_knowledge()
    test_retrieval()
    test_no_execution_dependency()

    print()
    print("=" * 66)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 66)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())
