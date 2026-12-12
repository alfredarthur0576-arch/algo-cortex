"""
Gold's trading session, pinned to what the broker actually does.

Every expectation here was measured from XAUUSDz M1 bars over 21 days
via MT5Provider, not from the config being tested. That matters: a
test written from the implementation proves nothing, because it agrees
with whatever the implementation happens to do.

Measured (UTC):

    Sunday     first bar 22:01, trading through 23:59
    Mon-Thu    00:00 - 23:59, continuous, 1378 bars/day
    Friday     00:00 - 20:57, then closed
    Saturday   no bars at all
    rollover   20:57 -> 22:00 every day (63 minutes)

Before the fix the gate disagreed with that in four places, and was
PERMISSIVE in one: it allowed entries into the 21:00-22:00 settlement
pause, when the market is shut and a stop cannot be filled.

No timezone bug was involved. MT5's newest tick and Python's UTC agreed
to the second, and Sunday opened at 22:01 on four consecutive weeks
with no drift.
"""
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, r"C:\Users\Perez T\Desktop\Algo-Cortex")

import config
from core import session as cs

UTC = timezone.utc
GOLD = "XAUUSD"


def at(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def open_at(when, canonical=GOLD):
    return cs.is_market_open(canonical, when)[0]


class TestGoldSessionMatchesTheBroker(unittest.TestCase):
    """Windows the broker trades, which the gate must allow."""

    def test_sunday_evening_after_2200_is_open(self):
        # The defect that started this. 22:01 is the measured first bar.
        self.assertTrue(open_at(at(2026, 10, 11, 22, 30)))
        self.assertTrue(open_at(at(2026, 10, 11, 23, 59)))

    def test_sunday_before_2200_is_closed(self):
        self.assertFalse(open_at(at(2026, 10, 11, 12, 0)))
        self.assertFalse(open_at(at(2026, 10, 11, 21, 59)))

    def test_monday_0000_is_open(self):
        # Broker's first Monday bar is 00:00. open_hour=1 used to refuse.
        self.assertTrue(open_at(at(2026, 10, 12, 0, 0)))
        self.assertTrue(open_at(at(2026, 10, 12, 0, 30)))

    def test_weekday_late_evening_is_open(self):
        # Broker trades to 23:59. close_hour=23 used to refuse.
        self.assertTrue(open_at(at(2026, 10, 13, 23, 0)))
        self.assertTrue(open_at(at(2026, 10, 13, 23, 59)))

    def test_midweek_is_open_across_the_day(self):
        for hour in (0, 6, 12, 18, 20):
            self.assertTrue(
                open_at(at(2026, 10, 14, hour)),
                "refused a midweek hour the broker trades: %02d:00" % hour,
            )


class TestGoldSessionRefusesTheRollover(unittest.TestCase):
    """The dangerous half: refusing when the market is shut."""

    def test_daily_rollover_pause_is_refused(self):
        # 20:57 -> 22:00 is a 63-minute hole in the broker's own data.
        # The old gate ALLOWED this.
        for hour, minute in ((21, 0), (21, 30), (21, 59)):
            self.assertFalse(
                open_at(at(2026, 10, 14, hour, minute)),
                "allowed an entry into the %02d:%02d settlement pause"
                % (hour, minute),
            )

    def test_rollover_is_refused_on_monday_too(self):
        self.assertFalse(open_at(at(2026, 10, 12, 21, 30)))

    def test_market_reopens_immediately_after_the_pause(self):
        self.assertTrue(open_at(at(2026, 10, 14, 22, 0)))
        self.assertTrue(open_at(at(2026, 10, 14, 22, 1)))


class TestGoldWeekend(unittest.TestCase):

    def test_saturday_is_closed_all_day(self):
        for hour in (0, 6, 12, 18, 23):
            self.assertFalse(
                open_at(at(2026, 10, 10, hour)),
                "Saturday %02d:00 should be closed" % hour,
            )

    def test_friday_after_2100_is_closed(self):
        # Broker's last Friday bar is 20:57.
        self.assertTrue(open_at(at(2026, 10, 9, 20, 30)))
        self.assertFalse(open_at(at(2026, 10, 9, 21, 30)))
        self.assertFalse(open_at(at(2026, 10, 9, 23, 0)))

    def test_the_whole_weekend_is_closed(self):
        # Friday 21:00 through Sunday 22:00, every hour of it.
        for hour in range(21, 24):
            self.assertFalse(open_at(at(2026, 10, 9, hour)))
        for hour in range(0, 22):
            self.assertFalse(open_at(at(2026, 10, 10, hour)))
            self.assertFalse(open_at(at(2026, 10, 11, hour)))


class TestGoldSessionShape(unittest.TestCase):

    def test_window_wraps_the_weekend(self):
        session = config.session_for("metals")
        opens = session["weekly_open"]["weekday"] * 1440 + \
            session["weekly_open"]["hour"] * 60
        closes = session["weekly_close"]["weekday"] * 1440 + \
            session["weekly_close"]["hour"] * 60
        self.assertGreater(
            opens, closes,
            "a Sun 22:00 -> Fri 21:00 window must wrap past Monday",
        )

    def test_label_matches_the_window(self):
        session = config.session_for("metals")
        self.assertIn("Sun 22:00", session["label"])
        self.assertIn("Fri 21:00", session["label"])

    def test_daily_break_is_declared(self):
        session = config.session_for("metals")
        self.assertEqual(tuple(session["daily_break"]), (21, 22))

    def test_gap_risk_still_reported(self):
        # Unchanged by this fix; asserted so it cannot be dropped.
        from providers import resolver  # noqa: F401
        session = config.session_for("metals")
        self.assertTrue(session.get("overnight_gap"))


class TestOtherGroupsUnchanged(unittest.TestCase):
    """The new path is opt-in. Nothing else may move."""

    def test_forex_still_24_5(self):
        # Monday 12:00 and Friday 12:00 open; Saturday closed.
        self.assertTrue(cs.is_market_open("EURUSD", at(2026, 10, 12, 12))[0])
        self.assertTrue(cs.is_market_open("EURUSD", at(2026, 10, 9, 12))[0])
        self.assertFalse(cs.is_market_open("EURUSD", at(2026, 10, 10, 12))[0])

    def test_crypto_still_247(self):
        self.assertTrue(
            cs.is_market_open("BTCUSD", at(2026, 10, 10, 12))[0]
        )
        self.assertTrue(
            cs.is_market_open("BTCUSD", at(2026, 10, 11, 3))[0]
        )

    def test_stock_session_unchanged(self):
        # The key is "stock", singular. "stocks" silently falls through
        # to the forex default, which would have compared 14.5 against
        # forex's 0 and read as a failure of the code under test.
        session = config.session_for("stock")
        self.assertNotIn("weekly_open", session)
        self.assertEqual(session["open_hour"], 14.5)

    def test_groups_without_a_weekly_window_use_the_old_path(self):
        for group in ("forex", "index", "stock", "crypto"):
            session = config.session_for(group)
            self.assertIsNone(
                session.get("weekly_open"),
                "%s should not have opted into the weekly path" % group,
            )


class TestRiskControlsUntouched(unittest.TestCase):
    """The fix must not have moved a single risk threshold."""

    def test_signal_score_gate_is_disabled(self):
        # Changed deliberately, and covered properly in
        # tests/test_score_gate_disabled.py - including that a score of
        # 13 now clears the gate while every other gate still refuses.
        # Asserted here so this file's "risk controls untouched" claim
        # does not quietly become a false one.
        self.assertIsNone(config.MIN_SIGNAL_SCORE)

    def test_reward_risk_unchanged(self):
        self.assertEqual(config.MIN_REWARD_RISK, 1.5)

    def test_risk_percent_unchanged(self):
        self.assertEqual(config.RISK_PER_TRADE_PERCENT, 0.5)

    def test_daily_loss_limit_unchanged(self):
        self.assertEqual(config.MAX_DAILY_LOSS_PERCENT, 4.0)

    def test_position_limit_unchanged(self):
        self.assertEqual(config.MAX_OPEN_POSITIONS, 40)

    def test_mt5_still_disabled(self):
        self.assertFalse(config.MT5_ENABLED)
        self.assertFalse(config.ALLOW_LIVE_ACCOUNT)
        self.assertFalse(config.ALLOW_CONTEST_ACCOUNT)


class TestInstantCoercionStillHolds(unittest.TestCase):
    def test_int_timestamp_is_accepted(self):
        stamp = int(at(2026, 10, 12, 12, 0).timestamp())
        self.assertTrue(cs.is_market_open(GOLD, stamp)[0])

    def test_nonsense_does_not_raise(self):
        ok, _ = cs.is_market_open(GOLD, object())
        self.assertIsInstance(ok, bool)


if __name__ == "__main__":
    result = unittest.main(verbosity=1, exit=False).result

    print()
    print(
        "RESULT: %d passed, %d failed"
        % (result.testsRun - len(result.failures) - len(result.errors),
           len(result.failures) + len(result.errors))
    )

    raise SystemExit(0 if result.wasSuccessful() else 1)
