"""
News-context shadow layer proofs (Item 5): summarise_once
with a mock LLM (HIGH escalation alerts once, would_veto is
recorded never applied), dormant-provider honesty, parse
fallback. Decision path is untouched by construction.

Run: python tests/test_news_context.py
"""

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _isolation

_isolation.isolate()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from news.context import latest, parse_summary, summarise_once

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


class FakeAlerter:
    def __init__(self):
        self.health = []

    def alert_health(self, message):
        self.health.append(message)
        return True


def fake_call(payload):
    def _call(prompt, system):
        return {"ok": True, "raw": json.dumps(payload),
                "provider": "fake", "model": "fake-1"}
    return _call


alerter = FakeAlerter()
res = summarise_once(
    prices={"XAUUSD": 4000.0, "BTCUSD": 60000.0},
    alerter=alerter,
    call_fn=fake_call({"risk_level": "HIGH", "gold": "g text",
                       "btc": "b text", "reasons": ["hot CPI"]}))
check("HIGH summary produced and stored",
      res.get("ok") is True and res.get("risk_level") == "HIGH",
      str(res))
check("would_veto recorded as data (shadow_only)",
      res.get("would_veto") is True and res.get("shadow_only") is True)
check("HIGH escalation alerts once",
      len(alerter.health) == 1 and "shadow only" in alerter.health[0],
      str(alerter.health))
check("latest() returns the stored row with prices",
      latest() is not None
      and latest()["prices"].get("XAUUSD") == 4000.0)

res2 = summarise_once(
    alerter=alerter,
    call_fn=fake_call({"risk_level": "HIGH", "gold": "g2",
                       "btc": "b2", "reasons": ["still hot"]}))
check("second consecutive HIGH does not re-alert",
      res2.get("ok") is True and len(alerter.health) == 1,
      str(alerter.health))

res3 = summarise_once(
    alerter=alerter,
    call_fn=fake_call({"risk_level": "NORMAL", "gold": "calm",
                       "btc": "calm", "reasons": []}))
check("NORMAL summary: no veto flag, no alert",
      res3.get("would_veto") is False and len(alerter.health) == 1,
      str(res3))

before = latest()
res4 = summarise_once(
    alerter=alerter,
    call_fn=lambda p, s: {"ok": False,
                          "error": "No AI provider configured."})
check("unconfigured provider: ok=False, nothing stored",
      res4.get("ok") is False and latest() == before,
      str(res4))

parsed = parse_summary("not json at all")
check("garbage LLM reply degrades to UNKNOWN (no veto)",
      parsed["risk_level"] == "UNKNOWN"
      and parsed["would_veto"] is False, str(parsed))

parsed2 = parse_summary('prefix {"risk_level":"low","gold":"x"} tail')
check("embedded JSON extracted, level normalised",
      parsed2["risk_level"] == "LOW" and parsed2["gold"] == "x",
      str(parsed2))

# The decision layer must stay untouched by this module.
import inspect

import core.decision as decision_module

src = inspect.getsource(decision_module)
check("decision.py does not import news.context (no veto wiring)",
      "news.context" not in src and "news_context" not in src)

print()
print("=" * 64)
print("%d passed, %d failed" % (_results["pass"], _results["fail"]))
print("=" * 64)

raise SystemExit(1 if _results["fail"] else 0)
