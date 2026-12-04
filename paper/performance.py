"""
The headline performance figures, from the closed book.
=======================================================

`storage.db.performance()` aggregates the `outcomes` table. That table
is an append-only event log, and on this install it holds 159 rows for
48 tickets: ticket 1000002 has 87 rows and 1000003 has 26, with
contradictory results for the same entry. Six closed trades are missing
from it entirely. Raw `SUM(profit)` is -683.04 while the account's 54
closed records net -140.55.

The Overview screen read the raw table, so it showed 159 trades and
-683.04. The account's `closed` list is the authoritative
one-record-per-trade ledger, and that is what the headline must read.

`db.performance()` is not deleted or changed. It stays available as the
raw historical view, under an explicit `database_performance` key, so
the difference stays visible rather than being silently discarded.

No account, ledger or database is written here. This module only reads
the records it is handed.
"""
from __future__ import annotations

from paper import simulator


def _counted(closed):
    """The records the report will count, with numeric fields filled.

    `simulator.report` excludes END_OF_DATA trades because their outcome
    is unknown. It also indexes `profit` directly, so a record written
    before that field existed would raise rather than be skipped. The
    copy is normalised here, once, for both the headline and the pattern
    table.
    """
    rows = []

    for record in closed or []:
        row = dict(record)

        if row.get("close_reason") == simulator.END_OF_DATA:
            continue

        row["profit"] = float(row.get("profit") or 0.0)
        row["profit_pips"] = float(row.get("profit_pips") or 0.0)
        rows.append(row)

    return rows


def headline(closed):
    """The same keys `db.performance()` returns, from the closed book."""
    counted = _counted(closed)
    report = simulator.report(None, None, counted)

    profits = [float(row.get("profit") or 0.0) for row in counted]

    return {
        # Named so a reader can tell which source produced the figure.
        "source": "paper account closed book",
        "total_trades": report.get("total") or 0,
        "wins": report.get("wins") or 0,
        "losses": report.get("losses") or 0,
        "win_rate": report.get("win_rate") or 0.0,
        "net_profit": round(float(report.get("net_profit") or 0.0), 2),
        "average_profit": round(
            float(report.get("average_profit") or 0.0), 2
        ),
        "best_trade": round(max(profits), 2) if profits else 0.0,
        "worst_trade": round(min(profits), 2) if profits else 0.0,
        "gross_profit": round(
            float(report.get("gross_profit") or 0.0), 2
        ),
        "gross_loss": round(float(report.get("gross_loss") or 0.0), 2),
        "profit_factor": report.get("profit_factor"),
        "expectancy": round(float(report.get("expectancy") or 0.0), 2),
        "total_pips": round(float(report.get("total_pips") or 0.0), 1),
        "max_drawdown": round(
            float(report.get("max_drawdown") or 0.0), 2
        ),
        "censored": report.get("censored"),
        "by_reason": report.get("by_reason") or [],
    }


def _pattern_key(record):
    """The same string the database stores in `pattern_names`."""
    names = record.get("pattern_names") or []

    if isinstance(names, str):
        names = [name.strip() for name in names.split(",") if name.strip()]

    return ", ".join(str(name) for name in names if name)


def by_pattern(closed, limit=15):
    """Which patterns made money, grouped over the closed book.

    Same shape and same `HAVING total >= 2` rule as
    `db.performance_by_pattern()`, but counted from one record per
    trade rather than from the event log.
    """
    groups = {}

    for record in _counted(closed):
        key = _pattern_key(record)

        if not key:
            continue

        row = groups.setdefault(key, {
            "patterns": key,
            "total": 0,
            "wins": 0,
            "net_profit": 0.0,
        })

        profit = float(record.get("profit") or 0.0)

        row["total"] += 1
        row["net_profit"] += profit

        if profit > 0:
            row["wins"] += 1

    results = [row for row in groups.values() if row["total"] >= 2]
    results.sort(key=lambda row: row["net_profit"], reverse=True)

    for row in results:
        row["losses"] = row["total"] - row["wins"]
        row["win_rate"] = round(
            (row["wins"] / row["total"]) * 100, 1
        ) if row["total"] else 0.0
        row["net_profit"] = round(row["net_profit"], 2)
        row["average_profit"] = round(
            row["net_profit"] / row["total"], 2
        ) if row["total"] else 0.0

    return results[:limit]
