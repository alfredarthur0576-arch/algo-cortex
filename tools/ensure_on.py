"""
Turn the bot on if a restart left it off, then report.

A restart resets the switch, because the switch is deliberately not
persisted: a bot that silently resumed trading after a restart you
had turned it off for is a bot nobody trusts to leave running.

Run: python tools/ensure_on.py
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
    status = get("/api/control/paper-trading/status")

    print(f"  before: {status['label']}")

    if not status["enabled"]:
        status = post("/api/control/paper-trading", {"enabled": True})
        print(f"  turned on: {status['label']}")

    else:
        print("  already on")

    print(f"  ai status: {status['ai_status']}")

    return 0


if __name__ == "__main__":
    sys.exit(main())