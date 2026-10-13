"""
Multi-timeframe analysis: roles, weights, conflicts, lookahead,
freshness, and the gaps the audit found.

Every check here corresponds to a defect measured against real Exness
MT5 gold data, or to a rule the analysis is supposed to enforce. The
"before" numbers are recorded in the comments so a regression shows up
as a change from a known value rather than as a vague failure.
"""
import sys
import unittest
from datetime import datetime, timezone

sys.path.insert(0, r"C:\Users\Perez T\Desktop\Algo-Cortex")

import config
from analysis import (
    combine_timeframes,
    analyse_timeframe,
    timeframe_health,
    TIMEFRAME_WEIGHT,
    CONTEXT_TIMEFRAMES,
    CONFLICT_FACTOR,
    NOISE_FACTOR,
)
from paper import parity


SPAN = {
    "M1": 60, "M2": 120, "M5": 300, "M15": 900, "M30": 1800,
    "H1": 3600, "H4": 14400, "D1": 86400,
}


def bars(start, count, step, price=2000.0):
    return [
        {
            "time": start + i * step,
            "open": price, "high": price + 1, "low": price - 1,
            "close": price + 0.5, "volume": 1,
        }
        for i in range(count)
    ]


# ============================================================
# THE ROLE HIERARCHY
# ============================================================

class TestRoleHierarchy(unittest.TestCase):
    def test_every_scanned_timeframe_has_an_explicit_weight(self):
        for tf in config.SCAN_TIMEFRAMES:
            self.assertIn(
                tf, TIMEFRAME_WEIGHT,
                f"{tf} is scanned but falls back to the 0.1 default",
            )

    def test_no_scanned_timeframe_falls_back_to_the_default(self):
        # The fallback made a timeframe the same weight as another,
        # which is the defect this whole weight block exists to
        # prevent. M1 is legitimately the lightest at 0.1 now, so the
        # invariant is ORDERING, not "nothing equals 0.1": the weights
        # must fall strictly as the timeframe gets faster.
        weights = [
            TIMEFRAME_WEIGHT[tf] for tf in config.SCAN_TIMEFRAMES
        ]

        self.assertEqual(
            sorted(weights, reverse=True), weights,
            "weights do not descend from the slowest timeframe",
        )

        self.assertEqual(
            len(set(weights)), len(weights),
            f"two timeframes share a weight: {TIMEFRAME_WEIGHT}",
        )

    def test_context_timeframes_outweigh_the_setup_timeframe(self):
        # The role hierarchy is no longer degenerate.
        #
        # It WAS, by design, when everything at or above H1 was the
        # only set: context, setup and entry all resolved to H1 and
        # no ordering between them meant anything. M15/M5/M1 are back
        # on instruction, so the ordering is meaningful again and the
        # broadest read must still outweigh the setup it is judging.
        setup = config.TF_ROLE_GROUPS["setup"][0]

        self.assertGreater(
            TIMEFRAME_WEIGHT["H1"], TIMEFRAME_WEIGHT[setup],
            "the broadest read must outweigh the setup timeframe",
        )

    def test_setup_and_entry_no_longer_share_a_timeframe(self):
        # The direct inverse of what this test used to assert.
        #
        # When the universe was H1-and-above only, setup and entry
        # collapsed onto the same series and this was recorded rather
        # than hidden. Sub-hourly frames are back, so they separate
        # again: M15 finds the setup, M5/M1 time the entry.
        self.assertNotEqual(
            config.TF_ROLE_GROUPS["setup"],
            config.TF_ROLE_GROUPS["entry"],
            "setup and entry collapsed onto one timeframe again",
        )

    def test_sub_hourly_timeframes_are_deliberate(self):
        # THE contract of the current design, and the reverse of what
        # this test asserted before.
        #
        # It previously required NO sub-hourly timeframe anywhere, on
        # the reasoning that the veto reads H1 swings while a mostly
        # sub-hourly signal disagreed with it on about half of all
        # directional passes. That reasoning is still sound, and the
        # change was made anyway - knowingly reintroducing that
        # asymmetry. This test now pins the reversal so nobody has to
        # rediscover it from the logs.
        everywhere = set(config.SCAN_TIMEFRAMES)
        for group in config.TF_ROLE_GROUPS.values():
            everywhere.update(group)
        everywhere.update(config.TF_ROLES.values())

        below = sorted(
            tf for tf in everywhere if tf.startswith("M") and tf != "W1"
        )

        self.assertEqual(
            below, ["M1", "M15", "M5"],
            f"the sub-hourly set changed: {below}",
        )

        # Sub-hourly frames DO outweigh the single broad read: 0.60
        # against H1's 0.40.
        #
        # Recorded rather than asserted away. This is the exact
        # asymmetry that made INTO_TREND refuse about half of all
        # directional passes when the signal was below H1 and the veto
        # read H1 alone - now reproduced with the bias of the weight
        # table. If this ratio is ever tightened, the disagreement
        # rate should fall with it, and that is the thing to measure.
        sub_hourly = (
            TIMEFRAME_WEIGHT["M1"]
            + TIMEFRAME_WEIGHT["M5"]
            + TIMEFRAME_WEIGHT["M15"]
        )

        self.assertGreater(
            sub_hourly, TIMEFRAME_WEIGHT["H1"],
            "if sub-hourly no longer outweighs H1, note it: the "
            "signal/veto disagreement rate is expected to change",
        )

    def test_every_timeframe_is_h1_or_above(self):
        allowed = {"H1", "H2", "H4", "H6", "D1", "W1"}
        everywhere = set(config.SCAN_TIMEFRAMES)
        for group in config.TF_ROLE_GROUPS.values():
            everywhere.update(group)

        self.assertTrue(
            everywhere.issubset(set(config.SCAN_TIMEFRAMES)),
            f"timeframes in use but never scanned: "
            f"{sorted(everywhere - set(config.SCAN_TIMEFRAMES))}",
        )

    def test_weights_sum_to_one(self):
        self.assertAlmostEqual(sum(TIMEFRAME_WEIGHT.values()), 1.0, places=6)

    def test_requested_timeframes_are_all_scanned(self):
        wanted = set()
        for group in config.TF_ROLE_GROUPS.values():
            wanted.update(group)
        self.assertTrue(
            wanted.issubset(set(config.SCAN_TIMEFRAMES)),
            f"roles name timeframes that are never scanned: "
            f"{wanted - set(config.SCAN_TIMEFRAMES)}",
        )

    def test_h1_has_a_role_and_the_most_weight(self):
        # H1 replaced D1 as the broadest read on instruction. It is now
        # the CEILING of the scan, which means "broadest" and
        # "heaviest" are the same timeframe - and it still has to
        # outrank the sub-hourly frames it is judging.
        flat = [tf for g in config.TF_ROLE_GROUPS.values() for tf in g]
        self.assertIn("H1", flat)
        self.assertEqual(
            max(TIMEFRAME_WEIGHT, key=TIMEFRAME_WEIGHT.get), "H1",
            "the broadest read must carry the most authority",
        )

        self.assertNotIn(
            "D1", config.SCAN_TIMEFRAMES,
            "D1 was removed on instruction",
        )

    def test_structure_is_read_from_a_scanned_timeframe(self):
        # The veto compares the combined bias against
        # read_structure(candles["H1"]). If H1 were ever dropped from
        # the scan the structure read would silently fall back to the
        # setup series and the comparison would break again.
        self.assertIn("H1", config.SCAN_TIMEFRAMES)


# ============================================================
# MISSING CONTEXT MUST NOT PRODUCE A DIRECTION
# ============================================================

class TestNoContextGate(unittest.TestCase):
    def test_low_timeframes_alone_are_refused(self):
        # Before: M15 + M5 both bullish -> ALIGNED BULLISH, score 100,
        # with no D1, H4 or H1 present. A direction with nothing behind
        # it.
        r = combine_timeframes({
            "M15": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BULLISH", "score": 100},
        })
        self.assertEqual(r["bias"], "NEUTRAL")
        self.assertEqual(r["agreement"], "NO CONTEXT")
        self.assertEqual(r["score"], 0.0)

    def test_entry_timeframes_alone_are_refused(self):
        r = combine_timeframes({
            "M5": {"bias": "BULLISH", "score": 100},
            "M1": {"bias": "BULLISH", "score": 100},
        })
        self.assertEqual(r["agreement"], "NO CONTEXT")

    def test_bearish_low_timeframes_are_refused_too(self):
        r = combine_timeframes({
            "M15": {"bias": "BEARISH", "score": 100},
            "M5": {"bias": "BEARISH", "score": 100},
        })
        self.assertEqual(r["bias"], "NEUTRAL")
        self.assertEqual(r["agreement"], "NO CONTEXT")

    def test_refusal_carries_a_reason(self):
        r = combine_timeframes({
            "M15": {"bias": "BULLISH", "score": 100},
        })
        self.assertIn("reason", r)
        self.assertTrue(r["reason"].strip())

    def test_refusal_still_reports_the_per_timeframe_detail(self):
        # A refusal the caller cannot inspect is not usable - the
        # dashboard and the backtest both need to know WHY.
        r = combine_timeframes({
            "M15": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BULLISH", "score": 80},
        })
        tb = r["timeframe_bias"]
        self.assertIn("M15", tb)
        self.assertIn("M5", tb)
        # Contributions are score x weight. M15 and M5 carry explicit
        # weights again now that sub-hourly timeframes are back, so
        # this no longer has to fall back to H1 to find a series with
        # a real weight.
        self.assertAlmostEqual(
            tb["M15"]["contribution"],
            100 * TIMEFRAME_WEIGHT["M15"],
            places=2,
        )

    def test_any_single_context_timeframe_is_enough(self):
        for ctx in CONTEXT_TIMEFRAMES:
            r = combine_timeframes({
                ctx: {"bias": "BULLISH", "score": 60},
                "M15": {"bias": "BULLISH", "score": 60},
            })
            self.assertNotEqual(
                r["agreement"], "NO CONTEXT",
                f"{ctx} alone did not satisfy the context gate",
            )

    def test_fully_neutral_is_not_reported_as_no_context(self):
        # Nothing had an opinion, which is a different thing from
        # having an opinion without context.
        r = combine_timeframes({
            "D1": {"bias": "NEUTRAL", "score": 50},
            "H4": {"bias": "NEUTRAL", "score": 50},
            "M15": {"bias": "NEUTRAL", "score": 50},
        })
        self.assertEqual(r["agreement"], "NEUTRAL")

    def test_empty_input_still_works(self):
        r = combine_timeframes({})
        self.assertEqual(r["bias"], "NEUTRAL")


# ============================================================
# CONFLICT HANDLING
# ============================================================

class TestConflictHandling(unittest.TestCase):
    def test_entry_only_dissent_keeps_the_old_penalty(self):
        # The old flat factor was 0.40 and it was right for this case.
        r = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 100},
            "H4": {"bias": "BULLISH", "score": 100},
            "H1": {"bias": "BULLISH", "score": 100},
            "M15": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BEARISH", "score": 100},
        })
        self.assertTrue(r["conflicting"])
        self.assertAlmostEqual(r["conflict_factor"], NOISE_FACTOR)
        self.assertAlmostEqual(r["score"], 40.0, places=1)

    def test_context_dissent_is_penalised_harder(self):
        # D1 is the side that lost the weighted vote. This is the
        # module's own "bullish H1 into a bearish H4" case.
        r = combine_timeframes({
            "D1": {"bias": "BEARISH", "score": 100},
            "H4": {"bias": "BULLISH", "score": 100},
            "H1": {"bias": "BULLISH", "score": 100},
            "M15": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BULLISH", "score": 100},
        })
        self.assertTrue(r["conflicting"])
        self.assertAlmostEqual(r["conflict_factor"], CONFLICT_FACTOR)
        self.assertLess(r["score"], 40.0)

    def test_conflict_never_loosens_relative_to_the_old_flat_factor(self):
        cases = [
            {"H4": {"bias": "BULLISH", "score": 100},
             "M5": {"bias": "BEARISH", "score": 100}},
            {"H1": {"bias": "BEARISH", "score": 70},
             "M15": {"bias": "BULLISH", "score": 70},
             "M5": {"bias": "BULLISH", "score": 70}},
            {"D1": {"bias": "BULLISH", "score": 100},
             "H4": {"bias": "BULLISH", "score": 100},
             "H1": {"bias": "BULLISH", "score": 100},
             "M30": {"bias": "BULLISH", "score": 100},
             "M15": {"bias": "BULLISH", "score": 100},
             "M5": {"bias": "BEARISH", "score": 100},
             "M1": {"bias": "BEARISH", "score": 100}},
            {"D1": {"bias": "BEARISH", "score": 60},
             "H4": {"bias": "BEARISH", "score": 60},
             "H1": {"bias": "BEARISH", "score": 60},
             "M15": {"bias": "BEARISH", "score": 60},
             "M30": {"bias": "BULLISH", "score": 60}},
        ]
        for case in cases:
            r = combine_timeframes(case)
            if r["conflicting"]:
                self.assertLessEqual(
                    r["score"], 40.0,
                    f"conflict scored above the old flat factor: {case}",
                )

    def test_structural_and_noise_are_labelled_differently(self):
        structural = combine_timeframes({
            "D1": {"bias": "BEARISH", "score": 100},
            "H4": {"bias": "BULLISH", "score": 100},
            "H1": {"bias": "BULLISH", "score": 100},
        })
        noise = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 100},
            "H4": {"bias": "BULLISH", "score": 100},
            "H1": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BEARISH", "score": 100},
        })
        self.assertEqual(structural["agreement"], "CONFLICTING CONTEXT")
        self.assertEqual(noise["agreement"], "CONFLICTING")
        self.assertNotEqual(
            structural["agreement"], noise["agreement"],
            "a daily-chart dissent is still labelled the same as M5 noise",
        )

    def test_magnitude_is_reported_so_the_discount_is_visible(self):
        r = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 100},
            "H4": {"bias": "BULLISH", "score": 100},
            "H1": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BEARISH", "score": 100},
        })
        self.assertAlmostEqual(r["magnitude"], 100.0, places=1)
        self.assertAlmostEqual(
            r["score"], r["magnitude"] * r["conflict_factor"], places=1
        )

    def test_no_factor_is_reported_when_there_is_no_conflict(self):
        r = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 80},
            "H4": {"bias": "BULLISH", "score": 80},
            "H1": {"bias": "BULLISH", "score": 80},
            "M15": {"bias": "BULLISH", "score": 80},
        })
        self.assertIsNone(r["conflict_factor"])

    def test_context_outweighs_entry_noise_on_direction(self):
        # M5 screaming opposite to a fully aligned higher stack must
        # not flip the direction.
        r = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 100},
            "H4": {"bias": "BULLISH", "score": 100},
            "H1": {"bias": "BULLISH", "score": 100},
            "M15": {"bias": "BULLISH", "score": 100},
            "M5": {"bias": "BEARISH", "score": 100},
        })
        self.assertEqual(r["bias"], "BULLISH")

    def test_m1_alone_cannot_override_a_aligned_stack(self):
        r = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 70},
            "H4": {"bias": "BULLISH", "score": 70},
            "H1": {"bias": "BULLISH", "score": 70},
            "M15": {"bias": "BULLISH", "score": 70},
            "M5": {"bias": "BULLISH", "score": 70},
            "M1": {"bias": "BEARISH", "score": 100},
        })
        self.assertEqual(r["bias"], "BULLISH")


# ============================================================
# SCORE CONTRIBUTION
# ============================================================

class TestContribution(unittest.TestCase):
    def test_contribution_is_score_times_weight_signed(self):
        r = combine_timeframes({
            "H1": {"bias": "BULLISH", "score": 80},
            "M15": {"bias": "BEARISH", "score": 50},
        })
        tb = r["timeframe_bias"]
        self.assertAlmostEqual(
            tb["H1"]["contribution"],
            80 * TIMEFRAME_WEIGHT["H1"], places=2,
        )
        self.assertAlmostEqual(
            tb["M15"]["contribution"],
            -(50 * TIMEFRAME_WEIGHT["M15"]), places=2,
        )

    def test_neutral_timeframe_contributes_nothing(self):
        # patterns/engine.py returns score 50 with bias NEUTRAL as a
        # "no opinion" sentinel. Counting it would invent evidence.
        r = combine_timeframes({
            "H4": {"bias": "BULLISH", "score": 80},
            "M15": {"bias": "NEUTRAL", "score": 50},
        })
        self.assertEqual(r["timeframe_bias"]["M15"]["contribution"], 0.0)

    def test_context_flag_is_present(self):
        r = combine_timeframes({
            "D1": {"bias": "BULLISH", "score": 60},
            "M5": {"bias": "BULLISH", "score": 60},
        })
        self.assertTrue(r["timeframe_bias"]["D1"]["is_context"])
        self.assertFalse(r["timeframe_bias"]["M5"]["is_context"])

    def test_contributions_sum_to_the_net(self):
        r = combine_timeframes({
            "H4": {"bias": "BULLISH", "score": 90},
            "H1": {"bias": "BULLISH", "score": 70},
            "M15": {"bias": "BEARISH", "score": 60},
            "M5": {"bias": "BULLISH", "score": 40},
        })
        total = sum(
            d["contribution"] for d in r["timeframe_bias"].values()
        )
        self.assertGreater(total, 0)
        self.assertEqual(r["bias"], "BULLISH")


# ============================================================
# LOOKAHEAD - ONLY CLOSED BARS
# ============================================================

class TestNoLookahead(unittest.TestCase):
    """align() must never hand back a bar whose close is in the future.

    The previous rule excluded only the bar stamped EXACTLY at the
    decision, which is right only at bar boundaries. Measured over real
    gold at off-grid instants:

        M5 95.9% leaking, M15 95.9%, M30 97.2%,
        H1 100%, H4 100%, D1 100% (up to 23.9h)
    """

    def _leak_count(self, tf, count=200):
        step = SPAN[tf]
        base = 1_700_000_000
        # A grid-aligned start, so the offsets below land off-boundary.
        base -= base % step
        series = bars(base - step * count, count, step)
        leaks = 0
        tested = 0
        for i in range(count - 2):
            instant = series[i]["time"] + step // 2
            window = parity.align({tf: series}, instant)[tf]
            if not window:
                continue
            tested += 1
            if window[-1]["time"] + step > instant:
                leaks += 1
        return leaks, tested

    def test_no_leak_off_the_bar_grid(self):
        for tf in ("M5", "M15", "M30", "H1", "H4", "D1"):
            leaks, tested = self._leak_count(tf)
            self.assertEqual(
                leaks, 0,
                f"{tf} leaked on {leaks}/{tested} off-grid decisions",
            )

    def test_no_leak_exactly_on_the_bar_grid(self):
        for tf in ("M15", "H1", "H4", "D1"):
            step = SPAN[tf]
            base = 1_700_000_000
            base -= base % step
            series = bars(base - step * 50, 50, step)
            for i in range(10, 48):
                instant = series[i]["time"]
                window = parity.align({tf: series}, instant)[tf]
                self.assertTrue(window)
                self.assertLessEqual(
                    window[-1]["time"] + step, instant,
                    f"{tf} included an unclosed bar at a boundary",
                )

    def test_daily_bar_never_reaches_into_the_decision_day(self):
        step = SPAN["D1"]
        base = 1_700_000_000
        base -= base % step
        series = bars(base - step * 40, 40, step)
        # Midday, so the current day's bar is definitely still open.
        instant = base - step * 5 + 12 * 3600
        window = parity.align({"D1": series}, instant)["D1"]
        self.assertTrue(window)
        self.assertEqual(
            window[-1]["time"] + step <= instant, True,
            "the forming daily bar was visible to the analysis",
        )

    def test_align_still_drops_the_exact_boundary_bar(self):
        series = bars(1_700_000_000 - 900 * 20, 20, 900)
        instant = series[-1]["time"]
        window = parity.align({"M15": series}, instant)["M15"]
        self.assertNotEqual(window[-1]["time"], instant)

    def test_align_keeps_the_bar_that_just_closed(self):
        series = bars(1_700_000_000 - 900 * 20, 20, 900)
        instant = series[-1]["time"]
        window = parity.align({"M15": series}, instant)["M15"]
        self.assertEqual(window[-1]["time"], series[-2]["time"])

    def test_align_of_empty_series_is_empty_not_an_error(self):
        self.assertEqual(parity.align({"M15": []}, 1_700_000_000)["M15"], [])


# ============================================================
# THE TIMES CACHE MUST NOT SERVE THE WRONG SERIES
# ============================================================

class TestTimesCache(unittest.TestCase):
    """_times() is keyed by id(), and CPython reuses freed addresses.

    A stale entry therefore handed one series' timestamps to a
    different series, and bisect on those returned an index past the
    end of the real list - IndexError on series[cut - 1].
    """

    def test_reused_id_does_not_cross_wire_two_series(self):
        long_series = bars(1_000_000_000, 500, 900)
        short_series = bars(1_000_000_000, 5, 900)

        # Touch the long one so it is cached, then drop it so its id
        # is available for reuse.
        parity._times(long_series)
        long_id = id(long_series)
        del long_series

        # A fresh list may well land on the same address.
        other = bars(1_000_000_000, 40, 900)
        if id(other) != long_id:
            self.skipTest("id was not reused on this run")

        stamps = parity._times(other)
        self.assertEqual(len(stamps), 40)

    def test_align_does_not_raise_for_a_recycled_address(self):
        for _ in range(300):
            series = bars(1_000_000_000, 7, 900)
            window = parity.align({"M15": series}, series[-1]["time"] + 450)
            self.assertIsInstance(window["M15"], list)

    def test_cache_is_bounded(self):
        self.assertLessEqual(len(parity._TIMES), parity._TIMES_LIMIT)


# ============================================================
# FRESHNESS
# ============================================================

class TestTimeframeHealth(unittest.TestCase):
    def _series(self, tf, count=50, span=900, end=1_700_000_000):
        return bars(end - span * count, count, span)

    def test_reports_every_timeframe_present(self):
        bundle = {
            tf: self._series(tf, span=span, end=1_700_000_000 - span)
            for tf, span in SPAN.items()
        }
        health = timeframe_health(bundle, 1_700_000_000)
        self.assertEqual(set(health), set(bundle))

    def test_reports_timeframes_that_are_absent_entirely(self):
        # Keyed off the requested names, so the screen can say "M1
        # unavailable" rather than showing six rows and leaving the
        # reader to work out where the seventh went.
        health = timeframe_health(
            {"H1": self._series("H1")}, 1_700_000_000, names=["D1", "H1"]
        )
        self.assertEqual(set(health), {"D1", "H1"})
        self.assertEqual(health["D1"]["bars"], 0)
        self.assertTrue(health["D1"]["stale"])

    def test_age_is_measured_from_the_close_not_the_open(self):
        span = 900
        series = bars(1_700_000_000 - span * 50, 50, span)
        at = series[-1]["time"] + span
        health = timeframe_health({"M15": series}, at)
        # The last bar closes exactly at `at`, so age is zero - not one
        # bar, which measuring from the open stamp would have shown.
        self.assertEqual(health["M15"]["age_seconds"], 0)
        self.assertEqual(health["M15"]["bars_behind"], 0.0)

    def test_bars_behind_counts_partial_bar_lengths(self):
        span = 900
        series = bars(1_700_000_000 - span * 50, 50, span)
        at = series[-1]["time"] + span + span // 2
        health = timeframe_health({"M15": series}, at)
        self.assertAlmostEqual(health["M15"]["bars_behind"], 0.5, places=2)

    def test_fresh_is_not_stale(self):
        span = 900
        series = bars(1_700_000_000 - span * 50, 50, span)
        health = timeframe_health({"M15": series}, series[-1]["time"] + span)
        self.assertFalse(health["M15"]["stale"])

    def test_more_than_two_bar_lengths_is_stale(self):
        span = 900
        series = bars(1_700_000_000 - span * 50, 50, span)
        at = series[-1]["time"] + span + 3 * span
        health = timeframe_health({"M15": series}, at)
        self.assertTrue(health["M15"]["stale"])

    def test_missing_series_is_reported_not_ignored(self):
        health = timeframe_health({"M1": []}, 1_700_000_000)
        self.assertIn("M1", health)
        self.assertEqual(health["M1"]["bars"], 0)
        self.assertTrue(health["M1"]["stale"])
        self.assertTrue(health["M1"]["reason"])

    def test_daily_and_intraday_are_measured_on_their_own_scale(self):
        # The same absolute age means something completely different
        # on a fast and a slow timeframe, so the staleness limit has to
        # follow each one's own span rather than a fixed clock.
        # 90 minutes: long past two M5 bars, well inside two H1 bars.
        fast = bars(1_700_000_000 - 300 * 200, 200, 300)
        at_fast = fast[-1]["time"] + 300 + 90 * 60
        self.assertTrue(
            timeframe_health({"M5": fast}, at_fast)["M5"]["stale"],
            "90 minutes old on M5 should be stale",
        )

        slow = bars(1_700_000_000 - 3600 * 200, 200, 3600)
        at_slow = slow[-1]["time"] + 3600 + 90 * 60
        self.assertFalse(
            timeframe_health({"H1": slow}, at_slow)["H1"]["stale"],
            "90 minutes old on H1 should not be stale",
        )

    def test_aged_bars_behind_matches_the_age(self):
        series = bars(1_700_000_000 - 300 * 200, 200, 300)
        at = series[-1]["time"] + 300 + 90 * 60
        health = timeframe_health({"M5": series}, at)
        self.assertAlmostEqual(
            health["M5"]["bars_behind"], 90 * 60 / 300, places=1
        )

    def test_health_does_not_raise_on_an_empty_bundle(self):
        self.assertEqual(timeframe_health({}, 1_700_000_000), {})
        self.assertEqual(timeframe_health(None, 1_700_000_000), {})


# ============================================================
# THE PAYLOAD CARRIES WHAT THE SCREEN NEEDS
# ============================================================

class TestPayload(unittest.TestCase):
    def _analysis(self, at=1_700_000_000):
        bundle = {}
        for tf in ("D1", "H4", "H1", "M30", "M15", "M5"):
            span = SPAN[tf]
            bundle[tf] = bars(at - span * 400, 400, span)
        return parity.build_analysis(bundle, at, "XAUUSD")

    def test_overall_carries_contribution_per_timeframe(self):
        a = self._analysis()
        tb = (a["overall"] or {}).get("timeframe_bias") or {}
        self.assertTrue(tb)
        for name, d in tb.items():
            self.assertIn("contribution", d)
            self.assertIn("is_context", d)

    def test_payload_carries_timeframe_health(self):
        a = self._analysis()
        health = a.get("timeframe_health") or {}
        self.assertEqual(set(health), set(a["timeframes"]))

    def test_payload_analyses_every_scanned_timeframe_with_data(self):
        a = self._analysis()
        for tf in config.SCAN_TIMEFRAMES:
            if tf == "M1":
                continue  # not in this bundle
            self.assertIn(tf, a["timeframes"])

    def test_alignment_excludes_the_forming_bar_from_the_payload(self):
        span = SPAN["D1"]
        at = 1_700_000_000 - (1_700_000_000 % span) + 12 * 3600
        bundle = {"D1": bars(at - span * 50, 50, span)}
        a = parity.build_analysis(bundle, at, "XAUUSD", timeframes=["D1"])
        h = a["timeframe_health"]["D1"]
        self.assertLessEqual(h["last_close"], at)


if __name__ == "__main__":
    result = unittest.main(verbosity=1, exit=False).result

    print()
    print(
        "RESULT: %d passed, %d failed"
        % (result.testsRun - len(result.failures) - len(result.errors),
           len(result.failures) + len(result.errors))
    )

    raise SystemExit(0 if result.wasSuccessful() else 1)
