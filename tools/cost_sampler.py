"""
Demo cost sampler - measure real round-trip costs on the DEMO account.

Opens a minimum-lot (0.01) market position with wide broker SL/TP,
closes it immediately, and reads the resulting deals
(history_deals_get) for fill prices vs the quotes captured at send
time, plus per-deal commission and swap. Rows append to
data/cost_samples.csv.

Safety, in order:
  - execution.mt5_account.demo_account() must prove DEMO before
    EVERY send (open and close). Any failure aborts the round.
  - config.LIVE_TRADING must be False.
  - Volume is the symbol minimum (0.01), never more.
  - Magic 0 (manual): the route ignores these positions entirely,
    and the sampler only ever closes tickets it opened itself.
  - A failed close is retried, then reported LOUDLY in the row -
    a sampler position left open carries wide SL/TP at the broker
    and is visible in the terminal for manual closing.

Usage:
    python tools/cost_sampler.py --rounds 1
    python tools/cost_sampler.py --rounds 12 --interval-seconds 2100
"""

import argparse
import csv
import os
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))

import config

COLUMNS = [
    "ts_utc", "hour_utc", "canonical", "broker_symbol", "direction",
    "volume", "quote_bid_send", "quote_ask_send", "quote_mid_send",
    "spread_price_quoted", "fill_entry", "slippage_entry_price",
    "quote_bid_close", "quote_ask_close", "fill_exit",
    "slippage_exit_price", "commission_entry", "commission_exit",
    "commission_total", "swap_total", "profit_net",
    "roundtrip_seconds", "retcode_open", "retcode_close", "note",
]

_WIDE = {"XAUUSD": 500.0, "BTCUSD": 5000.0}


def _iso(epoch):
    return datetime.fromtimestamp(
        epoch, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _verify_demo():
    from execution.mt5_account import demo_account

    return demo_account()  # raises LiveTradingBlocked unless DEMO


def _round_trip(mt5, canonical, broker_symbol):
    row = {c: "" for c in COLUMNS}
    row.update({
        "ts_utc": _iso(time.time()),
        "hour_utc": datetime.now(timezone.utc).hour,
        "canonical": canonical,
        "broker_symbol": broker_symbol,
        "direction": "BUY",
        "volume": 0.01,
    })

    info = mt5.symbol_info(broker_symbol)
    if info is None:
        row["note"] = "symbol_info None"
        return row

    volume_min = float(getattr(info, "volume_min", 0.01) or 0.01)
    row["volume"] = volume_min
    wide = _WIDE.get(canonical, 500.0)

    tick = mt5.symbol_info_tick(broker_symbol)
    if tick is None:
        row["note"] = "no tick at send"
        return row

    row.update({
        "quote_bid_send": tick.bid,
        "quote_ask_send": tick.ask,
        "quote_mid_send": (tick.bid + tick.ask) / 2.0,
        "spread_price_quoted": round(tick.ask - tick.bid, 10),
    })

    # Demo proof immediately before the open send.
    _verify_demo()

    request = {
        "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),
        "symbol": broker_symbol,
        "volume": volume_min,
        "price": 0.0,
        "sl": round(tick.ask - wide, 2),
        "tp": round(tick.ask + wide, 2),
        "deviation": int(getattr(config, "MT5_DEVIATION_POINTS", 20)),
        "magic": int(getattr(config, "COST_SAMPLER_MAGIC", 777001)),
        "comment": "cost-sample-v2",
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        "type_filling": 1,
        "type": int(getattr(mt5, "ORDER_TYPE_BUY", 0)),
    }

    started = time.time()
    result = mt5.order_send(request)
    row["retcode_open"] = getattr(result, "retcode", "")
    ticket = int(getattr(result, "order", 0) or 0)

    if ticket == 0 or int(getattr(result, "retcode", 0)) not in (10008, 10009, 10010):
        row["note"] = (
            f"open refused rc={row['retcode_open']} "
            f"{getattr(result, 'comment', '')}")
        return row

    # Resolve the position ticket (order ticket != position ticket
    # on netting accounts; on hedging MT5 they usually match).
    position_ticket = ticket
    for _attempt in range(10):
        positions = mt5.positions_get(ticket=ticket)
        if positions:
            position_ticket = int(positions[0].ticket)
            break
        time.sleep(0.2)

    tick_close = mt5.symbol_info_tick(broker_symbol)
    if tick_close is not None:
        row.update({
            "quote_bid_close": tick_close.bid,
            "quote_ask_close": tick_close.ask,
        })

    # Demo proof again immediately before the close send.
    _verify_demo()

    close_request = {
        "action": int(getattr(mt5, "TRADE_ACTION_DEAL", 1)),
        "symbol": broker_symbol,
        "volume": volume_min,
        "price": 0.0,
        "deviation": int(getattr(config, "MT5_DEVIATION_POINTS", 20)),
        "magic": int(getattr(config, "COST_SAMPLER_MAGIC", 777001)),
        "comment": "cost-sample-v2-close",
        "position": position_ticket,
        "type_time": int(getattr(mt5, "ORDER_TIME_GTC", 0)),
        "type_filling": 1,
        "type": int(getattr(mt5, "ORDER_TYPE_SELL", 1)),
    }

    close_result = None
    for _attempt in range(3):
        _verify_demo()
        close_result = mt5.order_send(close_request)
        row["retcode_close"] = getattr(close_result, "retcode", "")
        if not mt5.positions_get(ticket=position_ticket):
            break
        time.sleep(0.5)

    row["roundtrip_seconds"] = round(time.time() - started, 2)

    still_open = bool(mt5.positions_get(ticket=position_ticket))
    if still_open:
        row["note"] = (
            f"WARNING position {position_ticket} still open after "
            "close attempts - close it in the terminal")

    # Deals: entry + exit for this position.
    time.sleep(0.5)
    deals = mt5.history_deals_get(
        datetime.fromtimestamp(started - 60, tz=timezone.utc),
        datetime.now(timezone.utc)) or []

    entry_deal = exit_deal = None
    for deal in deals:
        if int(getattr(deal, "position_id", 0)) != position_ticket:
            continue
        entry = int(getattr(deal, "entry", -1))
        if entry == 0:      # DEAL_ENTRY_IN
            entry_deal = deal
        elif entry == 1:    # DEAL_ENTRY_OUT
            exit_deal = deal

    if entry_deal is not None:
        row["fill_entry"] = getattr(entry_deal, "price", "")
        row["commission_entry"] = getattr(entry_deal, "commission", "")
        try:
            row["slippage_entry_price"] = round(
                float(entry_deal.price) - float(row["quote_ask_send"]), 6)
        except (TypeError, ValueError):
            pass

    if exit_deal is not None:
        row["fill_exit"] = getattr(exit_deal, "price", "")
        row["commission_exit"] = getattr(exit_deal, "commission", "")
        try:
            row["slippage_exit_price"] = round(
                float(row["quote_bid_close"]) - float(exit_deal.price), 6)
        except (TypeError, ValueError):
            pass

    try:
        row["commission_total"] = round(
            float(row["commission_entry"] or 0)
            + float(row["commission_exit"] or 0), 10)
    except (TypeError, ValueError):
        pass

    swaps = [
        float(getattr(d, "swap", 0.0) or 0.0)
        for d in (entry_deal, exit_deal) if d is not None
    ]
    row["swap_total"] = round(sum(swaps), 10) if swaps else ""

    profits = [
        float(getattr(d, "profit", 0.0) or 0.0)
        for d in (entry_deal, exit_deal) if d is not None
    ]
    row["profit_net"] = round(sum(profits), 10) if profits else ""

    if entry_deal is None:
        row["note"] = (row["note"] + " entry deal not found in history"
                       ).strip()

    return row


def _append_row(path, row):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    needs_header = not os.path.exists(path) or os.path.getsize(path) == 0

    with open(path, "a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        if needs_header:
            writer.writeheader()
        writer.writerow(row)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Measure demo round-trip costs (min lot).")
    parser.add_argument("--rounds", type=int, default=1)
    parser.add_argument("--interval-seconds", type=float, default=0)
    parser.add_argument(
        "--symbols", default="XAUUSD,BTCUSD",
        help="canonicals, comma-separated (default both routed)")
    parser.add_argument(
        "--out", default=os.path.join(
            str(config.DATA_DIR), "cost_samples.csv"))
    args = parser.parse_args(argv)

    if getattr(config, "LIVE_TRADING", False):
        print("REFUSING: LIVE_TRADING is True. Cost sampling is "
              "demo-only by design.")
        return 1

    import MetaTrader5 as mt5

    from execution.mt5_autopilot import route_broker_symbol

    if not mt5.initialize():
        print(f"REFUSING: MT5 initialize failed {mt5.last_error()}")
        return 1

    try:
        _verify_demo()
    except Exception as error:
        print(f"REFUSING: demo proof failed: {error}")
        return 1

    canonicals = [s.strip().upper() for s in args.symbols.split(",")
                  if s.strip()]

    try:
        for round_no in range(1, args.rounds + 1):
            for canonical in canonicals:
                broker_symbol = route_broker_symbol(canonical)
                try:
                    row = _round_trip(mt5, canonical, broker_symbol)
                except Exception as error:
                    row = {c: "" for c in COLUMNS}
                    row.update({
                        "ts_utc": _iso(time.time()),
                        "hour_utc": datetime.now(timezone.utc).hour,
                        "canonical": canonical,
                        "broker_symbol": broker_symbol,
                        "note": f"exception: {type(error).__name__}: {error}",
                    })

                _append_row(args.out, row)
                print(f"round {round_no} {canonical}: "
                      f"open_rc={row.get('retcode_open')} "
                      f"close_rc={row.get('retcode_close')} "
                      f"fill_in={row.get('fill_entry')} "
                      f"fill_out={row.get('fill_exit')} "
                      f"comm={row.get('commission_total')} "
                      f"swap={row.get('swap_total')} "
                      f"note={row.get('note')}", flush=True)

            if round_no < args.rounds and args.interval_seconds > 0:
                time.sleep(args.interval_seconds)
    finally:
        mt5.shutdown()

    return 0


if __name__ == "__main__":
    sys.exit(main())
