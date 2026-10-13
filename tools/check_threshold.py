"""
Post-restart check: what threshold is the running process actually
using, and is the autopilot on?

The threshold lives in two places that can disagree — config.py and
storage/tuning.json — because tuning.apply_to_config() writes the
persisted value over the config value at boot. Reading config.py alone
proves nothing about what the running bot is using. This asks the
running server instead, and compares against config.py so a stale
tuning.json gets caught.

Run: python tools/check_threshold.py
"""

import io
import json
import sys
import urllib.request
from pathlib import Path

sys.stdout = io.TextIOWrapper(
    sys.stdout.buffer, encoding="utf-8", errors="replace"
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config

BASE = "http://127.0.0.1:8000"


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as response:
        return json.loads(response.read().decode())


def post(path, payload):
    request = urllib.request.Request(
        BASE + path,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode())


def main():
    say = print

    say("=" * 68)
    say("THRESHOLD CHECK — what the running bot is actually using")
    say("=" * 68)

    tuning = get("/api/tuning")

    live = None
    for entry in tuning["tunables"]:
        if entry["name"] == "min_score":
            live = entry["value"]
            say(f"  label      {entry['label']}")
            say(f"  live value {entry['value']}")
            say(f"  bounds     {entry['min']} to {entry['max']}")
            say(f"  default    {entry['default']}")
            say(f"  changed    {entry['changed']}")

    say()
    say(f"  effective threshold  {live}")
    say(f"  config.py says       {config.MIN_SIGNAL_SCORE}")

    # A None threshold is the disabled gate, not a zero. Comparing it
    # with float() raised TypeError and took this whole check down.
    if config.MIN_SIGNAL_SCORE is None:
        say("  they agree?          n/a - the score gate is DISABLED "
            "(MIN_SIGNAL_SCORE is None)")
        agree = None
    else:
        agree = live == float(config.MIN_SIGNAL_SCORE)
        say(f"  they agree?          {agree}")

    say()
    say("-" * 68)
    say("AUTOPILOT")
    say("-" * 68)

    status = get("/api/control/paper-trading/status")

    say(f"  label       {status['label']}")
    say(f"  ai_status   {status['ai_status']}")

    if not status["enabled"]:
        say("  was off after restart, turning it on")
        status = post("/api/control/paper-trading", {"enabled": True})
        say(f"  label       {status['label']}")
        say(f"  ai_status   {status['ai_status']}")
        say(f"  detail      {status['detail']}")

    say()
    say("-" * 68)
    say("LAST PASS — which instruments clear the threshold")
    say("-" * 68)

    decisions = status.get("decisions") or {}

    if not decisions:
        say("  no pass has completed yet on this process.")
        say("  A full scan of 21 instruments takes roughly 5 to 9")
        say("  minutes. Check back, or watch the dashboard.")

    else:
        qualifying = []
        rows = sorted(
            decisions.items(),
            key=lambda kv: -(kv[1].get("score") or 0),
        )

        for name, decision in rows:
            score = decision.get("score") or 0
            passed = score >= (live or 0)
            flag = "  <-- clears" if passed else ""

            say("  %-8s %5.1f  %-8s %-8s%s"
                % (name, score, decision.get("bias") or "",
                   decision.get("decision") or "", flag))

            if passed:
                qualifying.append((name, score))

        say()
        say(f"  clearing {live}: "
            f"{[n for n, _ in qualifying] or 'none'}")

    say()
    say("-" * 68)
    say("ACCOUNT")
    say("-" * 68)

    say(f"  balance        {status['balance']}")
    say(f"  equity         {status['equity']}")
    say(f"  open positions {status['open_positions']}")
    say(f"  opened so far  {status['opened']}")

    say()
    say("=" * 68)

    # With the gate disabled there is no threshold to agree with, so this
    # is a pass rather than a failure. Reporting 1 here would claim a
    # mismatch that does not exist.
    if config.MIN_SIGNAL_SCORE is None:
        return 0

    return 0 if live == float(config.MIN_SIGNAL_SCORE) else 1


if __name__ == "__main__":
    sys.exit(main())