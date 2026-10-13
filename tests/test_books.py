"""
Book knowledge tests.

The extraction is only useful if it actually finds the patterns, and
only trustworthy if the cross-check reports honestly when it does
not. Both are tested here against whatever books are present, and
the alias table is tested directly so a typo in it is caught rather
than showing up later as a silently missing pattern.
"""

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
# LIBRARY
# ============================================================

def test_discovery():
    print("\nBOOK DISCOVERY")

    found = books.find_books()

    print(f"        found {len(found)} file(s)")

    check("search does not crash", True)

    bad = [
        f for f in found
        if f.suffix.lower() not in (".pdf", ".txt", ".md")
    ]
    check("only book-like files are returned", not bad, str(bad))

    skipped = [f for f in found if "readme" in f.stem.lower()]
    check("readme files are skipped", not skipped, str(skipped))


def test_aliases():
    print("\nALIAS TABLE")

    from patterns import catalogue

    known = {
        entry["name"].upper()
        for family in catalogue().values()
        for entry in family
    }

    unknown = [
        name for name in books.PATTERN_ALIASES
        if name not in known
    ]
    check("every alias maps to a real pattern",
          not unknown, str(unknown))

    # The specific case that motivated the table: the book writes
    # "The Tweezers Tops and Bottoms" and an exact search for
    # "TWEEZER BOTTOM" misses it.
    check("tweezer bottom has a plural alias",
          any("bottoms" in a for a in books.PATTERN_ALIASES["TWEEZER BOTTOM"]),
          str(books.PATTERN_ALIASES.get("TWEEZER BOTTOM")))

    check("marubozu has a short fallback alias",
          "marubozu" in books.PATTERN_ALIASES["BULLISH MARUBOZU"])

    empty = [k for k, v in books.PATTERN_ALIASES.items() if not v]
    check("no pattern has an empty alias list", not empty, str(empty))


def test_extraction():
    print("\nEXTRACTION")

    # A synthetic page in the phrasing a book would use.
    page = """
    The Tweezers Tops and Bottoms

    The tweezers top formation is considered as a bearish reversal
    pattern that appears at the top of an uptrend after a strong
    advance in price has already taken place over a period of days.
    The two candles in the formation have virtually identical highs.

    The tweezers bottom formation consists of two candlesticks as
    well, but this time it is found at the bottom of a downtrend and
    it has two long shadows at the lowest lows of the recent decline.
    """

    rules = books.extract_rules([page], "Synthetic")

    check("tweezer top extracted", "TWEEZER TOP" in rules,
          str(list(rules)))
    check("tweezer bottom extracted via alias",
          "TWEEZER BOTTOM" in rules, str(list(rules)))
    check("extracted text carries the source book",
          rules.get("TWEEZER BOTTOM", [{}])[0].get("book") == "Synthetic")

    text = (rules.get("TWEEZER BOTTOM") or [{}])[0].get("text", "")
    check("extracted text is substantial",
          len(text) > 100, f"{len(text)} chars")
    check("extracted text mentions the substance",
          "downtrend" in text.lower() or "shadow" in text.lower(),
          text[:120])

    check("empty input returns empty rules",
          books.extract_rules([], "Nothing") == {})

    check("empty pages return empty rules",
          books.extract_rules(None, "Nothing") == {})


def test_reference_block():
    print("\nREFERENCE PROMPT BLOCK")

    books.build()

    block = books.build_reference_block(["TWEEZER BOTTOM"])

    check("block is produced for a documented pattern",
          len(block) > 0)

    check("block names the source books",
          "REFERENCE TEXT" in block, block[:100])

    check("block is bounded in length",
          len(block) <= 7000, f"{len(block)} chars")

    empty = books.build_reference_block(["NOT A REAL PATTERN NAME"])
    check("undocumented pattern produces no block", empty == "")


def test_cross_check():
    print("\nCROSS-CHECK")

    report = books.cross_check()

    check("some patterns were checked", report["checked"] > 0)
    check("documented count is not negative", report["documented"] >= 0)
    check(
        "documented plus missing equals checked",
        report["documented"] + len(report["undocumented"])
        == report["checked"],
        f"{report['documented']} + {len(report['undocumented'])} "
        f"vs {report['checked']}",
    )

    # Every entry must state what the code implements, which is the
    # whole value of the comparison.
    missing_rule = [
        c["pattern"] for c in report["comparison"]
        if not c["implemented"]
    ]
    check("every checked pattern states its implemented rule",
          not missing_rule, str(missing_rule))

    with_text = [c for c in report["comparison"] if c["in_books"]]
    check("documented entries carry book text",
          all(c["text"] for c in with_text))

    print(f"        {report['documented']}/{report['checked']} documented")
    if report["undocumented"]:
        print(f"        absent from books: "
              f"{', '.join(report['undocumented'])}")


def test_cache():
    print("\nCACHE")

    status = books.status()

    check("knowledge file exists after build", status["exists"])
    check("sources are listed", len(status["sources"]) > 0)
    check("search paths are reported",
          len(status["search_paths"]) > 0)


# ============================================================
# RUNNER
# ============================================================

def run():
    print("=" * 66)
    print("ALgO-CORTEX BOOK KNOWLEDGE TESTS")
    print("=" * 66)

    test_discovery()
    test_aliases()
    test_extraction()
    test_reference_block()
    test_cross_check()
    test_cache()

    print()
    print("=" * 66)
    print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
    print("=" * 66)

    return 0 if _results["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(run())