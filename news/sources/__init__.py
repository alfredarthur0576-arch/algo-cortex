"""
The Stage A source set: FRED, BLS, BEA and the Federal Reserve.

Reuters, X, Kitco and FXStreet are deliberately absent. Reuters has no
public RSS and requires a licence; X is pay-per-use and off; Kitco has no
confirmed official feed; FXStreet is not enabled until its terms are
accepted.

`default_sources()` is the only list. Adding a source is adding an entry
here, so there is no second place to forget.
"""
from .base import (
    Source, SourceError, SourceUnconfigured, UrllibTransport,
)
from .fred import FredSource
from .rss import BEA_URL, BLS_URL, FED_URL, RssSource


def default_sources(transport=None):
    transport = transport or UrllibTransport()

    return [
        FredSource(transport),
        RssSource("bls", BLS_URL, "employment", "BLS news release", transport),
        RssSource("bea", BEA_URL, "growth", "BEA news release", transport),
        RssSource(
            "fed", FED_URL, "monetary_policy",
            "Federal Reserve press release", transport,
        ),
    ]


__all__ = [
    "Source",
    "SourceError",
    "SourceUnconfigured",
    "UrllibTransport",
    "default_sources",
]
