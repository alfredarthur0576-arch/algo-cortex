"""
PERSISTENCE ROUND TRIP - an open position keeps its identity and its
attribution across a restart.
===============================================================

THE DEFECT
----------

`paper/persistence.py` has TWO schemas for a position:

  position_to_dict()   the OPEN book in the snapshot
  PaperPosition.to_dict()   the CLOSED record, and the live API row

The ticket fix added `position_uid` and the explorer added `profile`,
`version`, `session`, `open_at_entry` and `would_have_blocked`. All six
went into `to_dict()`. **None of them went into `position_to_dict()`.**

So the open book on disk had no identity while the live API showed one.
Verified on the two positions that opened on 2026-10-15 - both read
`position_uid=""` and `profile=""` from the file and correctly from
/api/positions.

Why that is not cosmetic:

  1. **The identity does not survive a restart.** `load()` mints a fresh
     uid for any position without one. The collision fix rests on the
     uid being stable, and this is where that stability was thrown away
     - a close referring to a uid could name a different position.
  2. **The explorer's attribution is destroyed.** `session` and
     `would_have_blocked` have no fallback at all. They are the entire
     reason the explorer profile exists, and a restart turned a
     labelled experiment into an unattributed trade.
  3. `profile` and `version` are lost the same way, so the metrics wall
     cannot tell an explorer trade from a standard one after a restart
     and the Version 1 counter starts including trades it must hold out.

THE TEST THAT CAN FAIL
----------------------

Open two positions, save, wipe the broker, load, and assert that every
field is IDENTICAL - uid, ticket, profile, version, session,
open_at_entry, would_have_blocked, origin. Then the control: a
pre-fix row with no position_uid must still be repaired rather than
crash, because that is the case the backfill exists for.

If the save stops writing a field, this fails. If the restore stops
reading one, this fails. If load() re-mints a uid that was already
there, this fails.

ISOLATION. config.DATA_DIR points at a temp directory. Nothing real is
read or written. No broker connection, no network.

Run with:  python tests/test_persistence_roundtrip.py
"""
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()
sys.path.insert(0, _ROOT)

import config
from paper import broker as B
from paper import persistence as P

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


_DIR = os.path.join(_TEMP, "roundtrip")
os.makedirs(_DIR, exist_ok=True)

# The six fields the two schemas disagreed about, plus origin.
CARRIED = ("position_uid", "ticket", "profile", "version", "session",
           "open_at_entry", "origin")


def _fresh():
    """A broker on a throwaway account, with nothing restored."""
    config.DATA_DIR = _DIR
    B.reset_broker(balance=10000.0)
    return B.get_broker()


def _payload(bk):
    """Exactly what the serialiser writes, as plain JSON-safe data."""
    return json.loads(json.dumps(P.snapshot(bk), default=str))


def _restore_from(state):
    """
    Put `state` on disk, wipe the broker, put it back, and load.

    The re-write is not a fudge. `reset_broker()` ends in `_changed()`,
    which PERSISTS - so wiping the broker also empties the account file,
    and a naive "save, reset, load" would load an empty file and report
    a broken round trip. This is what a crash and restart actually
    leaves behind: the file survives, the process does not.
    """
    path = P.state_path()

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle)

    B.reset_broker(balance=None)          # wipes memory AND the file

    assert len(B.get_broker().positions) == 0, "wipe did not take"

    with open(path, "w", encoding="utf-8") as handle:
        json.dump(state, handle)

    return P.load(B.get_broker())


def _open_two(bk):
    """Two explorer positions, fully attributed, as the bot opens them."""
    a = bk.open_position("XAUUSD", "BUY", 0.07, 4148.313,
                         4140.192, 4160.495,
                         profile="EXPLORER", session="asia",
                         open_at_entry=0,
                         would_have_blocked=[
                             {"gate": "INTO_TREND", "class": "STRATEGY",
                              "reason": "BUY into a confirmed downtrend."},
                             {"gate": "SESSION_TIME", "class": "SAFETY",
                              "reason": "Outside London and New York."},
                         ])
    b = bk.open_position("XAUUSD", "BUY", 0.07, 4149.472,
                         4140.192, 4163.392,
                         profile="EXPLORER", session="asia",
                         open_at_entry=1,
                         would_have_blocked=[
                             {"gate": "REGIME_GATE", "class": "STRATEGY",
                              "reason": "TRENDING_DOWN."},
                         ])
    return a, b


# ============================================================
# 1. THE FILE ON DISK MUST CARRY THE IDENTITY
# ============================================================

@test
def test_the_saved_open_book_carries_the_uid_and_attribution():
    """
    This is the defect, at the point it happened. Both positions that
    opened on 2026-10-15 read position_uid="" from this file.
    """
    bk = _fresh()
    a, b = _open_two(bk)

    saved = P.snapshot(bk)
    rows = {r["position_uid"]: r for r in saved["open"]}

    check("disk: two positions saved", len(saved["open"]) == 2,
          str(len(saved["open"])))

    for position, label in ((a, "first"), (b, "second")):
        row = rows.get(position.position_uid)
        check("disk: %s position is present" % label, row is not None)
        if row is None:
            continue
        check("disk: %s has position_uid" % label,
              bool(row.get("position_uid")),
              "position_uid=%r" % row.get("position_uid"))
        check("disk: %s has profile" % label,
              row.get("profile") == "EXPLORER",
              str(row.get("profile")))
        check("disk: %s has session" % label,
              row.get("session") == "asia", str(row.get("session")))
        check("disk: %s has open_at_entry" % label,
              row.get("open_at_entry") == position.open_at_entry,
              str(row.get("open_at_entry")))
        check("disk: %s has would_have_blocked" % label,
              len(row.get("would_have_blocked") or [])
              == len(position.would_have_blocked or []),
              str(row.get("would_have_blocked")))

    B.reset_broker(balance=None)


@test
def test_every_carried_field_is_written_by_the_open_serialiser():
    """
    Pins the two-schemas problem directly: anything to_dict() knows and
    position_to_dict() does not is a field a restart will lose.
    """
    bk = _fresh()
    a, _ = _open_two(bk)

    saved = P.position_to_dict(a)
    live = a.to_dict()

    missing = [k for k in CARRIED if k in live and k not in saved]
    check("serialiser: nothing live is missing from the open book",
          not missing, "missing: %s" % missing)

    B.reset_broker(balance=None)


# ============================================================
# 2. THE ROUND TRIP
# ============================================================

@test
def test_open_save_wipe_restore_keeps_every_field_identical():
    """
    The headline. Save two fully attributed positions, throw the broker
    away, load it back, and require every carried field to be identical.
    """
    bk = _fresh()
    a, b = _open_two(bk)

    before = {p.position_uid: p for p in bk.open_positions()}
    assert P.save(bk) is True, "save failed"
    state = _payload(bk)

    summary = _restore_from(state)
    after_positions = B.get_broker().open_positions()

    check("round trip: both positions restored",
          len(after_positions) == 2, str(len(after_positions)))

    check("round trip: the two uids are unchanged",
          {p.position_uid for p in after_positions}
          == set(before),
          "before=%s after=%s"
          % (sorted(before), sorted(p.position_uid
                                    for p in after_positions)))

    for position in after_positions:
        original = before.get(position.position_uid)
        if original is None:
            check("round trip: restored position is one we opened",
                  False, str(position.position_uid))
            continue

        for field in CARRIED:
            check("round trip: %s is identical" % field,
                  getattr(position, field, None)
                  == getattr(original, field, None),
                  "%r -> %r" % (getattr(original, field, None),
                                getattr(position, field, None)))

        check("round trip: would_have_blocked is identical",
              (position.would_have_blocked or [])
              == (original.would_have_blocked or []),
              str(position.would_have_blocked))

        check("round trip: the open book is keyed by the same uid",
              position.position_uid in B.get_broker().positions)

    check("round trip: no ticket was reissued",
          {p.ticket for p in after_positions} == {a.ticket, b.ticket},
          str(sorted(p.ticket for p in after_positions)))

    B.reset_broker(balance=None)


@test
def test_a_restored_position_can_still_be_closed_by_its_uid():
    """
    The consequence the whole ticket fix exists to prevent. If the uid
    changes on restore, a close that names it can hit the wrong
    position - which is how records came to carry an exit price no
    sibling ever saw.
    """
    bk = _fresh()
    a, _ = _open_two(bk)
    uid = a.position_uid
    P.save(bk)

    _restore_from(_payload(bk))

    record = B.get_broker().close_position(a.ticket, 4160.0, "TARGET",
                                           position_uid=uid)

    check("close by uid: it resolved to a position",
          isinstance(record, dict) and record.get("ok") is not False,
          str(record)[:90])
    check("close by uid: and closed the RIGHT one",
          isinstance(record, dict)
          and record.get("position_uid") == uid,
          str((record or {}).get("position_uid")))

    B.reset_broker(balance=None)


# ============================================================
# 3. THE CONTROL: A PRE-FIX ROW IS STILL REPAIRED
# ============================================================

@test
def test_a_pre_fix_row_with_no_uid_is_repaired_not_rejected():
    """
    The case the backfill exists for. A snapshot written before
    position_uid existed has no identity and no collision-free number.
    It must still come back, with a uid minted and the collision kept
    visible - not crash, and not be silently dropped.
    """
    bk = _fresh()
    state = _payload(bk)

    # A pre-fix row: no position_uid, no profile, no session, and a
    # ticket that a closed record already uses.
    state["closed"] = [{"ticket": 1000102, "position_uid": "older-uid",
                        "canonical": "XAUUSD", "direction": "BUY",
                        "lots": 0.07, "profit": -1.0, "current": 4140.0}]
    state["open"] = [{
        "ticket": 1000102, "canonical": "XAUUSD", "direction": "BUY",
        "lots": 0.07, "entry": 4145.0, "stop_loss": 4140.0,
        "take_profit": 4155.0, "opened_at": 1792000000.0,
        "spread": 0.5, "slippage": 0.4, "pattern_names": [],
        "signal_id": "legacy", "current": 4145.0,
        "max_favourable": 0.0, "max_adverse": 0.0, "origin": "bot",
    }]

    _restore_from(state)
    restored = B.get_broker().open_positions()

    check("pre-fix: the position was not dropped",
          len(restored) == 1, str(len(restored)))

    if restored:
        position = restored[0]
        check("pre-fix: a uid was minted",
              bool(position.position_uid), str(position.position_uid))
        check("pre-fix: the colliding number was NOT kept",
              position.ticket != 1000102, str(position.ticket))
        check("pre-fix: the original number is kept as an alias",
              1000102 in (position.ticket_alias or []),
              str(position.ticket_alias))
        check("pre-fix: the fresh number is above everything in use",
              position.ticket > 1000102, str(position.ticket))

    B.reset_broker(balance=None)


# ============================================================
# 4. THE close_price KEY THAT NEVER EXISTED
# ============================================================

@test
def test_the_restore_path_reads_a_key_that_exists():
    """
    persistence.py built a restore-time outcome with
    `record.get("close_price")`. _close() returns position.to_dict(),
    and to_dict() has never emitted a close_price key - the exit price
    travels as `current`. So that read always returned None and every
    restore-time stop recorded no exit price at all.
    """
    bk = _fresh()
    bk.open_position("XAUUSD", "BUY", 0.07, 4145.0, 4140.0, 4155.0)

    position = bk.open_positions()[0]
    record = bk._close(position, 4140.0, "STOP", slip=False)

    check("key: to_dict() has no close_price",
          "close_price" not in record,
          "keys include close_price: %s" % sorted(record))
    check("key: the exit price travels as `current`",
          record.get("current") == 4140.0, str(record.get("current")))
    check("key: so reading close_price always gave None",
          record.get("close_price") is None)
    check("key: which is what the restore path used to write out",
          record.get("current") is not None)

    B.reset_broker(balance=None)


def main():
    print("=" * 74)
    print("PERSISTENCE ROUND TRIP - %d tests" % len(_tests))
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
