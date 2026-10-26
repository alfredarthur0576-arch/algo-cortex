"""
News - Stage A: fetch, classify, log, expose. No gate.

WHAT THIS PACKAGE IS
--------------------

A read-only news and economic-calendar layer built from official sources
only. It produces structured records and an in-memory snapshot. Nothing
here is imported by `core/decision.py`, and nothing here can open, close,
size or refuse a trade on its own.

Stage A was approved with these limits:

  * sources: FRED, BLS, BEA and the Federal Reserve only
  * output is structured: times, source, category, impact, currency and
    the published text stored as data
  * the published text is inert. It is never evaluated, executed or fed
    into decision code as an instruction
  * a feed failure is not a trading failure: trading continues and the
    status says NEWS_FEED_DOWN
  * append-only logs live under `logs/news/`, never `data/` or `storage/`
  * secrets come from environment variables only

`news/gate.py` defines a would-block verdict for Stage C. It is not wired
into the decision path. A test parses `news/gate.py` and
`news/status.py` and fails if either touches the published-text field.

PUBLIC API
----------

    snapshot()      the current in-memory snapshot, no I/O
    status()        a small, read-only summary for MiG and the dashboard
    refresh()       fetch once (used by tests and by the background loop)
    headlines()     published text for DISPLAY only
    risk_state()    the Stage C verdict, not wired in

READ-ONLY FOR CALLERS
---------------------

No function here changes broker state, risk state, config or the ledger.
"""
from .gate import NEWS_RISK, risk_state
from .pipeline import NewsPipeline, get_pipeline, reset_pipeline
from .status import summarize


def snapshot():
    """The current in-memory snapshot. Never fetches and never reads a file."""
    return get_pipeline().snapshot()


def status(now=None):
    """A read-only summary built from the in-memory snapshot."""
    return summarize(get_pipeline().snapshot(), now=now)


def refresh(now=None):
    """Fetch every source once. Network only; used by the background loop."""
    return get_pipeline().refresh(now=now)


def ensure_fresh(max_age=None):
    """Start one background refresh if the snapshot is stale. Returns at once."""
    return get_pipeline().ensure_fresh(max_age=max_age)


def start_background(interval=None):
    """Start the single refresh loop. Safe to call twice."""
    return get_pipeline().start_background(interval=interval)


def headlines(limit=10, since_hours=48, now=None):
    """
    Published text, for DISPLAY ONLY.

    Kept out of `news/status.py` on purpose: the status path is parsed by
    a test that fails if it can reach this field at all.
    """
    return get_pipeline().headlines(limit=limit, since_hours=since_hours, now=now)


__all__ = [
    "NEWS_RISK",
    "NewsPipeline",
    "ensure_fresh",
    "get_pipeline",
    "headlines",
    "refresh",
    "reset_pipeline",
    "risk_state",
    "snapshot",
    "start_background",
    "status",
    "summarize",
]
