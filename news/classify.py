"""
Impact classification - a local, versioned table keyed by EVENT NAME.

WHY A TABLE AND NOT A MODEL
---------------------------

Impact must not be inferred from free text. Text is how a phrase in a
press release becomes an instruction, and a keyword rule ("strong",
"surge") would make a low-value release look high-impact on wording
alone.

So scheduled events are classified by looking up a normalised event NAME
in a fixed table. An unknown name is low/other. Unknown never becomes
high by guessing.

RSS items are not classified at all. They arrive as published text, and
the rss source gives them a fixed category and `impact="low"`. They can
be shown and logged, but they can never gate.

TABLE_VERSION is stored on every record, so a later analysis can tell
which rules produced the impact it is reading.
"""
TABLE_VERSION = "v1"

# name -> (category, impact)
TABLE = {
    # Inflation
    "consumer price index": ("inflation", "high"),
    "cpi": ("inflation", "high"),
    "producer price index": ("inflation", "medium"),
    "ppi": ("inflation", "medium"),
    "personal income and outlays": ("inflation", "medium"),
    "core pce": ("inflation", "medium"),
    "pce": ("inflation", "medium"),
    "employment cost index": ("inflation", "medium"),
    "import and export price indexes": ("inflation", "low"),

    # Employment
    "employment situation": ("employment", "high"),
    "non-farm payrolls": ("employment", "high"),
    "nonfarm payrolls": ("employment", "high"),
    "job openings and labor turnover survey": ("employment", "medium"),
    "jolts": ("employment", "medium"),
    "unemployment insurance weekly claims": ("employment", "medium"),
    "weekly claims": ("employment", "medium"),

    # Growth and demand
    "gross domestic product": ("growth", "high"),
    "gdp": ("growth", "high"),
    "advance retail sales": ("consumption", "high"),
    "retail sales": ("consumption", "high"),
    "industrial production": ("growth", "medium"),
    "ism manufacturing": ("growth", "medium"),
    "ism services": ("growth", "medium"),
    "durable goods": ("growth", "medium"),
    "new residential construction": ("housing", "low"),
    "existing home sales": ("housing", "low"),
    "university of michigan": ("sentiment", "medium"),

    # Money and the Fed
    "fomc statement": ("monetary_policy", "high"),
    "fomc rate decision": ("monetary_policy", "high"),
    "fomc meeting": ("monetary_policy", "high"),
    "beige book": ("monetary_policy", "low"),
}

UNKNOWN = {"category": "other", "impact": "low", "matched": False}


def normalise(name):
    """Lower-case, punctuation-free, single-spaced. Never a substring match."""
    text = str(name or "").lower()
    for char in ",.-–—/()[]{}:;'\"&":
        text = text.replace(char, " ")
    return " ".join(text.split())


def scheduled(name):
    """
    Classify a scheduled event NAME.

    Returns {category, impact, matched, table_version}. The value never
    depends on the published text of a release.
    """
    key = normalise(name)
    row = TABLE.get(key)

    if row is None:
        return dict(UNKNOWN, table_version=TABLE_VERSION)

    return {
        "category": row[0],
        "impact": row[1],
        "matched": True,
        "table_version": TABLE_VERSION,
    }


def is_known(name):
    return scheduled(name)["matched"]
