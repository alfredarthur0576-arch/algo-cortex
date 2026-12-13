"""
Observe-only monitors (never block anything):

- Total exposure: combined stop-distance risk across ALL open
  positions on the account (bot, manual, sampler - one book),
  as % of balance overall and per symbol. Positions without a
  broker stop are reported separately at full notional: their
  risk is unbounded by a stop, which the dashboard must show
  rather than hide.
- Slippage tracker: expected (signal/decision-layer) price vs
  actual broker fill per order, persisted as JSONL, with a
  weekly summary against the cost assumptions the backtests use.
- Live vs backtest tracker: running live PF / win rate / avg R
  for the current strategy version compared with the recorded
  backtest range for that version (config.BACKTEST_RANGES).
"""

import json
import os
import time

import config

CONTRACT_SIZES = {"XAUUSD": 100.0, "BTCUSD": 1.0}


def _lots_of(position):
    try:
        return float(position.get("volume")
                     or position.get("lots") or 0)
    except (TypeError, ValueError):
        return 0.0


def _price_of(position, *keys):
    for key in keys:
        value = position.get(key)
        if value not in (None, ""):
            try:
                return float(value)
            except (TypeError, ValueError):
                continue
    return 0.0


def exposure_report(positions, balance, contract_of=None):
    """
    positions: MT5-shaped dicts (ticket, symbol/canonical,
    volume or lots, price_open/entry, sl/stop_loss, source).
    contract_of(canonical) -> contract size; defaults to the
    verified Exness sizes (XAUUSD 100 oz/lot, BTCUSD 1 BTC/lot).
    balance: account balance the % figures are taken of.
    """
    def contract_for(canonical):
        if contract_of is not None:
            try:
                value = float(contract_of(canonical))
                if value > 0:
                    return value
            except Exception:
                pass
        return float(CONTRACT_SIZES.get(str(canonical).upper(), 0) or 0)

    try:
        balance = float(balance or 0)
    except (TypeError, ValueError):
        balance = 0.0

    per_symbol = {}
    total_risk = 0.0
    total_notional = 0.0
    no_stop_count = 0

    for position in positions or []:
        if not isinstance(position, dict):
            continue
        canonical = str(position.get("canonical")
                        or position.get("symbol") or "?").upper()
        # Broker symbols (XAUUSDz/BTCUSDz) canonicalise by prefix.
        if canonical not in CONTRACT_SIZES:
            for known in CONTRACT_SIZES:
                if canonical.startswith(known):
                    canonical = known
                    break
        lots = _lots_of(position)
        contract = contract_for(canonical)
        entry = _price_of(position, "price_open", "entry")
        stop = _price_of(position, "sl", "stop_loss")
        notional = entry * contract * lots
        bucket = per_symbol.setdefault(canonical, {
            "positions": 0, "risk_usd": 0.0, "notional_usd": 0.0,
            "no_stop_positions": 0,
        })
        bucket["positions"] += 1
        bucket["notional_usd"] += notional
        total_notional += notional
        if stop > 0 and entry > 0 and contract > 0:
            risk = abs(entry - stop) * contract * lots
            bucket["risk_usd"] += risk
            total_risk += risk
        else:
            bucket["no_stop_positions"] += 1
            no_stop_count += 1

    def pct_of(value):
        return round(value / balance * 100.0, 4) if balance > 0 else 0.0

    for bucket in per_symbol.values():
        bucket["risk_pct"] = pct_of(bucket["risk_usd"])
        bucket["notional_pct"] = pct_of(bucket["notional_usd"])
        bucket["risk_usd"] = round(bucket["risk_usd"], 2)
        bucket["notional_usd"] = round(bucket["notional_usd"], 2)

    return {
        "balance": balance,
        "positions": sum(b["positions"] for b in per_symbol.values()),
        "total_risk_usd": round(total_risk, 2),
        "total_risk_pct": pct_of(total_risk),
        "total_notional_usd": round(total_notional, 2),
        "total_notional_pct": pct_of(total_notional),
        "no_stop_positions": no_stop_count,
        "per_symbol": per_symbol,
    }


def _slippage_path():
    configured = getattr(config, "SLIPPAGE_LOG_FILE", "")
    if configured:
        return configured
    root = getattr(config, "DATA_DIR", None) or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "data")
    return os.path.join(str(root), "reliability", "slippage.jsonl")


class SlippageTracker:
    """Append-only JSONL of expected-vs-actual fills."""

    def __init__(self, path=None):
        self._path = path or _slippage_path()

    def record(self, symbol, direction, expected, actual, contract,
               lots, spread_usd=None, ticket=None, at=None):
        try:
            expected = float(expected)
            actual = float(actual)
        except (TypeError, ValueError):
            return None
        sign = 1.0 if str(direction).upper() == "BUY" else -1.0
        adverse_price = (actual - expected) * sign
        contract = float(contract or 0)
        lots = float(lots or 0)
        row = {
            "at": time.time() if at is None else at,
            "symbol": str(symbol or "").upper(),
            "direction": str(direction or "").upper(),
            "ticket": ticket,
            "expected": expected, "actual": actual,
            "adverse_price": adverse_price,
            "adverse_usd": adverse_price * contract * lots,
            "spread_usd": spread_usd,
            "contract": contract, "lots": lots,
        }
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row) + "\n")
        except OSError:
            return None
        return row

    def rows(self, since=None):
        out = []
        try:
            with open(self._path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if since is not None and float(row.get("at") or 0) < since:
                        continue
                    out.append(row)
        except OSError:
            return []
        return out

    def weekly_summary(self, days=7, now=None):
        now = time.time() if now is None else now
        rows = self.rows(since=now - days * 86400)
        if not rows:
            return {"orders": 0, "days": days, "avg_adverse_usd": None,
                    "worst_adverse_usd": None,
                    "avg_modelled_spread_usd": None,
                    "per_symbol": {},
                    "assumption_note": (
                        "Backtest cost model: measured spread + "
                        "commission (config.COMMISSION_PER_LOT_USD) "
                        "+ price-terms stress. Fill-vs-expected here "
                        "is pure slippage beyond the modelled entry.")}
        adverse = [float(r["adverse_usd"]) for r in rows]
        modelled = [float(r["spread_usd"]) for r in rows
                    if r.get("spread_usd") is not None]
        per_symbol = {}
        for row in rows:
            bucket = per_symbol.setdefault(row["symbol"], {
                "orders": 0, "adverse_total": 0.0, "_modelled": []})
            bucket["orders"] += 1
            bucket["adverse_total"] += float(row["adverse_usd"])
            if row.get("spread_usd") is not None:
                bucket["_modelled"].append(float(row["spread_usd"]))
        for bucket in per_symbol.values():
            bucket["avg_adverse_usd"] = round(
                bucket["adverse_total"] / bucket["orders"], 4)
            bucket["adverse_total"] = round(bucket["adverse_total"], 2)
            modelled_list = bucket.pop("_modelled")
            bucket["avg_modelled_spread_usd"] = (
                round(sum(modelled_list) / len(modelled_list), 4)
                if modelled_list else None)
        return {
            "orders": len(rows), "days": days,
            "avg_adverse_usd": round(sum(adverse) / len(adverse), 4),
            "worst_adverse_usd": round(max(adverse), 2),
            "avg_modelled_spread_usd": (
                round(sum(modelled) / len(modelled), 4)
                if modelled else None),
            "per_symbol": per_symbol,
            "assumption_note": (
                "Backtest cost model: measured spread + commission "
                "(config.COMMISSION_PER_LOT_USD) + price-terms "
                "stress. Positive avg adverse = fills worse than "
                "the decision-layer modelled entry."),
        }


def live_vs_backtest(closed_trades, strategy_version, ranges=None):
    """
    closed_trades: [{net|pnl, r}] for the CURRENT strategy
    version, oldest first. ranges: config.BACKTEST_RANGES shape
    {version: {metric: [low, high]}}.
    """
    ranges = ranges if ranges is not None else getattr(
        config, "BACKTEST_RANGES", {}) or {}
    pnls = []
    rs = []
    for trade in closed_trades or []:
        value = trade.get("net", trade.get("pnl"))
        try:
            pnls.append(float(value))
        except (TypeError, ValueError):
            continue
        if trade.get("r") is not None:
            try:
                rs.append(float(trade["r"]))
            except (TypeError, ValueError):
                pass
    if not pnls:
        return {"trades": 0, "status": "no_data",
                "strategy_version": strategy_version}
    wins = [p for p in pnls if p > 0]
    losses = [p for p in pnls if p < 0]
    gross_profit = sum(wins)
    gross_loss = -sum(losses)
    live = {
        "trades": len(pnls),
        "profit_factor": (round(gross_profit / gross_loss, 3)
                          if gross_loss > 0 else None),
        "win_rate": round(len(wins) / len(pnls), 3),
        "avg_r": (round(sum(rs) / len(rs), 3) if rs else None),
    }
    expected = (ranges or {}).get(strategy_version)
    if not expected:
        return {**live, "status": "no_backtest_range",
                "strategy_version": strategy_version,
                "backtest_range": None}
    below = []
    for metric in ("profit_factor", "win_rate", "avg_r"):
        value = live.get(metric)
        bounds = expected.get(metric)
        if value is None or not bounds:
            continue
        if value < bounds[0]:
            below.append(metric)
    return {**live,
            "status": "below_range" if below else "within_range",
            "below_range_metrics": below,
            "strategy_version": strategy_version,
            "backtest_range": expected}
