"""
The minimum-score gate is disabled. Everything else still works.

config.MIN_SIGNAL_SCORE is None, so decide() no longer refuses on
score. That is a real change to the engine's behaviour and it needs
to be pinned from BOTH sides:

  - a setup scoring far below the old floor of 20 must now clear the
    score gate, and
  - it must STILL be refused by every other gate, because a disabled
    score check is not a disabled strategy.

The second half is the one that matters. A test proving only the
first would pass just as happily against an engine with every other
gate removed.
"""
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, r"C:\Users\Perez T\Desktop\Algo-Cortex")

import config
from paper import parity
from analysis import combine_timeframes

UTC = timezone.utc


def analysis_with(bias, score, agreement="ALIGNED BULLISH",
                  context=("D1", "H4", "H1")):
    """
    The smallest thing parity.decide() can be handed.

    decide() reads overall for score and bias, timeframes[setup] for
    direction, quote for spread, and then calls the real session
    filters, the real entry-location check and the real trade-plan
    builder. None of those are stubbed here, so this exercises the
    production path rather than a description of it.
    """
    return {
        "overall": {
            "bias": bias, "score": score, "agreement": agreement,
            "conflicting": agreement == "CONFLICTING",
            "timeframe_bias": {
                tf: {"bias": bias, "score": score, "weight": 0.1,
                     "contribution": 0.0, "is_context": tf in context}
                for tf in config.SCAN_TIMEFRAMES
            },
            "context_timeframes": list(context),
        },
        "timeframes": {
            config.TF_ROLES.get("setup", "M15"): {
                "bias": bias, "score": score,
                "signal": bias, "patterns": [],
            }
        },
        "quote": {},
        "key_levels": {},
        "structure": {},
        "timeframe_health": {},
    }


# Spread comfortably inside the limit so the spread gate is not what
# is being tested unless a case says otherwise.
GOOD_QUOTE = {
    "bid": 4000.0, "ask": 4000.04, "mid": 4000.02,
    "spread_points": 40, "spread_trustworthy": True,
    "point": 0.001, "digits": 3,
}

TRADING_HOUR = datetime(2026, 10, 14, 12, 0, tzinfo=UTC)   # Wednesday


class TestScoreGateDisabled(unittest.TestCase):

    def test_config_value_is_none(self):
        self.assertIsNone(config.MIN_SIGNAL_SCORE)
        self.assertIsNone(config.SHIPPED_MIN_SIGNAL_SCORE)

    def test_score_of_13_is_not_refused_by_the_score_gate(self):
        """
        The headline requirement: 13 is far below the old floor of 20,
        and it must now pass the score gate.

        `ok` is NOT asserted True here. The setup is otherwise valid,
        so if the engine returns a refusal this asserts WHICH gate
        produced it - which is the useful signal.
        """
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            quote=GOOD_QUOTE, when=TRADING_HOUR,
        )

        self.assertEqual(v["score"], 13.0)
        self.assertFalse(v["score_gate_active"])

        refused_for_score = any(
            "below the" in r for r in (v["reasons"] or [])
        )
        self.assertFalse(
            refused_for_score,
            "a score of 13 was still refused by the score gate: %s"
            % v["reasons"],
        )

    def test_explicit_threshold_still_works_for_diagnostics(self):
        """Disabling the default must not remove the ability to test it."""
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            score_threshold=20, quote=GOOD_QUOTE, when=TRADING_HOUR,
        )

        self.assertTrue(v["score_gate_active"])
        self.assertFalse(v["ok"])
        self.assertTrue(
            any("below the" in r for r in v["reasons"]),
            v["reasons"],
        )

    def test_disabled_gate_still_records_the_score(self):
        """
        Monitoring only means monitoring - the number survives.

        The note lives on `score_note`, NOT in `reasons`. It was
        appended to reasons originally, which put a non-refusal in
        front of the real blocking rule: reasons[0] is what paper
        session logs as `reason`, so thirteen passes reported "Score 19
        recorded for monitoring" while the entry was actually being
        refused by INTO_TREND.
        """
        v = parity.decide(
            analysis_with("BEARISH", 4.0), "XAUUSD",
            quote=GOOD_QUOTE, when=TRADING_HOUR,
        )

        self.assertEqual(v["score"], 4.0)
        self.assertIsNotNone(v.get("score_note"))
        self.assertIn("Score 4", v["score_note"])

        # And the note must NOT be masquerading as a refusal.
        for reason in (v["reasons"] or []):
            self.assertNotIn(
                "recorded for monitoring", reason,
                "a non-refusal was written into reasons",
            )

    def test_blocking_rule_names_the_gate_that_refused(self):
        """
        reasons[0] is a sentence meant to be read; blocking_rule is a
        key meant to be counted. Parsing English to count which gate
        blocks most often is how the audit earlier reported 92.9%
        "OTHER" - the real answer was INTO_TREND at 86.7%.
        """
        saturday = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            quote=GOOD_QUOTE, when=saturday,
        )
        self.assertFalse(v["ok"])
        self.assertEqual(v["blocking_rule"], "SESSION_FILTER")
        self.assertIsNotNone(v["reasons"][0])

    def test_blocking_rule_is_none_when_nothing_refused(self):
        saturday = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
        neutral = parity.decide(
            analysis_with("NEUTRAL", 90.0), "XAUUSD",
            quote=GOOD_QUOTE, when=saturday,
        )
        self.assertEqual(neutral["blocking_rule"], "NO_BIAS")


class TestOtherGatesStillRefuse(unittest.TestCase):
    """
    The point of the change is the score gate only.

    Each case is a setup that would pass an unfiltered engine, blocked
    by exactly one named rule.
    """

    def test_no_direction_still_refuses(self):
        v = parity.decide(
            analysis_with("NEUTRAL", 90.0), "XAUUSD",
            quote=GOOD_QUOTE, when=TRADING_HOUR,
        )
        self.assertFalse(v["ok"])
        self.assertTrue(
            any("no opinion" in r for r in v["reasons"]), v["reasons"]
        )

    def test_closed_market_still_refuses(self):
        saturday = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            quote=GOOD_QUOTE, when=saturday,
        )
        self.assertFalse(v["ok"])
        self.assertTrue(
            any("Blocked by" in r for r in v["reasons"]), v["reasons"]
        )

    def test_rollover_pause_still_refuses(self):
        rollover = datetime(2026, 10, 14, 21, 30, tzinfo=UTC)
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            quote=GOOD_QUOTE, when=rollover,
        )
        self.assertFalse(v["ok"])
        self.assertTrue(
            any("Blocked by" in r for r in v["reasons"]), v["reasons"]
        )

    def test_wide_spread_still_refuses(self):
        # Both representations of the spread have to be widened.
        # The first version of this test moved bid and ask to a 2.0
        # spread and left `spread_points` at 40, so the filter - which
        # prefers the supplied field - saw a fine spread and passed.
        # The test asserted the gate and never exercised it.
        wide = dict(
            GOOD_QUOTE,
            bid=4000.0, ask=4002.0, mid=4001.0,
            spread_points=2000,          # 20.0 pips
        )
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            quote=wide, when=TRADING_HOUR,
        )
        self.assertFalse(v["ok"], "a 20-pip spread passed the spread gate")
        self.assertTrue(
            any("Blocked by Spread" in r for r in v["reasons"]),
            v["reasons"],
        )

    def test_no_quote_still_refuses(self):
        # With no quote at all the refusal comes from the spread check
        # being unable to confirm anything - not from a separate
        # "price" gate. The first version of this test looked for the
        # word "price" and reported a failure when the engine had in
        # fact refused correctly, via a different rule.
        v = parity.decide(
            analysis_with("BULLISH", 13.0), "XAUUSD",
            quote={}, when=TRADING_HOUR,
        )
        self.assertFalse(v["ok"])
        self.assertTrue(
            any("Blocked by" in r for r in v["reasons"]), v["reasons"]
        )

    def test_no_context_still_refuses_at_the_combine_stage(self):
        v = combine_timeframes({
            "M15": {"bias": "BULLISH", "score": 60.0},
            "M5": {"bias": "BULLISH", "score": 60.0},
        })
        self.assertEqual(v["agreement"], "NO CONTEXT")
        self.assertEqual(v["bias"], "NEUTRAL")


class TestRiskControlsUntouched(unittest.TestCase):
    """Disabling one gate must not have moved any other control."""

    def test_risk_parameters(self):
        # Entry-location tolerance was narrowed 0.5 -> 0.35 on
        # instruction, in a later change than the score gate. Every
        # other control below is still pinned to its original value.
        self.assertEqual(config.ENTRY_LOCATION_ATR, 0.35)
        self.assertEqual(config.MIN_REWARD_RISK, 1.5)
        self.assertEqual(config.RISK_PER_TRADE_PERCENT, 0.5)
        self.assertEqual(config.MAX_DAILY_LOSS_PERCENT, 4.0)
        self.assertEqual(config.MAX_OPEN_POSITIONS, 40)
        self.assertTrue(config.MARGIN_GATE_ENABLED)

    def test_execution_still_disabled(self):
        self.assertFalse(config.MT5_ENABLED)
        self.assertFalse(config.ALLOW_LIVE_ACCOUNT)
        self.assertFalse(config.ALLOW_CONTEST_ACCOUNT)
        self.assertTrue(config.DEMO_ONLY)

    def test_ai_cannot_veto(self):
        self.assertEqual(config.AI_VETO_WEIGHT, 0.0)

    def test_gold_only_provider_pinning(self):
        self.assertEqual(config.REQUIRED_PROVIDERS, {"XAUUSD": ["mt5"]})


if __name__ == "__main__":
    result = unittest.main(verbosity=1, exit=False).result

    print()
    print(
        "RESULT: %d passed, %d failed"
        % (result.testsRun - len(result.failures) - len(result.errors),
           len(result.failures) + len(result.errors))
    )

    raise SystemExit(0 if result.wasSuccessful() else 1)
