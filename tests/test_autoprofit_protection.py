"""
MANDATORY PROTECTION, BASKET PROFIT TAKING AND THE RE-ENTRY COOLDOWN
===================================================================

Proof for RUN_AUTOPROFIT_2026-10-26. Five properties, each of which
reduces what the bot is allowed to do:

  1. No position opens without BOTH a stop loss and a take profit, and
     a missing or wrong-sided leg is refused with a NAMED blocking
     rule at the broker, at the manual order validator and at the
     execution backend.
  2. A stop is never moved further away, or anywhere at all, after the
     position exists.
  3. The basket profit rule closes with reason BASKET_PROFIT and
     closed_by=bot, and that classifies as a strategy exit.
  4. The cooldown is 12 SETUP-TIMEFRAME BARS, not 12 three-second scan
     passes, and it blocks re-entry while it runs.
  5. When the cooldown clears, re-entry still passes every other gate
     (governor, caps, mandatory protection).

Offline. No broker, no network, isolated from the live journal.

Run: python tests/test_autoprofit_protection.py
"""

import ast
import inspect
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _isolation

_isolation.isolate()

import config
from paper.broker import (PaperBroker, BOT, STRATEGY_EXIT, close_kind)
from risk.basket import BasketManager
from core import manual as manual_module
from core import signals as signals_module
from execution.contract import OrderRequest
from execution.paper_backend import PaperBackend

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

PASS = [0]
FAIL = [0]


def check(description, condition, detail=""):
    if condition:
        PASS[0] += 1
        print(f"  PASS  {description}")
    else:
        FAIL[0] += 1
        print(f"  FAIL  {description}")
        if detail:
            print(f"        {detail}")


def section(title):
    print()
    print(title)
    print("-" * len(title))


def fresh_book():
    book = PaperBroker(10000.0)
    book.on_change = None
    return book


def refuse(book, **kwargs):
    return book.open_position(
        canonical=kwargs.pop("canonical", "XAUUSD"),
        direction=kwargs.pop("direction", "BUY"),
        lots=kwargs.pop("lots", 0.07),
        mid_price=kwargs.pop("mid_price", 4000.0),
        **kwargs,
    )


# ============================================================
# 1. BOTH LEGS ARE MANDATORY, WITH A NAMED RULE
# ============================================================

def test_missing_stop_is_refused():
    section("1. A POSITION WITHOUT A STOP IS REFUSED")

    book = fresh_book()

    result = refuse(book, stop_loss=None, take_profit=4020.0)

    check("the broker returns None, not a position", result is None,
          str(result))
    check("nothing was added to the book", book.open_positions() == [],
          str(len(book.open_positions())))
    check("the refusal names MANDATORY_STOP_LOSS",
          (book.last_refusal or {}).get("blocking_rule")
          == "MANDATORY_STOP_LOSS",
          str(book.last_refusal))

    # The refusal must happen BEFORE a ticket is issued, or a refused
    # order silently consumes a number that later looks like a trade.
    before = book._high_water
    refuse(book, stop_loss=None, take_profit=4020.0)

    check("the refused order did not advance the ticket counter",
          book._high_water == before,
          f"{before} -> {book._high_water}")


def test_missing_target_is_refused():
    section("2. A POSITION WITHOUT A TARGET IS REFUSED")

    book = fresh_book()

    result = refuse(book, stop_loss=3990.0, take_profit=None)

    check("the broker returns None", result is None, str(result))
    check("nothing was added to the book", book.open_positions() == [])
    check("the refusal names MANDATORY_TAKE_PROFIT",
          (book.last_refusal or {}).get("blocking_rule")
          == "MANDATORY_TAKE_PROFIT",
          str(book.last_refusal))

    before = book._high_water
    refuse(book, stop_loss=3990.0, take_profit=None)

    check("the refused order did not advance the ticket counter",
          book._high_water == before,
          f"{before} -> {book._high_water}")


def test_wrong_side_legs_are_refused():
    section("3. A LEG ON THE WRONG SIDE IS REFUSED")

    book = fresh_book()

    buy_stop_above = refuse(book, stop_loss=4010.0, take_profit=4020.0)
    check("a BUY stop above the entry is refused",
          buy_stop_above is None
          and (book.last_refusal or {}).get("blocking_rule")
          == "MANDATORY_STOP_LOSS",
          str(book.last_refusal))

    buy_target_below = refuse(book, stop_loss=3990.0, take_profit=3995.0)
    check("a BUY target below the entry is refused",
          buy_target_below is None
          and (book.last_refusal or {}).get("blocking_rule")
          == "MANDATORY_TAKE_PROFIT",
          str(book.last_refusal))

    sell_target_above = refuse(
        book, direction="SELL", stop_loss=4010.0, take_profit=4005.0,
    )
    check("a SELL target above the entry is refused",
          sell_target_above is None
          and (book.last_refusal or {}).get("blocking_rule")
          == "MANDATORY_TAKE_PROFIT",
          str(book.last_refusal))


def test_manual_and_execution_refuse():
    section("4. MANUAL AND EXECUTION PATHS REFUSE TOO")

    ok, reason, _ = manual_module.validate_order(
        "XAUUSD", "BUY", 0.1, 3990.0, None, 4000.0,
    )
    check("manual: a missing take profit is refused", ok is False,
          str(reason))
    check("manual: the reason says take profit",
          "take profit" in str(reason).lower(), str(reason))

    ok, reason, _ = manual_module.validate_order(
        "XAUUSD", "BUY", 0.1, 3990.0, 3995.0, 4000.0,
    )
    check("manual: a BUY target below entry is refused", ok is False,
          str(reason))

    ok, _, order = manual_module.validate_order(
        "XAUUSD", "BUY", 0.1, 3990.0, 4020.0, 4000.0,
    )
    check("manual: both legs on the right side is accepted", ok is True,
          str(reason))
    check("manual: the target survives normalisation",
          order and order["take_profit"] == 4020.0, str(order))

    backend = PaperBackend()

    no_target = backend.place(OrderRequest(
        canonical="XAUUSD", direction="BUY", lots=0.1,
        stop_loss=3990.0, take_profit=None,
    ))
    check("execution: a missing take profit is refused",
          no_target.ok is False and "take profit" in no_target.reason.lower(),
          no_target.reason)

    no_stop = backend.place(OrderRequest(
        canonical="XAUUSD", direction="BUY", lots=0.1,
        stop_loss=None, take_profit=4020.0,
    ))
    check("execution: a missing stop is refused",
          no_stop.ok is False and "stop loss" in no_stop.reason.lower(),
          no_stop.reason)


def test_signal_surfaces_the_named_rule():
    section("5. THE SIGNAL LAYER FORWARDS THE RULE NAME")

    source = inspect.getsource(signals_module.open_position)

    check("signals reads the broker's blocking_rule",
          'refusal.get("blocking_rule")' in source,
          "the named rule would be flattened to RISK_GOVERNOR")
    check("signals returns it as blocking_rule",
          '"blocking_rule": refusal.get("blocking_rule")' in source)

    # Parsed, not grepped: the rule names must be in the safety table.
    from core import gate_policy

    check("MANDATORY_STOP_LOSS is declared SAFETY",
          gate_policy.classify("MANDATORY_STOP_LOSS") == gate_policy.SAFETY)
    check("MANDATORY_TAKE_PROFIT is declared SAFETY",
          gate_policy.classify("MANDATORY_TAKE_PROFIT") == gate_policy.SAFETY)


# ============================================================
# 2. THE STOP IS NEVER MOVED
# ============================================================

def test_stop_never_moves():
    section("6. THE STOP AND TARGET SURVIVE RESCANS")

    book = fresh_book()

    position = refuse(book, stop_loss=3990.0, take_profit=4020.0)

    original_stop = position.stop_loss
    original_target = position.take_profit

    for price in (4001.0, 4010.0, 4019.0, 4002.0, 3995.0):
        book.update("XAUUSD", price)
        book.mark_to_market({"XAUUSD": price})

    check("the stop never moved", position.stop_loss == original_stop,
          f"{original_stop} -> {position.stop_loss}")
    check("the target never moved",
          position.take_profit == original_target,
          f"{original_target} -> {position.take_profit}")
    check("the position is still open", not position.closed)

    # A stop that is moved further away is the specific failure the
    # brief names. There is no trailing code in the paper path, and a
    # source check keeps it that way.
    source = open(
        os.path.join(ROOT, "paper", "broker.py"), encoding="utf-8-sig"
    ).read()
    tree = ast.parse(source)

    writes = []
    for node in ast.walk(tree):
        targets = []
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            targets = [node.target]

        for target in targets:
            if (isinstance(target, ast.Attribute)
                    and target.attr in ("stop_loss", "take_profit")
                    and isinstance(target.value, ast.Name)
                    and target.value.id == "position"):
                writes.append((node.lineno, target.attr))

    check("the broker assigns a position's stop only at construction",
          writes == [], str(writes))


# ============================================================
# 3. BASKET PROFIT TAKING NAMES ITSELF
# ============================================================

def test_basket_close_reason_and_attribution():
    section("7. BASKET_CLOSE RECORDS BASKET_PROFIT / BOT")

    book = fresh_book()

    refuse(book, stop_loss=3990.0, take_profit=4020.0)

    for position in book.open_positions():
        position.current = 4018.0

    records = book.close_all(
        reason="BASKET_PROFIT", closed_by=BOT,
    )

    check("the basket close produced a record", len(records) == 1,
          str(len(records)))
    record = records[0]

    check("the reason is BASKET_PROFIT",
          record["close_reason"] == "BASKET_PROFIT",
          str(record.get("close_reason")))
    check("the closer is the bot", record["closed_by"] == BOT,
          str(record.get("closed_by")))
    check("it classifies as a strategy exit",
          record["close_kind"] == STRATEGY_EXIT,
          str(record.get("close_kind")))
    check("close_kind() agrees",
          close_kind("BASKET_PROFIT", BOT) == STRATEGY_EXIT)

    # The scanner must pass the reason and the closer, not rely on a
    # default that says a person did it.
    scanner = ast.parse(open(
        os.path.join(ROOT, "scanner.py"), encoding="utf-8-sig"
    ).read())

    close_calls = [
        node for node in ast.walk(scanner)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "close_all"
    ]

    check("the scanner calls close_all once", len(close_calls) == 1,
          str(len(close_calls)))

    if close_calls:
        keywords = {kw.arg: kw.value for kw in close_calls[0].keywords}
        reason = keywords.get("reason")
        closer = keywords.get("closed_by")

        check("scanner: reason=BASKET_PROFIT",
              isinstance(reason, ast.Constant)
              and reason.value == "BASKET_PROFIT",
              ast.dump(reason) if reason else "missing")
        check("scanner: closed_by=BOT",
              isinstance(closer, ast.Name) and closer.id == "BOT",
              ast.dump(closer) if closer else "missing")

    record_close_calls = [
        node for node in ast.walk(scanner)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "record_close"
    ]

    check("the scanner tells the basket manager the same reason",
          bool(record_close_calls)
          and any(
              isinstance(arg, ast.Constant)
              and arg.value == "BASKET_PROFIT"
              for arg in record_close_calls[0].args
          ),
          "record_close does not name BASKET_PROFIT")


# ============================================================
# 4. THE COOLDOWN IS IN SETUP BARS AND BLOCKS RE-ENTRY
# ============================================================

def test_basket_uses_the_adaptive_pullbacks():
    section("8. THE 70% / 60% PULLBACKS ACTUALLY USE PRICE AND ATR")

    def analysis_for(atr, resistance=None, support=None):
        return {
            "canonical": "XAUUSD",
            "timeframes": {
                "M15": {"indicators": {"atr": {"value": atr}}},
            },
            "key_levels": {
                "resistance": ({"price": resistance}
                               if resistance is not None else {}),
                "support": ({"price": support}
                            if support is not None else {}),
            },
        }

    # ---- Level proximity: 70% ----
    manager = BasketManager()
    book = fresh_book()
    position = refuse(book, stop_loss=3990.0, take_profit=4020.0)

    position.current = position.entry + 0.10

    verdict = manager.evaluate(book, {
        "XAUUSD": analysis_for(
            atr=10.0, resistance=position.current + 2.0,
        ),
    })

    check("price within 1 ATR of resistance pulls the target to 70%",
          "Pulled back to 70%" in verdict.get("basis", ""),
          verdict.get("basis"))

    # ---- Momentum: 60%, measured in PRICE not dollars ----
    #
    # atr = 1.0 and a 0.4 move is 0.4 ATR. The money made on it is
    # about $2.80, and dividing DOLLARS by a 1.0 ATR would wrongly
    # look like 2.8 ATR and fire the 60% pull.
    manager = BasketManager()
    book = fresh_book()
    position = refuse(book, stop_loss=3990.0, take_profit=4020.0)

    position.current = position.entry + 0.40

    verdict = manager.evaluate(book, {
        "XAUUSD": analysis_for(atr=1.0, resistance=position.current + 50.0),
    })

    check("a 0.4 ATR move does NOT trigger the 2.0 ATR momentum pull",
          "consumed" not in verdict.get("basis", ""),
          verdict.get("basis"))

    # A genuine 2+ ATR price move does.
    position.current = position.entry + 2.1

    verdict = manager.evaluate(book, {
        "XAUUSD": analysis_for(atr=1.0, resistance=position.current + 50.0),
    })

    check("a 2.1 ATR move pulls the target to 60%",
          "Pulled back to 60%" in verdict.get("basis", ""),
          verdict.get("basis"))

    # The scanner must hand evaluate() the analyses themselves, not the
    # {analysis, signal} envelopes that contain them.
    scanner_source = open(
        os.path.join(ROOT, "scanner.py"), encoding="utf-8-sig"
    ).read()

    check("the scanner passes the analyses, not the envelopes",
          "basket.evaluate(broker, analyses)" in scanner_source,
          "the ATR and level pulls would be silently skipped")


def test_cooldown_counts_setup_bars():
    section("9. A COOLDOWN IS 12 SETUP-TIMEFRAME BARS")

    manager = BasketManager()
    span = 900          # M15
    start = 1_800_000_000.0

    manager.start_cooldown(
        "XAUUSD", bars=config.RESHOT_COOLDOWN_BARS,
        bar_close=start, span_seconds=span,
    )

    check("the configured cooldown is 12 bars",
          config.RESHOT_COOLDOWN_BARS == 12,
          str(config.RESHOT_COOLDOWN_BARS))

    check("no bar has closed yet",
          manager.observe("XAUUSD", start, span)
          == config.RESHOT_COOLDOWN_BARS)

    # Eleven bars closed: still one to go, so a re-entry is still
    # blocked. This is the case the old 3-second tick could not see.
    remaining = manager.observe("XAUUSD", start + 11 * span, span)
    check("after 11 bars, 1 remains", remaining == 1, str(remaining))
    check("re-entry is still blocked at 11 bars",
          manager.blocked_reason("XAUUSD") is not None,
          str(manager.blocked_reason("XAUUSD")))

    remaining = manager.observe("XAUUSD", start + 12 * span, span)
    check("the twelfth bar clears it", remaining == 0, str(remaining))
    check("re-entry is allowed after 12 bars",
          manager.blocked_reason("XAUUSD") is None)

    # A partial bar must not count, or the cooldown expires early.
    manager.start_cooldown(
        "XAUUSD", bars=12, bar_close=start, span_seconds=span,
    )
    manager.observe("XAUUSD", start + span - 1, span)
    check("a partial bar does not advance the cooldown",
          manager.in_cooldown("XAUUSD") == 12,
          str(manager.in_cooldown("XAUUSD")))


def test_cooldown_blocks_the_decision_gate():
    section("10. THE DECISION GATE REFUSES BASKET_COOLDOWN")

    manager = BasketManager()
    manager.start_cooldown("XAUUSD", bars=12)

    check("the manager blocks with a stated reason",
          "cooling down" in (manager.blocked_reason("XAUUSD") or ""),
          str(manager.blocked_reason("XAUUSD")))

    decision_source = open(
        os.path.join(ROOT, "core", "decision.py"), encoding="utf-8-sig"
    ).read()

    check("decision.py reads the basket cooldown",
          "get_basket_manager().blocked_reason(canonical)"
          in decision_source)
    check("decision.py refuses with the named rule",
          'refuse("BASKET_COOLDOWN", blocked)' in decision_source)

    scanner_source = open(
        os.path.join(ROOT, "scanner.py"), encoding="utf-8-sig"
    ).read()

    tick_calls = [
        node for node in ast.walk(ast.parse(scanner_source))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "tick"
    ]

    check("the scanner no longer ticks on every 3-second pass",
          tick_calls == [], str([node.lineno for node in tick_calls]))
    check("the scanner advances cooldowns by closed bars",
          "basket.observe(" in scanner_source)


def test_reentry_still_passes_every_other_gate():
    section("11. AFTER THE COOLDOWN, EVERY OTHER GATE STILL RUNS")

    manager = BasketManager()
    manager.start_cooldown("XAUUSD", bars=1)
    manager.tick(1)

    check("the cooldown is clear", manager.in_cooldown("XAUUSD") == 0)

    book = fresh_book()

    # Mandatory protection still applies after a cooldown.
    refused = refuse(book, stop_loss=None, take_profit=4020.0)
    check("a missing stop is still refused after the cooldown",
          refused is None)

    # The lot cap still applies.
    capped = refuse(
        book, lots=99.0, stop_loss=3990.0, take_profit=4020.0,
    )
    check("the lot cap still applies after the cooldown",
          capped is not None and capped.lots <= 0.20,
          str(getattr(capped, "lots", None)))

    # The risk governor is still consulted, even with the cooldown
    # clear and both legs present.
    governed = fresh_book()
    governed.governed = True
    governed._risk_gate = lambda: {
        "reason": "Forced governor refusal for the test.",
        "checks": [{"name": "Daily loss limit", "pass": False}],
    }

    blocked = refuse(governed, stop_loss=3990.0, take_profit=4020.0)

    check("the governor still refuses after the cooldown",
          blocked is None
          and "Forced governor refusal"
          in str((governed.last_refusal or {}).get("reason")),
          str(governed.last_refusal))


# ============================================================
# MAIN
# ============================================================

def main():
    print()
    print("=" * 72)
    print("MANDATORY PROTECTION, BASKET PROFIT AND RE-ENTRY")
    print("=" * 72)

    test_missing_stop_is_refused()
    test_missing_target_is_refused()
    test_wrong_side_legs_are_refused()
    test_manual_and_execution_refuse()
    test_signal_surfaces_the_named_rule()
    test_stop_never_moves()
    test_basket_close_reason_and_attribution()
    test_basket_uses_the_adaptive_pullbacks()
    test_cooldown_counts_setup_bars()
    test_cooldown_blocks_the_decision_gate()
    test_reentry_still_passes_every_other_gate()

    print()
    print("=" * 72)
    print(f"RESULT: {PASS[0]} passed, {FAIL[0]} failed")
    print("=" * 72)

    return 1 if FAIL[0] else 0


if __name__ == "__main__":
    sys.exit(main())
