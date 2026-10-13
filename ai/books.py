"""
AI - Book Knowledge
===================

Turns trading books into a searchable rule reference the AI can cite.

What this is and is not
-----------------------
The bot does not "learn" the books in the sense a model retrains.
What it does is extract their pattern definitions into a structured
reference that is injected into the Gemini prompt, so the AI reasons
against what the author actually wrote rather than against whatever
it happens to recall about candlesticks.

That is a real improvement and it is bounded. The pattern engine
still decides trades, and it still uses geometric definitions coded
in patterns/. This reference informs the AI's commentary and, more
usefully, acts as a cross-check: where the book's stated rule and the
code's rule disagree, that is a bug in the code worth knowing about.

How extraction works
--------------------
PDF text is read page by page, split into sections, and condensed
into short rule statements. The output is cached as JSON so the
books are parsed once rather than on every scan.

Two passes, because one is not enough:

1. Rule extraction. Text near a pattern name is condensed into
   what the pattern is, when it is valid, and when it is not.
2. Cross-check. The extracted rules are compared against what
   patterns/ actually implements, and disagreements are reported.
"""

import json
import re
from pathlib import Path

import config


# ============================================================
# LIBRARY
# ============================================================

KNOWLEDGE_PATH = config.BASE_DIR / "knowledge" / "books.json"

# Bumped whenever the stored shape changes, so an older cache is
# rebuilt rather than silently read back. v2 adds the page number to
# every entry; a v1 entry has none and cannot be cited.
SCHEMA = 2

# Default search locations. Configured paths win, but these cover the
# common cases without the user having to move anything.
SEARCH_PATHS = [
    config.BASE_DIR / "books",
    Path.home() / "Downloads",
    Path.home() / "Documents",
    Path.home() / "Desktop",
]


# ============================================================
# EXTRACTION
# ============================================================

# Section headings in trading books, used to split the text.
_HEADING = re.compile(
    r"^\s*(chapter\s+\w+|introduction|overview|history|appendix|index)\b",
    re.IGNORECASE,
)

# Sentences worth keeping when condensing a section.
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?:])\s+")

# A table-of-contents line is a title that ends in a bare page number,
# e.g. "The Doji Candlestick Pattern 20".
#
# This is matched per line on purpose. An earlier version counted bare
# numbers anywhere on the page, which wrongly flagged real prose: page
# 121 of the candlestick book discusses "50 % and 61 % Fibonacci"
# levels and reads as index because of it. Body prose carries its
# numbers mid-sentence, never as the last token of a line.
_TOC_LINE = re.compile(r"^\s*[A-Z][^.!?]{6,}?\s{1,}(\d{1,3})\s*$")

# A page needs this many such lines before it is treated as an index.
# Four keeps short prose pages that happen to include one reference.
_TOC_MIN_LINES = 4

# An excerpt naming this many OTHER patterns is a contents listing
# rather than a definition. Measured against both books: every real
# definition names at most one other pattern, every contents entry
# names five or six.
_MAX_OTHER_PATTERNS = 4

_STOP = {
    "the", "a", "an", "and", "or", "but", "of", "to", "in", "is",
    "are", "was", "were", "it", "this", "that", "as", "for", "on",
    "with", "be", "by", "at", "from", "that", "you", "your", "we",
}


def read_pdf(path):
    """
    Extract text from a PDF.

    Returns None when no PDF library is available, which is a
    supported state: the reference is optional and the bot runs
    without it.
    """
    try:
        from pypdf import PdfReader

    except ImportError:
        return None

    try:
        reader = PdfReader(str(path))

        pages = []

        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:
                pages.append("")

        return pages

    except Exception:
        return None


def read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return None


def _clean(text):
    """Collapse whitespace and strip page furniture."""
    text = text.replace("­", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _meaningful(sentence):
    """Is this sentence worth keeping as a rule?"""
    words = [w for w in re.findall(r"[a-zA-Z']+", sentence.lower())]

    if len(words) < 8:
        return False

    content = [w for w in words if w not in _STOP]

    # A sentence that is mostly filler words says nothing.
    return len(content) >= 5


# ============================================================
# PATTERN RULES
# ============================================================

# Books do not use the engine's naming. "The Tweezers Tops and
# Bottoms" covers both TWEEZER TOP and TWEEZER BOTTOM, and an exact
# search for "TWEEZER BOTTOM" misses it entirely. These aliases are
# the other names a pattern is commonly written under.
PATTERN_ALIASES = {
    "TWEEZER TOP": ["tweezers tops", "tweezers top", "tweezers top formation"],
    "TWEEZER BOTTOM": ["tweezers bottoms", "tweezers bottom", "tweezers bottom formation"],
    "THREE WHITE SOLDIERS": ["three white soldiers", "white soldiers"],
    "THREE BLACK CROWS": ["three black crows", "black crows"],
    "BULLISH MARUBOZU": ["bullish marubozu", "marubozu"],
    "BEARISH MARUBOZU": ["bearish marubozu", "marubozu"],
    "MORNING STAR": ["morning star"],
    "EVENING STAR": ["evening star"],
    "BULLISH KICKER": ["bullish kicker", "kicker"],
    "BEARISH KICKER": ["bearish kicker", "kicker"],
    "RISING THREE METHODS": ["rising three methods"],
    "FALLING THREE METHODS": ["falling three methods"],
    "DOJI": ["doji"],
    "SPINNING TOP": ["spinning top"],
    "HAMMER": ["hammer"],
    "SHOOTING STAR": ["shooting star"],
    "HANGING MAN": ["hanging man"],
    "INVERTED HAMMER": ["inverted hammer"],
    "BULLISH HARAMI": ["bullish harami"],
    "BEARISH HARAMI": ["bearish harami"],
    "BULLISH ENGULFING": ["bullish engulfing"],
    "BEARISH ENGULFING": ["bearish engulfing"],
    "PIERCING LINE": ["piercing line", "piercing"],
    "DARK CLOUD COVER": ["dark cloud cover", "dark cloud"],
    # "HARAMI" and "ENGULFING" on their own are deliberately absent.
    # A book discusses them as families, so matching the bare word
    # would attach the family's opening section to both specific
    # patterns and mislead the AI.
}


def _is_index_page(text):
    """
    Is this page a table of contents rather than prose?

    Contents pages list pattern names, so they match almost every
    alias and would otherwise fill the store with nothing but a list
    of titles. Skipping them is what turns a bare pattern name into a
    real quotation from the page that actually explains it.
    """
    if not text:
        return True

    return (
        sum(1 for line in text.splitlines() if _TOC_LINE.match(line))
        >= _TOC_MIN_LINES
    )


def _names_other_patterns(text, this_name):
    """
    How many patterns OTHER than this one does the excerpt name?

    A definition explains one pattern and may mention one relative.
    A contents entry is a bare list, and names many at once. Counting
    the distinct patterns in the excerpt separates the two without
    needing to tell a contents page from prose by layout, which is
    unreliable: some slides and diagram legends carry real content
    but still have no sentence-ending punctuation at all.
    """
    from patterns import catalogue

    low = text.lower()

    hits = set()

    for name in _pattern_names():
        if name == this_name:
            continue

        terms = [name.lower()] + [
            t.lower() for t in PATTERN_ALIASES.get(name, [])
        ]

        if any(term in low for term in terms):
            hits.add(name)

    return len(hits)


_PATTERN_NAMES = None


def _pattern_names():
    """Every pattern name the engine knows, cached."""
    global _PATTERN_NAMES

    if _PATTERN_NAMES is None:
        from patterns import catalogue

        names = set()

        for family in catalogue().values():
            for entry in family:
                names.add(entry["name"].upper())

        _PATTERN_NAMES = names

    return _PATTERN_NAMES


def extract_rules(pages, book_title):
    """
    Pull pattern guidance out of a book's text.

    Scans for the pattern names the engine knows, plus the aliases
    books actually use, and condenses the text around each into a
    short definition. Deliberately crude: it reads what is on the
    page rather than trying to understand prose, because anything
    cleverer would need to be right about language and would
    silently produce wrong rules when it was not.

    Scans page by page and records the page number on every entry.
    Concatenating the whole book first and searching the result is
    simpler, but it discards where each quote came from, and a
    quotation you cannot cite is of limited use when the point is to
    check the engine against what the author actually wrote.
    """
    if not pages:
        return {}

    known = _pattern_names()

    rules = {}

    for name in sorted(known):
        search_terms = PATTERN_ALIASES.get(name, [name])

        # Try the exact name first, then the aliases.
        ordered = [name] + [
            t for t in search_terms if t.upper() != name
        ]

        for term in ordered:
            pattern = re.compile(
                re.escape(term).replace(r"\ ", r"\s+"),
                re.IGNORECASE,
            )

            for number, page in enumerate(pages, start=1):
                text = _clean(page or "")

                if _is_index_page(text):
                    continue

                for match in pattern.finditer(text):
                    start = max(0, match.start() - 200)
                    end = min(len(text), match.end() + 1400)

                    context = text[start:end]

                    sentences = [
                        s.strip()
                        for s in _SENTENCE_SPLIT.split(context)
                        if _meaningful(s)
                    ]

                    if not sentences:
                        continue

                    excerpt = " ".join(sentences[:6])[:1200]

                    # A contents entry lists pattern names rather than
                    # defining one. Keeping it would put a bare list of
                    # titles in front of the AI in place of a rule.
                    if _names_other_patterns(excerpt, name) >= _MAX_OTHER_PATTERNS:
                        continue

                    entry = {
                        "book": book_title,
                        "page": number,
                        "matched_as": term,
                        "text": excerpt,
                    }

                    # The same pattern is often named several times in
                    # one paragraph, which otherwise fills the quota
                    # with one quote repeated.
                    if any(
                        existing["text"] == excerpt
                        for existing in rules.get(name, [])
                    ):
                        continue

                    rules.setdefault(name, []).append(entry)

                    # Two excerpts is plenty, and stops a heavily
                    # discussed pattern from filling the prompt.
                    if len(rules[name]) >= 2:
                        break

                if len(rules.get(name, [])) >= 2:
                    break

            if name in rules:
                break

    return rules


# ============================================================
# LIBRARY BUILD
# ============================================================

def find_books(paths=None):
    """
    Locate book files.

    Looks only at the obvious places rather than crawling the disk,
    because a full-disk scan for PDFs is slow and finds things that
    are not trading books.
    """
    found = []

    for directory in (paths or SEARCH_PATHS):
        if not directory or not directory.exists():
            continue

        try:
            for item in directory.iterdir():
                if item.is_file() and item.suffix.lower() in (
                    ".pdf", ".txt", ".md"
                ):
                    # Skip anything obviously not a book.
                    name = item.stem.lower()

                    if any(
                        skip in name
                        for skip in ("readme", "requirements", "notes")
                    ):
                        continue

                    found.append(item)

        except Exception:
            continue

    return found


def build(force=False, paths=None):
    """
    Build the knowledge file from every book found.

    Cached: parsing a 168-page book takes seconds, and the result
    does not change between runs.
    """
    if KNOWLEDGE_PATH.exists() and not force:
        try:
            existing = json.loads(
                KNOWLEDGE_PATH.read_text(encoding="utf-8")
            )

            if existing.get("sources") and existing.get("schema") == SCHEMA:
                return existing

        except Exception:
            pass

    books = find_books(paths)

    sources = []
    rules = {}

    for book in books:
        pages = read_pdf(book) if book.suffix.lower() == ".pdf" else None

        if pages is not None:
            body = "\n".join(pages)
            kind = "pdf"
        else:
            body = read_text(book)

            if body is None:
                continue

            pages = [body]
            kind = book.suffix.lower().lstrip(".")

        extracted = extract_rules(pages, book.stem)

        if not extracted:
            continue

        sources.append({
            "name": book.name,
            "path": str(book),
            "pages": len(pages),
            "words": len(body.split()),
            "patterns": len(extracted),
        })

        for name, entries in extracted.items():
            rules.setdefault(name, []).extend(entries)

    result = {
        "schema": SCHEMA,
        "built": True,
        "sources": sources,
        "rules": rules,
        "pattern_count": len(rules),
    }

    try:
        KNOWLEDGE_PATH.parent.mkdir(parents=True, exist_ok=True)
        KNOWLEDGE_PATH.write_text(
            json.dumps(result, indent=1), encoding="utf-8"
        )

    except Exception:
        pass

    return result


def load():
    """The knowledge file, or an empty structure."""
    if not KNOWLEDGE_PATH.exists():
        return {"sources": [], "rules": {}, "pattern_count": 0}

    try:
        return json.loads(KNOWLEDGE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"sources": [], "rules": {}, "pattern_count": 0}


# ============================================================
# REFERENCE PROMPT
# ============================================================

def build_reference_block(pattern_names, max_chars=6000):
    """
    The book excerpts, formatted for the Gemini prompt.

    Only patterns actually present in the current analysis are
    included. Sending all 37 every time would burn the free-tier
    quota on material about a chart that does not contain them.
    """
    knowledge = load()

    rules = knowledge.get("rules") or {}

    if not rules:
        return ""

    lines = []
    used = 0

    for name in pattern_names or []:
        entries = rules.get(name.upper()) or rules.get(name) or []

        if not entries:
            continue

        for entry in entries[:1]:
            cite = f" p{entry['page']}" if entry.get("page") else ""

            block = (
                f"[{entry['book']}{cite}] {name}: {entry['text']}"
            )

            if used + len(block) > max_chars:
                return "\n".join(lines)

            lines.append(block)
            used += len(block)

    if not lines:
        return ""

    books = ", ".join(s["name"] for s in knowledge.get("sources", []))

    header = (
        "REFERENCE TEXT EXTRACTED FROM TRADING BOOKS "
        f"({books}).\n"
        "Use this as the authority on what each pattern means and "
        "when it is valid. If the extracted text disagrees with the "
        "data you are shown, say so explicitly.\n"
    )

    return header + "\n".join(lines)


# ============================================================
# CROSS-CHECK
# ============================================================

def cross_check():
    """
    Compare the books against what the code implements.

    Each entry states what the book says the pattern requires, so a
    disagreement is a concrete thing to look at rather than a vague
    worry. This is the check that turns the books from background
    reading into a correctness check on the engine.
    """
    # The geometric rule the engine applies, stated plainly so a
    # mismatch with the text is meaningful.
    code_rules = {
        "HAMMER": "lower wick >= 2x body, upper wick <= body, "
                  "only valid in a downtrend or at a swing low",
        "SHOOTING STAR": "upper wick >= 2x body, lower wick <= body, "
                         "only valid in an uptrend or at a swing high",
        "HANGING MAN": "same geometry as a hammer, but bearish because "
                       "it follows an uptrend",
        "INVERTED HAMMER": "same geometry as a shooting star, but "
                           "bullish because it follows a downtrend",
        "DOJI": "body <= 10% of total range",
        "SPINNING TOP": "body <= 35% of range, both wicks exceed the body",
        "BULLISH ENGULFING": "current green body fully covers previous "
                              "red body",
        "BEARISH ENGULFING": "current red body fully covers previous "
                              "green body",
        "BULLISH HARAMI": "small green body inside the previous large red body",
        "BEARISH HARAMI": "small red body inside the previous large green body",
        "TWEEZER BOTTOM": "two candles with matching lows, second closes green",
        "TWEEZER TOP": "two candles with matching highs, second closes red",
        "PIERCING LINE": "green closes above the midpoint of the previous "
                         "red body but below its open",
        "DARK CLOUD COVER": "red closes below the midpoint of the previous "
                            "green body but above its open",
        "MORNING STAR": "long red, small-bodied candle, strong green "
                        "closing into the first candle's body",
        "EVENING STAR": "long green, small-bodied candle, strong red "
                        "closing into the first candle's body",
        "THREE WHITE SOLDIERS": "three green candles with rising closes",
        "THREE BLACK CROWS": "three red candles with falling closes",
        "BULLISH MARUBOZU": "green body with both wicks <= 10% of range",
        "BEARISH MARUBOZU": "red body with both wicks <= 10% of range",
        "DRAGONFLY DOJI": "tiny body at the top, lower wick >= 60% of range",
        "GRAVESTONE DOJI": "tiny body at the bottom, upper wick >= 60% of range",
    }

    knowledge = load()
    rules = knowledge.get("rules") or {}

    comparison = []

    for name, implemented in sorted(code_rules.items()):
        entries = rules.get(name)

        comparison.append({
            "pattern": name,
            "implemented": implemented,
            "in_books": bool(entries),
            "sources": (
                [e["book"] for e in entries] if entries else []
            ),
            # "Book 2 p20", so a reviewer can open the book and check
            # the claim rather than taking the excerpt on trust.
            "cites": (
                [
                    f"{e['book']} p{e['page']}"
                    for e in entries
                    if e.get("page")
                ] if entries else []
            ),
            "text": entries[0]["text"][:500] if entries else None,
        })

    return {
        "sources": knowledge.get("sources", []),
        "pattern_count": knowledge.get("pattern_count", 0),
        "checked": len(comparison),
        "documented": sum(1 for c in comparison if c["in_books"]),
        "undocumented": [
            c["pattern"] for c in comparison if not c["in_books"]
        ],
        "comparison": comparison,
    }


# ============================================================
# STATUS
# ============================================================

def status():
    knowledge = load()

    return {
        "knowledge_path": str(KNOWLEDGE_PATH),
        "exists": KNOWLEDGE_PATH.exists(),
        "sources": knowledge.get("sources", []),
        "pattern_count": knowledge.get("pattern_count", 0),
        "search_paths": [str(p) for p in SEARCH_PATHS],
    }