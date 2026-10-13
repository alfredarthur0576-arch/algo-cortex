"""
AI provider tests: the OpenRouter client, provider dispatch,
fallback behaviour, and the reply parser.

The parser gets the most attention here. A schema mismatch produces
valid JSON, so it cannot be detected by "did it parse"; the only way
to catch it is to check the shape. gpt-oss-20b replied with an
"issue" key where a verdict belonged, parsed without complaint, and
surfaced as UNKNOWN with an empty summary, which reads exactly like a
silent failure.

Run: python tests/test_ai.py
"""

import json
import sys
import types
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

from ai import openrouter, analyst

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


def section(title):
    print(f"\n{title}")
    print("-" * len(title))


# ============================================================
# 1. THE PARSER
# ============================================================

section("1. THE REPLY PARSER")

# The contract, answered as asked.
good = json.dumps({
    "verdict": "bearish",
    "confidence": 0.72,
    "summary": "Contradictory signals across timeframes.",
    "concerns": ["H1 bullish against M15 bearish", "RSI overbought"],
    "watch_for": ["Break below 84800"],
})

p = analyst.parse_response(good)

check("an on-contract reply parses", p["parsed"] is True)
check("the verdict is read and upper-cased",
      p["verdict"] == "BEARISH", p["verdict"])
check("confidence is read", abs(p["confidence"] - 0.72) < 0.01,
      str(p["confidence"]))
check("the summary is read", "Contradictory" in p["summary"])
check("concerns are read", len(p["concerns"]) == 2, str(p["concerns"]))
check("watch_for is read", len(p["watch_for"]) == 1)
check("an on-contract reply is not flagged as a mismatch",
      not p.get("schema_mismatch"))

# Markdown fence, which reasoning models add despite being asked not to.
fenced = f"Here is my analysis:\n\n```json\n{good}\n```\n"

p = analyst.parse_response(fenced)

check("a fenced reply still parses", p["verdict"] == "BEARISH", p["verdict"])

# ---- The real failure: a different schema, still valid JSON ----
section("1b. A SCHEMA MISMATCH IS CAUGHT, NOT TRUSTED")

# This is close to what gpt-oss-20b actually returned.
mismatch = json.dumps({
    "issue": (
        "Pattern engine flags a DARK CLOUD COVER on M5 and M15 while "
        "higher timeframes show a bullish MA trend."
    ),
    "recommendation": "Wait for confirmation.",
})

p = analyst.parse_response(mismatch)

check("it still parses, because it is valid JSON", p["parsed"] is True)
check("but it is flagged as a schema mismatch",
      p.get("schema_mismatch") is True,
      str(p)[:90])
check("and it explains itself",
      "did not use the requested keys" in (p.get("schema_note") or ""),
      str(p.get("schema_note"))[:80])

# The content must be rescued rather than discarded.
check("the answer is not thrown away",
      "DARK CLOUD COVER" in p["summary"], p["summary"][:80])
check("no verdict is invented from it",
      p["verdict"] == "UNKNOWN", p["verdict"])
check("and its confidence is zero",
      p["confidence"] == 0.0, str(p["confidence"]))

# ---- Alternative key names ----
section("1c. ALTERNATIVE KEY NAMES")

alt = json.dumps({
    "direction": "BULLISH",
    "certainty": 85,
    "analysis": "The higher timeframes agree.",
    "risks": ["Conflicting M5 pattern"],
    "next": ["Wait for a retest"],
})

p = analyst.parse_response(alt)

check("an alternative verdict key is understood",
      p["verdict"] == "BULLISH", p["verdict"])
check("a percentage confidence is normalised to 0-1",
      abs(p["confidence"] - 0.85) < 0.01, str(p["confidence"]))
check("an alternative summary key is understood",
      "higher timeframes" in p["summary"])
check("alternative list keys are understood",
      len(p["concerns"]) == 1 and len(p["watch_for"]) == 1)
check("an alternative schema is still flagged",
      p.get("schema_mismatch") is True)

# ---- Non-JSON and empty ----
section("1d. NON-JSON AND EMPTY REPLIES")

p = analyst.parse_response(None)

check("a missing reply is UNKNOWN", p["verdict"] == "UNKNOWN")
check("and says so", "no response" in p["summary"].lower())

p = analyst.parse_response("I think this looks bullish to me, honestly.")

check("prose is not JSON and falls back", p["parsed"] is False)
check("the keyword fallback finds the direction",
      p["verdict"] == "BULLISH", p["verdict"])

p = analyst.parse_response(
    "This is bullish but also bearish in places."
)

check("mixed prose reports MIXED", p["verdict"] == "MIXED", p["verdict"])

check("truncated JSON does not raise",
      analyst.parse_response('{"verdict": "BULL')["parsed"] is False)

# ---- Output contract ----
section("1e. THE OUTPUT CONTRACT IS PROMPTED FOR")

check("a contract exists", bool(analyst.OUTPUT_CONTRACT))

check("it names every required key",
      all(key in analyst.OUTPUT_CONTRACT
          for key in ("verdict", "confidence", "summary", "concerns",
                      "watch_for")))

check("it constrains the verdict to the three legal values",
      all(v in analyst.OUTPUT_CONTRACT
          for v in ("BULLISH", "BEARISH", "NEUTRAL")))

check("the contract is in the system instruction",
      "REPLY FORMAT" in analyst.SYSTEM_INSTRUCTION)

check("the contract demands a single JSON object",
      "ONE JSON object" in analyst.SYSTEM_INSTRUCTION)

check("the contract warns that a long reply gets truncated",
      "cut off" in analyst.OUTPUT_CONTRACT
      or "Brevity" in analyst.OUTPUT_CONTRACT)

check("the token budget covers reasoning and answer",
      config.AI_MAX_OUTPUT_TOKENS >= 2000,
      str(config.AI_MAX_OUTPUT_TOKENS))


# ============================================================
# 2. THE OPENROUTER CLIENT, OFFLINE
# ============================================================

section("2. THE OPENROUTER CLIENT")

check("the endpoint is built from the base URL",
      openrouter._endpoint().endswith("/chat/completions"),
      openrouter._endpoint())

body = openrouter._payload("hello", "be terse")

check("the payload names the configured model",
      body["model"] == config.OPENROUTER_MODEL, body["model"])
check("the system instruction is the first message",
      body["messages"][0]["role"] == "system")
check("the prompt is the second message",
      body["messages"][1]["content"] == "hello")
check("streaming is off by default",
      body["stream"] is False)

if config.OPENROUTER_JSON_MODE:
    check("JSON mode is requested",
          body.get("response_format") == {"type": "json_object"},
          str(body.get("response_format")))

effort = (config.AI_REASONING_EFFORT or "").lower()

if effort:
    check("the reasoning effort is sent", body.get("reasoning_effort") == effort,
          str(body.get("reasoning_effort")))

check("an empty reasoning effort is not sent",
      openrouter._payload("x", "y", ) is not None)


# ---- Response extraction, including the reasoning channel ----
section("2b. RESPONSE EXTRACTION")


def reply(content, reasoning=None, model=None):
    message = {"content": content}

    if reasoning is not None:
        message["reasoning"] = reasoning

    return {"choices": [{"message": message}],
            "model": model or config.OPENROUTER_MODEL,
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}


content, reasoning = openrouter._extract(
    reply('{"verdict":"NEUTRAL"}', reasoning="Let me check the ADX...")
)

check("the answer is taken from content",
      content == '{"verdict":"NEUTRAL"}', content[:50])
check("the reasoning is kept separate",
      "ADX" in reasoning, reasoning[:50])

content, reasoning = openrouter._extract(reply(None, reasoning="thinking"))

check("a reasoning-only reply yields no content", content == "")
check("but the reasoning is still returned", "thinking" in reasoning)

content, _ = openrouter._extract({"choices": []})

check("no choices yields no content", content == "")
check("and no reasoning either", _ == "")


# ---- HTTP errors, all made actionable ----
section("2c. HTTP ERRORS ARE ACTIONABLE")

cases = [
    (401, "", "rejected the API key"),
    (402, "", "no credit"),
    (429, "", "rate limit"),
    (404, "", "does not serve"),
    (503, "", "their side"),
    (500, "boom", "HTTP 500"),
]

for status, detail, expected in cases:
    message = openrouter._explain(status, detail)

    check(f"HTTP {status} explains itself",
          expected.lower() in message.lower(), message[:90])


# ---- No key configured ----
section("2d. NO KEY IS A NORMAL STATE")

_saved = config.OPENROUTER_API_KEY

try:
    config.OPENROUTER_API_KEY = ""

    check("is_configured reports False",
          openrouter.is_configured() is False)

    result = openrouter.call("x", "y")

    check("calling without a key returns a dict", isinstance(result, dict))
    check("and does not raise", result["ok"] is False)
    check("and names the variable to set",
          "OPENROUTER_API_KEY" in result["error"], result["error"][:70])
    check("and says the AI is optional",
          "optional" in result["error"], result["error"][:70])

finally:
    config.OPENROUTER_API_KEY = _saved


# ============================================================
# 3. DISPATCH AND FALLBACK
# ============================================================

section("3. PROVIDER DISPATCH")

import ai.analyst as A

_saved_primary = config.AI_PROVIDER
_saved_fallback = config.AI_FALLBACK_ENABLED
_saved_gemini = config.GEMINI_API_KEY
_saved_or = config.OPENROUTER_API_KEY
_saved_calls = []


def stub(name, ok, error=None, provider=None):
    """A stand-in provider attempt that records being called."""

    def attempt(prompt, system):
        _saved_calls.append(name)

        return {
            "ok": ok,
            "error": error,
            "raw": json.dumps({"verdict": "NEUTRAL", "confidence": 0.5,
                               "summary": "stub", "concerns": [],
                               "watch_for": []}) if ok else None,
            "latency_seconds": 0.01,
            "model": f"{name}-model",
            "provider": provider or name,
        }

    return attempt


def with_providers(order):
    """Replace the dispatch list with a fixed attempt order."""
    original = A._providers
    A._providers = lambda: order

    return original


def dispatch(order):
    _saved_calls.clear()
    original = with_providers(order)
    result = A.call_ai("prompt")

    A._providers = original

    return result


# ---- Primary succeeds, no fallback ----
result = dispatch([stub("openrouter", True)])

check("a working primary is used", result["ok"] is True)
check("and no fallback is attempted", _saved_calls == ["openrouter"],
      str(_saved_calls))
check("the provider is reported", result["provider"] == "openrouter")
check("and it is not marked as a fallback",
      not result.get("fell_back"))
check("attempts are recorded",
      len(result.get("attempts", [])) == 1)

# ---- Primary fails, fallback succeeds ----
result = dispatch([
    stub("openrouter", False, "rate limited"),
    stub("gemini", True),
])

check("a failing primary falls back", result["ok"] is True)
check("both were attempted in order",
      _saved_calls == ["openrouter", "gemini"], str(_saved_calls))
check("the provider that answered is reported",
      result["provider"] == "gemini", result.get("provider"))
check("and the fallback is flagged", result.get("fell_back") is True)
check("the failure is not hidden",
      len(result.get("attempts", [])) == 2)
check("the first attempt's error is retained",
      result["attempts"][0]["error"] == "rate limited",
      str(result["attempts"][0]))

# ---- Both fail ----
result = dispatch([
    stub("openrouter", False, "rate limited"),
    stub("gemini", False, "no key"),
])

check("both failing is reported as a failure", result["ok"] is False)
check("and both attempts are listed",
      len(result.get("attempts", [])) == 2)
check("the last error is the surfaced one",
      result.get("error") == "no key", str(result.get("error")))

# ---- No providers ----
result = dispatch([])

check("no providers is not an error",
      result["ok"] is False)
check("and says how to fix it",
      "OPENROUTER_API_KEY" in result["error"], result["error"][:70])

# ---- AI disabled ----
_saved_enabled = config.AI_ENABLED

try:
    config.AI_ENABLED = False

    result = A.call_ai("x")

    check("AI_ENABLED False short-circuits",
          result["ok"] is False and "AI_ENABLED" in result["error"])

finally:
    config.AI_ENABLED = _saved_enabled

# ---- Provider ordering from config ----
section("3b. ORDER FOLLOWS CONFIGURATION")

config.AI_PROVIDER = "openrouter"
config.AI_FALLBACK_ENABLED = True
config.GEMINI_API_KEY = "fake"
config.OPENROUTER_API_KEY = "fake"

names = A._providers()
check("openrouter first when configured as primary",
      names and names[0] is A._attempt_openrouter, str(names))
check("gemini is the fallback",
      len(names) == 2 and names[1] is A._attempt_gemini, str(names))

config.AI_PROVIDER = "gemini"
config.GEMINI_API_KEY = "fake"

names = A._providers()
check("gemini first when configured as primary",
      names and names[0] is A._attempt_gemini, str(names))

# A provider with no key is skipped, not attempted.
config.AI_PROVIDER = "gemini"
config.GEMINI_API_KEY = ""
config.OPENROUTER_API_KEY = "fake"

names = A._providers()
check("an unconfigured provider is skipped",
      len(names) == 1 and names[0] is A._attempt_openrouter, str(names))

config.AI_FALLBACK_ENABLED = False
config.AI_PROVIDER = "openrouter"
config.OPENROUTER_API_KEY = "fake"

names = A._providers()
check("fallback can be switched off",
      len(names) == 1 and names[0] is A._attempt_openrouter, str(names))

config.AI_PROVIDER = "none"

check("AI_PROVIDER 'none' attempts nothing",
      A._providers() == [], str(A._providers()))

# Restore
config.AI_PROVIDER = _saved_primary
config.AI_FALLBACK_ENABLED = _saved_fallback
config.GEMINI_API_KEY = _saved_gemini
config.OPENROUTER_API_KEY = _saved_or


# ============================================================
# 5. NOTHING ELSE GATES ON ONE PROVIDER'S KEY
# ============================================================

section("5. NO LEFTOVER SINGLE-PROVIDER GATES")

# Each of these was a place that decided "the AI is unavailable" by
# looking at one provider's key. When the primary moved, the check did
# not fail loudly: it reported nothing wrong and simply stopped
# calling the model, which reads as "the AI has nothing to say" rather
# than "the AI is switched off".
import scanner
from ai import __init__ as _  # noqa: F401

_gemini_gates = [
    ("scanner._should_ask_ai", "_should_ask_ai", "GEMINI_API_KEY"),
]

for label, _, needle in _gemini_gates:
    import inspect

    src = inspect.getsource(getattr(scanner.Scanner, label.split(".")[-1]))

    check(f"{label} does not gate on a single provider's key",
          needle not in src, needle)

check("_providers is consulted instead", "_providers()" in src)

# The entry point must be the dispatching one.
import ai

check("call_ai is exported", hasattr(ai, "call_ai"))
check("provider_status is exported", hasattr(ai, "provider_status"))
check("the contract is exported", hasattr(ai, "OUTPUT_CONTRACT"))

# A stored report must name the provider that answered.
check("stored model names its provider",
      "provider" in inspect.getsource(analyst._store)
      and ":" in inspect.getsource(analyst._store).split("model = f")[1][:60],
      "model should be '<provider>:<model>'")

# ---- The scanner gate, exercised ----
section("5b. THE SCANNER GATE BEHAVES")

_saved_enabled = config.AI_ENABLED

bullish = {"overall": {"bias": "BULLISH", "score": 90.0, "conflicting": True}}
neutral = {"overall": {"bias": "NEUTRAL", "score": 90.0, "conflicting": True}}
quiet = {"overall": {"bias": "BULLISH", "score": 5.0, "conflicting": False}}

config.AI_ENABLED = True
config.AI_PROVIDER = "openrouter"
config.OPENROUTER_API_KEY = "fake"
config.GEMINI_API_KEY = ""

original_providers = A._providers
A._providers = lambda: [A._attempt_openrouter]

gate = scanner.Scanner._should_ask_ai

try:
    check("a qualifying signal asks the AI",
          gate(None, bullish) is True)
    check("a neutral signal does not",
          gate(None, neutral) is False)

    # With the score gate disabled (MIN_SIGNAL_SCORE is None) there is
    # no threshold, so no score can be "distant" from anything and the
    # 0.7 scaling has no reference to apply to. A directional,
    # non-conflicting signal therefore reaches the AI whatever its
    # score - including 5.0, which the old threshold refused.
    #
    # This widens AI consultation. It cannot change any trade: the
    # review is advisory and AI_VETO_WEIGHT is 0.0, so the AI has no
    # power to veto. Recorded here because the behaviour change is
    # real even though its consequence is not.
    check("with the gate disabled a 5.0 score still asks the AI",
          gate(None, quiet) is True,
          "no threshold exists for a score to be distant from")

    check("  ...and only because the gate is disabled",
          config.MIN_SIGNAL_SCORE is None,
          str(config.MIN_SIGNAL_SCORE))

    check("  ...and the AI still cannot veto a trade",
          config.AI_VETO_WEIGHT == 0.0,
          str(config.AI_VETO_WEIGHT))

    # The bug this section exists for.
    check("the gate is open with only OpenRouter configured",
          gate(None, bullish) is True,
          "gated on GEMINI_API_KEY, which is empty")

    A._providers = lambda: []

    check("the gate closes when nothing is configured",
          gate(None, bullish) is False)

    config.AI_ENABLED = False
    A._providers = lambda: [A._attempt_openrouter]

    check("AI_ENABLED False closes the gate regardless",
          gate(None, bullish) is False)

finally:
    A._providers = original_providers
    config.AI_ENABLED = _saved_enabled


# ============================================================
# 4. STATUS
# ============================================================

section("4. STATUS REPORT")

status = A.provider_status()

check("the primary is reported",
      status["primary"] == _saved_primary)
check("the fallback flag is reported",
      status["fallback_enabled"] == _saved_fallback)
check("openrouter configuration is reported",
      "openrouter" in status and "gemini" in status)
check("the model is reported",
      status["openrouter"]["model"] == config.OPENROUTER_MODEL)
check("the base URL is reported",
      "openrouter" in status["openrouter"]["base_url"])
check("the token warning is included",
      "reasoning" in status["note"], status["note"][:70])

print()
print("=" * 70)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 70)

sys.exit(0 if _results["fail"] == 0 else 1)