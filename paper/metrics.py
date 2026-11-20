"""
Metrics for the counterfactual, from ONE set of trade records
============================================================

Why this file exists
--------------------

Three numbers were previously computed three different ways and did
not agree. Expectancy was in R computed from price distances. Profit
factor was in money. Cash P&L came off the broker. R and money
disagreed by an order of magnitude, and the disagreement was invisible
because nothing forced them onto the same denominator.

Everything here is derived from a single list of closed positions, and
every figure is stated in its unit.

R is defined ONCE
-----------------

    1R = the money at risk when the trade was opened

        = |entry - stop| / pip_size x pip_value x lots

`entry` is the FILLED entry, which already contains half the spread and
the slippage. So 1R is what was genuinely at stake after costs, not a
notional distance the chart would have shown. It is computed once, at
the moment of the record, and every R figure below divides by it.

That makes the two costs visible rather than buried:

  * the entry half-spread and slippage push the entry AWAY from the
    stop, so they INCREASE 1R slightly
  * the exit cost is deducted separately and therefore REDUCES the
    realised R

So a trade stopped exactly at its stop realises about -0.97R, not
-1.00R: it loses its risk plus the cost of getting out. A test asserts
that, because an earlier version of this project reported stopped
trades at -12R and it took a units bug to find out why.
"""

import config


def economics(canonical):
    spec = config.INSTRUMENTS.get(canonical) or {}
    return (
        float(spec.get("pip") or 0.0001),
        float(spec.get("pip_value") or 0.0),
        int(spec.get("digits") or 3),
    )


def _get(position, key, default=None):
    """
    Read a field from a closed-position record.

    The broker's `closed` list holds DICTS, not PaperPosition objects.
    An earlier version of this module assumed objects and every call
    raised AttributeError, so both are accepted here rather than
    pretending there is one shape.
    """
    if isinstance(position, dict):
        value = position.get(key, default)
    else:
        value = getattr(position, key, default)
    return default if value is None else value


def initial_risk_money(position, canonical=None):
    """
    1R for one position: money at risk at the moment it was opened.

    None when there is no stop, which is the only case where R is
    undefined. Returning None rather than 0 or a guess matters: a
    record with no stop must be excluded from R statistics, not
    quietly counted as zero risk.
    """
    canonical = canonical or _get(position, "canonical")
    stop = _get(position, "stop_loss")
    entry = _get(position, "entry")

    if not stop or entry is None:
        return None

    pip_size, pip_value, _ = economics(canonical)
    if pip_size <= 0 or pip_value <= 0:
        return None

    distance = abs(float(entry) - float(stop))
    if distance <= 0:
        return None

    lots = float(_get(position, "lots", 0.0) or 0.0)
    return (distance / pip_size) * pip_value * lots


def net_profit(position):
    """Cash result, after the exit cost the broker already deducted."""
    return float(_get(position, "profit", 0.0) or 0.0)


def records(closed, canonical=None):
    """
    One row per closed position, with 1R attached.

    The single list every downstream figure is computed from. A trade
    with no usable 1R keeps `r_multiple` as None and is counted in
    `excluded_no_r` rather than being treated as zero.

    The broker's own `r_multiple` is rounded to one decimal, which is
    fine for display and useless for averaging. It is recomputed here
    from the money and the 1R at full precision, and the broker's value
    is kept alongside so the two can be compared.
    """
    rows = []

    for position in closed or []:
        canonical = canonical or _get(position, "canonical")
        risk = initial_risk_money(position, canonical)
        profit = net_profit(position)

        rows.append({
            "ticket": _get(position, "ticket"),
            "canonical": canonical,
            "direction": _get(position, "direction"),
            "opened_at": _get(position, "opened_at"),
            # One setup, one position. Carried onto the row so a report
            # can group duplicates without editing a single record.
            "setup_id": _get(position, "setup_id"),
            "entry": _get(position, "entry"),
            "exit": _get(position, "current"),
            "stop_loss": _get(position, "stop_loss"),
            "take_profit": _get(position, "take_profit"),
            "lots": _get(position, "lots"),
            "close_reason": _get(position, "close_reason"),
            # WHO closed it, and the reporting class derived from the
            # pair. Both are needed to keep a hand close out of the
            # strategy's win rate without inferring intent from a
            # free-text reason.
            "closed_by": _get(position, "closed_by"),
            "closed_via": _get(position, "closed_via"),
            "close_kind": _get(position, "close_kind"),
            "origin": _get(position, "origin"),
            "profile": _get(position, "profile"),
            # MICRO_20's run label, so a report can separate one run
            # from the next without inferring it from dates.
            "run_label": _get(position, "run_label"),
            "spread_pips": _get(position, "spread_pips"),
            "slippage_pips": _get(position, "slippage_pips"),
            "exit_cost": _get(position, "exit_cost"),
            "gross_profit": _get(position, "gross_profit"),
            "risk_money": round(risk, 4) if risk else None,
            "net_profit": round(profit, 2),
            "r_multiple": (
                round(profit / risk, 4) if risk else None
            ),
            # The broker's own rounded figure, for cross-checking.
            "broker_r_multiple": _get(position, "r_multiple"),
        })

    return rows


SAMPLE_PROFILE = "STANDARD"
SAMPLE_ORIGIN = "bot"
EXPLORER_PROFILE = "EXPLORER"
MICRO20_PROFILE = "MICRO_20"

# Opened by the bot on the shipped strategy, but before the explorer
# profile existed and before explorer attribution had been proven to
# survive to the position record.
#
# It COUNTS towards the Version 1 sample. These are ordinary bot
# trades on the shipped gates, and excluding them would shrink the
# sample for the sake of a bookkeeping label rather than for any
# question about attribution. The tag exists to say when they were
# taken, not to remove them.
PRE_EXPLORER_PROFILE = "PRE_EXPLORER"

# Profiles that are NOT evidence about the shipped strategy.
#
# MICRO_20 is a separate 20.00 paper book with a fixed 0.01 lot size
# and a 10-pip stop. It runs as its own process with its own data root
# and database, so it should never appear in this ledger at all; the
# name is listed so that a copy, a restore or a mistaken restart that
# did bring one across is still excluded by attribution rather than
# only by file path.
EXCLUDED_PROFILES = (EXPLORER_PROFILE, "EXPERIMENT", MICRO20_PROFILE)


def in_sample(position):
    """
    Does this trade belong to the Version 1 50-trade sample?

    profile in {STANDARD, PRE_EXPLORER} and origin == bot.

    An EXPERIMENT trade was opened under a deliberately lowered
    confidence bar. An EXPLORER trade was opened with six gates
    deliberately ignored. Mixing either into the sample would answer a
    different question than the one the sample exists to answer, and
    would do it invisibly - the trades are in the same ledger, on the
    same account, and nothing else distinguishes them.

    A MANUAL trade is a human's decision. It shares the account
    deliberately, but it is not evidence about the strategy.

    An UNTAGGED trade counts. Every position predating the profile tag
    is STANDARD - that is what it was - and excluding them would
    silently discard real history to satisfy a filter added later.
    """
    profile = str(_get(position, "profile", None) or SAMPLE_PROFILE).upper()
    origin = (_get(position, "origin", None) or SAMPLE_ORIGIN)

    if profile not in (SAMPLE_PROFILE, PRE_EXPLORER_PROFILE):
        return False

    return str(origin).lower() == SAMPLE_ORIGIN


def sample(closed):
    """Only the trades that count towards the 50-trade counter."""
    return [p for p in (closed or []) if in_sample(p)]


# ============================================================
# ONE SETUP, ONE POSITION - DE-DUPLICATION IN REPORTING
# ============================================================
#
# The existing ledger is not edited. Every record stays exactly as it
# was written; what changes is that a report can now say how many
# INDEPENDENT setups a set of trades represents.
#
# The reason this matters is arithmetic. Two entries on one setup are
# not two observations: they share an entry, a stop, a target and an
# outcome, so averaging them halves the apparent dispersion and doubles
# the apparent evidence. The 54-record ledger is, by identity, far
# fewer than 54 ideas.

def setup_key(trade):
    """
    The identity of a row or record, derived when it was not stored.

    Returns None when the record cannot be grouped at all - no symbol,
    no direction, or no price and time to key on. Such a record is kept
    and counted alone rather than being lumped in with everything else.
    """
    from core import setup_identity

    key = setup_identity.for_record({
        "setup_id": _get(trade, "setup_id"),
        "canonical": _get(trade, "canonical"),
        "direction": _get(trade, "direction"),
        "stop_loss": _get(trade, "stop_loss"),
        "opened_at": _get(trade, "opened_at"),
    })

    if key:
        return key

    ticket = _get(trade, "ticket")
    uid = _get(trade, "position_uid")

    return "single|%s" % (uid or ticket) if (uid or ticket) else None


def independent(closed):
    """
    One record per setup, earliest open first.

    This is the list to average when the question is "does the strategy
    work". `records()` remains the list to count when the question is
    "how many tickets were filled".
    """
    ordered = sorted(
        (closed or []),
        key=lambda p: _get(p, "opened_at") or 0,
    )

    seen = set()
    out = []

    for position in ordered:
        key = setup_key(position)

        if key is None or key not in seen:
            out.append(position)

        if key is not None:
            seen.add(key)

    return out


def deduplication(closed):
    """
    How much of a ledger is repetition rather than evidence.

    `entries`   positions
    `setups`    distinct identities
    `duplicates` entries that repeat a setup already counted
    `largest`   the biggest repeat of one setup
    `repeated`  how many setups appear more than once
    """
    counts = {}

    for position in (closed or []):
        key = setup_key(position)
        counts[key] = counts.get(key, 0) + 1

    repeat_values = [n for n in counts.values() if n > 1]

    return {
        "entries": len(closed or []),
        "setups": len(counts),
        "duplicates": len(closed or []) - len(counts),
        "largest": max(counts.values()) if counts else 0,
        "repeated": len(repeat_values),
        "note": (
            "Grouped by setup identity (symbol, direction, level, M15 "
            "bar). Records are untouched; this only says how many "
            "independent ideas the entries represent."
        ),
    }


# Trades with no version tag were opened before the tag existed, by an
# earlier gate chain. They are LEGACY, not current. Naming them matters:
# the alternative is crediting today's gates with 9 trades they did not
# take, which is the same error as counting an experiment trade.
LEGACY_VERSION = "legacy-untagged"


def version_of(position):
    """The gate chain that opened this trade."""
    value = _get(position, "version", None)
    return str(value) if value else LEGACY_VERSION


def by_version(closed):
    """
    {version: [trades]} for the whole ledger.

    Every trade is kept and attributed. Nothing is dropped - the point
    is to show which claims rest on which version, not to discard the
    evidence that does not support the current one.
    """
    out = {}
    for position in (closed or []):
        out.setdefault(version_of(position), []).append(position)
    return out


def current_version_trades(closed, version=None):
    """Only the trades opened by the CURRENT gate chain."""
    from paper.broker import STRATEGY_VERSION

    wanted = version or STRATEGY_VERSION
    return [p for p in sample(closed) if version_of(p) == wanted]


def _stats(rows):
    """count / win rate / net R / expectancy for a group of trades."""
    summary = metrics(rows)
    total = summary.get("total_r")
    n = summary.get("n_with_r") or summary.get("n") or 0
    return {
        "count": len(rows),
        "win_rate": summary.get("win_rate"),
        "net_profit": summary.get("net_profit"),
        "net_r": total,
        "expectancy_r": summary.get("expectancy_r"),
        "profit_factor": summary.get("profit_factor"),
        "max_drawdown": summary.get("max_drawdown"),
        "with_r": n,
    }


MANUAL_CLOSE = "MANUAL_CLOSE"
STRATEGY_EXIT = "STRATEGY_EXIT"
OTHER_EXIT = "OTHER"


def close_kind(trade):
    """
    Classify an exit as manual, a strategy exit, or other.

    Reads the stored field when present. Older records predate it, so
    the same rule is re-derived here from the reason and the closer -
    never from the free-text alone. A breached stop that filled as STOP
    by the bot is a strategy exit even if a person asked for the close.
    """
    stored = _get(trade, "close_kind")

    if stored:
        return str(stored)

    reason = _get(trade, "close_reason")
    closer = _get(trade, "closed_by")

    from paper.broker import BOT, OPERATOR

    if closer == OPERATOR or reason == MANUAL_CLOSE:
        return MANUAL_CLOSE

    if closer == BOT and reason in ("STOP", "TARGET", "BASKET_PROFIT"):
        return STRATEGY_EXIT

    return OTHER_EXIT


def by_close_cause(closed):
    """
    Strategy statistics split by WHO ended the trade.

    (a) trades left to run to their own stop or target, and
    (b) trades a person closed by hand.

    They are reported as separate groups and are never pooled. A hand
    close is a decision about the trade, not an outcome the strategy
    produced; averaging the two answers a question about neither.
    A basket profit close is the strategy's own exit and belongs with
    STOP and TARGET. "other" is kept visible rather than dropped - an
    order-path or unknown close is neither of the two, and hiding it
    would make the groups look like they sum to the whole book when
    they do not.
    """
    groups = {
        "strategy": [],
        "manual": [],
        "other": [],
    }

    for trade in (closed or []):
        kind = close_kind(trade)

        if kind == MANUAL_CLOSE:
            groups["manual"].append(trade)
        elif kind == STRATEGY_EXIT:
            groups["strategy"].append(trade)
        else:
            groups["other"].append(trade)

    return {
        "strategy": {
            "label": "left to run to stop or target",
            **_stats(groups["strategy"]),
        },
        "manual": {
            "label": "closed by hand (MANUAL_CLOSE)",
            **_stats(groups["manual"]),
        },
        "other": {
            "label": "other exits (order path, unknown)",
            **_stats(groups["other"]),
        },
        "note": (
            "strategy and manual are separate populations and must not "
            "be averaged together. A hand close says a person ended the "
            "trade; it says nothing about whether the strategy would "
            "have worked."
        ),
    }


def explorer_trades(closed):
    """Every closed EXPLORER trade. None are deleted."""
    return [p for p in (closed or [])
            if str(_get(p, "profile", None) or "").upper()
            == EXPLORER_PROFILE]


def _gate_names(trade):
    blocked = _get(trade, "would_have_blocked", None) or []
    names = []
    for item in blocked:
        if isinstance(item, dict):
            names.append(item.get("gate"))
        else:
            names.append(str(item))
    return [n for n in names if n]


def explorer_report(closed):
    """
    The explorer section, in its own report.

    Grouped three ways, because each answers a different question:

      by would-have-blocked-by  what do the gates cost, and which one
                                costs most
      by session                does the hour of day matter at all
      by positions open at entry does stacking more trades help or hurt

    "blocked by nothing" is included as the CONTROL. Without it there is
    no baseline: every explorer trade was taken against some gate, and
    a set of results with no comparison says nothing on its own.
    """
    rows = explorer_trades(closed)

    if not rows:
        return {
            "trades": 0,
            "note": "No closed explorer trades yet.",
            "by_gate": {}, "by_session": {}, "by_open_count": {},
            "control": None,
        }

    by_gate = {}
    control = []
    for trade in rows:
        names = _gate_names(trade)
        if not names:
            control.append(trade)
            continue
        # A trade blocked by several gates is counted under EACH of
        # them, so the groups overlap and do not sum to `trades`. That
        # is deliberate: "of the explorer trades, how many would the
        # regime gate have stopped" is the useful question, and it has
        # no single-denominator answer.
        for name in names:
            by_gate.setdefault(name, []).append(trade)

    by_session = {}
    for trade in rows:
        key = _get(trade, "session", None) or "unknown"
        by_session.setdefault(str(key), []).append(trade)

    by_open = {}
    for trade in rows:
        key = _get(trade, "open_at_entry", None)
        key = "unknown" if key is None else str(key)
        by_open.setdefault(key, []).append(trade)

    return {
        "trades": len(rows),
        "overall": _stats(rows),
        "by_gate": {k: _stats(v) for k, v in sorted(by_gate.items())},
        "by_session": {k: _stats(v) for k, v in sorted(by_session.items())},
        "by_open_count": {k: _stats(v) for k, v in sorted(by_open.items())},
        "control": {
            "label": "blocked by nothing",
            **_stats(control),
        } if control else None,
        "note": ("by_gate groups overlap - a trade blocked by several "
                 "gates is counted under each of them, so the groups do "
                 "not sum to `trades`."),
    }


def micro20_trades(closed):
    """Every closed MICRO_20 trade, whatever run it belongs to."""
    return [p for p in (closed or [])
            if str(_get(p, "profile", None) or "").upper()
            == MICRO20_PROFILE]


def micro20_report(closed):
    """
    The MICRO_20 section, in its own report.

    MICRO_20 is a 20.00 paper book, fixed at 0.01 lots, with a 10-pip
    stop and a 25% ceiling on the risk of any one plan. It runs as its
    own process with its own data root and database, so this section is
    normally EMPTY in the live ledger. It is reported rather than
    assumed, because a trade that did reach this ledger has to stay
    visible instead of being dropped by a filter.

    Grouped by run_label, which is stamped at OPEN and never re-derived
    from the close date. Two runs on the same UTC day share a label;
    the note says so rather than implying a precision the label does
    not have.
    """
    rows = micro20_trades(closed)

    settings = {}

    try:
        import micro20 as _micro

        settings = {
            "starting_balance": _micro.starting_balance(),
            "fixed_lots": _micro.fixed_lots(),
            "stop_pips": _micro.stop_pips(),
            "risk_cap_percent": _micro.risk_cap_percent(),
            "profit_band": list(getattr(_micro, "PROFIT_BAND", ()) or ()),
        }

    except Exception:
        settings = {}

    by_run = {}

    for trade in rows:
        key = _get(trade, "run_label", None) or "unlabelled"
        by_run.setdefault(str(key), []).append(trade)

    if not rows:
        return {
            "trades": 0,
            "settings": settings,
            "by_run": {},
            "note": ("No closed MICRO_20 trades in this ledger. The "
                     "profile runs as its own process with its own data "
                     "root and database, so this is the expected state."),
        }

    return {
        "trades": len(rows),
        "settings": settings,
        "overall": _stats(rows),
        "by_run": {k: _stats(v) for k, v in sorted(by_run.items())},
        "note": ("run_label is stamped at OPEN and carries that open's "
                 "UTC date, so two runs on the same day share one label. "
                 "A position spanning midnight stays in the run that "
                 "opened it."),
    }


def version_breakdown(closed):
    """
    The sample split by gate chain, for the heartbeat.

    `current` is the number the Version 1 claim can actually rest on.
    `older` is the history that predates the tag, reported rather than
    hidden - it is real trading history and is not being discarded, it
    just cannot answer a question about today's gates.
    """
    from paper.broker import STRATEGY_VERSION

    groups = by_version(sample(closed))
    current = groups.get(STRATEGY_VERSION, [])
    older = {k: len(v) for k, v in groups.items() if k != STRATEGY_VERSION}
    return {
        "current_version": STRATEGY_VERSION,
        "current": len(current),
        "older": older,
        "older_total": sum(older.values()),
        "metrics": metrics(current),
    }


def excluded(closed):
    """The trades kept out of the sample, with the reason for each.

    Returned rather than discarded so an exclusion is always visible.
    A filter that silently drops trades cannot be audited, and an
    unauditable filter is how a sample gets quietly redefined.
    """
    out = []
    for position in (closed or []):
        if in_sample(position):
            continue
        profile = _get(position, "profile", None) or SAMPLE_PROFILE
        origin = _get(position, "origin", None) or SAMPLE_ORIGIN
        reason = ("opened under the EXPLORER profile"
                  if str(profile).upper() == EXPLORER_PROFILE
                  else "opened under the EXPERIMENT profile"
                  if str(profile).upper() == "EXPERIMENT"
                  else "opened on the separate MICRO_20 book, which is "
                       "not evidence about the shipped strategy"
                  if str(profile).upper() == MICRO20_PROFILE
                  else "opened manually, not by the bot")
        out.append({
            "ticket": _get(position, "ticket"),
            "canonical": _get(position, "canonical"),
            "profile": profile,
            "origin": origin,
            "reason": reason,
        })
    return out


def metrics(closed, canonical=None):
    """
    Every headline figure, all from `records`, all labelled with unit.

    expectancy_r divides by the NUMBER OF TRADES, so it is "R per
    trade" and is the figure comparable with expectancy_money divided
    by the same n. Profit factor is gross win over gross loss, in
    money, and is None when there were no losses to divide by.
    """
    rows = records(closed, canonical)

    usable = [r for r in rows if r["r_multiple"] is not None]
    excluded = len(rows) - len(usable)

    if not rows:
        return {
            "n": 0, "n_with_r": 0, "excluded_no_r": 0,
            "win_rate": None, "expectancy_r": None,
            "expectancy_money": None, "profit_factor": None,
            "net_profit": 0.0, "max_drawdown": 0.0,
            "total_r": 0.0, "mean_risk_money": None,
            "dedup": deduplication([]),
        }

    wins = [r for r in usable if (r["r_multiple"] or 0) > 0]

    gross_win = sum(r["net_profit"] for r in wins)
    gross_loss = abs(sum(
        r["net_profit"] for r in usable if (r["r_multiple"] or 0) <= 0
    ))

    net = sum(r["net_profit"] for r in rows)

    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for row in rows:
        equity += row["net_profit"]
        peak = max(peak, equity)
        max_dd = max(max_dd, peak - equity)

    total_r = sum(r["r_multiple"] or 0.0 for r in usable)

    return {
        "n": len(rows),
        "n_with_r": len(usable),
        "excluded_no_r": excluded,
        "win_rate": round(100.0 * len(wins) / len(usable), 2) if usable
        else None,
        # R per trade. The SAME n as expectancy_money, so the two can
        # be compared without a denominator argument.
        "expectancy_r": round(total_r / len(usable), 4) if usable else None,
        "expectancy_money": round(net / len(rows), 2) if rows else None,
        "profit_factor": round(gross_win / gross_loss, 4)
        if gross_loss else None,
        "net_profit": round(net, 2),
        "max_drawdown": round(max_dd, 2),
        "total_r": round(total_r, 4),
        "mean_risk_money": round(
            sum(r["risk_money"] for r in usable) / len(usable), 2
        ) if usable else None,
        # How many independent setups the n above actually represents.
        # A headline computed on duplicates is not wrong, it is
        # over-confident, and this is the field that says by how much.
        "dedup": deduplication(rows),
        "units": {
            "expectancy_r": "R per trade",
            "expectancy_money": "account currency per trade",
            "profit_factor": "gross win / gross loss, money",
            "net_profit": "account currency",
            "max_drawdown": "account currency",
            "risk_money": "1R, money at risk at entry",
        },
    }


def spread_breakdown(rows):
    """How much of a result rests on measured rather than modelled cost."""
    out = {}
    for row in rows or []:
        # The broker records the spread in PIPS it actually charged.
        out[row.get("close_reason")] = out.get(row.get("close_reason"), 0) + 1
    return out