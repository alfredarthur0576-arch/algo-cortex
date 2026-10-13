"""
One real order on the Exness demo account, placed and closed.

Deliberately the smallest possible real trade: 0.01 lots with a stop
well away from the price. This is not a test of the strategy, it is a
test of the plumbing, and the only way to prove the plumbing works is
to send something through it and read the broker's answer.

What it proves that 174 offline tests could not:
  - order_send reaches the broker
  - the demo gate permits this account
  - the broker accepts our symbol, volume, stop and filling mode
  - the fill is confirmable via order_get
  - positions read back and reconcile
  - the close actually flattens it

Run: python tests/demo_order_roundtrip.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import config
from execution.contract import OrderRequest
from execution import mt5_account
from execution.mt5_backend import MT5Backend

SYMBOL_PREFERENCE = ["BTCUSDz", "ETHUSDz", "XAUUSDz"]
LOTS = 0.01


def line(char="-", n=68):
    print(char * n)


print(line("="))
print("REAL DEMO ORDER, ROUND TRIP")
print(line("="))

# ----------------------------------------------------------------
# 1. Preconditions
# ----------------------------------------------------------------
print("\n1. PRECONDITIONS")

print(f"   TRADING_ENABLED : {config.TRADING_ENABLED}")
print(f"   MT5_ENABLED     : {config.MT5_ENABLED}")
print(f"   DEMO_ONLY       : {config.DEMO_ONLY}")
print(f"   MT5_PATH        : {config.MT5_PATH}")

if not config.TRADING_ENABLED:
    print("\n   REFUSING. TRADING_ENABLED is False.")
    sys.exit(1)

backend = MT5Backend()

if not backend.available():
    print("\n   REFUSING. The backend is not available:")
    print("  ", backend.status().get("reason"))
    sys.exit(1)

account = mt5_account.demo_account()

print(f"   account         : {account.label()}")
print(f"   balance         : {account.balance}")
print(f"   hedging         : {backend.is_hedging()}")

# ----------------------------------------------------------------
# 2. Market state
# ----------------------------------------------------------------
print("\n2. MARKET STATE")

mt5 = mt5_account._binding()

# Prefer a weekend-tradeable symbol. This test runs whenever it is
# run, and gold, FX and indices are all closed from Friday evening
# until Sunday evening. Crypto is the one asset class that is open
# every day, so it is the only one that can prove the round trip at
# the weekend rather than reporting a closed market forever.
SYMBOL = None
CANONICAL = None
pip = None

for candidate in SYMBOL_PREFERENCE:
    info = mt5.symbol_info(candidate)

    if info is None:
        print(f"   {candidate:<10} not offered on this account")
        continue

    if int(getattr(info, "trade_mode", 0)) != 4:
        print(f"   {candidate:<10} cannot be traded (trade_mode "
              f"{info.trade_mode})")
        continue

    SYMBOL = candidate
    CANONICAL = candidate.replace("z", "").replace("Z", "")
    pip = config.INSTRUMENTS.get(
        CANONICAL, config.INSTRUMENTS["BTCUSD"]
    )["pip"]

    print(f"   {candidate:<10} open and tradable -> using it")

    break

if SYMBOL is None:
    print("\n   Nothing on this account is tradable right now.")
    print("   That is a market-hours fact, not a fault.")
    sys.exit(2)

info = mt5.symbol_info(SYMBOL)

print(f"   symbol          : {info.name}")
print(f"   canonical       : {CANONICAL}")
print(f"   digits          : {info.digits}")
print(f"   bid / ask       : {info.bid} / {info.ask}")
print(f"   volume          : min={info.volume_min} "
      f"max={info.volume_max} step={info.volume_step}")
print(f"   spread          : {info.spread} points")
print(f"   trade_mode      : {info.trade_mode} (4 = full)")

entry_ref = info.ask

# Stop and target sized in pips appropriate to the instrument, so the
# same distances make sense on crypto as on gold.
stop_pips, target_pips = 20, 40

stop = round(entry_ref - (stop_pips * pip), info.digits)
target = round(entry_ref + (target_pips * pip), info.digits)

print(f"\n   planned BUY     : {LOTS} lots")
print(f"   pip             : {pip}")
print(f"   stop            : {stop}  ({stop_pips} pips)")
print(f"   target          : {target}  ({target_pips} pips, 2R)")

# ----------------------------------------------------------------
# 3. Place
# ----------------------------------------------------------------
print("\n3. PLACING")

result = backend.place(
    OrderRequest(
        canonical=CANONICAL,
        direction="BUY",
        lots=LOTS,
        stop_loss=stop,
        take_profit=target,
    )
)

print(f"   ok              : {result.ok}")
print(f"   ticket          : {result.ticket}")
print(f"   broker symbol   : {result.broker_symbol}")
print(f"   retcode         : {result.retcode}")
print(f"   broker comment  : {result.retcode_comment}")
print(f"   reason          : {result.reason}")

if not result.ok:
    print("\n   ORDER FAILED.")
    print("   The audit log holds the full attempt.")
    sys.exit(1)

# ----------------------------------------------------------------
# 4. Confirm the broker agrees
# ----------------------------------------------------------------
print("\n4. CONFIRMING THE BROKER AGREES")

time.sleep(1.5)

live = mt5.positions_get(symbol=SYMBOL)
ours = [p for p in (live or []) if p.magic == config.MT5_MAGIC]

print(f"   positions on {SYMBOL} : {len(live or [])}")
print(f"   carrying our magic     : {len(ours)}")

if not ours:
    print("\n   The order reported success but no position exists.")
    print("   That is the failure mode fill confirmation exists to")
    print("   catch. Do NOT retry without checking the terminal.")
    sys.exit(1)

position = ours[0]

print(f"   ticket     : {position.ticket}")
print(f"   volume     : {position.volume}")
print(f"   open price : {position.price_open}")
print(f"   current    : {position.price_current}")
print(f"   sl / tp    : {position.sl} / {position.tp}")
print(f"   profit     : {position.profit}")
print(f"   comment    : {position.comment}")

# ----------------------------------------------------------------
# 5. Reconcile through the backend
# ----------------------------------------------------------------
print("\n5. RECONCILIATION")

rows = backend.positions()
row = next((r for r in rows if r["ticket"] == position.ticket), None)

if row is None:
    print("   the position did not come back through positions()")
    sys.exit(1)

print(f"   canonical   : {row['canonical']}  (was XAUUSD)")
print(f"   direction   : {row['direction']}")
print(f"   lots        : {row['lots']}")
print(f"   entry       : {row['entry']}")
print(f"   stop / tp   : {row['stop_loss']} / {row['take_profit']}")
print(f"   managed     : {row['managed']}")
print(f"   source      : {row['source']}")
print(f"   mfe / mae   : {row['mfe']} / {row['mae']}  "
      "(null, not 0, for broker-side positions)")

# ----------------------------------------------------------------
# 6. Close
# ----------------------------------------------------------------
print("\n6. CLOSING")

closed = backend.close(position.ticket, reason="ROUNDTRIP TEST")

print(f"   ok            : {closed.ok}")
print(f"   retcode       : {closed.retcode}")
print(f"   broker comment: {closed.retcode_comment}")
print(f"   reason        : {closed.reason}")

time.sleep(2)

still = [
    p for p in (mt5.positions_get(symbol=SYMBOL) or [])
    if p.magic == config.MT5_MAGIC
]

print(f"   positions left: {len(still)}")

if still:
    print("\n   STILL OPEN. Closing again to leave nothing behind.")
    backend.close(still[0].ticket, reason="ROUNDTRIP CLEANUP")
    time.sleep(2)

final = [
    p for p in (mt5.positions_get(symbol=SYMBOL) or [])
    if p.magic == config.MT5_MAGIC
]

print(f"   after cleanup : {len(final)}")

# ----------------------------------------------------------------
# 7. Audit trail
# ----------------------------------------------------------------
print("\n7. AUDIT TRAIL")

from execution import audit

for entry in audit.tail()[-8:]:
    result_ = entry.get("result") or {}

    print(
        f"   {entry['at_iso'][11:19]}  {entry['event']:<18} "
        f"{entry.get('account') or ''}  "
        f"{result_.get('retcode', '')} {result_.get('reason', '')[:40]}"
    )

print()
print(line("="))
print("ROUND TRIP COMPLETE" if not final else "ROUND TRIP INCOMPLETE")
print(line("="))