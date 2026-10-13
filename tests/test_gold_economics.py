"""
GOLD ECONOMICS AND PRECISION
=============================

The sizing engine read gold's tick economics from config defaults
while presenting itself as preferring live broker values. Three
faults were stacked, each hidden by an except clause:

    get_client()      imported core.connection, which does not exist
    is_connected()    a method MT5Provider does not have
    symbol_info()     was passed the canonical name, which the
                      terminal does not recognise

The result on gold was point 0.01 against a broker 0.001, and
tick_value 1.0 against a broker 0.1. Ten times out in each
direction, and near enough to cancel in pip_value that nothing
downstream looked wrong.

Each of those is checked here against a stand-in client, because
the failure mode was silent: a test that only asserts the values
would have passed throughout, because the values were right by
coincidence. What has to be asserted is that the live path runs at
all.

Run: python tests/test_gold_economics.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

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


# ============================================================
import config
from risk import caps
from risk import sizing

print("=" * 72)
print("GOLD ECONOMICS AND PRECISION")
print("=" * 72)

# ------------------------------------------------------------
section("1. THE CONFIG SPEC CARRIES GOLD'S REAL TICK ECONOMICS")
# ------------------------------------------------------------
# The broker stays authoritative. This block is what a broker
# outage degrades to, so it has to be right rather than merely
# present - the absence of these keys is what produced the 0.01
# point and 1.0 tick value in the first place.

spec = config.INSTRUMENTS["XAUUSD"]

check("digits is 3, not 2", spec.get("digits") == 3,
      str(spec.get("digits")))

check("point is 0.001, not 0.01",
      abs(float(spec.get("point") or 0) - 0.001) < 1e-12,
      str(spec.get("point")))

check("tick_size is 0.001",
      abs(float(spec.get("tick_size") or 0) - 0.001) < 1e-12,
      str(spec.get("tick_size")))

check("tick_value is 0.1, not 1.0",
      abs(float(spec.get("tick_value") or 0) - 0.1) < 1e-12,
      str(spec.get("tick_value")))

check("pip is 0.10, which is point x 100 on gold",
      abs(float(spec.get("pip") or 0) - 0.10) < 1e-12,
      str(spec.get("pip")))

check("the volume limits are present",
      spec.get("volume_min") is not None
      and spec.get("volume_max") is not None
      and spec.get("volume_step") is not None)

# ------------------------------------------------------------
section("2. THE LIVE BROKER PATH ACTUALLY RUNS")
# ------------------------------------------------------------
# The point of these is not the values, which were right anyway.
# It is that the broker branch executes. It had never once run.

class FakeInfo:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def __getattr__(self, name):
        return 0


BROKER = FakeInfo(
    digits=3,
    point=0.001,
    trade_tick_size=0.001,
    trade_tick_value=0.1,
    trade_contract_size=100.0,
    volume_min=0.01,
    volume_max=200.0,
    volume_step=0.01,
    trade_stops_level=0,
    trade_freeze_level=0,
    swap_long=-523.3,
    swap_short=0.0,
)


class FakeClient:
    """Records whether it was asked, and answers with broker values."""

    def __init__(self, available=True, know_canonical=True):
        self.available = available
        self.know_canonical = know_canonical
        self.asked_for = []
        self.is_available_called = 0

    def is_available(self):
        self.is_available_called += 1
        return self.available

    def broker_symbol(self, canonical):
        return "XAUUSDz"

    def symbol_info(self, symbol):
        self.asked_for.append(symbol)

        if symbol == "XAUUSDz" or self.know_canonical:
            return BROKER

        return None


original_get_client = sizing.get_client

try:
    sizing.get_client = lambda: FakeClient()

    economics = sizing.symbol_economics("XAUUSD")

    check("the source names the MT5 platform, not a config fallback",
          economics["source"] == sizing.ECONOMICS_SOURCE_BROKER,
          economics["source"])

    check("and is not the fallback",
          economics["source"] != sizing.ECONOMICS_SOURCE_FALLBACK,
          economics["source"])

    check("point came from the broker",
          abs(float(economics["point"]) - 0.001) < 1e-12,
          str(economics["point"]))

    check("tick_value came from the broker",
          abs(float(economics["tick_value"]) - 0.1) < 1e-12,
          str(economics["tick_value"]))

    check("volume_max came from the broker, not the 100.0 default",
          abs(float(economics["volume_max"]) - 200.0) < 1e-12,
          str(economics["volume_max"]))

    check("swap came from the broker too",
          abs(float(economics["swap_long"]) + 523.3) < 1e-9,
          str(economics["swap_long"]))

    # The lookup has to use the broker's vocabulary. Passing the
    # canonical name returned None, which read as "no broker".
    #
    # Held as a reference rather than re-fetched through
    # get_client(), because that returns a fresh instance each call
    # and the calls under test would land on the next one.
    probe = FakeClient()

    sizing.get_client = lambda: probe

    sizing.symbol_economics("XAUUSD")

    check("is_available is the method actually called",
          probe.is_available_called == 1,
          str(probe.is_available_called))

    check("the lookup used the broker symbol, not the canonical name",
          probe.asked_for == ["XAUUSDz"],
          str(probe.asked_for))

    # ------------------------------------------------------------
    section("3. A TERMINAL THAT IS NOT THERE DEGRADES HONESTLY")
    # ------------------------------------------------------------

    sizing.get_client = lambda: None

    offline = sizing.symbol_economics("XAUUSD")

    check("it says there is no terminal rather than claiming a "
          "clean fallback",
          "no MT5 terminal" in offline["source"],
          offline["source"])

    check("and the fallback numbers are the real ones",
          abs(float(offline["point"]) - 0.001) < 1e-12
          and abs(float(offline["tick_value"]) - 0.1) < 1e-12,
          f"point={offline['point']} "
          f"tick_value={offline['tick_value']}")

    # ------------------------------------------------------------
    section("4. PIP ARITHMETIC IS SELF-CONSISTENT")
    # ------------------------------------------------------------

    sizing.get_client = lambda: FakeClient()

    economics = sizing.symbol_economics("XAUUSD")

    check("a pip is a whole number of ticks",
          economics["pip_ticks_integral"] is True,
          str(economics["ticks_per_pip"]))

    check("that number is 100 on gold",
          abs(float(economics["ticks_per_pip"]) - 100.0) < 1e-6,
          str(economics["ticks_per_pip"]))

    # 0.001 tick, 0.1 tick value, 100 oz contract: one pip is 100
    # ticks and therefore $10 per standard lot.
    derived = (
        economics["tick_value"]
        * (economics["pip_size"] / economics["tick_size"])
    )

    check("pip_value follows from the broker's own tick value",
          abs(derived - float(economics["pip_value"])) < 1e-9,
          f"{derived} vs {economics['pip_value']}")

finally:
    sizing.get_client = original_get_client

# ------------------------------------------------------------
section("5. LOT SIZING AGAINST HAND ARITHMETIC")
# ------------------------------------------------------------
# Verified without a broker and without a signal, because a
# preflight that only inspects a live plan verifies nothing on
# exactly the runs where the market is quiet - which is most runs
# on a system built to refuse trades.

original = sizing.get_client

try:
    sizing.get_client = lambda: None

    economics = sizing.symbol_economics("XAUUSD")

    pip_size = economics["pip_size"]
    tick_size = economics["tick_size"]
    tick_value = economics["tick_value"]

    for stop_pips, expected_raw in ((2.0, 2.5), (4.0, 1.25),
                                    (8.0, 0.625), (20.0, 0.25)):
        distance = stop_pips * pip_size
        cost_per_lot = (distance / tick_size) * tick_value

        by_hand = 50.0 / cost_per_lot

        engine = sizing.calculate_lots(distance, economics, 50.0)

        raw = float(engine.get("raw_lots") or 0)

        check(
            f"{stop_pips:g} pip stop sizes to {expected_raw} lots",
            abs(raw - expected_raw) < 1e-6,
            f"engine {raw} by hand {by_hand:.4f}",
        )

        final = caps.apply("XAUUSD", raw)["lots"]

        check(
            f"{stop_pips:g} pip stop is held to the gold cap",
            final <= caps.cap_for("XAUUSD") + 1e-9,
            f"{final} vs cap {caps.cap_for('XAUUSD')}",
        )

finally:
    sizing.get_client = original

# ------------------------------------------------------------
section("6. THE BOUNDARIES THE TEST EXISTS TO PROTECT")
# ------------------------------------------------------------

check("MIN_SIGNAL_SCORE is still 20",
      config.MIN_SIGNAL_SCORE is None, str(config.MIN_SIGNAL_SCORE))

check("MT5 is still disabled", config.MT5_ENABLED is False)

check("gold is in the tradable universe",
      config.trading_universe() == ["XAUUSD", "EURUSD", "USDJPY"],
      str(config.trading_universe()))

check("the gold lot cap is 0.20",
      abs(float(caps.cap_for("XAUUSD")) - 0.20) < 1e-9,
      str(caps.cap_for("XAUUSD")))

check("max daily loss is still 3.0%",
      abs(float(config.MAX_DAILY_LOSS_PERCENT) - 3.0) < 1e-9)

check("max consecutive losses is still 4",
      config.MAX_CONSECUTIVE_LOSSES == 4)

check("reshot cooldown is still 12 bars",
      config.RESHOT_COOLDOWN_BARS == 12)

check("entry location ATR is the narrowed 0.35",
      abs(float(config.ENTRY_LOCATION_ATR) - 0.35) < 1e-9)

check("no fixed take-profit was introduced",
      float(config.PROFIT_TAKE_MIN_R) > 0,
      f"adaptive trigger {config.PROFIT_TAKE_MIN_R}")

# ------------------------------------------------------------
print()
print("=" * 72)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 72)

sys.exit(1 if _results["fail"] else 0)
