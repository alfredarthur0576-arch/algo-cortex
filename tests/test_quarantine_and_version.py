"""
QUARANTINE + VERSION SPLIT.

Two things this proves.

1. QUARANTINE. The order journal is append-only, so fabricated records
   cannot be removed from it - and removing lines from an audit trail
   is what tampering looks like. So they stay, a sidecar manifest names
   them, and every reader skips them.

   The test that matters is the negative one: it writes a fake record,
   quarantines it, and asserts it is GONE from what the dashboard
   reads while STILL PRESENT in the file. If quarantine ever worked by
   editing the journal, this fails - and that is the whole point.

2. VERSION SPLIT. The 9 trades in the ledger predate the version tag
   and were opened by an earlier gate chain. They must be reported
   separately from the current one, not averaged into it and not
   deleted.

ISOLATION. Redirects ALGOCORTEX_AUDIT_DIR and config.DATA_DIR into a
temp directory before any project import. Touches nothing real.

Run with:  python tests/test_quarantine_and_version.py
"""
import os
import sys
import tempfile

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(_ROOT, "tests"))
import _isolation

_TEMP = _isolation.isolate()

import json

from execution import audit
from paper import metrics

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


class Journal:
    """A throwaway journal in the temp directory."""

    def __enter__(self):
        self.path = audit._path()
        # audit.record() creates this itself; the test writes directly,
        # so it has to create it too.
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.existed = os.path.exists(self.path)
        self.manifest = audit.quarantine_path()
        self.had_manifest = os.path.exists(self.manifest)
        if self.existed:
            os.remove(self.path)
        return self

    def __exit__(self, *exc):
        for path in (self.path, self.manifest):
            try:
                if os.path.exists(path):
                    os.remove(path)
            except OSError:
                pass
        return False

    def write(self, count, at_base=1_700_000_000.0):
        entries = []
        for i in range(count):
            entry = {
                "at": at_base + i,
                "at_iso": "2026-10-14T02:49:50",
                "event": "place_attempt",
                "account": None,
                "backend": "test-fake",
            }
            entries.append(entry)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(entry) + "\n")
        return entries

    def lines(self):
        with open(self.path, encoding="utf-8") as handle:
            return [l for l in handle.read().splitlines() if l.strip()]

    def fake_keys(self):
        """Keys for records that only a TEST would ever write."""
        return [float(i) for i in range(1_700_000_000, 1_700_000_000 + 4)]


@test
def test_quarantine_hides_records_without_editing_the_journal():
    """The negative test. The journal must keep every line."""
    with Journal() as j:
        j.write(4)
        before = len(j.lines())
        check("setup: 4 records written",
              before == 4 and len(audit.read_today(limit=100)) == 4,
              "%s / %s" % (before, len(audit.read_today(limit=100))))

        audit.write_manifest(j.fake_keys(), reason="test")
        check("quarantine: the manifest exists",
              os.path.exists(audit.quarantine_path()))
        check("quarantine: 4 keys recorded",
              len(audit.quarantine_keys()) == 4)

        after = len(j.lines())
        check("quarantine: THE JOURNAL STILL HAS ALL 4 LINES", after == 4,
              "the file was edited - that is the failure mode this "
              "test exists to catch")
        check("quarantine: and readers now return none",
              len(audit.read_today(limit=100)) == 0,
              str(len(audit.read_today(limit=100))))


@test
def test_quarantine_hides_only_what_it_names():
    with Journal() as j:
        entries = j.write(4)
        # Name the first two only.
        audit.write_manifest([e["at"] for e in entries[:2]],
                             reason="partial")

        visible = audit.read_today(limit=100)
        check("partial: exactly 2 of 4 remain visible", len(visible) == 2,
              str(len(visible)))
        check("partial: and they are the LAST two, not the first",
              sorted(e["at"] for e in visible)
              == sorted(e["at"] for e in entries[2:]),
              str(sorted(e["at"] for e in visible)))
        check("partial: the file still has all 4", len(j.lines()) == 4)


@test
def test_a_manifest_is_never_silently_overwritten():
    with Journal() as j:
        j.write(1)
        audit.write_manifest([1_700_000_000.0], reason="first", window={"n": 1})

        raised = None
        try:
            audit.write_manifest([1_700_000_000.0], reason="second")
        except RuntimeError as exc:
            raised = exc

        check("manifest: a second manifest RAISES",
              isinstance(raised, RuntimeError), str(raised))
        info = audit.quarantine_info()
        check("manifest: and the FIRST reason survives",
              info and info.get("reason") == "first", str(info))


@test
def test_quarantine_is_silent_when_there_is_no_manifest():
    with Journal() as j:
        j.write(2)
        check("absent: readers pass everything through",
              len(audit.read_today(limit=100)) == 2)
        check("absent: and quarantine_keys() is empty",
              audit.quarantine_keys() == set())


# ============================================================
# VERSION SPLIT
# ============================================================

@test
def test_untagged_trades_are_legacy_not_current():
    legacy = [{"ticket": 1}, {"ticket": 2}, {"ticket": 3}]
    check("version: untagged trades are LEGACY",
          metrics.version_of(legacy[0]) == metrics.LEGACY_VERSION)
    check("version: none of them count as current",
          metrics.current_version_trades(legacy) == [],
          str(len(metrics.current_version_trades(legacy))))
    check("version: but they are still kept as sample trades",
          len(metrics.sample(legacy)) == 3)


@test
def test_current_version_trades_are_reported_separately():
    from paper.broker import STRATEGY_VERSION

    mixed = [
        {"ticket": 1},
        {"ticket": 2, "version": "v0.9-old"},
        {"ticket": 3, "version": STRATEGY_VERSION, "profile": "STANDARD"},
        {"ticket": 4, "version": STRATEGY_VERSION, "profile": "STANDARD"},
    ]
    current = metrics.current_version_trades(mixed)
    check("split: 2 of 4 are the current version", len(current) == 2,
          str(len(current)))

    breakdown = metrics.version_breakdown(mixed)
    check("split: current counted = 2", breakdown["current"] == 2,
          str(breakdown["current"]))
    check("split: older kept, not deleted",
          breakdown["older_total"] == 2, str(breakdown["older_total"]))
    check("split: the older versions are named",
          set(breakdown["older"]) == {metrics.LEGACY_VERSION, "v0.9-old"},
          str(breakdown["older"]))
    check("split: the headline metrics describe the CURRENT version only",
          breakdown["metrics"]["n"] == 2, str(breakdown["metrics"]["n"]))
    check("split: and the whole ledger is still 4 - nothing deleted",
              breakdown["current"] + breakdown["older_total"] == 4,
              "%s + %s" % (breakdown["current"], breakdown["older_total"]))


def main():
    print("=" * 74)
    print("QUARANTINE + VERSION SPLIT - %d tests" % len(_tests))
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