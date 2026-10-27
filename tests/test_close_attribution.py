"""
WHO CLOSED THAT TRADE, AND THE LAST UNCLASSIFIED GATE.
=====================================================

TWO THINGS THIS PINS
--------------------

**1. OPEN_RISK_CAP was unclassified.**

`core/gate_policy.py` had no entry for it, so `classify()` fell through to
`DEFAULT_CLASS = SAFETY`. The behaviour was right and the omission was
invisible - which is what the fail-closed default is for, and also what
it cannot report. `tests/test_rule_name_agreement.py` cross-checks every
name `decision.py` refuses with against the table, and was FAILING on
exactly this one: a money gate that was SAFETY by accident rather than by
decision.

**2. A close did not say who made it.**

`signals.close_position` hardcoded `reason="MANUAL"` for every close that
was not a stop or a target. Two callers above it - `core/manual.py` and
`execution/paper_backend.py` - each accepted a `reason` parameter and then
DISCARDED it, calling `close_position(ticket)` with nothing. So the word
was constant, and a constant carries no information.

On 2026-10-15 two positions were flattened. The record said `MANUAL`. The
operator confirmed they had closed them by hand - but nothing in the
ledger would have distinguished that from an unattended routine doing it
without supervision, and there is no order journal for paper closes, so
the ledger was the only account.

So now:

  * `signals.close_position` REQUIRES a reason and raises without one.
    A default would be worse than the hardcode, because a default looks
    deliberate.
  * `closed_by` records WHO, separately from `close_reason`, which records
    WHAT happened.
  * both callers pass their reason through instead of dropping it
  * a breached stop still fills as STOP by the BOT, whatever was asked

THE TEST THAT CAN FAIL
----------------------

Each case asserts the opposite of the one before it:

  * a close with no reason RAISES rather than inventing one
  * a human click records HUMAN CLOSE and closed_by=operator
  * the order path records ORDER CLOSE and closed_by=order_path
  * a stop reached by price records STOP and closed_by=bot
  * a target reached by price records TARGET and closed_by=bot
  * a breached stop overrides the caller's reason
  * a reason that is passed through is the one that lands
  * OPEN_RISK_CAP is declared SAFETY, KEPT, never relaxed, and the
    policy table has nothing unclassified

ISOLATION. config.DATA_DIR and ALGOCORTEX_AUDIT_DIR point at a temp
directory. Nothing real is read or written. No broker, no network.

Run with:  python tests/test_close_attribution.py
"""
import ast
import inspect
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
import explorer
from core import gate_policy
from paper import broker as B

_tests = []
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


def test(fn):
    _tests.append((fn.__name__, fn))
    return fn


def _fresh():
    """
    A throwaway broker with the LIVE risk governor switched off.

    `reset_broker()` hands back the module SINGLETON, and the singleton
    is `governed=True`. A governed broker reads and writes the real risk
    ledger in `logs/governor.json`, so a test that opens a position
    through it inherits whatever the live bot recorded that day.

    That is not hypothetical. On 2026-10-15 the governor halted on four
    consecutive losses, and every `open_position` in this file silently
    returned None - a refusal, not a failure - so four tests errored on
    `NoneType.ticket` for reasons that had nothing to do with what they
    were checking.

    `governed=False` is the supported way out, and the reason
    PaperBroker's own comment gives: ad-hoc brokers are ungoverned so
    they do not inherit the live ledger. This test is about who closed a
    trade, not about the risk ceiling, so the ceiling has no business in
    it.
    """
    d = os.path.join(_TEMP, "attrib")
    os.makedirs(d, exist_ok=True)
    config.DATA_DIR = d
    B.reset_broker(balance=10000.0)
    broker = B.get_broker()
    broker.governed = False
    # A previous test may have replaced `_risk_gate` on the singleton
    # (the forced-refusal contract test does). `reset_broker` reuses the
    # instance, so the override would follow it here and refuse every
    # open for a reason that belongs to another test.
    broker.__dict__.pop("_risk_gate", None)
    return broker


def _gold(bk, entry=4148.0, stop=4140.0, target=4160.0):
    return bk.open_position("XAUUSD", "BUY", 0.07, entry, stop, target)


# ============================================================
# 1. NO REASON IS NO CLOSE
# ============================================================

@test
def test_closing_without_a_reason_raises():
    """
    The whole point. A close that cannot say who made it is not a
    record, so the call fails loudly instead of inventing a word.
    """
    from core import signals as signal_engine

    bk = _fresh()
    position = _gold(bk)

    raised = False
    try:
        signal_engine.close_position(position.ticket)
    except ValueError as exc:
        raised = True
        check("no reason: the error names the requirement",
              "requires a reason" in str(exc), str(exc)[:90])
        check("no reason: and it lists the accepted values",
              "STOP" in str(exc) and "HUMAN CLOSE" in str(exc),
              str(exc)[:90])
    except Exception as exc:                     # noqa: BLE001
        check("no reason: raised ValueError, not %s" % type(exc).__name__,
              False, str(exc)[:90])

    check("no reason: it raised", raised,
          "a close happened without ever saying who made it")
    check("no reason: and the position is still open",
          len(bk.open_positions()) == 1, str(len(bk.open_positions())))
    check("no reason: and nothing was recorded as closed",
          len(bk.closed) == 0, str(len(bk.closed)))

    B.reset_broker(balance=None)


@test
def test_a_blank_reason_is_also_refused():
    from core import signals as signal_engine

    bk = _fresh()
    position = _gold(bk)

    for blank in ("", "   "):
        raised = False
        try:
            signal_engine.close_position(position.ticket, reason=blank)
        except ValueError:
            raised = True
        check("blank reason %r is refused" % blank, raised)

    B.reset_broker(balance=None)


# ============================================================
# 2. THE BOT'S OWN EXITS
# ============================================================

@test
def test_a_stop_reached_by_price_records_stop_by_bot():
    bk = _fresh()
    position = _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)

    bk.update("XAUUSD", 4139.0)          # through the stop
    record = bk.closed[-1] if bk.closed else None

    check("stop: the position closed", record is not None)
    if record:
        check("stop: close_reason is STOP",
              record.get("close_reason") == "STOP",
              str(record.get("close_reason")))
        check("stop: closed_by is the bot, not a person",
              record.get("closed_by") == B.BOT,
              str(record.get("closed_by")))
        check("stop: it filled at the stop, not the market",
              abs(float(record.get("current")) - 4140.0) < 1e-6,
              str(record.get("current")))

    B.reset_broker(balance=None)


@test
def test_a_target_reached_by_price_records_target_by_bot():
    bk = _fresh()
    _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)

    bk.update("XAUUSD", 4161.0)          # through the target
    record = bk.closed[-1] if bk.closed else None

    check("target: the position closed", record is not None)
    if record:
        check("target: close_reason is TARGET",
              record.get("close_reason") == "TARGET",
              str(record.get("close_reason")))
        check("target: closed_by is the bot",
              record.get("closed_by") == B.BOT,
              str(record.get("closed_by")))

    B.reset_broker(balance=None)


# ============================================================
# 3. A HUMAN, AND AN AUTOMATED ROUTINE - AND THEY DIFFER
# ============================================================

@test
def test_a_human_click_is_recorded_as_a_person():
    from core import manual as manual_engine

    bk = _fresh()
    position = _gold(bk)

    manual_engine.close_position(position.ticket)
    record = bk.closed[-1] if bk.closed else None

    check("human: the position closed", record is not None)
    if record:
        check("human: close_reason says a person",
              record.get("close_reason") == "HUMAN CLOSE",
              str(record.get("close_reason")))
        check("human: closed_by is the operator",
              record.get("closed_by") == B.OPERATOR,
              str(record.get("closed_by")))

    B.reset_broker(balance=None)


@test
def test_the_order_path_is_recorded_as_automated():
    from execution import paper_backend

    bk = _fresh()
    position = _gold(bk)

    backend = paper_backend.PaperBackend()
    backend.close(int(position.ticket))
    record = bk.closed[-1] if bk.closed else None

    check("order path: the position closed", record is not None)
    if record:
        check("order path: close_reason says an order closed it",
              record.get("close_reason") == "ORDER CLOSE",
              str(record.get("close_reason")))
        check("order path: closed_by is NOT the operator",
              record.get("closed_by") == B.ORDER_PATH,
              str(record.get("closed_by")))
        check("order path: so a routine is distinguishable from a person",
              record.get("closed_by") != B.OPERATOR)

    B.reset_broker(balance=None)


@test
def test_the_two_are_different_records():
    """
    The original defect, stated as a test. One human close and one
    routine close must not produce the same pair of fields, or the
    ledger says nothing about who acted.
    """
    from core import manual as manual_engine
    from execution import paper_backend

    bk = _fresh()
    a = _gold(bk)
    b = _gold(bk, entry=4148.5)

    manual_engine.close_position(a.ticket)
    paper_backend.PaperBackend().close(int(b.ticket))

    records = bk.closed
    check("pair: two records", len(records) == 2, str(len(records)))
    if len(records) == 2:
        check("pair: different close_reasons",
              records[0].get("close_reason") != records[1].get("close_reason"),
              "%s vs %s" % (records[0].get("close_reason"),
                            records[1].get("close_reason")))
        check("pair: different initiators",
              records[0].get("closed_by") != records[1].get("closed_by"),
              "%s vs %s" % (records[0].get("closed_by"),
                            records[1].get("closed_by")))

    B.reset_broker(balance=None)


# ============================================================
# 4. THE REASON IS PASSED THROUGH, NOT DISCARDED
# ============================================================

@test
def test_a_custom_reason_survives_to_the_record():
    """
    `core/manual.py` and `execution/paper_backend.py` both accepted a
    `reason` and threw it away. A caller could say "this was a risk-off
    flatten" and the record would not have shown it.
    """
    from core import signals as signal_engine

    bk = _fresh()
    position = _gold(bk)

    signal_engine.close_position(
        position.ticket, reason="RISK OFF FLATTEN", closed_by=B.OPERATOR)
    record = bk.closed[-1] if bk.closed else None

    check("passthrough: the reason is the one that was given",
          record and record.get("close_reason") == "RISK OFF FLATTEN",
          str(record and record.get("close_reason")))

    B.reset_broker(balance=None)


@test
def test_a_breached_stop_overrides_the_callers_reason():
    """
    The protective order wins. The caller asked for a market close but
    the stop was already through, so the position fills at the stop and
    the record must say the BOT closed it - otherwise a human's exit is
    recorded as though they chose the level.
    """
    from core import signals as signal_engine

    bk = _fresh()
    position = _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)
    bk.mark_to_market({"XAUUSD": 4135.0})   # through the stop, not closed

    signal_engine.close_position(
        position.ticket, reason="HUMAN CLOSE", closed_by=B.OPERATOR)
    record = bk.closed[-1] if bk.closed else None

    check("breached stop: it filled as STOP, not as the request",
          record and record.get("close_reason") == "STOP",
          str(record and record.get("close_reason")))
    check("breached stop: and the bot is recorded as the closer",
          record and record.get("closed_by") == B.BOT,
          str(record and record.get("closed_by")))

    B.reset_broker(balance=None)


@test
def test_the_result_echoes_both_fields():
    from core import signals as signal_engine

    bk = _fresh()
    position = _gold(bk)

    out = signal_engine.close_position(
        position.ticket, reason="HUMAN CLOSE", closed_by=B.OPERATOR)

    check("echo: the caller is told what was recorded",
          out.get("close_reason") == "HUMAN CLOSE"
          and out.get("closed_by") == B.OPERATOR,
          "%s / %s" % (out.get("close_reason"), out.get("closed_by")))

    B.reset_broker(balance=None)


@test
def test_no_close_path_hardcodes_manual_anymore():
    """
    The literal that caused it. Checked across the three files that
    close a paper position, so the word cannot creep back in.
    """
    import inspect

    from core import manual as manual_engine
    from core import signals as signal_engine
    from execution import paper_backend

    # Parsed, not grepped.
    #
    # `inspect.getsource` returns the whole module, and this function's
    # docstring quotes the old call verbatim in order to explain what
    # changed - so a substring check matches its own explanation. The AST
    # sees only real code, so a docstring cannot make this pass or fail.
    import ast

    tree = ast.parse(inspect.getsource(signal_engine))

    def _hardcoded_manual(node):
        for call in ast.walk(node):
            if not isinstance(call, ast.Call):
                continue
            for kw in call.keywords:
                if (kw.arg == "reason"
                        and isinstance(kw.value, ast.Constant)
                        and kw.value.value == "MANUAL"):
                    return True
        return False

    check("source: signals.close_position does not hardcode it",
          not _hardcoded_manual(
              next(n for n in tree.body
                   if isinstance(n, ast.FunctionDef)
                   and n.name == "close_position")),
          "the constant is back")

    check("source: and no function in the module passes reason=MANUAL",
          not any(_hardcoded_manual(n) for n in tree.body
                  if isinstance(n, ast.FunctionDef)),
          "some other close path hardcodes it")

    check("source: manual.close_position passes its reason through",
          "reason=reason" in inspect.getsource(manual_engine.close_position)
          and "closed_by=OPERATOR" in inspect.getsource(
              manual_engine.close_position),
          "the reason is being discarded again")

    backend_src = inspect.getsource(paper_backend.PaperBackend.close)
    check("source: paper_backend.close passes its reason through",
          "reason=reason" in backend_src
          and "closed_by=ORDER_PATH" in backend_src,
          "the order path is discarding its reason again")


# ============================================================
# 5. OPEN_RISK_CAP IS DECLARED, NOT ACCIDENTALLY SAFETY
# ============================================================

# ============================================================
# 6. A GOVERNOR REFUSAL MUST NOT CRASH THE PASS
# ============================================================

@test
def test_the_refusal_guard_precedes_the_dereference():
    """
    The defect, stated as an order.

    `signals.open_position` stamps `position.attribution` on the object
    `broker.open_position` returned. That object is **None whenever the
    risk governor refuses** - which is documented, is the normal way the
    daily loss ceiling and the consecutive-loss halt say no, and is not
    an error.

    The `if position is None` guard existed, but sat BELOW the stamping,
    so it was dead code. The first time the governor halted, every scan
    pass died with:

        AttributeError: 'NoneType' object has no attribute 'attribution'

    and the autopilot went to state ERROR and stayed there. A safety
    control working exactly as designed took the engine down with it.

    Checked by PARSING, not by reading: the guard's line number has to
    come before the assignment's. A comment, a docstring, or a
    reordering cannot satisfy this.
    """
    import ast

    from core import signals as sig

    tree = ast.parse(inspect.getsource(sig))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "open_position")

    guard_line = None
    deref_line = None

    for node in ast.walk(fn):
        if isinstance(node, ast.If):
            test = node.test
            if (isinstance(test, ast.Compare)
                    and isinstance(test.left, ast.Name)
                    and test.left.id == "position"
                    and isinstance(test.comparators[0], ast.Constant)
                    and test.comparators[0].value is None):
                if guard_line is None or node.lineno < guard_line:
                    guard_line = node.lineno

        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (isinstance(target, ast.Attribute)
                        and target.attr == "attribution"
                        and isinstance(target.value, ast.Name)
                        and target.value.id == "position"):
                    deref_line = node.lineno

    check("guard: the None check exists", guard_line is not None)
    check("guard: the attribution stamp exists", deref_line is not None)
    check("guard: the guard comes FIRST, so it is not dead code",
          guard_line is not None and deref_line is not None
          and guard_line < deref_line,
          "guard at line %s, dereference at line %s"
          % (guard_line, deref_line))


@test
def test_a_governor_refusal_returns_none_and_says_why():
    """
    The precondition that made the crash possible, asserted directly.

    `PaperBroker.open_position` returns **None** when the risk governor
    refuses, and puts the reason on `last_refusal`. That is documented on
    the method and it is the normal way the daily loss ceiling and the
    consecutive-loss halt say no - not an error, not an exception.

    So the caller must treat None as a refusal. It did not, and the
    AttributeError followed. The end-to-end path is guarded by the
    ordering test above, which is exact; this pins the contract that
    makes the ordering matter, and that the reason survives for the
    dashboard.

    Reaching `signals.open_position` itself would need a full `analysis`
    dict that clears every gate up to the risk one, which is a large
    fixture for a fact the ordering check already guarantees. So the
    contract is tested here and the ordering there, and neither pretends
    to be the other.
    """
    bk = _fresh()
    bk.governed = True

    bk._risk_gate = lambda: {
        "reason": "Forced refusal for the test.",
        "checks": [{"name": "Daily loss limit", "pass": False,
                    "detail": "forced"}],
    }

    result = bk.open_position("XAUUSD", "BUY", 0.07, 4148.0,
                              4140.0, 4160.0)

    check("refusal contract: the broker returns None, not an exception",
          result is None, str(result)[:80])
    check("refusal contract: and nothing was opened",
          bk.open_positions() == [],
          str([p.ticket for p in bk.open_positions()]))
    check("refusal contract: the reason is on last_refusal for the UI",
          "Forced refusal" in str((bk.last_refusal or {}).get("reason")),
          str((bk.last_refusal or {}).get("reason"))[:80])
    check("refusal contract: named as the risk governor, not a mystery",
          (bk.last_refusal or {}).get("checks") is not None)

    B.reset_broker(balance=None)


@test
def test_open_risk_cap_is_declared_safety():
    check("declared: it is in the table",
          "OPEN_RISK_CAP" in gate_policy.GATE_CLASSES)
    check("declared: as SAFETY",
          gate_policy.classify("OPEN_RISK_CAP") == gate_policy.SAFETY,
          str(gate_policy.classify("OPEN_RISK_CAP")))
    check("declared: the whole table is classified",
          gate_policy.unclassified() == [], str(gate_policy.unclassified()))


@test
def test_open_risk_cap_is_kept_and_never_relaxed():
    check("kept: it is in KEPT_GATES",
          "OPEN_RISK_CAP" in explorer.KEPT_GATES)
    check("kept: it is NOT relaxed",
          "OPEN_RISK_CAP" not in explorer.RELAXED_GATES)
    check("kept: kept() is True", explorer.kept("OPEN_RISK_CAP"))
    check("kept: relaxed() is False", not explorer.relaxed("OPEN_RISK_CAP"))


@test
def test_the_safety_relaxations_are_still_only_the_two_named_ones():
    """
    Declaring one more SAFETY gate must not quietly widen what the
    explorer may relax. The two named overrides are the whole exception.
    """
    relaxed_safety = [g for g in explorer.RELAXED_GATES
                      if gate_policy.is_safety(g)]
    check("relaxed: only the named overrides are SAFETY-classified",
          set(relaxed_safety) <= set(explorer.SAFETY_OVERRIDES),
          str(relaxed_safety))
    check("relaxed: GROUP_CAP and OPEN_RISK_CAP are not among them",
          "GROUP_CAP" not in relaxed_safety
          and "OPEN_RISK_CAP" not in relaxed_safety,
          str(relaxed_safety))


# ============================================================
# 7. THE ACTIVITY REPORT COUNTS OPERATOR CLOSES
# ============================================================
#
# On 2026-10-27 the activity panel reported `manual_closed = 0` for a
# run with ten operator closes. `source` was inferred from whether a
# pattern name contained "MANUAL", which is a property of how a trade
# was OPENED. Every CLOSE ALL therefore counted as a bot trade and the
# panel showed a 67% win rate for a book a person had flattened.
#
# The ledger had the answer all along (`closed_by = operator`). These
# tests pin the report to it, and pin the per-run counter that makes
# contamination visible on the dashboard instead of having to be
# reconstructed afterwards.

@test
def test_an_operator_close_is_not_counted_as_a_bot_trade():
    from server import _paper_activity

    bk = _fresh()

    bot = _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)
    hand = _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)

    # The person flattens one before either target is reached. Closing
    # first matters: a single mark-to-market at 4161 would have closed
    # both as bot targets and proved nothing.
    bk.close_position(hand.ticket, price=4150.0, reason="CLOSE ALL",
                      closed_by=B.OPERATOR)

    # The bot's trade is left alone and reaches its target.
    bk.update("XAUUSD", 4161.0)

    report = _paper_activity()
    by_ticket = {r["ticket"]: r for r in report["closed"]}

    check("activity: the CLOSE ALL is attributed to the operator",
          by_ticket[hand.ticket]["source"] == "manual",
          str(by_ticket[hand.ticket]["source"]))
    check("activity: the target is attributed to the bot",
          by_ticket[bot.ticket]["source"] == "bot",
          str(by_ticket[bot.ticket]["source"]))

    summary = report["summary"]
    check("summary: one bot close", summary["bot_closed"] == 1,
          str(summary["bot_closed"]))
    check("summary: one manual close", summary["manual_closed"] == 1,
          str(summary["manual_closed"]))
    check("summary: the operator close is named in the note",
          "manual" in report["note"].lower())

    # The whole point: the statistics are the bot's alone. The hand
    # close is not evidence for or against the strategy.
    check("summary: net is the bot's result only",
          abs(summary["net"] - by_ticket[bot.ticket]["profit"]) < 0.01,
          "%s vs %s" % (summary["net"],
                        by_ticket[bot.ticket]["profit"]))
    check("summary: the manual trade's profit is excluded",
          abs(summary["net"] - summary["gross_win"]) < 0.01)

    B.reset_broker(balance=None)


@test
def test_the_run_counter_says_how_many_closes_a_person_made():
    """
    A lifetime count cannot answer "is THIS run contaminated?" - the 34
    pre-run closes would swamp a run of ten trades. The marker's first
    ticket is the boundary, and moving it by one must move the count.
    """
    import json
    import tempfile

    import server
    from server import _paper_activity

    bk = _fresh()
    first = _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)
    second = _gold(bk, entry=4148.0, stop=4140.0, target=4160.0)

    bk.close_position(second.ticket, price=4150.0, reason="CLOSE ALL",
                      closed_by=B.OPERATOR)
    bk.update("XAUUSD", 4161.0)          # the first reaches its target

    marker = os.path.join(tempfile.mkdtemp(prefix="acortex_run_"),
                          "session_run.json")
    original = server._PAPER_RUN_MARKER
    server._PAPER_RUN_MARKER = type(original)(marker)

    try:
        with open(marker, "w", encoding="utf-8") as fh:
            json.dump({"run_label": "TEST_RUN",
                       "first_ticket": first.ticket}, fh)

        summary = _paper_activity()["summary"]
        check("run: both closes are inside the run",
              summary["run_closed"] == 2, str(summary["run_closed"]))
        check("run: the operator close is counted",
              summary["run_manual_closed"] == 1,
              str(summary["run_manual_closed"]))
        check("run: the run is marked contaminated",
              summary["contaminated"] is True)
        check("run: the label travels with the count",
              summary["run_label"] == "TEST_RUN",
              str(summary["run_label"]))

        # Same account, same closes, a marker one ticket later: the
        # contaminated run is behind us and the counter resets.
        with open(marker, "w", encoding="utf-8") as fh:
            json.dump({"run_label": "NEXT_RUN",
                       "first_ticket": second.ticket + 1}, fh)

        summary = _paper_activity()["summary"]
        check("run: a later boundary reports no closes",
              summary["run_closed"] == 0, str(summary["run_closed"]))
        check("run: and no contamination",
              summary["contaminated"] is False)
        check("run: while the lifetime count still sees both",
              summary["closed_count"] == 2, str(summary["closed_count"]))
    finally:
        server._PAPER_RUN_MARKER = original
        B.reset_broker(balance=None)


@test
def test_the_classifier_reads_the_closer_not_the_pattern_names():
    """
    Each case asserts the opposite of the one before it, so a
    classifier that always answers "bot" fails, and one that always
    answers "manual" fails too.
    """
    from server import _paper_close_source

    cases = [
        # (description, record, expected)
        ("operator + strategy patterns",
         {"closed_by": B.OPERATOR, "close_reason": "CLOSE ALL",
          "pattern_names": ["BULLISH PIN BAR", "BULLISH ENGULFING"]},
         "manual"),
        ("bot + STOP",
         {"closed_by": B.BOT, "close_reason": "STOP",
          "pattern_names": ["BULLISH PIN BAR"]},
         "bot"),
        ("legacy row, no closer, TARGET",
         {"close_reason": "TARGET", "pattern_names": ["HAMMER"]},
         "bot"),
        ("legacy row, no closer, CLOSE ALL",
         {"close_reason": "CLOSE ALL", "pattern_names": ["HAMMER"]},
         "manual"),
        ("legacy row, operator flat for restart",
         {"close_reason": "OPERATOR FLAT FOR RESTART",
          "pattern_names": ["HAMMER"]},
         "manual"),
        ("legacy manual order",
         {"close_reason": "MANUAL", "pattern_names": ["MANUAL"]},
         "manual"),
        ("order path is neither",
         {"closed_by": B.ORDER_PATH, "close_reason": "ORDER CLOSE"},
         "unknown"),
        ("restored stop is still the strategy's",
         {"closed_by": "unknown", "close_reason": "STOP"},
         "bot"),
    ]

    for label, record, expected in cases:
        got = _paper_close_source(record)
        check("classifier: %s -> %s" % (label, expected),
              got == expected, "got %r" % got)


def main():
    print("=" * 74)
    print("CLOSE ATTRIBUTION + OPEN_RISK_CAP - %d tests" % len(_tests))
    print("=" * 74)
    for name, fn in _tests:
        try:
            fn()
        except Exception as exc:
            _results["fail"] += 1
            print("  ERROR %s: %s: %s" % (name, type(exc).__name__, exc))
    print()
    print("RESULT: %d passed, %d failed"
          % (_results["pass"], _results["fail"]))
    return 1 if _results["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
