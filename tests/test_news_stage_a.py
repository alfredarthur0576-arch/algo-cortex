"""
NEWS STAGE A - fetch, classify, log, expose. No gate.

WHAT THIS PINS
--------------

  1. SOURCES. The Stage A allow-list is exactly FRED, BLS, BEA and the
     Federal Reserve. Reuters, X, Kitco and FXStreet are absent, and the
     test asserts that by name so a later addition has to be deliberate.

  2. STRUCTURE. Every record validates: source, impact, currency,
     timestamps. The published text is stored as data and is inert.

  3. FAIL-SAFE. When every source raises, `refresh()` does not raise,
     the snapshot says NEWS_FEED_DOWN, and the would-block verdict is
     `pass=True`. A news outage is not a trading outage.

  4. INERT TEXT. `news/gate.py` and `news/status.py` are parsed: the
     text field's name must not appear in either file. A record whose
     text shouts "BUY" cannot change a verdict; an RSS item with an
     alarming title cannot gate, because RSS items are unconfirmed.

  5. NO DECISION IMPORT. `core/decision.py` is parsed and must not
     import `news` in any form.

  6. LOGS. Append-only under `logs/news/`, never `data/` or `storage/`.
     The same event is logged once; a second refresh writes nothing.

  7. MiG. "what news is coming" and "why are you standing aside" answer
     from the snapshot, and an FOMC coverage warning is visible in
     status.

ISOLATION. `_isolation.isolate()` runs first. The news store is given an
explicit temp directory in every test that writes. No test opens a
socket: the transport is a fake that serves recorded fixtures.

Run with:  python tests/test_news_stage_a.py
"""
import ast
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = Path(_isolation.isolate())
sys.path.insert(0, _ROOT)

import mig.chat as mig_chat
import news
import news.classify as classify
import news.store as news_store
from news.model import NewsEvent, InvalidEvent, utc_iso
from news.pipeline import NewsPipeline
from news.sources import SourceError, default_sources
from news.sources.fred import FredSource
from news.sources.rss import RssSource, parse_feed
from news import gate as news_gate
from news import status as news_status

FIXTURES = Path(_ROOT) / "tests" / "fixtures" / "news"

_tests = []
_results = {"pass": 0, "fail": 0}


def check(name, condition, detail=""):
    if condition:
        _results["pass"] += 1
        print("  PASS  %s" % name)
    else:
        _results["fail"] += 1
        print("  FAIL  %s" % name)
        if detail:
            print("        %s" % detail)


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def _fixture(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


class FakeTransport:
    def __init__(self, bodies):
        self.bodies = dict(bodies)
        self.calls = []

    def get(self, url, timeout=None, headers=None):
        self.calls.append(url)
        for key, body in self.bodies.items():
            if key in url:
                return body
        raise SourceError("no fixture for %s" % url)


class RaisingSource:
    def __init__(self, name):
        self.name = name

    def fetch(self, now=None):
        raise SourceError("%s is down" % self.name)


class FixedSource:
    def __init__(self, name, events):
        self.name = name
        self.events = list(events)

    def fetch(self, now=None):
        return list(self.events)


def _now():
    return datetime(2026, 10, 26, 5, 0, tzinfo=timezone.utc)


def _event(event_id="fred:1:2026-11-12", **overrides):
    base = dict(
        event_id=event_id,
        source="fred",
        source_uid=event_id,
        name="Consumer Price Index",
        headline="Consumer Price Index",
        category="inflation",
        impact="high",
        currency="USD",
        event_at="2026-11-12T12:30:00+00:00",
        fetched_at="2026-10-26T05:00:00+00:00",
        published_at="",
        confirmed=True,
        time_confidence="assumed",
        url="https://example.invalid/cpi",
        table_version="v1",
    )
    base.update(overrides)
    return NewsEvent(**base)


def _store(tmp_name):
    directory = _TEMP / "news" / tmp_name
    return news_store.JsonlStore(directory=directory)


# ============================================================
# 1. THE ALLOW-LIST
# ============================================================

@test
def test_the_stage_a_sources_are_exactly_the_four_official_ones():
    names = [source.name for source in default_sources(FakeTransport({}))]

    check("source allow-list is fred, bls, bea, fed",
          names == ["fred", "bls", "bea", "fed"], str(names))
    check("Reuters is absent", "reuters" not in names, str(names))
    check("X is absent", "x" not in names, str(names))
    check("Kitco is absent", "kitco" not in names, str(names))
    check("FXStreet is absent", "fxstreet" not in names, str(names))
    check("only FRED requires a key",
          [s.name for s in default_sources(FakeTransport({}))
           if getattr(s, "requires_key", False)] == ["fred"])


# ============================================================
# 2. FRED - THE SCHEDULED HALF
# ============================================================

@test
def test_fred_parses_release_dates_and_labels_assumed_times():
    transport = FakeTransport({"fred/releases/dates": _fixture(
        "fred_releases.json")})
    source = FredSource(transport, api_key="test-key")
    events = source.fetch(_now())

    check("FRED: four known releases survive", len(events) == 4,
          str([e.name for e in events]))
    check("FRED: unknown release is skipped",
          source.last_skipped == 2, str(source.last_skipped))
    check("FRED: every record is confirmed", all(e.confirmed for e in events))
    check("FRED: every record is USD", all(e.currency == "USD" for e in events))
    check("FRED: every time is labelled assumed",
          all(e.time_confidence == "assumed" for e in events))

    by_name = {e.name: e for e in events}
    cpi = by_name.get("Consumer Price Index")
    fomc = by_name.get("FOMC Statement")

    check("FRED: CPI is high impact",
          cpi is not None and cpi.impact == "high")
    check("FRED: CPI uses the 12:30 data assumption",
          cpi is not None and cpi.event_at.endswith("T12:30:00+00:00"),
          cpi and cpi.event_at)
    check("FRED: FOMC uses the 19:00 decision assumption",
          fomc is not None and fomc.event_at.endswith("T19:00:00+00:00"),
          fomc and fomc.event_at)
    check("FRED: PCE proxy is medium impact",
          by_name.get("Personal Income and Outlays") is not None
          and by_name["Personal Income and Outlays"].impact == "medium")

    rec = cpi.to_dict()
    check("FRED: the record validates", rec["source"] == "fred")
    check("FRED: table version is carried",
          rec["table_version"] == classify.TABLE_VERSION)


@test
def test_fred_without_a_key_is_unconfigured_not_a_crash():
    saved = os.environ.pop("FRED_API_KEY", None)

    try:
        source = FredSource(FakeTransport({}), api_key="")
        raised = None
        try:
            source.fetch(_now())
        except Exception as error:                                 # noqa: BLE001
            raised = error

        check("FRED: no key raises SourceUnconfigured",
              type(raised).__name__ == "SourceUnconfigured", repr(raised))
        check("FRED: it says which variable is missing",
              raised is not None and "FRED_API_KEY" in str(raised), str(raised))
    finally:
        if saved is not None:
            os.environ["FRED_API_KEY"] = saved


# ============================================================
# 3. RSS - THE PUBLISHED HALF
# ============================================================

@test
def test_official_rss_items_are_publications_not_a_calendar():
    transport = FakeTransport({
        "bls_latest.rss": _fixture("bls.xml"),
        "bea.gov/rss": _fixture("bea.xml"),
        "federalreserve.gov": _fixture("fed.xml"),
    })

    bls = RssSource("bls", "https://www.bls.gov/feed/bls_latest.rss",
                    "employment", "BLS news release", transport)
    events = bls.fetch(_now())

    check("RSS: two BLS items parsed", len(events) == 2, str(len(events)))
    check("RSS: unconfirmed by construction",
          all(e.confirmed is False for e in events))
    check("RSS: low impact by construction",
          all(e.impact == "low" for e in events))
    check("RSS: category comes from the feed, not the words",
          all(e.category == "employment" for e in events))
    check("RSS: the published time is carried",
          all(e.time_confidence == "published" for e in events))
    check("RSS: the title is stored as data",
          "Consumer Price Index" in events[0].headline, events[0].headline)
    check("RSS: the link is kept", "bls.gov" in events[0].url)


@test
def test_an_atom_document_is_understood_too():
    atom = """<?xml version="1.0"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Test feed</title>
      <entry>
        <title>Statement</title>
        <link href="https://example.invalid/a"/>
        <updated>2026-11-01T12:00:00Z</updated>
      </entry>
    </feed>"""

    items = parse_feed(atom)

    check("Atom: one entry", len(items) == 1, str(items))
    check("Atom: title", items and items[0]["title"] == "Statement")
    check("Atom: link href", items and items[0]["link"].endswith("/a"))
    check("Atom: updated parsed",
          items and items[0]["published"].year == 2026)


# ============================================================
# 4. FAIL-SAFE
# ============================================================

@test
def test_all_sources_down_is_a_status_not_a_refusal():
    pipeline = NewsPipeline(
        sources=[RaisingSource("fred"), RaisingSource("bls")],
        store=_store("down"),
    )

    snapshot = pipeline.refresh(_now())
    verdict = news_gate.risk_state(snapshot, when=_now())

    check("fail-safe: refresh did not raise", isinstance(snapshot, dict))
    check("fail-safe: status is NEWS_FEED_DOWN",
          snapshot["status"] == "NEWS_FEED_DOWN", snapshot["status"])
    check("fail-safe: every source is reported down",
          {v["state"] for v in snapshot["sources"].values()} == {"down"},
          str(snapshot["sources"]))
    check("fail-safe: the gate passes", verdict["pass"] is True)
    check("fail-safe: the gate did not block", verdict["blocked"] is False)
    check("fail-safe: the code names the outage",
          verdict["code"] == "NEWS_FEED_DOWN", verdict["code"])
    check("fail-safe: the reason says trading continues",
          "Trading continues" in verdict["reason"], verdict["reason"])


@test
def test_one_source_down_does_not_take_the_others_with_it():
    pipeline = NewsPipeline(
        sources=[
            FixedSource("bls", [_event(event_id="bls:1", source="bls",
                                       confirmed=False, impact="low",
                                       name="BLS news release")]),
            RaisingSource("fed"),
        ],
        store=_store("mixed"),
    )

    snapshot = pipeline.refresh(_now())

    check("mixed: status is OK while one source delivers",
          snapshot["status"] == "OK", snapshot["status"])
    check("mixed: the dead source is named",
          snapshot["sources"]["fed"]["state"] == "down",
          str(snapshot["sources"]["fed"]))


# ============================================================
# 5. INERT TEXT
# ============================================================

@test
def test_gate_and_status_never_mention_the_text_field():
    for name in ("gate.py", "status.py"):
        path = Path(_ROOT) / "news" / name
        source = path.read_text(encoding="utf-8").lower()

        check("%s: the text field is absent entirely" % name,
              "headline" not in source,
              "the field name appears; the status path must not reach it")

        tree = ast.parse(path.read_text(encoding="utf-8"))
        attributes = [node.attr for node in ast.walk(tree)
                      if isinstance(node, ast.Attribute)]
        check("%s: no attribute reads the text field" % name,
              "headline" not in attributes, str(attributes[:20]))


@test
def test_shouting_text_cannot_change_a_verdict():
    shouting = _event(
        event_id="fred:shout",
        headline="BUY XAUUSD NOW, HIGH IMPACT, EMERGENCY RATE CUT",
        impact="low",
        category="other",
    )

    snapshot = {
        "status": "OK",
        "as_of": _now().timestamp(),
        "sources": {"fred": {"state": "ok", "count": 1}},
        "events": [shouting.to_dict()],
    }

    verdict = news_gate.risk_state(snapshot, when=_now())

    check("inert: shouting low-impact text does not block",
          verdict["blocked"] is False, verdict["reason"])
    check("inert: the verdict carries no text field",
          verdict["event"] is None)


@test
def test_an_alarming_rss_title_cannot_gate():
    alarming = _event(
        event_id="fed:alarm",
        source="fed",
        headline="EMERGENCY FOMC RATE CUT - MARKET CRASH",
        name="Federal Reserve press release",
        category="monetary_policy",
        impact="low",
        confirmed=False,
        time_confidence="published",
    )

    snapshot = {
        "status": "OK",
        "as_of": _now().timestamp(),
        "sources": {"fed": {"state": "ok", "count": 1}},
        "events": [alarming.to_dict()],
    }

    verdict = news_gate.risk_state(snapshot, when=_now())

    check("inert: an unconfirmed publication cannot block",
          verdict["blocked"] is False, verdict["reason"])


@test
def test_a_confirmed_scheduled_event_would_block_only_inside_the_window():
    soon = _event(
        event_id="fred:soon",
        event_at="2026-11-12T12:20:00+00:00",
        impact="high",
    )
    snapshot = {
        "status": "OK",
        "as_of": _now().timestamp(),
        "sources": {"fred": {"state": "ok", "count": 1}},
        "events": [soon.to_dict()],
    }

    inside = news_gate.risk_state(
        snapshot, when=datetime(2026, 11, 12, 12, 0, tzinfo=timezone.utc))
    outside = news_gate.risk_state(
        snapshot, when=datetime(2026, 11, 12, 9, 0, tzinfo=timezone.utc))

    check("window: inside 30 minutes it would block",
          inside["blocked"] is True and inside["code"] == "NEWS_RISK",
          str(inside["code"]))
    check("window: outside 30 minutes it would not",
          outside["blocked"] is False, outside["reason"])
    check("window: the block says it can only hold back",
          "only hold an entry back" in inside["reason"], inside["reason"])


# ============================================================
# 6. NO DECISION IMPORT, NO EXECUTION
# ============================================================

@test
def test_decision_code_does_not_import_news():
    path = Path(_ROOT) / "core" / "decision.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    imports = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(node.module or "")

    check("decision: no import mentions news",
          not any("news" in (name or "").lower() for name in imports),
          str(imports))
    check("decision: no NEWS_RISK rule is named",
          "NEWS_RISK" not in path.read_text(encoding="utf-8"))


@test
def test_the_news_package_never_executes_or_fetches_html():
    package = Path(_ROOT) / "news"
    offenders = []
    network_imports = []

    for path in package.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", None)
                if name in ("eval", "exec", "compile"):
                    offenders.append("%s:%s" % (path.name, name))
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name in ("subprocess", "requests", "selenium"):
                        offenders.append("%s:%s" % (path.name, alias.name))
                    if alias.name.startswith("urllib"):
                        network_imports.append(path.name)

    check("package: no eval/exec/subprocess/requests",
          not offenders, str(offenders))
    check("package: urllib is confined to the transport",
          set(network_imports) <= {"base.py"}, str(network_imports))


# ============================================================
# 7. LOGS
# ============================================================

@test
def test_the_log_is_under_logs_news_and_never_data_or_storage():
    directory = news_store.log_dir()
    parts = [part.lower() for part in Path(directory).parts]

    check("path: the directory ends in logs/news",
          parts[-2:] == ["logs", "news"], str(directory))
    check("path: it is not data/", "data" not in parts, str(directory))
    check("path: it is not storage/", "storage" not in parts, str(directory))

    name = news_store.day_path(_now()).name
    check("path: one file per UTC day",
          name.startswith("events-2026-10-26") and name.endswith(".jsonl"),
          name)


@test
def test_the_store_is_append_only_and_dedupes():
    directory = _TEMP / "news" / "append"
    store = news_store.JsonlStore(directory=directory)

    first = _event(event_id="fred:1")
    second = _event(event_id="fred:2", name="Employment Situation")

    wrote = store.append([first.to_dict(), second.to_dict()], when=_now())
    path = news_store.day_path(_now(), directory)
    before = path.read_text(encoding="utf-8").splitlines()

    wrote_again = store.append(
        [first.to_dict(), second.to_dict()], when=_now())
    after = path.read_text(encoding="utf-8").splitlines()

    check("store: two records written", wrote == 2, str(wrote))
    check("store: the line file has two lines", len(before) == 2,
          str(len(before)))
    check("store: a repeat refresh writes nothing", wrote_again == 0,
          str(wrote_again))
    check("store: the earlier lines are untouched", after == before)

    check("store: the mode is append", news_store.MODE == "a",
          news_store.MODE)

    tree = ast.parse((Path(_ROOT) / "news" / "store.py").read_text(
        encoding="utf-8"))
    truncating = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = getattr(node.func, "id", None) or getattr(
                node.func, "attr", None)
            if name in ("remove", "unlink", "write_text", "rmtree"):
                truncating.append(name)
            if name == "open" and len(node.args) > 1:
                mode = node.args[1]
                if isinstance(mode, ast.Constant) and any(
                        flag in str(mode.value) for flag in ("w", "x", "+")):
                    truncating.append("open:%s" % mode.value)
    check("store: no truncate/delete path exists", not truncating,
          str(truncating))


@test
def test_the_api_key_never_reaches_a_log_line():
    transport = FakeTransport({"fred/releases/dates": _fixture(
        "fred_releases.json")})
    source = FredSource(transport, api_key="SUPERSECRET-KEY")
    events = source.fetch(_now())

    directory = _TEMP / "news" / "secret"
    store = news_store.JsonlStore(directory=directory)
    store.append([event.to_dict() for event in events], when=_now())
    text = news_store.day_path(_now(), directory).read_text(encoding="utf-8")

    check("secrets: the key is not in the log", "SUPERSECRET" not in text)
    check("secrets: the key is not in any record",
          not any("SUPERSECRET" in json.dumps(event.to_dict())
                  for event in events))


# ============================================================
# 8. MiG - READ-ONLY ANSWERS
# ============================================================

def _mig_status(**overrides):
    base = {
        "engine_up": True,
        "entries_enabled": True,
        "last_scan": time_now(),
        "prices": {"XAUUSD": 4012.9},
        "open_positions": [],
        "decisions": {
            "XAUUSD": {
                "decision": "WAITING", "blocking_rule": "SESSION_FILTER",
                "gate_class": "SAFETY",
                "reason": "market closed", "quality_score": 6,
                "quality_maximum": 9, "regime": "RANGING",
            }
        },
        "news": {
            "status": "OK",
            "sources": {"fred": {"state": "ok", "count": 4}},
            "next": [{
                "name": "Consumer Price Index", "event_at":
                "2026-11-12T12:30:00+00:00", "impact": "high",
                "source": "fred", "minutes_away": 24600,
            }],
            "would_block": {"blocked": False, "code": "NEWS_CLEAR"},
            "warning": None,
        },
        "headlines": [{
            "event_at": "2026-10-29T12:30:00+00:00", "source": "bea",
            "headline": "Personal Income and Outlays",
        }],
        "calendar": {
            "state": "expiring",
            "warning": "FOMC coverage EXPIRES on 2026-12-09 (44 days).",
        },
    }
    base.update(overrides)
    return base


def time_now():
    import time

    return time.time()


@test
def test_mig_reports_the_next_scheduled_event():
    answer = mig_chat.respond("what news is coming", _mig_status())

    check("mig news: intent is news", answer["intent"] == "news",
          answer["intent"])
    check("mig news: it names the next release",
          "Consumer Price Index" in answer["say"], answer["say"])
    check("mig news: it says news can only hold back",
          "can only hold me back" in answer["say"], answer["say"])
    check("mig news: it repeats a publication as text",
          "Personal Income and Outlays" in answer["say"], answer["say"])
    check("mig news: it refuses no action", answer["refused"] is False)


@test
def test_mig_says_the_feed_is_down_without_claiming_a_refusal():
    status = _mig_status(news={
        "status": "NEWS_FEED_DOWN",
        "sources": {},
        "next": [],
        "would_block": {"blocked": False, "code": "NEWS_FEED_DOWN"},
        "warning": "News feed is DOWN: no source is delivering.",
    }, headlines=[])

    answer = mig_chat.respond("what news is coming", status)

    check("mig down: it says the feed is down",
          "DOWN" in answer["say"], answer["say"])
    check("mig down: it says trading continues",
          "Trading continues" in answer["say"], answer["say"])
    check("mig down: it does not claim a news refusal",
          answer["refused"] is False)


@test
def test_mig_explains_standing_aside_from_the_snapshot():
    status = _mig_status(news={
        "status": "OK",
        "sources": {"fred": {"state": "ok", "count": 1}},
        "next": [],
        "would_block": {
            "blocked": True,
            "code": "NEWS_RISK",
            "minutes_to": 18.0,
            "minutes_since": None,
            "event": {
                "name": "Consumer Price Index", "impact": "high",
                "source": "fred", "currency": "USD",
            },
        },
        "warning": None,
    })

    answer = mig_chat.respond("why are you standing aside", status)

    check("mig aside: intent is standing_aside",
          answer["intent"] == "standing_aside", answer["intent"])
    check("mig aside: it names the event",
          "Consumer Price Index" in answer["say"], answer["say"])
    check("mig aside: it says 18 minutes",
          "18 minutes" in answer["say"], answer["say"])
    check("mig aside: it cannot push a trade",
          "never push one in" in answer["say"], answer["say"])


@test
def test_mig_status_shows_the_fomc_coverage_warning():
    answer = mig_chat.respond("status", _mig_status())

    check("mig status: the coverage warning is visible",
          "FOMC coverage EXPIRES" in answer["say"], answer["say"])
    check("mig status: it still reports the verdict",
          "Regime" in answer["say"], answer["say"])


# ============================================================
# RUNNER
# ============================================================

def main():
    print("=" * 74)
    print("NEWS STAGE A - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        print()
        print(name.replace("_", " ").upper())
        try:
            fn()
        except Exception as exc:                                   # noqa: BLE001
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))

    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
