"""
Startup self-test (reliability layer).

run_selftest(checks) takes {name: callable() -> (ok, detail)}
and returns a plain report dict. It never raises: a check that
throws is a failed check with the error as its detail. The
server supplies the live callables (MT5 book, scanner state,
credential presence, writable dirs, route state); this module
only orchestrates and shapes the report.
"""

import time


def run_selftest(checks):
    results = []
    passed = 0
    for name, fn in (checks or {}).items():
        try:
            outcome = fn()
            if isinstance(outcome, tuple):
                ok, detail = outcome
            else:
                ok, detail = bool(outcome), ""
        except Exception as error:
            ok, detail = False, str(error)
        ok = bool(ok)
        passed += 1 if ok else 0
        results.append({
            "name": str(name), "ok": ok, "detail": str(detail or ""),
        })
    return {
        "checked_at": time.time(),
        "ok": passed == len(results),
        "passed": passed,
        "failed": len(results) - passed,
        "checks": results,
    }


def summarise(report):
    if not report:
        return "self-test not run yet"
    failed = [c["name"] for c in report.get("checks") or [] if not c["ok"]]
    if not failed:
        return "self-test passed (%d/%d)" % (
            report.get("passed", 0), report.get("passed", 0))
    return "self-test FAILED: %s" % ", ".join(failed)
