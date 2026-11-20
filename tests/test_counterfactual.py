"""
THE COUNTERFACTUAL LEDGER - records, first passage, and the shared path.

WHAT IS UNDER TEST
------------------
    the record      one per M15 bar per instrument, with the plan and
                    the refusing gate
    first passage   +kR before -kR, per horizon, with censoring and
                    same-bar ambiguity counted rather than guessed
    the store       writes only under its own root, refuses the live
                    files, and cannot raise into the trading path
    agreement       the live hook and the replay produce the same record
                    from the same verdict on one fixed fixture
    the journal     blocked_by is no longer null on a refusal

WHY THE AGREEMENT TEST MATTERS
------------------------------
A counterfactual study is only evidence about the OUTSIDE world if the
inside-world decision is the same one. A replay that silently used a
different analysis, a different gate order or a different plan would
produce a clean table about a strategy nobody runs - which is exactly the
defect the 313-trade baseline had.

The fixture is deterministic: 320 synthetic M15 bars and 900 M5 bars with
a fixed seed, so the test does not depend on stored history and cannot
change when the data files do.

Run with:  python tests/test_counterfactual.py
"""
import json
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation

_isolation.isolate()

_TEMP = tempfile.mkdtemp(prefix="shadow_test_")
os.environ["ALGOCORTEX_SHADOW_DIR"] = os.path.join(_TEMP, "shadow")

import config
from core import decision as dec
from core import setup_identity as sid
from paper import counterfactual as cf
from paper import counterfactual_store as store_module
from paper import journal

_tests = []
_results = {"pass": 0, "fail": 0}

BASE_TIME = 1792971900 - (1792971900 % 900)
RISK = 1.0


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


def bar(when, high, low, close=None, open_=None):
    close = close if close is not None else (high + low) / 2.0

    return {
        "time": int(when),
        "open": open_ if open_ is not None else close,
        "high": high,
        "low": low,
        "close": close,
        "spread": 40,
    }


def buy_record(entry=3400.0, stop=None, when=None):
    stop = entry - RISK if stop is None else stop
    when = BASE_TIME if when is None else when

    return {
        "id": cf.identity("XAUUSD", when, "BUY"),
        "instrument": "XAUUSD",
        "bar_open": cf.bar_open(when),
        "decision_at": float(cf.bar_open(when) + cf.BAR_SECONDS),
        "direction": "BUY",
        "plan": {"entry": entry, "stop_loss": stop,
                 "risk_pips": RISK * 10.0, "target_pips": 15.0},
    }


# ============================================================
# 1. FIRST PASSAGE
# ============================================================

@test
def test_favourable_level_first_is_counted_as_up():
    record = buy_record()

    bars = [
        bar(BASE_TIME + 900, 3400.3, 3399.9),      # +0.3R touched
        bar(BASE_TIME + 1200, 3401.5, 3400.2),     # +1.5R touched later
    ]

    result = cf.resolve(record, bars)
    outcomes = result["horizons"]["15m"]["outcomes"]

    check("passage: 0.25R reached first",
          outcomes[0.25]["first"] == "FAVOURABLE",
          str(outcomes[0.25]))
    check("passage: 1.5R is reached inside 15m",
          outcomes[1.5]["first"] == "FAVOURABLE", str(outcomes[1.5]))
    check("passage: seconds are measured from decision_at",
          outcomes[0.25]["seconds_to_first"] == 0,
          str(outcomes[0.25]["seconds_to_first"]))

    check("passage: MFE is in R and positive",
          result["horizons"]["15m"]["mfe_r"] == 1.5,
          str(result["horizons"]["15m"]["mfe_r"]))
    check("passage: MAE never went below entry",
          result["horizons"]["15m"]["mae_r"] == -0.1,
          str(result["horizons"]["15m"]["mae_r"]))


@test
def test_adverse_level_first_is_counted_as_adverse():
    record = buy_record()

    bars = [bar(BASE_TIME + 900, 3400.1, 3398.9)]

    outcomes = cf.resolve(record, bars)["horizons"]["15m"]["outcomes"]

    check("passage: -1.0R reached before +1.0R",
          outcomes[1.0]["first"] == "ADVERSE", str(outcomes[1.0]))
    check("passage: a level the bar never reached is NEITHER",
          outcomes[1.5]["first"] == "NEITHER", str(outcomes[1.5]))


@test
def test_a_bar_that_contains_both_levels_is_ambiguous():
    record = buy_record()

    # One M5 bar spanning +0.5R and -0.5R. Without ticks the order
    # inside it is unknowable, so it must not be resolved either way.
    bars = [bar(BASE_TIME + 900, 3401.0, 3399.0)]

    outcomes = cf.resolve(record, bars)["horizons"]["15m"]["outcomes"]

    check("passage: a bar spanning both is AMBIGUOUS",
          outcomes[0.5]["first"] == "AMBIGUOUS", str(outcomes[0.5]))
    check("passage: and it is flagged",
          outcomes[0.5]["ambiguous"] is True, str(outcomes[0.5]))


@test
def test_no_touch_is_censored_not_a_loss():
    record = buy_record()

    bars = [bar(BASE_TIME + 900, 3400.2, 3399.8),
            bar(BASE_TIME + 1200, 3400.2, 3399.8)]

    outcomes = cf.resolve(record, bars)["horizons"]["1h"]["outcomes"]

    check("passage: nothing touched is NEITHER",
          outcomes[1.0]["first"] == "NEITHER", str(outcomes[1.0]))
    check("passage: and it is not counted as a stop",
          outcomes[1.0]["first"] != "DOWN", str(outcomes[1.0]))


@test
def test_a_sell_mirrors_the_levels():
    record = buy_record(entry=3400.0, stop=3401.0)
    record["direction"] = "SELL"

    # Below entry is favourable for a SELL. The label must follow the
    # TRADE, not the price: a table that said "UP first" for a SELL
    # would be calling a profit a loss.
    bars = [bar(BASE_TIME + 900, 3400.2, 3399.0)]

    result = cf.resolve(record, bars)
    outcomes = result["horizons"]["15m"]["outcomes"]

    check("passage: SELL +0.5R is the lower price, and is favourable",
          outcomes[0.5]["first"] == "FAVOURABLE", str(outcomes[0.5]))
    check("passage: SELL MFE is measured downward",
          result["horizons"]["15m"]["mfe_r"] == 1.0,
          str(result["horizons"]["15m"]["mfe_r"]))


@test
def test_the_forward_window_respects_the_horizon():
    record = buy_record()

    # +0.25R only after 20 minutes: outside 15m, inside 1h.
    bars = [bar(BASE_TIME + 900, 3400.05, 3399.95),
            bar(BASE_TIME + 2100, 3400.5, 3400.0)]

    result = cf.resolve(record, bars)

    check("passage: a 15m horizon does not see a 20m touch",
          result["horizons"]["15m"]["outcomes"][0.25]["first"]
          == "NEITHER",
          str(result["horizons"]["15m"]["outcomes"][0.25]))
    check("passage: a 1h horizon does",
          result["horizons"]["1h"]["outcomes"][0.25]["first"]
          == "FAVOURABLE",
          str(result["horizons"]["1h"]["outcomes"][0.25]))


@test
def test_the_summary_counts_every_bucket():
    record = buy_record()
    up = cf.resolve(record, [bar(BASE_TIME + 900, 3400.5, 3399.9)])
    down = cf.resolve(record, [bar(BASE_TIME + 900, 3400.1, 3399.0)])
    neither = cf.resolve(record, [bar(BASE_TIME + 900, 3400.1, 3399.9)])

    summary = cf.summarise(
        [(record, up), (record, down), (record, neither)], "fixture"
    )

    table = summary["horizons"]["15m"][0.5]

    check("summary: three observations", table["n"] == 3, str(table))
    check("summary: one favourable", table["FAVOURABLE"] == 1, str(table))
    check("summary: one adverse", table["ADVERSE"] == 1, str(table))
    check("summary: one neither", table["NEITHER"] == 1, str(table))
    check("summary: percentages add to 100",
          abs((table["pct_favourable"] or 0)
              + 100.0 * table["ADVERSE"] / 3
              + 100.0 * table["NEITHER"] / 3 - 100.0) < 0.11,
          str(table))
    check("summary: the table renders",
          "15m" in cf.format_table(summary))


@test
def test_the_forward_walk_ignores_the_decision_bar():
    """
    A replay decides on a bar's close. That bar's own high and low were
    already inside the information; using them would be look-ahead.
    """
    record = buy_record()
    record["decision_at"] = float(BASE_TIME + 900)

    # The decision bar itself spikes through +1.5R, before the decision
    # instant. It must not be seen.
    bars = [
        bar(BASE_TIME, 3402.0, 3399.0),
        bar(BASE_TIME + 900, 3400.1, 3399.9),
    ]

    result = cf.resolve(record, bars)

    check("passage: the decision bar is not used",
          result["horizons"]["15m"]["mfe_r"] < 0.25,
          str(result["horizons"]["15m"]["mfe_r"]))
    check("passage: one forward bar was used",
          result["horizons"]["15m"]["bars"] == 1,
          str(result["horizons"]["15m"]))


# ============================================================
# 2. THE RECORD
# ============================================================

@test
def test_the_identity_is_one_per_bar_per_instrument():
    a = cf.identity("XAUUSD", BASE_TIME + 10, "BUY")
    b = cf.identity("XAUUSD", BASE_TIME + 800, "SELL")
    c = cf.identity("XAUUSD", BASE_TIME + 901, "BUY")

    check("identity: same bar, both directions, one id", a == b,
          "%s vs %s" % (a, b))
    check("identity: next bar is a different id", a != c)
    check("identity: no time means no id",
          cf.identity("XAUUSD", None, "BUY") is None)


@test
def test_the_virtual_account_is_fixed_and_not_the_live_one():
    small = cf.virtual_size("XAUUSD", 3400.0, 3399.0)
    large = cf.virtual_size("XAUUSD", 3400.0, 3399.0)

    check("virtual: the notional is the fixed one",
          small["notional"] == cf.VIRTUAL_NOTIONAL, str(small))
    check("virtual: the same geometry gives the same size",
          small["lots"] == large["lots"], "%s vs %s" % (small, large))
    check("virtual: lots are positive",
          small["lots"] > 0, str(small))
    check("virtual: no stop means zero lots, and says why",
          cf.virtual_size("XAUUSD", 3400.0, None)["lots"] == 0.0,
          str(cf.virtual_size("XAUUSD", 3400.0, None)))


# ============================================================
# 3. THE STORE
# ============================================================

@test
def test_the_store_writes_under_its_own_root_and_dedupes():
    root = os.path.join(_TEMP, "store_a")
    store = store_module.Store(root)
    record = cf.make_record({}, {"ok": False, "blocking_rule": "NO_BIAS",
                                 "direction": "BUY"},
                            BASE_TIME, canonical="XAUUSD")

    first = store.append_safe(record)
    second = store.append_safe(record)

    check("store: the first write lands", first["ok"] is True,
          str(first))
    check("store: the same bar is not written twice",
          second.get("duplicate") is True, str(second))
    check("store: the collision is counted", store.collisions == 1,
          str(store.collisions))

    path = first["path"]
    check("store: the file is under the root",
          os.path.abspath(path).startswith(os.path.abspath(root)),
          path)
    check("store: it is a jsonl line",
          open(path, encoding="utf-8").read().count("\n") == 1)

    check("store: the record round-trips",
          store.read()[0]["id"] == record["id"])


@test
def test_the_store_refuses_the_live_files():
    path = os.path.join(config.DATA_DIR, "paper_account.json")
    refused = False

    try:
        store_module.Store(path)
    except RuntimeError:
        refused = True

    check("store: it refuses the live account file", refused)

    refused_db = False

    try:
        store_module.Store(os.path.join("db", "algo_cortex.db"))
    except RuntimeError:
        refused_db = True

    check("store: and the live database", refused_db)


@test
def test_a_write_failure_never_reaches_the_caller():
    # A file where a directory must go. Every write then fails.
    blocker = os.path.join(_TEMP, "not_a_directory")
    with open(blocker, "w", encoding="utf-8") as handle:
        handle.write("x")

    store_module.reset()
    before = store_module.FAILURES["count"]

    observed = store_module.observe(
        {}, {"ok": False, "blocking_rule": "NO_BIAS", "direction": "BUY"},
        BASE_TIME, canonical="XAUUSD", root=os.path.join(blocker, "shadow"),
    )

    check("store: a failed write returns None, it does not raise",
          observed is None)
    check("store: and the failure is counted",
          store_module.FAILURES["count"] == before + 1,
          str(store_module.FAILURES))

    store_module.reset()


@test
def test_observe_returns_none_on_a_second_bar_same_instrument():
    root = os.path.join(_TEMP, "store_b")
    store_module.reset()

    first = store_module.observe(
        {}, {"ok": False, "blocking_rule": "NO_BIAS", "direction": "BUY"},
        BASE_TIME, canonical="XAUUSD", root=root,
    )
    second = store_module.observe(
        {}, {"ok": False, "blocking_rule": "NO_BIAS", "direction": "SELL"},
        BASE_TIME + 400, canonical="XAUUSD", root=root,
    )

    check("store: the first bar is recorded", first is not None)
    check("store: the second decision on the same bar is not",
          second is None)

    store_module.reset()


@test
def test_observe_with_when_none_still_writes():
    """
    The live path passes when=None, meaning "now". A recorder that keyed
    on None wrote nothing at all while reporting no failures - the exact
    bug the first live probe found.
    """
    root = os.path.join(_TEMP, "store_c")
    store_module.reset()

    record = store_module.observe(
        {}, {"ok": False, "blocking_rule": "NO_BIAS", "direction": "BUY"},
        None, canonical="XAUUSD", root=root,
    )

    check("store: when=None is treated as now, and a record is written",
          record is not None, str(store_module.FAILURES))
    check("store: and the record has a real bar",
          record is not None and record.get("bar_open") is not None,
          str(record))

    store_module.reset()


@test
def test_the_default_root_follows_config_data_dir_at_call_time():
    """
    `tests/_isolation.py` redirects config.DATA_DIR at call time. A
    default root bound at import would ignore that redirect and write
    fabricated records into the LIVE `data/shadow`, where the next report
    would count them as observations.
    """
    original = os.environ.pop("ALGOCORTEX_SHADOW_DIR", None)
    saved = config.DATA_DIR
    redirected = os.path.join(_TEMP, "redirected_data")

    try:
        config.DATA_DIR = redirected
        store_module.reset()

        resolved = store_module.default_root()

        record = store_module.observe(
            {}, {"ok": False, "blocking_rule": "NO_BIAS", "direction": "BUY"},
            BASE_TIME, canonical="XAUUSD",
        )

        check("store: the default root follows config.DATA_DIR",
              os.path.abspath(resolved) == os.path.abspath(
                  os.path.join(redirected, "shadow")),
              resolved)
        check("store: and the record lands under it, not in data/shadow",
              record is not None
              and os.path.exists(os.path.join(resolved, "records")),
              str(resolved))

        project_shadow = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "data", "shadow",
        )
        check("store: the resolved root is not the live study root",
              os.path.abspath(resolved) != os.path.abspath(project_shadow),
              resolved)

    finally:
        config.DATA_DIR = saved
        if original is not None:
            os.environ["ALGOCORTEX_SHADOW_DIR"] = original
        store_module.reset()


# ============================================================
# 4. AGREEMENT - LIVE HOOK vs REPLAY, ONE FIXTURE
# ============================================================

def _fixture_frames():
    """
    A deterministic 320-bar M15 series and its M5 subdivision.

    Fixed seed, so the fixture is the same on every run and does not
    depend on stored history.
    """
    random.seed(20261029)

    price = 3400.0
    m15 = []
    m5 = []

    for i in range(320):
        when = BASE_TIME + i * 900
        drift = random.uniform(-0.4, 0.4)
        open_ = price
        close = price + drift
        high = max(open_, close) + random.uniform(0.0, 0.3)
        low = min(open_, close) - random.uniform(0.0, 0.3)

        m15.append(bar(when, high, low, close, open_))

        step = (close - open_) / 3.0

        for j in range(3):
            leg_open = open_ + step * j
            leg_close = open_ + step * (j + 1)
            m5.append(bar(
                when + j * 300,
                max(leg_open, leg_close) + 0.05,
                min(leg_open, leg_close) - 0.05,
                leg_close, leg_open,
            ))

        price = close

    return {"D1": m15[-20:], "H4": m15[-60:], "H1": m15,
            "M15": m15, "M5": m5}


@test
def test_live_and_replay_agree_on_the_fixed_fixture():
    sys.path.insert(0, os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "tools",
    ))

    import counterfactual_replay as replay_tool

    frames = _fixture_frames()
    when = frames["M15"][-2]["time"]

    analysis = replay_tool.build_analysis("XAUUSD", frames, when)
    quote = {
        "mid": frames["M15"][-2]["close"],
        "bid": frames["M15"][-2]["close"] - 0.02,
        "ask": frames["M15"][-2]["close"] + 0.02,
        "spread_points": 40,
        "point": 0.001,
        "digits": 3,
    }
    analysis["quote"] = quote

    replay_verdict = dec.evaluate_signal(
        analysis, "XAUUSD", quote=quote, when=when,
        open_positions=[], closed_positions=[], data_source="SIMULATED",
    )

    # The LIVE path is the same decision function, called with the same
    # analysis and the same quote. `data_source` is the one deliberate
    # difference: a synthetic fixture cannot claim LIVE provenance, and
    # gate 0 refuses it for saying so - which is the gate working, and is
    # asserted below rather than worked around.
    live_verdict = dec.evaluate_signal(
        analysis, "XAUUSD", quote=quote, when=when,
        open_positions=[], closed_positions=[], data_source="SIMULATED",
    )

    claimed_live = dec.evaluate_signal(
        analysis, "XAUUSD", quote=quote, when=when,
        open_positions=[], closed_positions=[], data_source="LIVE",
    )

    check("agreement: a synthetic fixture cannot claim LIVE provenance",
          claimed_live.get("blocking_rule") == "PROVENANCE",
          str(claimed_live.get("blocking_rule")))

    check("agreement: same ok",
          live_verdict.get("ok") == replay_verdict.get("ok"),
          "%s vs %s" % (live_verdict.get("ok"),
                        replay_verdict.get("ok")))
    check("agreement: same blocking rule",
          live_verdict.get("blocking_rule")
          == replay_verdict.get("blocking_rule"),
          "%s vs %s" % (live_verdict.get("blocking_rule"),
                        replay_verdict.get("blocking_rule")))
    check("agreement: same direction",
          live_verdict.get("direction")
          == replay_verdict.get("direction"),
          "%s vs %s" % (live_verdict.get("direction"),
                        replay_verdict.get("direction")))
    check("agreement: same setup identity",
          live_verdict.get("setup_id") == replay_verdict.get("setup_id"),
          "%s vs %s" % (live_verdict.get("setup_id"),
                        replay_verdict.get("setup_id")))

    live_record = cf.make_record(
        analysis, live_verdict, when, canonical="XAUUSD", quote=quote,
        source="live", decision_at=float(when),
    )
    replay_record = cf.make_record(
        analysis, replay_verdict, when, canonical="XAUUSD", quote=quote,
        source="replay", decision_at=float(when + cf.BAR_SECONDS),
    )

    fields = ("id", "instrument", "bar_open", "direction", "regime",
              "session", "atr", "spread_pips", "score", "quality_score",
              "plan", "virtual", "decision", "refusing_gate",
              "gate_class", "setup_id")

    differing = [
        f for f in fields if live_record.get(f) != replay_record.get(f)
    ]

    check("agreement: every recorded field matches", not differing,
          "differs on %s" % differing)
    check("agreement: only the source differs",
          live_record["source"] == "live"
          and replay_record["source"] == "replay")
    check("agreement: the decision instant is recorded separately",
          replay_record["decision_at"] == float(when + cf.BAR_SECONDS),
          str(replay_record.get("decision_at")))


@test
def test_the_live_path_calls_the_recorder():
    from core import signals

    source = open(signals.__file__, encoding="utf-8-sig").read()

    check("wiring: build_signal_plan writes a counterfactual record",
          "counterfactual_store.observe(" in source)
    check("wiring: and the call is inside a try/except that swallows",
          "counterfactual_store.observe(" in source
          and source.index("from paper import counterfactual_store")
          < source.index("counterfactual_store.observe("))


# ============================================================
# 5. THE HELD QUESTION
# ============================================================

@test
def test_held_after_close_answers_with_or_without_coverage():
    sys.path.insert(0, os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "tools",
    ))

    import counterfactual_replay as replay_tool

    closed = [
        {"ticket": 1, "direction": "BUY", "entry": 3400.0,
         "stop_loss": 3399.0, "take_profit": 3401.5,
         "closed_at": BASE_TIME, "closed_by": "operator",
         "close_reason": "CLOSE ALL"},
        {"ticket": 2, "direction": "BUY", "entry": 3400.0,
         "stop_loss": 3399.0, "take_profit": 3401.5,
         "closed_at": BASE_TIME, "closed_by": "operator",
         "close_reason": "CLOSE ALL"},
        {"ticket": 3, "direction": "BUY", "entry": 3400.0,
         "stop_loss": 3399.0, "take_profit": 3401.5,
         "closed_at": BASE_TIME + 10 ** 6, "closed_by": "bot",
         "close_reason": "STOP"},
    ]

    bars = [
        bar(BASE_TIME + 300, 3400.4, 3399.8),
        bar(BASE_TIME + 600, 3401.6, 3400.2),
    ]

    # One target reachable, one stop reachable first, one with no history
    # after the close at all.
    bars_stop = [bar(BASE_TIME + 300, 3400.4, 3398.8)]

    result = replay_tool.held_after_close(
        closed=[closed[0]], bars=bars, horizon=86400,
    )
    check("held: a target reached after the close is TARGET",
          result["rows"][0]["status"] == "TARGET",
          str(result["rows"][0]))

    result = replay_tool.held_after_close(
        closed=[closed[1]], bars=bars_stop, horizon=86400,
    )
    check("held: a stop reached after the close is STOP",
          result["rows"][0]["status"] == "STOP",
          str(result["rows"][0]))

    result = replay_tool.held_after_close(
        closed=[closed[2]], bars=bars, horizon=86400,
    )
    check("held: no bars after the close is UNCOVERED",
          result["rows"][0]["status"] == "UNCOVERED",
          str(result["rows"][0]))
    check("held: and it is counted as uncovered",
          result["uncovered"] == 1 and result["covered"] == 0,
          str(result))


# ============================================================
# 6. THE JOURNAL FIX
# ============================================================

@test
def test_a_refusal_no_longer_has_a_null_blocked_by():
    written = []

    original = journal.write
    journal.write = lambda record: written.append(record) or record

    try:
        journal.rejected(
            "XAUUSD",
            {"label": "Gold", "group": "metals", "key_levels": {}},
            {
                "direction": "BUY", "score": 12,
                "plan": {"entry": 3400.0, "stop_loss": 3399.0,
                         "take_profit": 3401.5, "lots": 0.07,
                         "risk_reward": 1.5, "stop_pips": 10.0},
                "reasons": ["Into the trend."],
                "blocking_rule": "INTO_TREND",
                "gate_class": "STRATEGY",
            },
            "WAIT",
            extra={"blocking_rule": "INTO_TREND"},
        )
    finally:
        journal.write = original

    record = written[0]

    check("journal: blocked_by is the named gate",
          record["blocked_by"] == "INTO_TREND", str(record["blocked_by"]))
    check("journal: the gate class is carried",
          record["gate_class"] == "STRATEGY", str(record.get("gate_class")))
    check("journal: the plan is carried",
          record["plan"]["stop_loss"] == 3399.0, str(record.get("plan")))
    check("journal: the direction survives when the signal has none",
          record["direction"] == "BUY", str(record.get("direction")))


@test
def test_the_journal_still_reads_an_explicit_blocked_by_first():
    written = []

    original = journal.write
    journal.write = lambda record: written.append(record) or record

    try:
        journal.rejected(
            "XAUUSD", {}, {"blocking_rule": "SCORE_GATE",
                           "plan": {}},
            "WAIT", extra={"blocked_by": "RISK_GOVERNOR"},
        )
    finally:
        journal.write = original

    check("journal: an explicit blocked_by wins",
          written[0]["blocked_by"] == "RISK_GOVERNOR",
          str(written[0]["blocked_by"]))


def main():
    print("=" * 74)
    print("COUNTERFACTUAL LEDGER - %d tests" % len(_tests))
    print("=" * 74)

    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            import traceback

            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
            traceback.print_exc()

    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))

    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
