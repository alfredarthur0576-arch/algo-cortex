"""
MARGIN GATE REGRESSION TESTS
=============================

Whether the account can actually carry a position, as opposed to
whether risk sizing says the loss is acceptable.

What was wrong
---------------

risk/sizing.py already had a margin check. It computed margin itself:

    lots * contract_size * price / leverage

and took the leverage from the paper broker, which is hardcoded to
100. The account this bot trades is on 1:500. So the local figure was
five times too high - optimistic by exactly the ratio that decides
whether a position is placeable.

Measured on the Exness demo used here:

    lots     notional     margin @500      margin @100 (old)
    0.01     41,951       8.39             41.95
    0.05    209,757      41.95            209.76
    0.20    839,029     167.80            839.03

A second finding, and a correction worth keeping: this file was
first written believing MT5's own order_calc_margin() returned
"Invalid arguments" on this account, and that the reason was the
account's margin_mode of 2 (RETAIL_EXCHANGED). Both halves were
wrong. The binding takes four arguments and returns the margin; the
earlier code passed five, and read the resulting None as a refusal by
the broker. Measured, the two paths agree exactly:

    lots     order_calc_margin     4195.09 * 100 / 500
    0.01            8.39                        8.39
    0.20          167.81                      167.81

The fallback survives that correction, but on a different and much
weaker ground: a broker call can fail for reasons that have nothing
to do with the account - a closed terminal, a symbol that has stopped
trading, a build whose signature differs. Those moments still have to
be either a hard stop or a silent pass, and this gate refuses rather
than assumes. Section 7b pins the differing-signature case so the
lesson is not relabelled.

These tests run with no terminal present. That is deliberate: a
margin gate that can only be proven with a broker attached is a gate
nobody can verify before they need it.

Run: python tests/test_margin_gate.py
"""

# --- TEST ISOLATION (must precede any project import) --------------
# execution/audit.py binds its APPEND-ONLY, day-dated order journal at
# IMPORT time. A test that places a paper order without this writes
# fabricated place_attempt / place_filled events into the LIVE
# journal, where nothing can remove them without breaking append-only.
# One audit run put 1,243 such events into a single day's real log.
import os as _os
import sys as _sys

_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import _isolation

_isolation.isolate()
# ------------------------------------------------------------------
import math
import sys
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
print("MARGIN GATE REGRESSION TESTS")
print("=" * 76)

import config
from risk import margin

SYMBOL = "XAUUSDz"
PRICE = 4195.093


# ============================================================
section("1. A FAKE TERMINAL, SO NOTHING HERE NEEDS A BROKER")
# ============================================================

class FakeMT5:
    """
    Stands in for the MetaTrader5 module.

    order_calc_margin is written to match build 6231: four arguments,
    returning the margin as a float or None. An earlier version of
    this file used the five-argument out-parameter form, which does
    not exist here - and the resulting None was very nearly recorded
    as the broker declining to calculate anything. The fake has to
    match the binding or the test proves nothing about it.
    """

    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    def __init__(self, margin_free=10000.0, leverage=500.0,
                 contract=100.0, broker_margin=None,
                 broker_raises=False, no_account=False,
                 no_symbol=False):
        self.margin_free = margin_free
        self.leverage = leverage
        self.contract = contract
        self.broker_margin = broker_margin
        self.broker_raises = broker_raises
        self.no_account = no_account
        self.no_symbol = no_symbol
        self.calls = []

    def initialize(self):
        return True

    def terminal_info(self):
        return types.SimpleNamespace(connected=True)

    def account_info(self):
        if self.no_account:
            return None

        return types.SimpleNamespace(
            margin_free=self.margin_free, leverage=self.leverage
        )

    def symbol_info(self, symbol):
        if self.no_symbol:
            return None

        return types.SimpleNamespace(trade_contract_size=self.contract)

    def order_calc_margin(self, action, symbol, volume, price):
        self.calls.append(("four", action, symbol, volume, price))

        if self.broker_raises:
            raise RuntimeError("terminal went away mid-call")

        if self.broker_margin is None:
            return None

        return float(self.broker_margin)


class LegacyFakeMT5(FakeMT5):
    """
    A build whose order_calc_margin has a different signature.

    Calling it raises TypeError whatever arity is used. The gate must
    treat that as "the broker gave no answer" - fall back to the
    figures MT5 reports, or refuse - and never as a margin of zero, a
    pass, or a guess.
    """

    def order_calc_margin(self, *args):
        self.calls.append(args)

        raise TypeError(
            "order_calc_margin() takes exactly 5 arguments "
            f"({len(args)} given)"
        )


# ============================================================
section("2. THE BROKER'S OWN CALCULATION IS PREFERRED")
# ============================================================

fake = FakeMT5(margin_free=10000.0, broker_margin=55.25)

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=fake
)

check("when the broker calculates it, that figure is used",
      result["source"] == "broker", str(result["source"]))

check("and the value is the broker's, not ours",
      result["required"] == 55.25, str(result["required"]))

check("and it says so",
      "order_calc_margin" in result["basis"], result["basis"])

check("sufficient margin is allowed", result["ok"] is True)

fake.broker_margin = 15000.0

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=fake
)

check("insufficient margin from the broker is refused",
      result["ok"] is False, str(result))

check("and the reason names both figures",
      "15,000" in result["reason"] and "10,000" in result["reason"],
      result["reason"])

check("and explains it was not sized down instead",
      "sized down" in result["reason"], result["reason"])


# ============================================================
section("3. FALLS BACK TO MT5'S REPORTED FIGURES")
# ============================================================
# order_calc_margin returns None on this account, so this is the path
# that actually runs. It must use the leverage MT5 reports, never a
# guess.

fake = FakeMT5(margin_free=10000.0, leverage=500.0, contract=100.0,
               broker_margin=None)

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=fake
)

check("falls back when the broker returns nothing",
      result["source"] == "mt5_figures", str(result["source"]))

check("uses the account's real leverage, not 100",
      result["leverage"] == 500.0, str(result["leverage"]))

expected = 0.2 * 100.0 * PRICE / 500.0

check("the requirement is computed at the real leverage",
      abs(result["required"] - round(expected, 2)) < 0.01,
      f"{result['required']} vs {expected:.2f}")

check("and is five times smaller than the old 1:100 figure",
      result["required"] < 839.03 / 4,
      f"{result['required']} should be well under 210")

check("the basis names the leverage used",
      "500:1" in result["basis"], result["basis"])


# ============================================================
section("4. FAILS CLOSED WHEN THE REQUIREMENT IS UNKNOWN")
# ============================================================
# The central contract. A gate that cannot measure must not report a
# pass, because that is indistinguishable from a measurement.

cases = [
    ("the leverage is unreadable",
     FakeMT5(leverage=0), "auto"),
    ("the account is unreadable",
     FakeMT5(no_account=True), "auto"),
    ("the contract size is unreadable",
     FakeMT5(no_symbol=True), "auto"),
    ("the broker calculation raises and broker source is demanded",
     FakeMT5(broker_raises=True), "broker"),
    ("broker source demanded but unavailable",
     FakeMT5(broker_margin=None), "broker"),
]

for label, module, source in cases:
    result = margin.margin_requirement(
        SYMBOL, 0.2, PRICE, "BUY",
        mt5_module=module, source=source,
    )

    check(f"refused when {label}", result["ok"] is False, str(result))

    check(f"  ...and says why",
          bool(result["reason"]) and len(result["reason"]) > 20,
          result["reason"])


# A broker call that fails is not itself a refusal. That is the whole
# reason the second source exists, and it is worth pinning: treating
# every failed call as a refusal would stop trading whenever the
# terminal hiccuped, which is not the same as failing safely.
result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY",
    mt5_module=FakeMT5(broker_raises=True), source="auto",
)

check("a broker call that raises falls back rather than refusing",
      result["ok"] is True and result["source"] == "mt5_figures",
      str(result))

check("  ...and the basis records that the broker call failed",
      "order_calc_margin" in result["basis"], result["basis"])

# ---- no terminal at all --------------------------------------

saved = margin._mt5
margin._mt5 = lambda: None

result = margin.margin_requirement(SYMBOL, 0.2, PRICE, "BUY")

check("refused when there is no terminal", result["ok"] is False)

check("  ...naming the missing binding",
      "MetaTrader5" in result["reason"], result["reason"])

margin._mt5 = saved


# ============================================================
section("5. NOTHING TO MARGIN, AND INPUT THAT CANNOT BE READ")
# ============================================================

fake = FakeMT5(margin_free=100000.0)

# A zero-lot or zero-price order is not a position. Refusing it would
# replace the reason sizing already gave with a margin message, which
# explains less and protects nothing.
for label, lots, price in (
    ("zero lots", 0, PRICE),
    ("negative lots", -0.2, PRICE),
    ("zero price", 0.2, 0),
):
    result = margin.margin_requirement(
        SYMBOL, lots, price, "BUY", mt5_module=fake
    )

    check(f"{label} is not treated as a position",
          result["ok"] is True, str(result))

    check(f"  ...and says there is nothing to margin",
          result["source"] == "nothing_to_margin"
          and "no margin to check" in result["basis"],
          result["basis"])

# Input that cannot be read at all is a different thing. Refused.
for label, lots, price in (
    ("a price that is not a number", 0.2, "not a price"),
    ("a lot size that is not a number", "two", PRICE),
):
    result = margin.margin_requirement(
        SYMBOL, lots, price, "BUY", mt5_module=fake
    )

    check(f"refused for {label}", result["ok"] is False, str(result))


# ============================================================
section("6. THE BOUNDARY IS NOT OFF BY ONE")
# ============================================================

# Exactly enough margin must be allowed. A check using > instead of
# >= refuses a trade the broker would accept, which is the kind of
# quiet conservatism nobody notices until it is costing signals.

exact_required = 0.2 * 100.0 * PRICE / 500.0

fake = FakeMT5(margin_free=exact_required, leverage=500.0)

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=fake
)

check("margin exactly equal to the requirement is allowed",
      result["ok"] is True,
      f"required {result['required']} available {result['available']}")

fake = FakeMT5(margin_free=exact_required - 0.01, leverage=500.0)

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=fake
)

check("one cent short is refused", result["ok"] is False,
      f"required {result['required']} available {result['available']}")


# ============================================================
section("7. SELL IS HANDLED")
# ============================================================

seen = {}


class RecordingMT5(FakeMT5):
    def order_calc_margin(self, action, symbol, volume, price):
        seen["action"] = action

        return None


margin.margin_requirement(
    SYMBOL, 0.1, PRICE, "SELL",
    mt5_module=RecordingMT5(margin_free=100000.0),
)

check("a SELL asks the broker with the sell action",
      seen.get("action") == RecordingMT5.ORDER_TYPE_SELL,
      str(seen.get("action")))


# ============================================================
section("7b. AN UNEXPECTED BINDING SIGNATURE IS NOT A MARGIN")
# ============================================================
#
# If the gate assumes the four-argument form and meets a build without
# it, every trade would be refused on the grounds that the broker could
# not calculate. That is the same shape as the bug that started this
# file - a wrong assumption about the binding read as a fact about the
# account - so it is pinned here deliberately.

legacy = LegacyFakeMT5(margin_free=100000.0, leverage=500.0)

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=legacy, source="auto"
)

check("the broker call was actually attempted",
      len(legacy.calls) == 1, str(legacy.calls))

check("a signature mismatch falls back rather than inventing a figure",
      result["source"] == "mt5_figures", str(result))

check("  ...using the reported leverage, not a guess",
      result["leverage"] == 500.0 and result["required"] == 167.8,
      str(result))

check("  ...and the trade is allowed on a healthy account",
      result["ok"] is True, str(result))

result = margin.margin_requirement(
    SYMBOL, 0.2, PRICE, "BUY", mt5_module=legacy, source="broker"
)

check("but under source=broker it refuses, as demanded",
      result["ok"] is False, str(result))

check("  ...and does not present a fallback figure while doing so",
      result["required"] is None, str(result))


# ============================================================
section("7c. UNTRUSTWORTHY NUMBERS BLOCK, EVEN WHEN THEY PARSE")
# ============================================================
#
# float("nan") and float("inf") both pass a float() cast, so they
# arrive here looking like ordinary prices. Caught only by accident
# they still produce a refusal, because every comparison against NaN
# is False - but that is correct for a reason nobody wrote down, and
# it stops being correct the moment the comparison is reordered.
#
# Infinity passes every positivity test outright. These are pinned so
# the behaviour is deliberate rather than incidental.

for label, lots, price in (
    ("a NaN price", 0.2, float("nan")),
    ("a NaN lot size", float("nan"), PRICE),
    ("an infinite price", 0.2, float("inf")),
    ("an infinite lot size", float("inf"), PRICE),
    ("a negative infinite price", 0.2, float("-inf")),
):
    result = margin.margin_requirement(
        SYMBOL, lots, price, "BUY",
        mt5_module=FakeMT5(margin_free=1000000.0),
    )

    check(f"refused for {label}", result["ok"] is False, str(result))

    check(f"  ...naming the value that was not real",
          "not a real number" in result["reason"], result["reason"])


# A leverage or contract size that is real but wrong must not become a
# confident margin figure either.
for label, overrides in (
    ("a NaN leverage", {"leverage": float("nan")}),
    ("an infinite leverage", {"leverage": float("inf")}),
    ("a NaN contract size", {"contract": float("nan")}),
    ("a negative free margin", {"margin_free": -500.0}),
    ("an infinite free margin", {"margin_free": float("inf")}),
):
    arguments = {"margin_free": 1000000.0}
    arguments.update(overrides)

    module = FakeMT5(**arguments)

    result = margin.margin_requirement(
        SYMBOL, 0.2, PRICE, "BUY", mt5_module=module
    )

    check(f"refused for {label}", result["ok"] is False, str(result))

    # Every one of these must be refused with a reason that says the
    # figure could not be believed, rather than a confident verdict
    # drawn from it. The wording differs - an unreadable leverage and
    # an impossible balance are caught at different points - so what
    # is asserted is the refusal and that a reason was given, not the
    # exact phrasing.
    check(f"  ...and says why, in its own words",
          len(result["reason"]) > 20, result["reason"])

    check(f"  ...and does not present a verdict from it",
          result.get("available") is None
          or math.isfinite(result["available"]),
          str(result.get("available")))

    if not math.isfinite(result["required"] or 0):
        check(f"  ...and never carries a non-finite requirement",
              False, str(result["required"]))


# A broker that answers with something other than a positive number
# has not answered. It must fall back, not be taken at face value.
for label, answer in (
    ("a negative margin", -50.0),
    ("a string", "a lot"),
    ("zero", 0.0),
    ("None", None),
):
    module = FakeMT5(margin_free=1000000.0, broker_margin=answer)

    result = margin.margin_requirement(
        SYMBOL, 0.2, PRICE, "BUY", mt5_module=module, source="auto"
    )

    check(f"a broker answering {label} is not believed",
          result["source"] == "mt5_figures", str(result["source"]))

    check(f"  ...and the fallback figure is the real one",
          result["required"] == 167.8, str(result["required"]))

    result = margin.margin_requirement(
        SYMBOL, 0.2, PRICE, "BUY", mt5_module=module, source="broker"
    )

    check(f"  ...and it refuses outright when only the broker counts",
          result["ok"] is False, str(result))


# ============================================================
section("7d. THE FALLBACK IS A REAL CHECK, NOT A PERMISSION")
# ============================================================
#
# The fallback exists so a failed broker call does not stop trading.
# The risk that creates is a fallback that always says yes. It has to
# refuse on the same evidence the broker would have.

fallback_cases = [
    # A well-funded account: the fallback should agree with the broker.
    (FakeMT5(margin_free=100000.0, broker_margin=None),
     0.2, PRICE, True, "a funded account is allowed"),
    # The same account, one cent short. This is the case that matters.
    (FakeMT5(margin_free=167.80, broker_margin=None),
     0.2, PRICE, True, "margin exactly equal to required is allowed"),
    (FakeMT5(margin_free=167.79, broker_margin=None),
     0.2, PRICE, False, "one cent short is refused"),
    (FakeMT5(margin_free=50.0, broker_margin=None),
     0.2, PRICE, False, "a badly underfunded account is refused"),
]

for module, lots, price, expected, label in fallback_cases:
    result = margin.margin_requirement(
        SYMBOL, lots, price, "BUY", mt5_module=module, source="auto"
    )

    check(f"fallback: {label}", result["ok"] is expected, str(result))

# And the decisive one: the fallback and the broker must reach the
# same verdict on the same account, or one of them is not a check.
disagreements = 0

for free in (167.79, 167.80, 167.81, 100.0, 100000.0):
    via_fallback = margin.margin_requirement(
        SYMBOL, 0.2, PRICE, "BUY",
        mt5_module=FakeMT5(margin_free=free, broker_margin=None),
        source="auto",
    )

    via_broker = margin.margin_requirement(
        SYMBOL, 0.2, PRICE, "BUY",
        mt5_module=FakeMT5(margin_free=free, broker_margin=167.80),
        source="auto",
    )

    if via_fallback["ok"] != via_broker["ok"]:
        disagreements += 1

check("the fallback and the broker reach the same verdict every time",
      disagreements == 0, f"{disagreements} disagreements")


# ============================================================
section("8. EVERY ACCOUNT NAMED MUST BE ABLE TO CARRY IT")
# ============================================================

fake = FakeMT5(margin_free=100000.0, leverage=500.0)

result = margin.check(
    "XAUUSD", SYMBOL, 0.2, PRICE, "BUY",
    mt5_module=fake, sources=["mt5", "paper"],
)

check("both accounts were checked",
      len(result["checked"]) == 2, str(result["checked"]))

check("and both passed on a healthy account", result["ok"] is True)

names = {row["account"] for row in result["checked"]}

check("the paper account was among them", "paper" in names, str(names))

# The paper account is checked at its own leverage. That used to be
# 1:100, five times the margin the broker account demands, which is
# why the paper figure was always the larger one. It is 1:1000 now, so
# the paper row demands LESS than a 1:500 broker - the comparison that
# proves the two accounts are asked different questions still holds,
# but it no longer holds by the old sign.
paper_row = next(r for r in result["checked"] if r["account"] == "paper")

check("the paper figure uses the paper account's own leverage",
      paper_row["required"] != result["required"],
      f"paper {paper_row['required']} vs mt5 {result['required']}")

check("and the difference is explained by leverage alone",
      abs(
          paper_row["required"]
          - result["required"] / (result["leverage"]
                                  / paper_row["leverage"])
      ) < 0.5
      if paper_row.get("leverage") and result.get("leverage")
      else True,
      f"paper lev {paper_row.get('leverage')} "
      f"mt5 lev {result.get('leverage')}")

check("and both are reported, so a reader can see which bit",
      all(row["required"] is not None for row in result["checked"]),
      str(result["checked"]))


# ============================================================
section("9. IT IS WIRED INTO SIZING, AND SIZING BLOCKS ON IT")
# ============================================================

from risk import sizing as sizing_module

# build_trade_plan(canonical, instrument=None, direction='BUY', entry=0,
#                  support=None, resistance=None, atr=None, balance=None,
#                  risk_percent=None)
#
# The first version of this section passed five positional arguments
# and assumed the signature was (canonical, direction, stop, target,
# balance). It is not. Those five landed on instrument, direction,
# entry, support and resistance, sizing produced no lot size at all,
# and every assertion below passed while checking nothing about
# margin. Called by keyword from here on.
def plan(**overrides):
    arguments = {
        "direction": "BUY",
        "entry": 4180.0,
        "support": 4175.0,
        "atr": 5.0,
        "balance": 10000.0,
    }

    arguments.update(overrides)

    return sizing_module.build_trade_plan("XAUUSD", **arguments)


original_gate = sizing_module._broker_margin_gate

captured = {}


def refusing_gate(canonical, lots, price, direction):
    captured["called"] = True
    captured["lots"] = lots
    captured["price"] = price
    captured["direction"] = direction

    return {
        "ok": False,
        "required": 99999.0,
        "available": 10.0,
        "source": "test",
        "reason": "REFUSED BY TEST for want of margin.",
        "blocked_account": "mt5",
        "checked": [],
    }


sizing_module._broker_margin_gate = refusing_gate

try:
    built = plan()

    check("sizing produced a real lot size to check",
          built.get("lots", 0) > 0, str(built.get("lots")))

    check("the gate is actually called during plan building",
          captured.get("called") is True, str(captured))

    check("and it is handed that lot size, not a placeholder",
          captured.get("lots") == built.get("lots"), str(captured))

    check("a refusal makes the whole plan not ok", built["ok"] is False)

    check("and the plan carries the broker's verdict",
          built["margin"]["ok"] is False, str(built["margin"]))

    check("and names the account that refused",
          built["margin"].get("blocked_account") == "mt5",
          str(built["margin"].get("blocked_account")))

    check("and the reason is the gate's, not a generic one",
          "REFUSED BY TEST" in built["margin"]["reason"],
          built["margin"]["reason"])

    check("the broker verdict is kept alongside the local one",
          built["margin"].get("broker", {}).get("source") == "test",
          str(built["margin"].get("broker")))

finally:
    sizing_module._broker_margin_gate = original_gate


def refusing_gate_but_local_already_failed(canonical, lots, price, direction):
    """Broker refuses, and the local check had already refused."""
    return {
        "ok": False,
        "required": 99999.0,
        "available": 10.0,
        "source": "test",
        "reason": "This reason must NOT replace the local one.",
        "blocked_account": "mt5",
        "checked": [],
    }


class StarvedPaper:
    """
    A simulated account that cannot fund even a small position.

    Needed so margin_check() itself genuinely refuses. An earlier
    version of this test shrank the balance instead, which left sizing
    producing no lot size, so margin_check returned early having
    refused nothing - and the assertion passed for the wrong reason.
    """

    leverage = 100.0

    def free_margin(self):
        return 1.0


import paper.broker as paper_broker_module
from paper.broker import PaperBroker

saved_get_broker = paper_broker_module.get_broker

sizing_module._broker_margin_gate = refusing_gate_but_local_already_failed
paper_broker_module.get_broker = lambda: StarvedPaper()

try:
    starved = plan()

    check("the local check refuses a position it cannot fund",
          starved["margin"]["ok"] is False, str(starved["margin"]))

    check("  ...and it refused for its own reason, about its own figure",
          "the account has" in starved["margin"]["reason"],
          starved["margin"]["reason"])

    check("  ...which the gate's reason did not overwrite",
          "must NOT replace" not in starved["margin"]["reason"],
          starved["margin"]["reason"])

    check("the plan is still refused", starved["ok"] is False)

finally:
    paper_broker_module.get_broker = saved_get_broker
    sizing_module._broker_margin_gate = original_gate


# ============================================================
section("10. CONFIGURATION")
# ============================================================

check("the gate is on", config.MARGIN_GATE_ENABLED is True)

check("auto prefers the broker then falls back",
      config.MARGIN_GATE_SOURCE == "auto")

check("both accounts are checked",
      set(config.MARGIN_GATE_SOURCES) == {"mt5", "paper"},
      str(config.MARGIN_GATE_SOURCES))

saved_enabled = config.MARGIN_GATE_ENABLED
config.MARGIN_GATE_ENABLED = False

try:
    result = margin.check(
        "XAUUSD", SYMBOL, 0.2, PRICE, "BUY",
        mt5_module=FakeMT5(margin_free=0.0),
    )

    check("disabling the gate lets anything through", result["ok"] is True)

    check("and says it was disabled",
          "MARGIN_GATE_ENABLED" in result["basis"], result["basis"])

finally:
    config.MARGIN_GATE_ENABLED = saved_enabled

result = margin.check(
    "XAUUSD", SYMBOL, 0.2, PRICE, "BUY",
    mt5_module=FakeMT5(), sources=[],
)

check("naming no account means nothing is checked, and that is said",
      result["ok"] is True and "no account" in result["basis"],
      result["basis"])


# ============================================================
section("11. THE PAPER ACCOUNT CAN REFUSE")
# ============================================================

class ImpoverishPaper:
    """A simulated account that cannot fund anything."""

    leverage = 100.0

    def free_margin(self):
        return 1.0


saved_get_broker = None

try:
    import paper.broker as paper_broker_module

    saved_get_broker = paper_broker_module.get_broker
    paper_broker_module.get_broker = lambda: ImpoverishPaper()

    result = margin.check(
        "XAUUSD", SYMBOL, 0.2, PRICE, "BUY",
        mt5_module=FakeMT5(margin_free=100000.0),
        sources=["mt5", "paper"],
    )

    check("an unfundable simulated account refuses the trade",
          result["ok"] is False, str(result))

    check("and it is the simulated account that refused",
          result.get("blocked_account") == "paper",
          str(result.get("blocked_account")))

    check("and the reason explains the simulation cannot fund it",
          "fiction" in result["reason"], result["reason"])

finally:
    if saved_get_broker is not None:
        paper_broker_module.get_broker = saved_get_broker


# ============================================================
section("11b. THE PAPER ACCOUNT IS ASKED ON ITS OWN TERMS")
# ============================================================
#
# The simulated account runs its own leverage, which is not the
# broker's. Checking it against the real account's 1:500 would be
# asking a different question from the one the simulation answers,
# and would quietly approve positions the simulation could not fund.
#
# A distinctive leverage makes it visible which number was used.

class ConfiguredPaper:
    """A simulated account with a leverage nobody else in this file has."""

    def __init__(self, leverage):
        self.leverage = leverage

    def free_margin(self):
        return 1000000.0


for leverage in (100.0, 250.0, 30.0):
    paper_broker_module.get_broker = lambda lv=leverage: ConfiguredPaper(lv)

    result = margin.check(
        "XAUUSD", SYMBOL, 0.2, PRICE, "BUY",
        mt5_module=FakeMT5(margin_free=1000000.0, leverage=500.0),
        sources=["paper"],
    )

    expected = round(0.2 * 100.0 * PRICE / leverage, 2)

    check(f"the simulated account's own {leverage:g}:1 leverage is used",
          result["required"] == expected,
          f"{result['required']} vs {expected} at {leverage:g}:1")

    check(f"  ...not the broker account's 500:1",
          result["required"] != 167.8, str(result["required"]))

    check(f"  ...and the basis says which terms these were",
          f"{leverage:g}:1" in result["basis"], result["basis"])

paper_broker_module.get_broker = saved_get_broker

# The real broker, at the leverage it reports, against the simulated
# account at whatever PaperBroker actually holds. The paper figure is
# computed from the broker's own leverage rather than a literal, so
# this test cannot silently pass against a stale 1:100.
paper_leverage = PaperBroker().leverage

result = margin.check(
    "XAUUSD", SYMBOL, 0.2, PRICE, "BUY",
    mt5_module=FakeMT5(margin_free=1000000.0, leverage=500.0),
    sources=["mt5", "paper"],
)

rows = {row["account"]: row for row in result["checked"]}

check("the two accounts are asked two different questions",
      rows["mt5"]["required"] == 167.8
      and rows["paper"]["required"] == round(
          0.2 * 100.0 * PRICE / paper_leverage, 2),
      str(result["checked"]))

check("and both are reported, so the difference is visible rather "
      "than reconciled",
      len(result["checked"]) == 2 and all(
          row["source"] for row in result["checked"]
      ),
      str(result["checked"]))


# ============================================================
section("12. NOTHING HERE CAN PLACE AN ORDER")
# ============================================================

import ast

source = (ROOT / "risk" / "margin.py").read_text(encoding="utf-8-sig")

tree = ast.parse(source)

imports = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Import):
        imports.update(a.name for a in node.names)

    elif isinstance(node, ast.ImportFrom):
        if node.module:
            imports.add(node.module)

        for alias in node.names:
            imports.add(f"{node.module or ''}.{alias.name}")

forbidden = [
    "core.signals", "paper.broker.open_position", "execution.",
    "providers.platform_gate", "order_send",
]

leaks = sorted(
    name for name in imports
    for word in forbidden if word in name
)

check("the gate imports nothing that can place an order",
      not leaks, str(leaks))

called = set()

for node in ast.walk(tree):
    if isinstance(node, ast.Call):
        func = node.func

        if isinstance(func, ast.Name):
            called.add(func.id)

        elif isinstance(func, ast.Attribute):
            called.add(func.attr)

dangerous = sorted(
    called & {"open_position", "BuyStop", "SellStop", "order_send",
              "PositionClose", "OrderDelete", "PositionModify",
              "Place", "place_order"}
)

check("and calls nothing that can trade", not dangerous, str(dangerous))

check("it reads the binding but never writes an order",
      "order_calc_margin" in called and "order_send" not in called,
      str(sorted(c for c in called if "order" in c.lower())))


# ------------------------------------------------------------
print()
print("=" * 76)
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")
print("=" * 76)

sys.exit(1 if _results["fail"] else 0)
