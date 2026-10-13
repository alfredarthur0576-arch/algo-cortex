"""
Why is there an open position nobody opened?

Run: python tools/explain_position.py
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

BASE = "http://127.0.0.1:8000"
SNAPSHOT = (
    Path(__file__).resolve().parent.parent
    / "data" / "paper_account.json"
)


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as response:
        return json.loads(response.read().decode())


def main():
    say = print

    say("=" * 68)
    say("THE OPEN POSITION")
    say("=" * 68)

    account = get("/api/paper/positions")

    positions = (
        account.get("positions")
        if isinstance(account, dict)
        else account
    )

    for position in positions or []:
        for key in (
            "ticket", "canonical", "direction", "lots", "entry",
            "current", "stop_loss", "take_profit", "profit",
            "opened_at", "pattern_names", "signal_id",
        ):
            say(f"  {key:16} {position.get(key)}")

        say()

    say("=" * 68)
    say("SNAPSHOT ON DISK")
    say("=" * 68)

    if SNAPSHOT.exists():
        raw = json.loads(SNAPSHOT.read_text(encoding="utf-8"))

        say(f"  {SNAPSHOT.name}")
        say(f"  balance      {raw.get('balance')}")
        say(f"  open tickets {list((raw.get('positions') or {}).keys())}")
        say(f"  closed count {len(raw.get('closed') or [])}")
        say()

        for ticket, position in (raw.get("positions") or {}).items():
            say(f"  ticket {ticket}")
            say(f"    canonical   {position.get('canonical')}")
            say(f"    direction   {position.get('direction')}")
            say(f"    lots        {position.get('lots')}")
            say(f"    entry       {position.get('entry')}")
            say(f"    opened_at   {position.get('opened_at')}")

            import datetime

            opened = position.get("opened_at")

            if opened:
                when = datetime.datetime.fromtimestamp(opened)
                say(f"    opened at   {when}")

    else:
        say("  no snapshot file")

    say()
    say("=" * 68)
    say("THE DECISIONS FOR THAT INSTRUMENT, IF ANY")
    say("=" * 68)

    status = get("/api/control/paper-trading/status")

    for ticket in (json.loads(SNAPSHOT.read_text(encoding="utf-8"))
                   .get("positions") or {}):
        position = json.loads(SNAPSHOT.read_text(
            encoding="utf-8"))["positions"][ticket]
        name = position.get("canonical")

        decision = (status.get("decisions") or {}).get(name)

        say(f"  {name}: {json.dumps(decision, indent=4) if decision else 'no decision recorded'}")


if __name__ == "__main__":
    sys.exit(main())