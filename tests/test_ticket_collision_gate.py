"""
TICKET COLLISION GATE - a duplicate must stop the bot, a legacy one must not.
========================================================================

WHAT THIS PINS
--------------

`next_ticket` was seeded from a file that lagged the ledger, so it issued
numbers already in the closed history and one number named several
different trades. `close_position(ticket)` then resolved a CLOSE ALL to
whichever it found first, which is how two records came to carry an exit
price ~35 points from every sibling and an R of about 6 on a 1.5R target.

`position_uid` is now the real identity, and `_next_ticket` checks the
live ledger on every issue. That stops NEW collisions and repairs no
history, so `paper/state_audit.py` now has to tell two things apart:

  BLOCK   two OPEN positions on one number, or two records the ticket fix
          itself created (they carry a position_uid) on one number. That
          is the fault live today and the exact condition under which a
          close resolves to the wrong position. New entries stop.

  REPORT  collisions confined to records written BEFORE the fix, which
          carry no position_uid. Real ones exist - seven tickets name two
          or three trades each. They are counted, shown, excluded from
          every figure, and they do NOT block, because no action can
          clear them and a permanent block is a block people ignore.

THE TEST THAT CAN FAIL
----------------------

Each case below asserts the OPPOSITE of the one before it, so a change
that simply always-blocks or never-blocks fails immediately:

  * two open positions on one number        -> refuses
  * two post-fix records on one number      -> refuses
  * an open position on a post-fix number   -> refuses
  * legacy duplicates only                  -> does NOT refuse, but reports

A real one, not a synthetic: the live ledger's own 7 legacy collisions
must NOT block, or re-arming is impossible without editing history.

ISOLATION. Every account, snapshot and journal in this file is written to
a temp directory. Nothing real is read and nothing real is written. No
broker connection, no network.

Run with:  python tests/test_ticket_collision_gate.py
"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

from paper import state_audit as sa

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


NOW = 1792000000.0
_UID_A = "aaaaaaaa-1111-4111-8111-aaaaaaaaaaaa"
_UID_B = "bbbbbbbb-2222-4222-8222-bbbbbbbbbbbb"


def _iso(ts):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _post_fix(ticket, uid, **kw):
    """A record the ticket fix created: it carries a position_uid."""
    row = {"ticket": ticket, "position_uid": uid, "canonical": "XAUUSD",
           "direction": "BUY", "lots": 0.07, "entry": 4145.0,
           "current": 4141.0, "closed": True, "realised": True,
           "closed_at": NOW - 600, "profit": -42.0, "exit_cost": 0.46,
           "r_multiple": -1.01, "close_reason": "STOP"}
    row.update(kw)
    return row


def _pre_fix(ticket, **kw):
    """A record written before the fix: no position_uid key at all."""
    row = {"ticket": ticket, "canonical": "XAUUSD", "direction": "SELL",
           "lots": 0.07, "entry": 4188.0, "current": 4186.0,
           "closed": True, "realised": True, "closed_at": NOW - 900,
           "profit": 13.5, "exit_cost": 0.0, "r_multiple": 0.22,
           "close_reason": "CLOSE ALL"}
    row.update(kw)
    return row


def _open_pos(ticket, **kw):
    row = {"ticket": ticket, "position_uid": kw.pop("position_uid", _UID_A),
           "canonical": "XAUUSD", "direction": "BUY", "lots": 0.07,
           "entry": 4145.0, "current": 4145.0, "closed": False,
           "stop_loss": 4140.0, "take_profit": 4155.0}
    row.update(kw)
    return row


def _run(name, open_rows=None, closed_rows=None, now=NOW):
    """
    Audit a throwaway account. Returns (report, paths).

    The open book is written under BOTH keys, exactly as different
    writers spell it: `open` is what data/paper_account.json and
    data/paper_sessions/active.json use, `open_positions` is what this
    project's older fixtures used. The audit must see either, or it is
    blind to a real file - which is the defect this module had.
    """
    d = os.path.join(_TEMP, name)
    os.makedirs(d, exist_ok=True)

    account = os.path.join(d, "paper_account.json")
    with open(account, "w", encoding="utf-8") as handle:
        json.dump({
            "balance": 10716.72,
            "open": open_rows or [],
            "open_positions": open_rows or [],
            "closed": closed_rows or [],
            "next_ticket": 1000999,
        }, handle)

    snapshot = os.path.join(d, "active.json")
    with open(snapshot, "w", encoding="utf-8") as handle:
        json.dump({"saved_at": now - 60, "balance": 10716.72,
                   "open": open_rows or []}, handle)

    trades = os.path.join(d, "paper_session_trades.jsonl")
    with open(trades, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(
            {"at": _iso(now - 120), "ticket": 1000002, "event": "ENTRY",
             "direction": "SELL", "lots": 0.14, "entry_price": 4165.591,
             "stop_loss": 4168.97, "take_profit": 4160.522}) + "\n")
        handle.write(json.dumps(
            {"at": _iso(now - 60), "ticket": 1000002, "event": "EXIT",
             "direction": "SELL", "exit_price": 4160.5, "profit": 127.16})
            + "\n")

    paths = {"session_trades": trades, "session_snapshot": snapshot,
             "account": account}
    sa.clear_cache()
    return sa.audit(paths["session_trades"], paths["session_snapshot"],
                    paths["account"], now=now), paths


# ============================================================
# 1. THE OPEN BOOK - a duplicate here blocks
# ============================================================

@test
def test_two_open_positions_on_one_number_refuse():
    """
    The open book is the case that matters most: two live positions on
    one number means a close by number can hit either, and both are
    holding risk at the same moment.
    """
    report, _ = _run(
        "open_dupe",
        open_rows=[_open_pos(1000200, position_uid=_UID_A),
                   _open_pos(1000200, position_uid=_UID_B)],
    )
    c = report["detail"]["ticket_collisions"]

    check("open duplicate: the auditor SEES the open book",
          report["detail"]["account_open_count"] == 2,
          str(report["detail"]["account_open_count"]))
    check("open duplicate: 1000200 is found", c["open_collisions"] == [1000200],
          str(c["open_collisions"]))
    check("open duplicate: it BLOCKS", report["may_trade"] is False)
    check("open duplicate: TICKET_COLLISION is a finding",
          sa.TICKET_COLLISION in report["findings"], str(report["findings"]))
    check("open duplicate: and the reason names the number",
          "1000200" in " ".join(report["blocking"]), str(report["blocking"]))


# ============================================================
# 2. POST-FIX RECORDS - a duplicate here blocks
# ============================================================

@test
def test_two_post_fix_records_on_one_number_refuse():
    report, _ = _run("post_dupe", closed_rows=[
        _post_fix(1000300, _UID_A), _post_fix(1000300, _UID_B)])

    c = report["detail"]["ticket_collisions"]
    check("post-fix duplicate: 1000300 is found",
          c["post_fix_collisions"] == [1000300], str(c["post_fix_collisions"]))
    check("post-fix duplicate: it BLOCKS", report["may_trade"] is False)
    check("post-fix duplicate: TICKET_COLLISION is a finding",
          sa.TICKET_COLLISION in report["findings"])


@test
def test_one_post_fix_record_per_number_does_not_refuse():
    """
    The control. Distinct post-fix numbers are the NORMAL case and must
    not block - otherwise this gate would stop the bot every time it
    trades, and a gate that always fires is a gate that is ignored.
    """
    report, _ = _run("post_clean", closed_rows=[
        _post_fix(1000300, _UID_A), _post_fix(1000301, _UID_B)])

    c = report["detail"]["ticket_collisions"]
    check("control: distinct post-fix numbers do NOT block",
          report["may_trade"] is True, str(report["blocking"]))
    check("control: nothing is flagged",
          c["blocking_tickets"] == [] and c["legacy_collisions"] == [],
          str(c))


@test
def test_an_open_position_on_a_post_fix_number_refuses():
    report, _ = _run("open_vs_closed",
                     open_rows=[_open_pos(1000300, position_uid=_UID_A)],
                     closed_rows=[_post_fix(1000300, _UID_B)])

    c = report["detail"]["ticket_collisions"]
    check("open vs closed: the overlap is found",
          c["open_vs_closed"] == [1000300], str(c["open_vs_closed"]))
    check("open vs closed: it BLOCKS", report["may_trade"] is False)


# ============================================================
# 3. LEGACY DUPLICATES - reported, never blocking
# ============================================================

@test
def test_legacy_duplicates_are_reported_but_do_not_block():
    """
    Seven real tickets are in exactly this state. If this blocked, the
    bot could never trade again without editing history - which is the
    one thing this gate must not require.
    """
    report, _ = _run("legacy", closed_rows=[
        _pre_fix(1000400), _pre_fix(1000400, entry=4185.0, lots=0.03),
        _pre_fix(1000401), _pre_fix(1000401, entry=4149.0, direction="BUY"),
        _post_fix(1000500, _UID_A),
    ])

    c = report["detail"]["ticket_collisions"]
    check("legacy: both colliding tickets are found",
          c["legacy_collisions"] == [1000400, 1000401],
          str(c["legacy_collisions"]))
    check("legacy: it does NOT block", report["may_trade"] is True,
          str(report["blocking"]))
    check("legacy: nothing blocking was flagged",
          c["blocking_tickets"] == [], str(c["blocking_tickets"]))
    check("legacy: it IS still a finding, so it is not silent",
          sa.LEGACY_TICKET_COLLISION in report["findings"],
          str(report["findings"]))
    check("legacy: and the summary names them",
          "1000400" in report["summary"] and "1000401" in report["summary"],
          report["summary"][-160:])


@test
def test_a_post_fix_record_on_a_legacy_number_is_reported_not_blocked():
    """
    Where the two eras meet. 1000103 and 1000102 are in this state in the
    live ledger: a pre-fix trade and a post-fix trade share one number.
    The legacy side is inert, so this cannot block - but it must be
    visible, or 'which records collide' has a hole in it.
    """
    report, _ = _run("meet", closed_rows=[
        _pre_fix(1000600), _post_fix(1000600, _UID_A)])

    c = report["detail"]["ticket_collisions"]
    check("eras meet: 1000600 is reported as a post-fix-on-legacy overlap",
          c["post_fix_on_legacy_ticket"] == [1000600],
          str(c["post_fix_on_legacy_ticket"]))
    check("eras meet: it does NOT block", report["may_trade"] is True,
          str(report["blocking"]))


@test
def test_a_new_duplicate_beside_a_legacy_one_still_blocks():
    """
    The important asymmetry. Legacy history must not excuse a NEW
    collision: a post-fix record colliding with another post-fix record
    blocks even when legacy records share the number too.
    """
    report, _ = _run("new_beside_legacy", closed_rows=[
        _pre_fix(1000700), _pre_fix(1000700, entry=4185.0),
        _post_fix(1000700, _UID_A), _post_fix(1000700, _UID_B)])

    c = report["detail"]["ticket_collisions"]
    check("new beside legacy: the post-fix pair is caught",
          c["post_fix_collisions"] == [1000700], str(c["post_fix_collisions"]))
    check("new beside legacy: it BLOCKS", report["may_trade"] is False,
          str(report["blocking"]))


# ============================================================
# 4. THE AUDITOR MUST SEE THE REAL FILE SHAPE
# ============================================================

@test
def test_the_open_book_is_read_under_the_key_the_real_files_use():
    """
    The defect this module had. `data/paper_account.json` and
    `data/paper_sessions/active.json` both spell the open book `open`.
    The auditor used to read `open_positions` only, so on every real file
    it saw an empty book - and the old fixtures wrote the same wrong key
    the reader wanted, so no test ever caught it.

    An auditor that cannot see the open book cannot check it for
    anything. This is what made every collision check above necessary
    rather than merely nice.
    """
    d = os.path.join(_TEMP, "keyshape")
    os.makedirs(d, exist_ok=True)
    account = os.path.join(d, "paper_account.json")

    # ONLY the real key. No `open_positions` at all.
    with open(account, "w", encoding="utf-8") as handle:
        json.dump({"balance": 10000.0,
                   "open": [_open_pos(1000800, position_uid=_UID_A),
                            _open_pos(1000800, position_uid=_UID_B)],
                   "closed": []}, handle)

    snapshot = os.path.join(d, "active.json")
    with open(snapshot, "w", encoding="utf-8") as handle:
        json.dump({"saved_at": NOW - 60, "balance": 10000.0, "open": []},
                  handle)

    sa.clear_cache()
    report = sa.audit(os.path.join(d, "none.jsonl"), snapshot, account,
                      now=NOW)

    check("key shape: two open positions are visible under `open`",
          report["detail"]["account_open_count"] == 2,
          str(report["detail"]["account_open_count"]))
    check("key shape: and the duplicate under `open` is caught",
          report["detail"]["ticket_collisions"]["open_collisions"]
          == [1000800])
    check("key shape: and it blocks", report["may_trade"] is False)


# ============================================================
# 5. THE LIVE LEDGER'S OWN STATE MUST NOT BLOCK
# ============================================================

@test
def test_the_real_ledger_shape_does_not_block_on_legacy_collisions():
    """
    The live account, reproduced from the real numbers: 19 pre-fix
    records and 2 post-fix, with seven pre-fix tickets reused.

    This must be may_trade=True. If it is not, the bot cannot be
    re-armed without editing records that are only editable by rewriting
    history, and the gate would be doing the one thing it must not.
    """
    pre = [_pre_fix(t) for t in (1000098, 1000099, 1000100, 1000101,
                                 1000102, 1000103, 1000104, 1000105,
                                 1000106, 1000107)]
    # The seven real reused numbers, each a second distinct trade.
    for t in (1000098, 1000099, 1000100, 1000101, 1000102, 1000106,
              1000107):
        pre.append(_pre_fix(t, entry=4141.0, direction="BUY"))
    post = [_post_fix(1000102, _UID_A), _post_fix(1000103, _UID_B)]

    report, _ = _run("real_shape", closed_rows=pre + post)
    c = report["detail"]["ticket_collisions"]

    check("real ledger: 21 records, 19 pre-fix and 2 post-fix",
          c["pre_fix_records"] == len(pre) and c["post_fix_records"] == 2,
          "%d / %d" % (c["pre_fix_records"], c["post_fix_records"]))
    check("real ledger: seven legacy collisions are reported",
          len(c["legacy_collisions"]) == 7, str(c["legacy_collisions"]))
    check("real ledger: NONE of them blocks", report["may_trade"] is True,
          str(report["blocking"]))
    check("real ledger: and the two post-fix records are clean",
          c["post_fix_collisions"] == [], str(c["post_fix_collisions"]))
    check("real ledger: both post-fix overlaps are still visible",
          c["post_fix_on_legacy_ticket"] == [1000102, 1000103],
          str(c["post_fix_on_legacy_ticket"]))


def main():
    print("=" * 74)
    print("TICKET COLLISION GATE - %d tests" % len(_tests))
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
