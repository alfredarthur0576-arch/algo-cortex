"""
Startup self-test CLI (reliability layer).

Runs exactly the checks the server runs at boot (via
server._run_selftest) and prints PASS/FAIL per check. Exit 1
if anything failed. Telegram/Healthchecks show as FAIL with
"NOT set" detail until .env provides them - that is the
honest dormant state, not a crash.

Note: this runs in a fresh process, so the scanner check
reports the live scanner only if the server is already
running (it reads the shared status through the server
module's singleton, which starts stopped here). The
authoritative check is GET /api/selftest on the live server.

Usage: python tools/selftest.py
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


def main():
    import server

    report = server._run_selftest()
    print("SELF-TEST: %d passed, %d failed"
          % (report.get("passed", 0), report.get("failed", 0)))
    for check in report.get("checks") or []:
        print("  [%s] %-24s %s" % (
            "PASS" if check["ok"] else "FAIL",
            check["name"], check["detail"]))
    return 0 if report.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
