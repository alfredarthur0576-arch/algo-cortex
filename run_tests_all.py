import subprocess, sys, glob, os, re, time, hashlib

# The live paper account must survive a test run.
#
# It did not, twice on 2026-10-12, and nothing said so. tests/test_execution.py
# called paper_broker.get_broker() - the singleton whose on_change hook
# writes to config.DATA_DIR - so running the suite replaced the real
# book with a test position and then with an empty one. A day of trades,
# the ticket counter and a reconciled balance, gone, after a run that
# reported 3259 passed and 0 failed.
#
# A green suite is supposed to be harmless. This one was not, and the
# only reason it went unnoticed is that nothing compared the account
# before and after. So compare it, per file, and name the file that
# broke it. Catching it here costs a hash; not catching it costs the
# account.
LIVE_ACCOUNT = os.path.join("data", "paper_account.json")


def _fingerprint():
    try:
        with open(LIVE_ACCOUNT, "rb") as handle:
            return hashlib.md5(handle.read()).hexdigest()
    except OSError:
        return None


files = sorted(glob.glob("tests/test_*.py"))
print("running %d test files sequentially\n" % len(files), flush=True)
tot_p = tot_f = 0
crashed = []
touched_live = []
t0 = time.time()
for f in files:
    s = time.time()
    before = _fingerprint()
    try:
        r = subprocess.run([sys.executable, f], capture_output=True,
                           text=True, timeout=900)
        out = (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        print("  CRASH %-42s TIMEOUT" % f, flush=True)
        crashed.append((f, "timeout")); continue
    if _fingerprint() != before:
        touched_live.append(os.path.basename(f))
    m = re.findall(r"(\d+)\s+passed,\s*(\d+)\s+failed", out)
    name = os.path.basename(f)
    if m:
        p, fl = int(m[-1][0]), int(m[-1][1])
        tot_p += p; tot_f += fl
        status = "ok   " if fl == 0 else "FAIL "
        print("  %s %-42s %5d passed %3d failed  %5.1fs"
              % (status, name, p, fl, time.time() - s), flush=True)
        if fl:
            crashed.append((f, "%d failed" % fl))
            for line in out.splitlines():
                if line.strip().startswith("FAIL"):
                    print("        | %s" % line.strip()[:140], flush=True)
    else:
        # THE FIX: no count line means the file never completed.
        # Previously this was recorded as merely "no count" and left
        # out of the totals, which reported a crash as a pass.
        print("  CRASH %-42s never completed (rc=%d) %5.1fs"
              % (name, r.returncode, time.time() - s), flush=True)
        crashed.append((f, "crashed rc=%d" % r.returncode))
        for line in out.splitlines()[-10:]:
            if line.strip():
                print("        | %s" % line.strip()[:140], flush=True)
print("\n" + "=" * 70)
print("FILES : %d" % len(files))
print("CHECKS: %d passed, %d failed" % (tot_p, tot_f))
print("CRASHED / FAILING FILES: %d" % len(crashed))
for f, why in crashed:
    print("   %s -- %s" % (f, why))
if touched_live:
    # Reported as a failure of the suite, not a footnote. A test that
    # rewrites the live account is a defect in the test, and it will
    # destroy the paper record again the next time anybody runs it.
    print("LIVE PAPER ACCOUNT WRITTEN BY: %s" % ", ".join(touched_live))
    crashed.append(("LIVE ACCOUNT", "written by %s"
                    % ", ".join(touched_live)))
print("ELAPSED: %.0fs" % (time.time() - t0))
print("=" * 70)
raise SystemExit(1 if crashed else 0)
