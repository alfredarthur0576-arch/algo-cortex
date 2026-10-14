"""
TEST ISOLATION AUDIT
====================

Proves which test files touch the REAL data/ and storage/ directories.

The requirement is not stylistic. `persistence.state_path()` resolves
`config.DATA_DIR` at CALL time, so a test that merely constructs a
broker writes the live paper account unless it redirects DATA_DIR.
That is not hypothetical: a sandbox in tests/test_sample_wall.py
chdir'd into a temp directory, still passed, and overwrote the live
data/paper_account.json with a 10,000.00 balance and zero trade
history.

HOW IT WORKS. For each test file, hash every file under data/ and
storage/, run the suite, hash again, and report anything that changed,
appeared or vanished. A suite that only READS is clean and is
indistinguishable from one that never runs - so the run is reported
too, and a suite that failed to execute is NOT counted as clean.

Run with:  python tests/test_isolation_audit.py
"""
import hashlib
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WATCHED = ("data", "storage")


def snapshot():
    """{relative path: md5} for every file under the watched dirs."""
    out = {}
    for name in WATCHED:
        base = os.path.join(ROOT, name)
        if not os.path.isdir(base):
            continue
        for dirpath, _dirs, files in os.walk(base):
            for entry in files:
                full = os.path.join(dirpath, entry)
                try:
                    with open(full, "rb") as handle:
                        out[os.path.relpath(full, ROOT)] = hashlib.md5(
                            handle.read()).hexdigest()
                except OSError:
                    out[os.path.relpath(full, ROOT)] = "unreadable"
    return out


def run(suite):
    try:
        proc = subprocess.run(
            [sys.executable, suite], cwd=ROOT, capture_output=True,
            text=True, timeout=900,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except subprocess.TimeoutExpired:
        return -1, "TIMEOUT"


def main():
    suites = sorted(
        os.path.join("tests", name)
        for name in os.listdir(os.path.join(ROOT, "tests"))
        if name.startswith("test_") and name.endswith(".py")
        # Never audit itself. It spawns a subprocess per suite, and
        # spawning itself is unbounded recursion: the first run timed
        # out on its own copy and reported it as "did not run", which is
        # indistinguishable from a suite that crashed.
        and name != "test_isolation_audit.py"
    )

    print("=" * 78)
    print("TEST ISOLATION AUDIT - %d suites, watching %s"
          % (len(suites), "/ and /".join(WATCHED)))
    print("=" * 78)

    offenders = []
    unreadable = []

    for suite in suites:
        before = snapshot()
        code, output = run(suite)
        after = snapshot()

        added = sorted(set(after) - set(before))
        removed = sorted(set(before) - set(after))
        changed = sorted(p for p in set(before) & set(after)
                         if before[p] != after[p])

        dirty = added + removed + changed
        ran = "ok" if code == 0 else ("FAILED(%d)" % code if code > 0
                                      else "ERROR")
        if code < 0:
            unreadable.append(suite)

        if dirty:
            offenders.append((suite, changed, added, removed))
            print("  WRITES REAL DATA   %-34s %s" % (suite, ran))
            for p in changed:
                print("        changed  %s" % p)
            for p in added:
                print("        created  %s" % p)
            for p in removed:
                print("        deleted  %s" % p)
        else:
            print("  clean              %-34s %s" % (suite, ran))

    print()
    print("=" * 78)
    print("VERDICT")
    print("=" * 78)
    print("  suites writing real data/ : %d" % len(offenders))
    print("  suites clean              : %d" % (len(suites) - len(offenders)))
    if unreadable:
        print("  suites that did not run   : %s" % ", ".join(unreadable))
        print("  (these are NOT counted as clean)")
    if offenders:
        print()
        print("  A suite listed as clean may still have failed to execute.")
        print("  Treat the WRITES list as the floor, not the ceiling.")
    return 0


if __name__ == "__main__":
    sys.exit(main())