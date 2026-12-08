"""
SCAN DECISION LOGGING - proves logging never stops the scanner
==============================================================

Verifies that logs/scan_decisions.py:
  * writes one JSONL record per qualifying decision,
  * throttles by decision/direction/blocking-rule change or 60s per instrument,
  * always writes when confidence is within 10 points of the bar,
  * rotates the file at 20 MB keeping 3 files,
  * never raises an error that would stop the scanner.

Run: python tests/test_scan_decisions_logging.py
"""

import json
import os
import sys
import time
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
print("SCAN DECISION LOGGING")
print("=" * 76)

import config
from core import scan_decisions

# ---------------------------------------------------------------------------
# Point the log at a temp file so we don't pollute the real logs dir.
# ---------------------------------------------------------------------------
import tempfile

tmp_dir = Path(tempfile.mkdtemp(prefix="scan_decisions_test_"))
scan_decisions._PATH = tmp_dir / "scan_decisions.jsonl"

# Reset the in-memory throttle state so the test is deterministic.
scan_decisions._STATE = {}

RECORD = {
    "timestamp": time.time(),
    "instrument": "XAUUSD",
    "direction": "BUY",
    "score": 33.2,
    "confidence": {"score": 20.0},   # 35 points from bar 55 -> NOT near bar
    "confidence_bar": 55.0,
    "decision": "BLOCKED",
    "blocking_rule": "ENTRY_LOCATION",
    "quality": {"score": 3, "maximum": 5, "pass": False,
                "missing": ["at_key_level"]},
    "missing_factors": ["at_key_level"],
}

section("1. BASIC WRITE")

scan_decisions.write(RECORD)
check("write does not raise", True)

lines = scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
check("one line written", len(lines) == 1, f"got {len(lines)} lines")

record = json.loads(lines[0])
check("instrument recorded", record.get("instrument") == "XAUUSD")
check("direction recorded", record.get("direction") == "BUY")
check("score recorded", record.get("score") == 33.2)
check("confidence recorded", record.get("confidence") == 20.0)
check("confidence bar recorded", record.get("confidence_bar") == 55.0)
check("decision mapped to BLOCKED", record.get("decision") == "BLOCKED")
check("blocking rule recorded", record.get("blocking_rule") == "ENTRY_LOCATION")
check("quality recorded", record.get("quality", {}).get("score") == 3)
check("missing factors recorded", record.get("missing_factors") == ["at_key_level"])
check("timestamp present", "timestamp" in record and record["timestamp"] > 0)

section("2. THROTTLE - SAME DECISION IS NOT RE-WRITTEN IMMEDIATELY")

scan_decisions.write(RECORD)  # same as before, should be skipped
lines = scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
check("duplicate write suppressed", len(lines) == 1, f"got {len(lines)} lines")

section("3. THROTTLE - CHANGED DIRECTION IS WRITTEN")

RECORD["direction"] = "SELL"
scan_decisions.write(RECORD)
lines = scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
check("direction change writes new line", len(lines) == 2, f"got {len(lines)} lines")

section("4. THROTTLE - CHANGED BLOCKING RULE IS WRITTEN")

RECORD["direction"] = "BUY"
RECORD["blocking_rule"] = "QUALITY_CHECKLIST"
scan_decisions.write(RECORD)
lines = scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
check("blocking rule change writes new line", len(lines) == 3, f"got {len(lines)} lines")

section("5. ALWAYS WRITE WHEN CONFIDENCE WITHIN 10 POINTS OF BAR")

# Confidence 46.0, bar 55.0 -> within 10 points -> should always write
RECORD["confidence"] = {"score": 46.0}
RECORD["confidence_bar"] = 55.0
RECORD["decision"] = "BLOCKED"
RECORD["blocking_rule"] = "ENTRY_LOCATION"
RECORD["direction"] = "BUY"
# Reset state for this instrument to test the near-bar rule independently
scan_decisions._STATE.pop("NEARBAR", None)
RECORD["instrument"] = "NEARBAR"

scan_decisions.write(RECORD)
lines_before = len(scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines())

# Write again immediately with identical everything - near-bar should force a write
scan_decisions.write(RECORD)
lines_after = len(scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines())
check("near-bar confidence forces write even when unchanged",
      lines_after == lines_before + 1,
      f"before={lines_before} after={lines_after}")

section("6. CONFIDENCE NOT NEAR BAR - THROTTLED")

# Confidence 20.0, bar 55.0 -> 35 points away -> NOT near bar
RECORD["confidence"] = {"score": 20.0}
RECORD["confidence_bar"] = 55.0
RECORD["instrument"] = "FARBAR"
scan_decisions._STATE.pop("FARBAR", None)

scan_decisions.write(RECORD)
lines_before = len(scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines())

# Same everything, not near bar -> should NOT write
scan_decisions.write(RECORD)
lines_after = len(scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines())
check("far-bar confidence is throttled when unchanged",
      lines_after == lines_before,
      f"before={lines_before} after={lines_after}")

section("7. NEVER RAISES - BAD DATA")

# Pass garbage that would break json or field access
bad_records = [
    None,
    {},
    {"instrument": None, "decision": None, "direction": None},
    {"instrument": "XAUUSD", "confidence": "not a dict", "confidence_bar": "not a number"},
    {"instrument": "XAUUSD", "quality": "not a dict"},
    {"instrument": 12345, "decision": object(), "blocking_rule": object()},
]

for i, bad in enumerate(bad_records):
    try:
        scan_decisions.write(bad)
        check(f"bad record {i} does not raise", True)
    except Exception as e:
        check(f"bad record {i} does not raise", False, str(e))

section("8. NEVER RAISES - UNWRITABLE PATH")

# Point the log at a path that cannot be created
orig_path = scan_decisions._PATH
scan_decisions._PATH = Path("/nonexistent_dir_that_cannot_be_created/scan_decisions.jsonl")
scan_decisions._STATE = {}

try:
    scan_decisions.write(RECORD)
    check("unwritable path does not raise", True)
except Exception as e:
    check("unwritable path does not raise", False, str(e))

scan_decisions._PATH = orig_path

section("9. ROTATION - FILE CAP")

# Write one record, then drop the max-bytes cap to 0 so the next write
# forces rotation (any existing file is over the cap).
scan_decisions._PATH = tmp_dir / "scan_decisions_big.jsonl"
scan_decisions._STATE = {}

scan_decisions.write(RECORD)  # first write, no rotation yet
orig_max = scan_decisions.MAX_BYTES
scan_decisions.MAX_BYTES = 0  # any non-empty file is over the cap

# Use a different instrument so the throttle doesn't suppress it.
rec2 = dict(RECORD)
rec2["instrument"] = "BIG_2"
scan_decisions.write(rec2)  # should rotate the first file

files = list(tmp_dir.glob("scan_decisions_big*"))
check("rotation created a second file",
      len(files) >= 2, f"got {len(files)} files: {[f.name for f in files]}")

scan_decisions.MAX_BYTES = orig_max
scan_decisions._PATH = orig_path

section("10. MULTIPLE INSTRUMENTS TRACKED INDEPENDENTLY")

scan_decisions._STATE = {}
scan_decisions._PATH = tmp_dir / "scan_decisions_multi.jsonl"

rec_a = dict(RECORD)
rec_a["instrument"] = "INST_A"
rec_a["decision"] = "BLOCKED"
rec_a["blocking_rule"] = "RULE_1"

rec_b = dict(RECORD)
rec_b["instrument"] = "INST_B"
rec_b["decision"] = "PASSED"
rec_b["blocking_rule"] = None

scan_decisions.write(rec_a)
scan_decisions.write(rec_b)
scan_decisions.write(rec_a)  # same as before for A - should be skipped
scan_decisions.write(rec_b)  # same as before for B - should be skipped

lines = scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
check("two instruments each written once", len(lines) == 2, f"got {len(lines)} lines")

instruments_written = {json.loads(l).get("instrument") for l in lines}
check("both instruments present", instruments_written == {"INST_A", "INST_B"})

section("11. NUMERIC CONFIDENCE IS LOGGED (PRODUCTION SHAPE)")

# The scanner passes the confidence SCORE as a number, not the whole
# assessment dict. The logger must record it and apply the near-bar
# rule on it; when it only understood dicts, every production row was
# written with confidence=null.
scan_decisions._STATE = {}
scan_decisions._PATH = tmp_dir / "scan_decisions_numeric.jsonl"

numeric = dict(RECORD)
numeric.update({
    "instrument": "NUMERIC",
    "direction": "BUY",
    "confidence": 41.5,          # 3.5 points from the bar -> near bar
    "confidence_bar": 45.0,
    "decision": "BLOCKED",
    "blocking_rule": "ENTRY_LOCATION",
})

scan_decisions.write(numeric)
lines = scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
check("numeric confidence writes a record", len(lines) == 1,
      f"got {len(lines)} lines")

record = json.loads(lines[0])
check("blocked decision keeps its numeric confidence",
      record.get("confidence") == 41.5, str(record.get("confidence")))
check("blocked decision stays BLOCKED",
      record.get("decision") == "BLOCKED")
check("blocked decision keeps its gate",
      record.get("blocking_rule") == "ENTRY_LOCATION")

# Same record again: counts as within 10 points of the bar, so it must
# be written even though nothing changed and no minute has passed.
scan_decisions.write(numeric)
lines_after = len(
    scan_decisions.log_path().read_text(encoding="utf-8").strip().splitlines()
)
check("numeric confidence within 10 points forces a write",
      lines_after == len(lines) + 1,
      f"before={len(lines)} after={lines_after}")

section("SUMMARY")
print()
print(f"RESULT: {_results['pass']} passed, {_results['fail']} failed")

if _results["fail"]:
    sys.exit(1)
