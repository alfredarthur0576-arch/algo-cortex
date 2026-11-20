"""
Decision Journal
================

An append-only record of every trading decision, including the ones
that resulted in no trade.

Why this exists separately from the trades table
------------------------------------------------

The trades table stores what a filled order was: instrument, side,
size, prices, ticket. That is the broker's view and it is correct.

It does not store why. There is no column for the score that
authorised the trade or the one it finished with, none for support
and resistance at the time, none for the reason the entry was taken or
the reason the exit happened, and none for the R-multiple. Those
fields are the ones you need in order to judge the strategy, and they
are exactly the ones a schema added for fills does not think to keep.

Altering the live schema to add columns would work and would risk the
database for no benefit over an append-only log. This writes JSONL:
one file per day, one line per decision, nothing ever rewritten.

Three record types
------------------

  ENTRY      a position was opened
  EXIT       a position was closed, with the reason and the result
  REJECTED   an instrument passed no trade this pass, with every
             reason it was refused

The REJECTED records are the majority and they are the valuable ones.
"EURUSD scored 12" tells you the bot saw it and why it passed. Only
logging fills produces a record that is silent about 95% of the
decisions the engine actually made, which is a record that cannot be
used to improve anything.
"""

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

import config


ROOT = config.BASE_DIR / "logs" / "journal"


def _root():
    """
    Where the journal lives, resolved at CALL time.

    `ROOT` is bound when this module is imported, and the test isolation
    helper runs after that. A test that closed a paper position therefore
    appended its fabricated EXIT lines to the live journal, where they
    cannot be removed without editing an append-only file.

    The environment override is read on every write for the same reason
    `config.DATA_DIR` and `paper/trade_log.path()` are resolved on every
    call: a path captured at import cannot be redirected afterwards. The
    default is unchanged, so production behaviour is identical.
    """
    override = os.environ.get("ALGOCORTEX_JOURNAL_DIR")

    if override:
        return Path(override)

    return ROOT


def _today():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _path(day=None):
    root = _root()
    root.mkdir(parents=True, exist_ok=True)

    return root / f"decisions-{(day or _today())}.jsonl"


def write(record):
    """
    Append one decision. Never raises into the trading path.

    A journal that can stop a trade is a liability. If the disk is
    full or the directory unwritable the record is dropped and the
    bot carries on trading, because an inability to write an audit
    line is not a reason to stop managing risk.
    """
    record = dict(record)
    record["logged_at"] = time.time()
    record.setdefault(
        "logged_at_iso",
        datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )

    try:
        with _path().open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=str) + "\n")

        return True

    except Exception:
        return False


# ============================================================
# RECORD BUILDERS
# ============================================================

def _get(obj, key):
    """
    Read a field from either a dict or an object.

    The journal is called with a PaperPosition at the entry call site
    and a plain dict at the exit one, because that is what those two
    code paths actually hand over. Assuming a dict raised
    AttributeError on every entry — swallowed by the caller, so it
    would have written no ENTRY records at all and looked like
    "nothing has traded yet".
    """
    if obj is None:
        return None

    if isinstance(obj, dict):
        return obj.get(key)

    return getattr(obj, key, None)


def entry(signal, analysis, position, outcome=None):
    """
    Everything about an opening, in one record.

    `score` and `final_score` are separate because they are different
    numbers. The score can be cut by a multi-timeframe penalty before
    it is compared against the threshold, so "this traded at 78" and
    "this was presented as 87" can both be true and only the pair
    explains it.
    """
    plan = signal.get("plan") or {}

    levels = (analysis or {}).get("key_levels") or {}

    grade = signal.get("timeframe_grade") or {}

    return write({
        "type": "ENTRY",
        "canonical": signal.get("canonical"),
        "label": (analysis or {}).get("label"),
        "group": (analysis or {}).get("group"),
        "broker_symbol": signal.get("broker_symbol"),
        "direction": signal.get("direction"),
        "score": signal.get("base_score"),
        "final_score": signal.get("score"),
        "timeframe_band": grade.get("band"),
        "timeframe_reason": grade.get("reason"),
        "lots": signal.get("lots"),
        "lots_capped": (plan.get("sizing") or {}).get("capped"),
        "entry": signal.get("entry"),
        "mid": signal.get("mid"),
        "filled_entry": _get(position, "entry"),
        "stop_loss": signal.get("stop_loss"),
        "take_profit": signal.get("take_profit"),
        "reward_risk": signal.get("risk_reward"),
        "stop_pips": plan.get("stop_pips"),
        "target_pips": plan.get("take_profit_pips"),
        "support": (levels.get("support") or {}).get("price"),
        "resistance": (levels.get("resistance") or {}).get("price"),
        "risk_amount": (plan.get("sizing") or {}).get("actual_risk"),
        "patterns": signal.get("patterns"),
        "entry_reason": "; ".join(signal.get("reasons") or []),
        "ticket": _get(position, "ticket"),
        "signal_id": signal.get("signal_id") or _get(
            position, "signal_id"
        ),
        "outcome": (outcome or {}).get("decision"),
        "reason": (outcome or {}).get("reason"),
    })


def exit(record, canonical=None, note=None):
    """
    Everything about a closing, including why it closed.

    `reason` is the part that matters most and the easiest to get
    wrong. A trade that hit its target and a trade an operator closed
    by hand are both "closed", and only one of them says anything
    about the strategy. Recording the reason keeps them apart.
    """
    return write({
        "type": "EXIT",
        "canonical": record.get("canonical") or canonical,
        "label": record.get("label"),
        "direction": record.get("direction"),
        "ticket": record.get("ticket"),
        "lots": record.get("lots"),
        "entry": record.get("entry"),
        "exit": record.get("current"),
        "stop_loss": record.get("stop_loss"),
        "take_profit": record.get("take_profit"),
        "exit_reason": record.get("close_reason"),
        # WHO closed it, beside WHAT happened. Without these a report
        # cannot separate a trade left to reach its stop or target from
        # one a person flattened by hand, and the two must never be
        # averaged into one win rate.
        "closed_by": record.get("closed_by"),
        "closed_via": record.get("closed_via"),
        "close_kind": record.get("close_kind"),
        "profit": record.get("profit"),
        "profit_pips": record.get("profit_pips"),
        "r_multiple": record.get("r_multiple"),
        "mfe": record.get("mfe"),
        "mae": record.get("mae"),
        "held_seconds": record.get("duration_seconds"),
        "opened_at": record.get("opened_at"),
        "closed_at": record.get("closed_at"),
        "note": note,
    })


def rejected(canonical, analysis, signal, decision, extra=None):
    """
    An instrument that produced no trade this pass, and every reason.

    `all_reasons` is kept in full rather than truncated. The dashboard
    can shorten it for display, but the record on disk should be
    complete: the first reason in the list is often the learning
    adjustment, which is informative but not the reason the trade was
    refused, and a truncated record hides the actual blocker.

    `blocked_by` USED TO BE ALWAYS NULL ON A REFUSAL, and that is worth
    stating plainly. The field was read from `extra["blocked_by"]`, and
    the scanner never sets that key: it sets `blocking_rule` and
    `decision`. So every REJECTED record on disk said `blocked_by: null`
    while the named gate sat one key away, unused. A study of refusals
    therefore could not group them without re-deriving the gate, which
    is exactly the gap R2 exists to close.

    It now falls back, in order: an explicit blocked_by, the scanner's
    blocking_rule, the signal's own blocking_rule, then the decision
    string. `plan` is carried too - a refusal with no plan cannot be
    replayed, and most refusals happen after the plan exists.
    """
    extra = extra or {}

    blocked_by = (
        extra.get("blocked_by")
        or extra.get("blocking_rule")
        or signal.get("blocking_rule")
        or (decision if decision and decision != "REJECTED" else None)
    )

    plan = signal.get("plan") or {}

    return write({
        "type": "REJECTED",
        "canonical": canonical,
        "label": (analysis or {}).get("label"),
        "group": (analysis or {}).get("group"),
        "decision": decision,
        "bias": signal.get("bias"),
        "score": signal.get("score"),
        "base_score": signal.get("base_score"),
        "timeframe_band": (signal.get("timeframe_grade") or {}).get(
            "band"
        ),
        "direction": signal.get("direction") or plan.get("direction"),
        "support": (
            ((analysis or {}).get("key_levels") or {})
            .get("support") or {}
        ).get("price"),
        "resistance": (
            ((analysis or {}).get("key_levels") or {})
            .get("resistance") or {}
        ).get("price"),
        "all_reasons": signal.get("reasons") or [],
        "blocked_by": blocked_by,
        "gate_class": extra.get("gate_class") or signal.get("gate_class"),
        # The plan the refusal discarded. Entry, stop, target and lots,
        # so the same record can be replayed later without inventing
        # geometry the engine never produced.
        "plan": {
            "entry": plan.get("entry"),
            "stop_loss": plan.get("stop_loss"),
            "take_profit": plan.get("take_profit"),
            "lots": plan.get("lots"),
            "risk_reward": plan.get("risk_reward"),
            "stop_pips": plan.get("stop_pips"),
        },
        "setup_id": signal.get("setup_id"),
        "skipped": extra.get("skipped"),
        "rank": extra.get("rank"),
    })


# ============================================================
# READING
# ============================================================

def read(day=None, limit=None, kind=None):
    """Read records back. Used by the dashboard and the audit tool."""
    path = _path(day)

    if not path.exists():
        return []

    records = []

    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()

                if not line:
                    continue

                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue

    except Exception:
        return []

    if kind:
        records = [r for r in records if r.get("type") == kind]

    if limit:
        records = records[-limit:]

    return records


def summary(day=None):
    """Counts and headline numbers, for the dashboard."""
    records = read(day)

    entries = [r for r in records if r["type"] == "ENTRY"]
    exits = [r for r in records if r["type"] == "EXIT"]
    rejected = [r for r in records if r["type"] == "REJECTED"]

    wins = [r for r in exits if (r.get("r_multiple") or 0) > 0]
    losses = [r for r in exits if (r.get("r_multiple") or 0) < 0]

    return {
        "day": day or _today(),
        "path": str(_path(day)),
        "entries": len(entries),
        "exits": len(exits),
        "rejected": len(rejected),
        "wins": len(wins),
        "losses": len(losses),
        "net_profit": round(
            sum(r.get("profit") or 0 for r in exits), 2
        ),
        "total_r": round(
            sum(r.get("r_multiple") or 0 for r in exits), 2
        ),
        "win_rate": (
            round(100.0 * len(wins) / len(exits), 1) if exits else None
        ),
        "note": (
            "Every decision is recorded, including the instruments "
            "that were refused and why. A log of fills alone cannot "
            "be used to improve a strategy, because it is silent "
            "about almost every decision the engine made."
        ),
    }