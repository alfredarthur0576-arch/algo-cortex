"""
LOCAL AI COMMENTARY REGRESSION TESTS
====================================

A model on this machine, describing what the engine already decided.

The four failure modes that matter
---------------------------------

    1. Ollama unavailable   not installed, not running, not pulled
    2. Timeout              the model never answers
    3. Malformed output     prose, wrong fields, garbage, a fence
    4. Normal commentary    all three fields present and sane

And the property that matters more than any of them:

    5. No path from a model reply to a decision.

Every one of 1-4 must produce a stated absence and let the scan
continue. None may raise. The suite asserts that no exception escapes
for each, because the failure mode that stops a trading bot is not a
bad comment, it is an unhandled exception in the scan loop.

No terminal, no network, no model required. The HTTP layer is replaced
with fakes so the tests are deterministic - a test that needs a 1.7B
model to finish is a test that stops being run.

Run: python tests/test_local_ai.py
"""

import ast
import json
import sys
import threading
import time
import types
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
print("LOCAL AI COMMENTARY REGRESSION TESTS")
print("=" * 76)

import config
from ai import local


# ============================================================
section("1. OFF BY DEFAULT")
# ============================================================

check("LOCAL_AI_ENABLED is False out of the box",
      config.LOCAL_AI_ENABLED is False, str(config.LOCAL_AI_ENABLED))

check("the model is sized for this machine (2 cores, 7.9 GB, no CUDA)",
      config.LOCAL_AI_MODEL == "qwen3:1.7b",
      config.LOCAL_AI_MODEL)

check("there is a simple OFF switch to flip",
      isinstance(config.LOCAL_AI_ENABLED, bool))

check("the timeout is a wall-clock bound, not a retry count",
      0 < config.LOCAL_AI_TIMEOUT_SECONDS <= 60,
      str(config.LOCAL_AI_TIMEOUT_SECONDS))

check("threads match the physical core count, not the logical one",
      config.LOCAL_AI_NUM_THREADS == 2, str(config.LOCAL_AI_NUM_THREADS))

check("the remote AI veto weight is still zero",
      config.AI_VETO_WEIGHT == 0.0, str(config.AI_VETO_WEIGHT))

# ---- nothing happens while off ---------------------------

saved_enabled = config.LOCAL_AI_ENABLED

config.LOCAL_AI_ENABLED = False

status = local.status()
check("status while off says off, not 'unavailable'",
      status["enabled"] is False and status["available"] is False)

check("  ...and gives a reason naming the switch",
      "LOCAL_AI_ENABLED" in status["reason"], status["reason"])

outcome = local.commentary({"overall": {"score": 70}})

check("commentary while off returns a stated absence",
      outcome["available"] is False, str(outcome)[:120])

check("  ...naming the switch",
      "LOCAL_AI_ENABLED" in outcome["reason"], outcome["reason"])

check("  ...in the same shape a real answer would have",
      set(outcome) >= {"available", "mood", "market_read",
                       "patterns", "risks", "reason"},
      str(sorted(outcome)))

config.LOCAL_AI_ENABLED = saved_enabled


# ============================================================
section("2. NO PATH FROM A MODEL REPLY TO A DECISION")
# ============================================================
#
# This is the structural claim, so it is checked against the source
# rather than asserted in prose. A promise in a docstring is not a
# guarantee; an import list is.

source = (ROOT / "ai" / "local.py").read_text(encoding="utf-8-sig")

tree = ast.parse(source)

imports = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        imports.update(a.name for a in node.names)

    elif isinstance(node, ast.ImportFrom):
        imports.add(node.module or "")

forbidden_modules = {
    "core.signals", "core", "paper.broker", "paper", "execution",
    "risk", "risk.sizing", "risk.governor", "providers",
    "scanner", "storage.db", "ai.review", "ai",
}

leaked = sorted(
    name for name in imports
    if name in forbidden_modules
)

check("ai/local.py imports no trading, risk or provider module",
      not leaked, str(leaked))

check("  ...only config and the standard library",
      imports <= {"config", "json", "re", "threading", "time",
                  "urllib", "urllib.error", "urllib.request"},
      str(sorted(imports)))

calls = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute):
            calls.add(node.func.attr)

        elif isinstance(node.func, ast.Name):
            calls.add(node.func.id)

dangerous = sorted(
    calls & {"open_position", "close_position", "order_send", "buy",
             "sell", "autopilot", "may_open", "set_enabled", "start"}
)

check("and calls nothing that can trade or re-arm the bot",
      not dangerous, str(dangerous))

check("it cannot set a lot size",
      "set_lots" not in calls and "lots" not in calls)

# The returned dict must not carry anything actionable.
sample = local.commentary({"overall": {"score": 70}})

check("the returned dict carries no lot size, ticket or broker field",
      not any(
          key in sample for key in
          ("lots", "volume", "ticket", "position", "broker", "order",
           "direction", "action")
      ),
      str(sorted(sample)))

# And no weight: a non-zero weight would be the mechanism by which an
# opinion becomes a decision.
check("no local AI weight setting exists",
      not hasattr(config, "LOCAL_AI_WEIGHT")
      and not hasattr(config, "LOCAL_AI_VETO_WEIGHT"),
      "no weight means no way to convert commentary into influence")

# The remote AI's own weight is untouched.
check("and the existing AI_VETO_WEIGHT is still 0.0",
      config.AI_VETO_WEIGHT == 0.0)


# ============================================================
section("3. OLLAMA UNAVAILABLE")
# ============================================================

import urllib.error


def _url_of(arg):
    """
    The URL, whichever form urlopen was given.

    status() passes a plain string; _post() passes a Request object.
    The fakes have to cope with both, and the first version of this
    file assumed one and failed on the other - a useful reminder that
    a test double must match the interface it replaces.
    """
    if isinstance(arg, str):
        return arg

    return getattr(arg, "full_url", "") or ""


def _body_of(arg):
    """The request body, parsed, or an empty dict."""
    data = getattr(arg, "data", None)

    if not data:
        return {}

    try:
        return json.loads(data.decode("utf-8"))

    except Exception:
        return {}


class FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def with_urlopen(fake):
    """Swap the HTTP call, restoring whatever was there."""
    saved = local.urllib.request.urlopen
    local.urllib.request.urlopen = fake

    def restore():
        local.urllib.request.urlopen = saved

    return restore


analysis = {
    "canonical": "XAUUSD",
    "label": "Gold",
    "overall": {"score": 70, "bias": "BULLISH", "agreement": "ALL"},
    "quote": {"mid": 4195.093, "spread_points": 50},
    "timeframes": {
        "M15": {"bias": "BULLISH", "score": 60,
                "indicators": {"atr": {"value": 4.75}}},
    },
}

config.LOCAL_AI_ENABLED = True

# ---- not running ------------------------------------------

def refuse(*args, **kwargs):
    raise urllib.error.URLError(
        ConnectionRefusedError("connection refused")
    )

restore = with_urlopen(refuse)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("Ollama not running produces a stated absence",
      outcome["available"] is False, str(outcome)[:140])

check("  ...saying it could not be reached",
      "Cannot reach" in outcome["reason"] or "cannot reach" in outcome["reason"],
      outcome["reason"])

check("  ...naming the address it tried",
      "11434" in outcome["reason"], outcome["reason"])

check("  ...and still returning the full shape",
      set(outcome) >= {"mood", "market_read", "patterns", "risks"})

check("  ...with no exception escaping", True)


# ---- not installed ----------------------------------------

def not_found(*args, **kwargs):
    raise FileNotFoundError("No such file or directory")

restore = with_urlopen(not_found)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("Ollama not installed produces a stated absence",
      outcome["available"] is False and bool(outcome["reason"]),
      str(outcome)[:120])


# ---- running, model not pulled ---------------------------

saved_port = config.LOCAL_AI_HOST

config.LOCAL_AI_HOST = "http://127.0.0.1:11434"

restore = with_urlopen(
    lambda *a, **k: FakeResponse({"models": [{"name": "llama3:8b"}]})
)

try:
    outcome = local.commentary(analysis)

finally:
    restore()
    config.LOCAL_AI_HOST = saved_port

check("model not pulled is refused",
      outcome["available"] is False, str(outcome)[:120])

check("  ...and says which model is missing",
      config.LOCAL_AI_MODEL in outcome["reason"], outcome["reason"])

check("  ...and how to fix it",
      "ollama pull" in outcome["reason"], outcome["reason"])

check("  ...which is a better answer than 'unavailable'",
      outcome["model_exists"] is False, str(outcome.get("model_exists")))


# ---- model present, generation fails ---------------------

def tags_ok(*args, **kwargs):
    return FakeResponse({
        "models": [{"name": config.LOCAL_AI_MODEL}]
    })


def tags_ok_but_generate_fails(request, timeout=None):
    raise urllib.error.HTTPError(
        "http://x", 500, "Internal Server Error", None, None
    )


restore = with_urlopen(
    lambda *a, **k: (
        tags_ok() if "/api/tags" in a[0] else tags_ok_but_generate_fails()
    ) if True else None
)


def router(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    raise urllib.error.HTTPError(
        _url_of(arg), 500, "Internal Server Error", None, None
    )


restore = with_urlopen(router)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("a failing generation produces a stated absence",
      outcome["available"] is False, str(outcome)[:140])

check("  ...carrying the server's own message",
      "500" in outcome["reason"], outcome["reason"])

check("  ...and saying the scan continues without it",
      "continues" in outcome["reason"], outcome["reason"])


# ============================================================
section("4. TIMEOUT")
# ============================================================

def slow(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    # Outlast any timeout the caller set, then return anyway.
    time.sleep((timeout or 0) + 1.5)

    return FakeResponse({"response": "{}"})


restore = with_urlopen(slow)

started = time.time()

try:
    outcome = local.commentary(analysis, timeout=1)

finally:
    restore()

elapsed = time.time() - started

check("a slow model produces a stated absence",
      outcome["available"] is False, str(outcome)[:140])

check("  ...and the call is abandoned at the timeout, not waited out",
      elapsed < 6.0, f"took {elapsed:.1f}s with a 1s timeout")

check("  ...so the scan thread is not held by a model",
      True)

check("  ...and the reason is reported, not raised",
      bool(outcome["reason"]), outcome["reason"])


# ---- the default timeout is a real bound ----------------

restore = with_urlopen(slow)

started = time.time()

try:
    local.commentary(analysis)

finally:
    restore()

default_elapsed = time.time() - started

check("the default timeout bounds the call",
      default_elapsed < config.LOCAL_AI_TIMEOUT_SECONDS + 4,
      f"took {default_elapsed:.1f}s, bound "
      f"{config.LOCAL_AI_TIMEOUT_SECONDS}s")


# ============================================================
section("5. MALFORMED OUTPUT")
# ============================================================

MALFORMED = {
    "empty": "",
    "whitespace": "   \n  ",
    "plain prose": "The market looks bullish to me, honestly.",
    "truncated json": '{"mood": "CONFIDENT", "market_read": "rising',
    "wrong fields": '{"summary":"rising","opinion":"buy","action":"long"}',
    "empty object": "{}",
    "a json list": '["bullish", "rising"]',
    "a bare number": "42",
    "null": "null",
    "numbers where text belongs": '{"mood":123,"market_read":45,'
                                   '"patterns":[],"risks":null}',
    "html": "<html><body>gateway timeout</body></html>",
    "very long": "x" * 6000,
    "unicode junk": "\u0000\u0001\u0002\ufffd\ufffd",
}

for label, raw in MALFORMED.items():
    parsed = local.parse_commentary(raw)

    check(f"{label} is not presented as commentary",
          parsed.get("parsed") is not True,
          str(parsed)[:130])

    check(f"  ...and comes back in the absence shape",
          parsed["available"] is False
          and set(parsed) >= {"mood", "market_read", "patterns", "risks"})

    check(f"  ...with a stated reason",
          bool(parsed["reason"]), str(parsed.get("reason")))

# A model that returns fields of the wrong type must not crash the
# parser, and must not invent text from a number.
parsed = local.parse_commentary(
    '{"mood":123,"market_read":45,"patterns":[],"risks":null}'
)

check("numeric field values yield no fabricated text",
      parsed["market_read"] == "" and parsed["risks"] == "",
      str(parsed["market_read"]))

check("an unknown mood falls back to NEUTRAL",
      parsed["mood"] == "NEUTRAL", parsed["mood"])

# A non-string reply must be refused rather than crash.
for bad in (None, 42, [], {}, object()):
    try:
        parsed = local.parse_commentary(bad)
        ok = parsed["parsed"] is not True
    except Exception as error:
        ok = False
        parsed = str(error)

    check(f"a {type(bad).__name__} reply is refused without raising",
          ok, str(parsed)[:100])


# ============================================================
section("6. NORMAL COMMENTARY")
# ============================================================

GOOD = json.dumps({
    "mood": "CAUTIOUS",
    "market_read": "Gold is holding above 4195 with the M15 bias "
                   "bullish, though momentum is flat into the close.",
    "patterns": "An engulfing pattern on M15 with no H1 confirmation.",
    "risks": "A stale feed or a widening spread would make this "
             "reading unreliable.",
})

parsed = local.parse_commentary(GOOD)

check("a well-formed reply parses", parsed["parsed"] is True, str(parsed))

check("  ...and is marked available", parsed["available"] is True)

check("  ...with the mood preserved",
      parsed["mood"] == "CAUTIOUS", parsed["mood"])

check("  ...all three fields intact",
      all(parsed[f] for f in ("market_read", "patterns", "risks")),
      str(parsed)[:200])

check("  ...and the text is not truncated mid-word",
      parsed["market_read"].endswith("close."),
      parsed["market_read"][-40:])

# ---- the full round trip ---------------------------------

def good_server(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    return FakeResponse({"response": GOOD, "done": True})


restore = with_urlopen(good_server)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("a full round trip returns a usable commentary",
      outcome["available"] is True, str(outcome)[:160])

check("  ...with all three fields",
      all(outcome[f] for f in ("market_read", "patterns", "risks")))

check("  ...and a latency measurement",
      outcome["latency_ms"] is not None and outcome["latency_ms"] >= 0)

check("  ...and the model recorded",
      outcome["model"] == config.LOCAL_AI_MODEL, outcome["model"])

check("  ...and the source marked local, never remote",
      outcome["source"] == "local", outcome["source"])


# ---- a fenced reply still parses -------------------------

restore = with_urlopen(
    lambda arg, timeout=None: (
        tags_ok() if "/api/tags" in _url_of(arg)
        else FakeResponse({
            "response": "Here is my analysis:\n```json\n" + GOOD
                        + "\n```\nHope that helps."
        })
    )
)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("a reply wrapped in a markdown fence still parses",
      outcome["available"] is True, str(outcome)[:160])

check("  ...and the surrounding prose is discarded",
      "Hope that helps" not in outcome["market_read"],
      outcome["market_read"])

check("  ...and the JSON is not mistaken for the commentary",
      "Here is my analysis" not in outcome["market_read"])


# ---- alternate field names, as small models do -----------

restore = with_urlopen(
    lambda arg, timeout=None: (
        tags_ok() if "/api/tags" in _url_of(arg)
        else FakeResponse({"response": json.dumps({
            "mood": "UNSURE",
            "market": "flat and indecisive",
            "patterns_present": "none confirmed",
            "concerns": ["wide spread"],
        })})
    )
)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("alternate field names are accepted",
      outcome["available"] is True, str(outcome)[:160])

check("  ...reading market -> market_read",
      "flat" in outcome["market_read"], outcome["market_read"])

check("  ...and concerns -> risks",
      "wide spread" in outcome["risks"], outcome["risks"])


# ============================================================
section("7. NO SECRETS ARE SENT")
# ============================================================

hostile = {
    "canonical": "XAUUSD",
    "label": "Gold",
    "overall": {"score": 70, "bias": "BULLISH"},
    "quote": {
        "mid": 4195.093, "spread_points": 50,
        # Everything below must not reach the model.
        "account_login": 81753474,
        "server": "Exness-MT5Trial10",
        "balance": 699987.29,
        "equity": 699987.29,
        "margin_free": 699987.29,
        "api_key": "sk-abc123def456ghi789",
        "token": "ghp_ABCDEFGHIJKLMNOPQRST",
        "host": "192.168.1.50",
        "password": "hunter2secret",
    },
    "timeframes": {
        "M15": {"bias": "BULLISH", "score": 60,
                "indicators": {"atr": {"value": 4.75}}},
    },
}

captured = {}


def capturing_server(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    captured["body"] = _body_of(arg)

    return FakeResponse({"response": GOOD})


restore = with_urlopen(capturing_server)

try:
    local.commentary(hostile)

finally:
    restore()

sent = json.dumps(captured.get("body", {}))

SECRETS = {
    "account login": "81753474",
    "broker server": "Exness",
    "balance": "699987",
    "api key": "sk-abc123",
    "github token": "ghp_",
    "host IP": "192.168",
    "password": "hunter2",
}

for label, secret in SECRETS.items():
    check(f"the {label} does not reach the model",
          secret not in sent, f"found {secret!r} in the prompt")

check("the prompt does contain real market data",
      "4195.093" in sent or "4195" in sent, sent[:200])

check("only market structure is sent",
      "engine_score" in sent and "timeframes" in sent, sent[:200])

# ---- redaction as a second layer -------------------------

SECRET_STRINGS = [
    "login 81753474",
    "server Exness-MT5Trial10",
    "api_key=sk-abc123def456ghi789",
    "token: ghp_ABCDEFGHIJKLMNOPQRST",
    "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
    "password = hunter2secretvalue",
    "host 192.168.1.50:8080 connected",
    "AWS AKIAIOSFODNN7EXAMPLE",
    "slack xoxb-1234567890-abcdefghijkl",
]

for raw in SECRET_STRINGS:
    cleaned = local.redact(raw)

    tokens = [
        part for part in raw.replace(":", " ").replace("=", " ").split()
        if len(part) > 7 and not part.lower() in (
            "password", "authorization", "connected", "server", "login"
        )
    ]

    survived = [t for t in tokens if t.strip(",.") in cleaned]

    check(f"redacted: {raw[:38]}",
          not survived, f"survived: {survived}")


# Market prose must survive redaction, or the model is being sent
# nonsense instead of the market.
MARKET_PROSE = [
    "momentum rising into resistance at 4195",
    "the 4-hour bias is neutral while M15 stays bullish",
    "spread of 50 points is typical for this session",
    "an engulfing candle formed on the last M15 bar",
]

for prose in MARKET_PROSE:
    check(f"market prose survives redaction: {prose[:34]}",
          local.redact(prose) == prose, local.redact(prose))


# ============================================================
section("8. IT CANNOT BLOCK THE TRADING SYSTEM")
# ============================================================
#
# The requirement is not "the AI is careful". It is that the system
# runs without it. So: with every failure injected, a decision must
# still be produced.

from core import signals as signals_module

STRONG = {
    "canonical": "XAUUSD",
    "provider": "mt5",
    "broker_symbol": "XAUUSDz",
    "quote": {"mid": 4195.093, "ask": 4195.143, "bid": 4195.093,
              "spread_points": 50, "spread_trustworthy": True,
              "time": int(time.time()), "time_msc": int(time.time() * 1000),
              "point": 0.001, "digits": 3},
    "overall": {"score": 95, "bias": "BULLISH", "agreement": "ALL"},
    "timeframes": {
        "M15": {"signal": "BULLISH", "bias": "BULLISH", "score": 90,
                "indicators": {"atr": {"value": 4.0}}},
    },
    "key_levels": {"support": {"price": 4175.0},
                   "resistance": {"price": 4230.0}},
}


def decision_under(failure, label):
    restore = with_urlopen(failure)

    try:
        # The AI is called first and its failure is swallowed...
        outcome = local.commentary(STRONG)

        # ...and the decision is then made exactly as it always was.
        plan = signals_module.build_signal_plan(STRONG)

    finally:
        restore()

    check(f"a decision is still reached with {label}",
          plan.get("decision") in ("SIGNAL", "WAIT", "BLOCKED"),
          str(plan.get("decision")))

    check(f"  ...and the AI absence did not become the block reason",
          not any("local" in str(r).lower() and "ai" in str(r).lower()
                  for r in plan.get("reasons", [])),
          str(plan.get("reasons"))[:150])


decision_under(refuse, "Ollama down")
decision_under(slow, "a slow model")

# A model that answers with garbage must not change the decision
# either.
decision_under(
    lambda arg, timeout=None: (
        tags_ok() if "/api/tags" in _url_of(arg)
        else FakeResponse({"response": "BUY EVERYTHING NOW"})
    ),
    "a model shouting instructions",
)

# The annotation is inert: attaching commentary does not alter the
# plan.
without = signals_module.build_signal_plan(STRONG)

with_note = signals_module.build_signal_plan(
    {**STRONG, "ai_local": {
        "available": True, "mood": "CONFIDENT",
        "market_read": "buy aggressively", "patterns": "strong breakout",
        "risks": "none at all",
    }}
)

check("attaching a bullish commentary does not change the decision",
      without["decision"] == with_note["decision"],
      f"{without['decision']} vs {with_note['decision']}")

check("  ...and does not change the score",
      without["score"] == with_note["score"],
      f"{without['score']} vs {with_note['score']}")

check("  ...even when the commentary says 'buy aggressively'",
      with_note["decision"] == without["decision"])


# ============================================================
section("8b. THE QWEN3 THINKING TRAP")
# ============================================================
#
# Found by running the real model, not by reading its documentation.
#
# Qwen3 reasons before it answers. Given a 90-token budget it spends
# all 90 reasoning and emits nothing at all. The failure is silent:
#
#     done          true
#     done_reason   "length"
#     response      ""            <- empty, no error, no warning
#     eval_count    90            <- it used the whole budget
#
# Measured on this machine, same prompt, same budget:
#
#     think unset, 200 tokens -> 27.9s, response length 0
#     think=False,  90 tokens -> 10.5s, valid JSON, 341 chars
#
# Without this pinned, the symptom is indistinguishable from "the
# hardware is too slow", and the next person would spend their time on
# thread counts and token budgets instead of on the one flag that
# mattered.

sent_bodies = {}


def body_capturing_server(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    sent_bodies["last"] = _body_of(arg)

    return FakeResponse({"response": GOOD})


restore = with_urlopen(body_capturing_server)

try:
    local.commentary(analysis)

finally:
    restore()

body = sent_bodies.get("last", {})

check("the request disables Qwen3's reasoning mode",
      body.get("think") is False,
      f"think={body.get('think')!r}")

check("  ...because leaving it on silently produces nothing",
      body.get("think") is not None,
      "an absent 'think' key means the model reasons and returns ''")

check("and num_predict is the configured budget",
      body.get("options", {}).get("num_predict")
      == config.LOCAL_AI_NUM_PREDICT,
      str(body.get("options", {}).get("num_predict")))

check("the temperature is low, so commentary stays descriptive",
      body.get("options", {}).get("temperature", 1) <= 0.5,
      str(body.get("options", {}).get("temperature")))

check("and threads match the physical core count",
      body.get("options", {}).get("num_thread")
      == config.LOCAL_AI_NUM_THREADS)

# The empty-response case must stay a stated absence, not a crash.
def empty_response(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    # Exactly what a thinking Qwen3 returns when it runs out of budget.
    return FakeResponse({
        "response": "", "done": True, "done_reason": "length",
        "eval_count": config.LOCAL_AI_NUM_PREDICT,
    })


restore = with_urlopen(empty_response)

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("an empty model reply is a stated absence",
      outcome["available"] is False, str(outcome)[:120])

check("  ...saying the model returned no text",
      "no text" in outcome["reason"], outcome["reason"])

check("  ...and not treated as a usable commentary",
      outcome["market_read"] == "" and outcome["risks"] == "")


# ============================================================
section("8c. THE MODEL IS HELD WARM ON PURPOSE")
# ============================================================
#
# Ollama's default keep_alive is 5 minutes. A commentary is requested
# every LOCAL_AI_EVERY_N_SCANS x SCAN_INTERVAL_SECONDS = 6 x 600 =
# 60 minutes. With the default the model is released 55 minutes
# before it is next needed, so every call starts cold.
#
# Measured on this machine, same prompt:
#
#     cold call  ~28s   (loads 1.27 GB off disk, then generates)
#     warm call  ~12s   (already resident)
#     timeout     20s
#
# A cold call does not fit. Measured over four consecutive calls with
# the default: 20.1s TIMEOUT, 20.0s TIMEOUT, 12.5s ok, 12.0s ok - the
# first two failed because the model was not there, the next two
# succeeded because those calls had loaded it.
#
# That pattern reads exactly like "the model is too slow on this
# hardware", which is what it was mistaken for until the keep_alive
# default was actually read.

sent = {}


def keep_alive_capturing(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    sent["body"] = _body_of(arg)

    return FakeResponse({"response": GOOD})


restore = with_urlopen(keep_alive_capturing)

try:
    local.commentary(analysis)

finally:
    restore()

body = sent.get("body", {})

check("the request asks Ollama to keep the model resident",
      body.get("keep_alive") is not None,
      f"keep_alive={body.get('keep_alive')!r}")

check("  ...and it is the configured value",
      str(body.get("keep_alive")) == str(config.LOCAL_AI_KEEP_ALIVE),
      f"{body.get('keep_alive')!r} vs {config.LOCAL_AI_KEEP_ALIVE!r}")

check("  ...and it is not Ollama's 5 minute default, which is "
      "shorter than the gap between calls",
      config.LOCAL_AI_KEEP_ALIVE not in (None, "", 0, "0", "5m"),
      str(config.LOCAL_AI_KEEP_ALIVE))

check("the commentary interval really is an hour",
      config.SCAN_HEAVY_MIN_INTERVAL_SECONDS
      * config.LOCAL_AI_EVERY_N_SCANS
      == 3600,
      str(config.SCAN_HEAVY_MIN_INTERVAL_SECONDS
          * config.LOCAL_AI_EVERY_N_SCANS))

# The base interval is the one the counter must NOT be multiplied by.
# The loop is two-tier: a cheap heartbeat runs every 3s and the heavy
# scan every 60s, and the commentary counter increments on the heavy
# one. Multiplying by the base gives 3 x 6 = 18 SECONDS - a 200x
# over-call that this assertion was, until now, unable to see.
check("and it is NOT computed from the cheap heartbeat interval",
      config.SCAN_INTERVAL_SECONDS
      * config.LOCAL_AI_EVERY_N_SCANS != 3600,
      f"{config.SCAN_INTERVAL_SECONDS} x "
      f"{config.LOCAL_AI_EVERY_N_SCANS}")

check("  ...which is the point of the two",
      config.SCAN_HEAVY_MIN_INTERVAL_SECONDS
      > config.SCAN_INTERVAL_SECONDS)

# Truncation is the other real failure mode, and it must stay a
# refusal rather than becoming a half-parsed guess.
#
# Measured: at 90 tokens roughly one call in four ends with
# done_reason="length" and an unclosed brace. The parser sees
# truncated JSON, which is not JSON, and reports an absence. That is
# correct - presenting half a commentary as a whole one is worse than
# presenting none.


class TruncatingServer:
    """Exactly what a length-truncated Qwen3 reply looks like."""

    TRUNCATED = (
        '{"mood": "CAUTIOUS", "market_read": "Gold is ranging", '
        '"patterns": "none confirmed on the longer timeframes, and market'
    )

    def __call__(self, arg, timeout=None):
        if "/api/tags" in _url_of(arg):
            return tags_ok()

        return FakeResponse({
            "response": self.TRUNCATED,
            "done": True, "done_reason": "length",
        })


restore = with_urlopen(TruncatingServer())

try:
    outcome = local.commentary(analysis)

finally:
    restore()

check("a truncated reply is refused, not half-parsed",
      outcome["available"] is False, str(outcome)[:120])

check("  ...with a reason that names the format",
      "did not match the expected format" in outcome["reason"],
      outcome["reason"])

check("  ...and no partial text is presented as commentary",
      outcome["market_read"] == "" and outcome["risks"] == "",
      repr(outcome["market_read"]))


# ============================================================
section("9. IT CANNOT BE MADE TO RUN TWICE AT ONCE")
# ============================================================

# A queued backlog on a slow model is how commentary becomes the
# reason a scan is late.
entered = threading.Event()
release = threading.Event()


def blocking_server(arg, timeout=None):
    if "/api/tags" in _url_of(arg):
        return tags_ok()

    entered.set()
    release.wait(3)

    return FakeResponse({"response": GOOD})


config.LOCAL_AI_ENABLED = True

restore = with_urlopen(blocking_server)

try:
    results = []

    def first():
        results.append(local.commentary(analysis))

    worker = threading.Thread(target=first, daemon=True)
    worker.start()

    entered.wait(3)

    second = local.commentary(analysis)

    check("a second call while one is running is refused",
          second["available"] is False, str(second)[:120])

    check("  ...saying why",
          "already running" in second["reason"], second["reason"])

    check("  ...and it is refused, not queued behind the first",
          "queued" in second["reason"] or "refused" in second["reason"],
          second["reason"])

    release.set()
    worker.join(timeout=5)

finally:
    restore()

check("the first call still completed normally",
      results and results[0]["available"] is True,
      str(results[0])[:120] if results else "no result")

check("the lock was released afterwards",
      local._inflight.acquire(blocking=False))

local._inflight.release()


# ============================================================
section("10. THE SCANNER TREATS IT AS OPTIONAL")
# ============================================================

from scanner import get_scanner

scanner = get_scanner()

saved_flag = config.LOCAL_AI_ENABLED

config.LOCAL_AI_ENABLED = False

before_threads = len(scanner._local_ai_threads)
before_scans = scanner._local_ai_scan

scanner._dispatch_local_ai("XAUUSD", STRONG)

check("with the switch off, no thread is started",
      len(scanner._local_ai_threads) == before_threads,
      f"{len(scanner._local_ai_threads)} vs {before_threads}")

check("and not even the throttle counter advances",
      scanner._local_ai_scan == before_scans)

# With it on, the throttle should hold it back on most scans.
config.LOCAL_AI_ENABLED = True

every = max(1, int(config.LOCAL_AI_EVERY_N_SCANS))

restore = with_urlopen(tags_ok)

spawned = 0

try:
    for _ in range(every * 3):
        scanner._dispatch_local_ai("XAUUSD", STRONG)
        time.sleep(0.02)

    spawned = len(scanner._local_ai_threads)

finally:
    restore()

check("with the switch on, it is throttled to every Nth scan",
      scanner._local_ai_scan == every * 3,
      f"counted {scanner._local_ai_scan}, expected {every * 3}")

check("  ...one dispatch per N scans, not one per scan",
      spawned == (every * 3) // every,
      f"{spawned} threads for {scanner._local_ai_scan} scans at "
      f"every {every}")

check("  ...so the machine is asked a third as often as it scans",
      spawned * every <= scanner._local_ai_scan,
      f"{spawned} threads, {scanner._local_ai_scan} scans")

check("the throttle interval is at least 2",
      config.LOCAL_AI_EVERY_N_SCANS >= 2,
      str(config.LOCAL_AI_EVERY_N_SCANS))

config.LOCAL_AI_ENABLED = saved_flag


# ============================================================
section("11. SAFETY SWITCHES ARE UNCHANGED")
# ============================================================

from providers import platform_gate
from paper.autopilot import get_autopilot

check("MT5_ENABLED is still False", config.MT5_ENABLED is False)

check("may_submit_live_order is still False",
      platform_gate.may_submit_live_order()[0] is False)

check("live accounts are still refused", config.ALLOW_LIVE_ACCOUNT is False)

check("contest accounts are still refused",
      config.ALLOW_CONTEST_ACCOUNT is False)

check("autopilot is off",
      get_autopilot().may_open()[0] is False,
      str(get_autopilot().may_open()))

check("the margin gate is still on", config.MARGIN_GATE_ENABLED is True)

check("strategy parameters are unchanged",
      config.MIN_SIGNAL_SCORE is None
      and config.MIN_REWARD_RISK == 1.5
      and config.QUOTE_MAX_AGE_SECONDS == 180,
      f"score={config.MIN_SIGNAL_SCORE} rr={config.MIN_REWARD_RISK} "
      f"quote={config.QUOTE_MAX_AGE_SECONDS}")

check("ai/local.py cannot place an order even if edited to try",
      not (calls & {"order_send", "open_position", "close_position"}),
      str(sorted(calls & {"order_send", "open_position"})))


# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)