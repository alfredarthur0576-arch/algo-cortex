"""
Signal feed
===========

The feed is alert-only and read-only, so the tests are in two groups.

Functional: pattern mapping, the inside-bar breakout, tier rules,
JSONL append and outcome de-duplication, and the Telegram gate
(Strong only, M15/H1/H4 only, daily cap, no BUY/SELL wording).

Structural: walk every module under signalfeed/ and fail if any of
them can reach the execution, risk, paper or scanner packages. A
docstring claiming the feed cannot trade is a promise; an import
graph is evidence.

Run: python tests/test_signal_feed.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

import ast
import datetime as dt
import json
import shutil
import tempfile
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
print("SIGNAL FEED")
print("=" * 76)

import config
from signalfeed import detector, feed, store, telegram
from signalfeed.context import tier_for


# ------------------------------------------------------------
section("1. THE PACKAGE CANNOT REACH ANYTHING THAT CAN TRADE")
# ------------------------------------------------------------

FORBIDDEN_ROOTS = {
    "execution", "risk", "paper", "scanner", "core", "mt5_autopilot",
}
FORBIDDEN_STRINGS = ("place_order", "order_send", "execute_order", "close_all")


def imports_of(path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    found = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name.split(".")[0])

        elif isinstance(node, ast.ImportFrom):
            if node.module:
                found.add(node.module.split(".")[0])

    return found


leaks = []
dangerous_calls = []
files = sorted((ROOT / "signalfeed").glob("*.py"))

for path in files:
    found = imports_of(path)
    bad = found & FORBIDDEN_ROOTS

    if bad:
        leaks.append(f"{path.name}: {sorted(bad)}")

    source = path.read_text(encoding="utf-8-sig")

    for token in FORBIDDEN_STRINGS:
        if token in source:
            dangerous_calls.append(f"{path.name}: {token}")

check("every signalfeed module was read", len(files) >= 7, str(len(files)))
check("no signalfeed module imports execution/risk/paper/scanner/core",
      not leaks, str(leaks))
check("no signalfeed module names an order-placing call",
      not dangerous_calls, str(dangerous_calls))


# ------------------------------------------------------------
section("2. PATTERN NAMES MAP TO THE SIX FEED FAMILIES")
# ------------------------------------------------------------

CASES = {
    "BULLISH ENGULFING": ("engulfing", 1),
    "BEARISH ENGULFING": ("engulfing", -1),
    "HAMMER": ("hammer", 1),
    "HANGING MAN": ("hammer", -1),
    "SHOOTING STAR": ("shooting_star", -1),
    "INVERTED HAMMER": ("shooting_star", 1),
    "MORNING STAR": ("morning_star", 1),
    "EVENING STAR": ("evening_star", -1),
    "DOJI": ("doji", 0),
    "DRAGONFLY DOJI": ("doji", 0),
}

mapped_ok = True

for name, expected in CASES.items():
    record = {"name": name, "bias": "BULLISH"}
    mapped = detector.map_pattern(record)

    if mapped is None:
        mapped_ok = False
        print(f"        {name} did not map")
        continue

    if (mapped["pattern"], mapped["direction"]) != expected:
        mapped_ok = False
        print(f"        {name} -> {mapped['pattern']}, {mapped['direction']}")

check("all five shape families map to the right direction",
      mapped_ok)
check("an unknown pattern is ignored rather than guessed",
      detector.map_pattern({"name": "THREE WHITE SOLDIERS"}) is None)


def bar(time, open_, high, low, close):
    return {
        "time": time,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
    }


def inside_fixture(direction):
    mother = bar(0, 6, 10, 5, 7)
    inside = bar(1, 7, 9, 6, 8)

    if direction > 0:
        current = bar(2, 8.5, 11, 8.5, 10.5)
        current["close"] = 11.0
    else:
        current = bar(2, 6.5, 6.5, 4, 4.5)

    return [mother, inside, current]


up = detector._inside_breakout(inside_fixture(1))
down = detector._inside_breakout(inside_fixture(-1))
check("an inside bar that closes up is a bullish breakout",
      up is not None and up["direction"] == 1 and up["pattern"] == "inside_breakout")
check("an inside bar that closes down is a bearish breakout",
      down is not None and down["direction"] == -1)

still_inside = [bar(0, 6, 10, 5, 7), bar(1, 7, 9, 6, 8), bar(2, 7, 8.5, 6.5, 7.5)]
check("a bar still inside the range is a coil, not a breakout",
      detector._inside_breakout(still_inside) is None)

not_inside = [bar(0, 6, 10, 5, 7), bar(1, 6.5, 11, 4, 8), bar(2, 8, 12, 8, 11)]
check("a mother bar that is not wider is rejected",
      detector._inside_breakout(not_inside) is None)


# ------------------------------------------------------------
section("3. TIER RULES")
# ------------------------------------------------------------

check("D1 + H4 + H1 agree, at a level, in session, no news = Strong",
      tier_for(1, 3, True, True, True) == "Strong")
check("two agreeing timeframes with one context point = Watch",
      tier_for(1, 2, False, True, True) == "Watch")
check("no level and no session = Info",
      tier_for(1, 1, False, False, True) == "Info")
check("a news blackout can never be Strong",
      tier_for(1, 3, True, True, False) == "Info")
check("a doji is always Info, however good the context",
      tier_for(0, 3, True, True, True) == "Info")


# ------------------------------------------------------------
section("4. JSONL APPEND, MERGE AND HIT-RATE")
# ------------------------------------------------------------

temp = Path(tempfile.mkdtemp(prefix="cortex_signal_feed_"))
events_path = temp / "events.jsonl"
outcomes_path = temp / "outcomes.jsonl"
store.set_paths(events=events_path, outcomes=outcomes_path)

event_a = {
    "event_id": "XAUUSD:M15:2026-12-10T10:00:00Z:hammer:+1",
    "timeframe": "M15",
    "pattern": "hammer",
    "tier": "Strong",
    "direction_sign": 1,
    "bar_time": "2026-12-10T10:00:00Z",
    "alert": {"sent": True},
}
event_b = dict(event_a, event_id="b", pattern="doji", direction_sign=0,
               tier="Info", alert={"sent": False})

check("append_event writes a line", store.append_event(event_a) is True)
store.append_event(event_b)
check("append_outcome writes a line", store.append_outcome({
    "event_id": event_a["event_id"],
    "horizon": 4,
    "hit": True,
    "move_atr": 0.5,
    "up": True,
}) is True)

read_events = store.read_events()
read_outcomes = store.read_outcomes()
check("both lines are read back", len(read_events) == 2
      and len(read_outcomes) == 1)

merged = store.merge(read_events, read_outcomes)
first = next(row for row in merged if row["event_id"] == event_a["event_id"])
check("the outcome is attached to its event by event_id",
      first["outcomes"].get("4", {}).get("hit") is True)

summary = store.stats(read_events, read_outcomes)
check("stats reports one directional hit at 4 bars",
      next(row for row in summary["by_pattern"]
           if row["pattern"] == "hammer")["hit4"] == 100.0)
check("the matrix covers every pattern x timeframe",
      len(summary["matrix"]) == len(store.PATTERNS)
      * len(config.SIGNAL_FEED_TIMEFRAMES),
      str(len(summary["matrix"])))
check("a doji is counted as neutral, not as a directional miss",
      next(row for row in summary["by_pattern"]
           if row["pattern"] == "doji")["n4"] == 0)

store.set_paths(events=None, outcomes=None)
shutil.rmtree(temp, ignore_errors=True)


# ------------------------------------------------------------
section("5. OUTCOMES ARE MEASURED ONCE EACH")
# ------------------------------------------------------------

temp = Path(tempfile.mkdtemp(prefix="cortex_signal_outcomes_"))
store.set_paths(events=temp / "events.jsonl",
                outcomes=temp / "outcomes.jsonl")
feed.reset_state()

base = 1_800_000_000
bars = [
    bar(base + i * 900, 100 + i, 101 + i, 99 + i, 100.5 + i)
    for i in range(30)
]
event = {
    "event_id": "outcome-test",
    "timeframe": "M15",
    "pattern": "hammer",
    "direction_sign": 1,
    "bar_time": feed._iso(base + 10 * 900),
    "atr": 1.0,
    "prices": {"c": 110.5},
}
feed._STATE["recent"] = [event]
feed._STATE["outcomes_seen"] = set()

first = feed._measure_outcomes({"M15": bars}, base + 30 * 900)
check("three horizons are measured", first == 3, str(first))
check("each outcome is one appended line", len(store.read_outcomes()) == 3)

second = feed._measure_outcomes({"M15": bars}, base + 31 * 900)
check("a second pass measures nothing again", second == 0)
check("and does not duplicate the file", len(store.read_outcomes()) == 3)

store.set_paths(events=None, outcomes=None)
shutil.rmtree(temp, ignore_errors=True)
feed.reset_state()


# ------------------------------------------------------------
section("6. TELEGRAM: STRONG ONLY, M15+ ONLY, NO BUY/SELL")
# ------------------------------------------------------------

ALERT_EVENT = {
    "symbol": "XAUUSD",
    "timeframe": "M15",
    "pattern": "hammer",
    "direction": "BULL",
    "tier": "Strong",
    "prices": {"c": 4200.5},
    "context": {
        "d1": "UP", "h4": "UP", "h1": "UP",
        "session": "london", "news_clear": True,
        "nearest_level": {
            "kind": "support", "price": 4198.0, "distance_atr": 0.3,
        },
    },
}

text = telegram.format_alert(ALERT_EVENT)
check("the label is STRONG SETUP", "STRONG SETUP" in text)
check("it never says BUY or SELL", "BUY" not in text and "SELL" not in text)
check("it states that no order was placed", "No order was placed" in text)
check("it states the hit rate is not proven", "not proven" in text)


def clear_telegram_env():
    for key in ("SIGNAL_FEED_TELEGRAM_TOKEN", "SIGNAL_FEED_TELEGRAM_CHAT_ID",
                "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        os.environ.pop(key, None)


def restore_telegram_env(saved):
    for key, value in saved.items():
        os.environ[key] = value


_saved = {key: os.environ[key] for key in (
    "SIGNAL_FEED_TELEGRAM_TOKEN", "SIGNAL_FEED_TELEGRAM_CHAT_ID",
    "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
) if key in os.environ}

clear_telegram_env()
check("with no environment credentials, telegram is not configured",
      telegram.configured() is False)
check("and send refuses rather than raising",
      telegram.send("test") == (False, "not_configured"))
check("a transport that returns True reports sent",
      telegram.send("test", transport=lambda _text: True) == (True, "sent"))
check("a transport that raises is reported, not thrown",
      telegram.send("test", transport=lambda _text: 1 / 0)[0] is False)

restore_telegram_env(_saved)


def decision(event):
    return feed._alert_decision(event)


def event_for(tier="Strong", timeframe="M15", direction=1,
              bar_time="2026-12-10T10:00:00Z"):
    return {
        "tier": tier,
        "timeframe": timeframe,
        "pattern": "hammer",
        "direction_sign": direction,
        "bar_time": bar_time,
    }

feed.reset_state()
check("a Strong M15 setup is eligible",
      decision(event_for()) == (True, "eligible"))
check("a Strong M5 setup is logged but never sent",
      decision(event_for(timeframe="M5")) == (False, "timeframe"))
check("a Watch setup is not sent",
      decision(event_for(tier="Watch")) == (False, "tier"))
check("a neutral doji is not sent",
      decision(event_for(direction=0)) == (False, "neutral"))

feed.reset_state()
feed._STATE["sent_today"] = config.SIGNAL_FEED_DAILY_ALERT_CAP
check("the daily cap refuses the next alert",
      decision(event_for()) == (False, "daily_cap"))

feed.reset_state()
feed._STATE["last_key"][("M15", "hammer", 1)] = int(
    dt.datetime(2026, 12, 10, 10, 0, tzinfo=dt.UTC).timestamp()
)
check("the same key inside four bars is de-duplicated",
      decision(event_for(bar_time="2026-12-10T10:15:00Z"))
      == (False, "dedupe"))

feed.reset_state()
feed._STATE["last_any"] = int(
    dt.datetime(2026, 12, 10, 10, 0, tzinfo=dt.UTC).timestamp()
)
check("a different key inside the 15-minute cooldown waits",
      decision(event_for(bar_time="2026-12-10T10:05:00Z"))
      == (False, "cooldown"))

feed.reset_state()


# ------------------------------------------------------------
section("7. THE FEED DOES NOT TOUCH THE TRADING SWITCHES")
# ------------------------------------------------------------

check("SIGNAL_FEED_ENABLED is on by default", config.SIGNAL_FEED_ENABLED is True)
check("M5 is logged but not alerted on",
      "M5" in config.SIGNAL_FEED_TIMEFRAMES
      and "M5" not in config.SIGNAL_FEED_ALERT_TIMEFRAMES)
check("only Strong is alerted", tuple(config.SIGNAL_FEED_ALERT_TIERS) == ("Strong",))
check("the daily alert cap is three",
      config.SIGNAL_FEED_DAILY_ALERT_CAP == 3)
check("the feed has no entry-strategy setting",
      not hasattr(config, "SIGNAL_FEED_ENTRY_STRATEGY"))


print()
print("=" * 76)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 76)

raise SystemExit(1 if _results["fail"] else 0)
