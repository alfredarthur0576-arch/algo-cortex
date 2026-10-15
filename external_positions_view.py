"""
External paper session positions, shaped for the Positions screen.

tools/paper_session.py runs in its own process with its own
PaperBroker. /api/positions reads get_broker(), which is the internal
singleton, so every external position was invisible: the screen said
"No open positions" while a trade was open and the session was
running.

Nothing here writes, closes, or prices anything for the external
session. It reads its log, marks each row with its origin, and says so
on the row. A Close button on an external ticket would address the
internal broker, which has never heard of it, so those rows are marked
not closable here rather than left to fail in the browser.

Costs are subtracted explicitly. PaperBroker records cost_this_side on
both legs but does not deduct it, so its `profit` is gross; presenting
that as the result would overstate every external trade by its own
execution costs.
"""

from pathlib import Path

import config

# Silence after which the external session counts as stopped rather than
# running. tools/paper_session.py runs on a 60 second interval, so five
# minutes of silence is roughly five missed passes - not a slow pass,
# not a hiccup, a process that is no longer there.
STALE_AFTER_SECONDS = 300


def _read_jsonl(path, limit=None):
    import json
    rows = []
    if path is None or not Path(path).exists():
        return rows
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except Exception:
        return []
    return rows[-limit:] if limit else rows


def _spec(canonical):
    return config.INSTRUMENTS.get(canonical, {})


def _money_for(canonical, price_move, lots):
    """USD value of a price move, using the instrument's own pip spec."""
    spec = _spec(canonical)
    pip_size = float(spec.get("pip") or 0.0)
    pip_value = float(spec.get("pip_value") or 0.0)

    if not pip_size or not pip_value:
        return 0.0

    return (price_move / pip_size) * pip_value * lots


def external_positions(price=None):
    """
    Open and closed external positions, in the shape the Positions
    screen already renders.

    `price` is the current market price for the canonical. Without it
    floating P&L is reported as None rather than zero: "not yet known"
    and "worth nothing" are different, and only the first is true.
    """
    log_dir = getattr(config, "LOG_DIR", None)
    events_path = trades_path = None
    if log_dir:
        events_path = Path(log_dir) / "paper_session_events.jsonl"
        trades_path = Path(log_dir) / "paper_session_trades.jsonl"

    trades = _read_jsonl(trades_path, 500)
    events = _read_jsonl(events_path, 200)

    canonical = getattr(
        __import__("tools.paper_session", fromlist=["CANONICAL"]),
        "CANONICAL", "XAUUSD",
    ) if False else "XAUUSD"

    last = events[-1] if events else {}

    if price is None and last.get("bid") and last.get("ask"):
        price = (last["bid"] + last["ask"]) / 2.0

    exits, entries = {}, []
    for row in trades:
        if row.get("event") == "EXIT":
            exits[row.get("ticket")] = row
        elif row.get("event") == "ENTRY":
            entries.append(row)

    spec = _spec(canonical)
    label = spec.get("label", canonical)
    pip_size = float(spec.get("pip") or 0.0001)

    def _entry_row(entry):
        lots = entry.get("lots") or 0.0
        entry_price = entry.get("entry_price")
        stop = entry.get("stop_loss")
        take = entry.get("take_profit")
        direction = entry.get("direction")

        row = {
            "ticket": entry.get("ticket"),
            "canonical": canonical,
            "label": label,
            "group": spec.get("group"),
            "direction": direction,
            "lots": lots,
            "entry": entry_price,
            "current": price,
            "stop_loss": stop,
            "take_profit": take,
            "opened_at": entry.get("at"),
            "state": "OPEN",
            # The origin is on every row. A screen that mixes two
            # brokers without saying so is worse than two screens.
            "source": "external",
            "origin": "external paper session",
            # Closing this from the dashboard would address the
            # internal broker, which has no such ticket.
            "closable": False,
            "is_real_broker": False,
            "score": entry.get("score"),
            "agreement": entry.get("agreement"),
            "risk_reward": entry.get("risk_reward"),
            "spread_charged": entry.get("spread_charged"),
            "slippage_charged": entry.get("slippage_charged"),
            "patterns": [],
            "duration_seconds": None,
            "mfe": None,
            "mae": None,
        }

        if price is not None and entry_price is not None:
            move = (
                price - entry_price if direction == "BUY"
                else entry_price - price
            )
            row["profit_pips"] = round(move / pip_size, 1) if pip_size else None
            row["profit"] = round(
                _money_for(canonical, move, lots), 2
            )
        else:
            row["profit_pips"] = None
            row["profit"] = None

        if stop and entry_price is not None:
            risk_px = abs(entry_price - stop)
            row["r_multiple"] = (
                round(row["profit"] / _money_for(
                    canonical, risk_px, lots), 3
                ) if row["profit"] is not None and
                _money_for(canonical, risk_px, lots) else None
            )
        else:
            row["r_multiple"] = None

        return row

    def _closed_row(pair):
        entry, exit_row = pair["entry"], pair["exit"]
        lots = entry.get("lots") or 0.0
        entry_price = entry.get("entry_price")
        exit_price = exit_row.get("exit_price")
        direction = entry.get("direction")

        cost = (entry.get("cost_this_side") or 0.0) + \
               (exit_row.get("cost_this_side") or 0.0)

        gross = _money_for(
            canonical,
            (exit_price - entry_price) if direction == "BUY"
            else (entry_price - exit_price),
            lots,
        )

        duration = None
        try:
            from datetime import datetime
            duration = int((
                datetime.fromisoformat(exit_row["at"]) -
                datetime.fromisoformat(entry["at"])
            ).total_seconds())
        except Exception:
            duration = None

        stop = entry.get("stop_loss")
        r_value = None
        if stop and entry_price is not None:
            risk_usd = _money_for(
                canonical, abs(entry_price - stop), lots
            )
            if risk_usd:
                r_value = round((gross - cost) / risk_usd, 3)

        return {
            "ticket": entry.get("ticket"),
            "canonical": canonical,
            "label": label,
            "group": spec.get("group"),
            "direction": direction,
            "lots": lots,
            "entry": entry_price,
            "exit_price": exit_price,
            "current": exit_price,
            "close_reason": exit_row.get("reason"),
            "opened_at": entry.get("at"),
            "closed_at": exit_row.get("at"),
            "duration_seconds": duration,
            "state": "CLOSED",
            "source": "external",
            "origin": "external paper session",
            "closable": False,
            "is_real_broker": False,
            "gross": round(gross, 2),
            "cost": round(cost, 2),
            "profit": round(gross - cost, 2),
            "profit_pips": (
                round((
                    (exit_price - entry_price) if direction == "BUY"
                    else (entry_price - exit_price)
                ) / pip_size, 1) if pip_size and
                entry_price is not None and exit_price is not None
                else None
            ),
            "r_multiple": r_value,
            "score": entry.get("score"),
            "agreement": entry.get("agreement"),
            "patterns": [],
        }

    open_rows = [
        _entry_row(e) for e in entries if e.get("ticket") not in exits
    ]
    closed_rows = [
        _closed_row({"entry": e, "exit": exits[e["ticket"]]})
        for e in entries if e.get("ticket") in exits
    ]

    closed_rows.sort(key=lambda r: r.get("closed_at") or "", reverse=True)

    # Is the session actually alive?
    #
    # This used to be bool(events), which asks whether the log file has
    # any lines in it. That file is never emptied, so a session killed
    # an hour ago still reported itself as running, and its unmatched
    # ENTRY rows still reported themselves as open positions - a trade
    # with no process behind it, no price feed, no way to close it, and
    # a floating P&L frozen at whatever the market did last.
    #
    # Observed on the dashboard after the session was stopped: a SELL
    # 0.14 that looked live, sitting next to a real account it had
    # nothing to do with.
    #
    # Recency is the only honest test available from a log. The session
    # runs on a 60s interval, so five minutes of silence means stopped.
    from datetime import datetime as _dt, timezone as _tz

    stale_seconds = None
    age = None

    try:
        last_at = _dt.fromisoformat(str(last.get("at")))
        if last_at.tzinfo is None:
            last_at = last_at.replace(tzinfo=_tz.utc)

        age = (_dt.now(_tz.utc) - last_at).total_seconds()
        stale_seconds = round(age, 1)
    except Exception:
        age = None

    running = bool(events) and age is not None and age < STALE_AFTER_SECONDS

    if not running:
        # Not open any more - stranded. Somebody stopped the process
        # while these were live, so there will never be an exit for
        # them and no price will ever move them again.
        #
        # ARCHIVED_ABANDONED, not OPEN. It is the state the position is
        # in: an entry with no exit, in a session that died, that nobody
        # owns. Calling it OPEN put a position nobody can close, holding
        # a mark that will never resolve, into the same list as live
        # exposure - and it was counted in the open total and the group
        # exposure, so the screen claimed more risk than the account had
        # and the numbers disagreed with the header.
        #
        # Nothing is deleted. The row is still built, still carries its
        # entry, stop, target and mark, and is still returned - under
        # `archived`, where it is visible and inert.
        for row in open_rows:
            row["stranded"] = True
            row["session_running"] = False
            row["state"] = "ARCHIVED_ABANDONED"
            row["note"] = (
                "An entry with no exit, in a paper session that was "
                "stopped. It is not open exposure, it cannot be closed, "
                "and its mark is not a result. Retained for the record."
            )

    return {
        "open": open_rows,
        "archived": [r for r in open_rows if r.get("stranded")],
        "closed": closed_rows,
        "balance": last.get("balance"),
        "equity": last.get("equity"),
        "running": running,
        "last_pass_at": last.get("at"),
        "last_pass_age_seconds": stale_seconds,
        "stale": bool(events) and not running,
    }