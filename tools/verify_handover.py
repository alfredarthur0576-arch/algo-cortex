"""
Prove the AUTOMATIC -> MANUAL ownership handover.

Switching to MANUAL must:
  1. stop the bot opening anything
  2. leave every open position OPEN - nothing is closed
  3. re-tag those positions origin "bot" -> "manual", so the report
     stops crediting the strategy for a trade the human now owns
  4. persist that re-tag, so a restart does not silently undo it
  5. keep stops and targets armed on the handed-over positions

Runs on a throwaway broker and a temp snapshot directory. The live
account is never touched.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

os.chdir(Path(__file__).resolve().parent.parent)
sys.path.insert(0, ".")

import config

# Point persistence at a temp directory BEFORE anything imports it.
TMP = Path(tempfile.mkdtemp(prefix="handover_"))
config.DATA_DIR = TMP

from paper import persistence
from paper.broker import PaperBroker

failures = []


def check(label, condition, detail=""):
    print("  %-52s %s" % (label, "PASS" if condition else "FAIL"))
    if not condition:
        failures.append(label)


broker = PaperBroker(10000.0)

bot_trade = broker.open_position(
    "XAUUSD", "BUY", 0.07, 4165.0,
    stop_loss=4160.0, take_profit=4180.0, origin="bot")

manual_trade = broker.open_position(
    "XAUUSD", "SELL", 0.07, 4165.0,
    stop_loss=4170.0, take_profit=4160.0, origin="manual")

print()
print("  HANDOVER: AUTOMATIC -> MANUAL")
print("  " + "-" * 66)
print("    before: #%s origin=%s   #%s origin=%s"
      % (bot_trade.ticket, bot_trade.origin,
         manual_trade.ticket, manual_trade.origin))

open_before = {p.ticket for p in broker.open_positions()}

# --- the same loop the endpoint runs ----------------------------
handed_over = []

for position in broker.open_positions():
    if getattr(position, "origin", "bot") != "manual":
        position.origin = "manual"
        handed_over.append(position.ticket)

persistence.save(broker)

print("    after : handed over tickets %s" % handed_over)
print()

check("nothing was closed", {p.ticket for p in broker.open_positions()}
      == open_before, "%d open" % len(broker.open_positions()))

check("the bot's trade is now the user's",
      broker.positions[bot_trade.ticket].origin == "manual",
      broker.positions[bot_trade.ticket].origin)

check("an already-manual trade is not double counted",
      handed_over == [bot_trade.ticket], str(handed_over))

check("the re-tag was persisted",
      persistence.load(PaperBroker(1.0), TMP)["restored"])

# --- survives a restart -----------------------------------------
revived = PaperBroker(1.0)
summary = persistence.load(revived, TMP)
restored = {p.ticket: getattr(p, "origin", "bot")
            for p in revived.open_positions()}

check("after a restart the handover is still there",
      all(v == "manual" for v in restored.values()), str(restored))

check("both positions restored", len(restored) == 2, str(restored))

# --- stops still armed on the handed-over position --------------
taker = revived.positions[bot_trade.ticket]
check("stop survives the handover", taker.stop_loss == 4160.0,
      str(taker.stop_loss))
check("target survives the handover", taker.take_profit == 4180.0,
      str(taker.take_profit))

revived.update_all({"XAUUSD": 4150.0})
closed = taker.closed
check("a handed-over position is STILL stopped out",
      closed and taker.close_reason == "STOP",
      taker.close_reason if closed else "still open")

check("filled at the stop, not the market",
      closed and abs(taker.close_price - 4160.0) < 1e-6,
      str(taker.close_price))

print()
print("  " + "=" * 66)
if failures:
    print("  %d CHECK(S) FAILED: %s" % (len(failures), ", ".join(failures)))
    raise SystemExit(1)
print("  all checks passed")