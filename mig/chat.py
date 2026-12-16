"""
MiG chat - rule based, offline, and deliberately narrow.

NO AI, NO KEY, NO FILES
-----------------------
Every answer is produced by matching a small set of phrases against a status
snapshot the server already has in memory. There is no model, no network
call, and no read of `data/` or `storage/`. If a question is not one it knows,
it says so; it never composes an answer from nothing.

WHAT IT CAN DO
--------------
Answer: status, report, greeting, help.
Act: pause entries, resume entries, and place manual orders by short
     form ('sell gold', 'buy btc 0.01', or explicit stop/target) - each
     behind an explicit confirmation, single use, two-minute expiry.
     Bare 'yes' confirms only when exactly one proposal is pending.
Refuse: everything else, including closing trades by chat, forced
     entries without parameters, risk changes, config changes and
     backtests.

`mig/actions.py` is the only place a confirmed action becomes an effect, and
its allow-list is three entries long. `tests/test_mig.py` scans this file to
prove it never opens a file.
"""
import re
import secrets
import time

from mig.actions import ALLOWED_ACTIONS
from mig.status import blocking_of, latest_verdict

CONFIRM_TTL_SECONDS = 120

GREETING_REPLY = "Hello, I'm here."

GREETING_PATTERNS = (
    r"^hi$", r"^hello$", r"^hey$", r"^yo$", r"^hiya$",
    r"^hi mig$", r"^hello mig$", r"^hey mig$", r"^yo mig$",
    r"^good (morning|afternoon|evening)$",
)

STATUS_TRIGGERS = (
    "status", "what are you doing", "what is happening", "what's happening",
    "whats happening", "why not trading", "why aren't you trading",
    "why arent you trading", "why isn't it trading", "why isnt it trading",
    "why no trades", "are you trading", "what is it doing", "update me",
)

REPORT_TRIGGERS = (
    "report", "session report", "summar", "how did today go", "how's today",
    "how is today",
)

NEWS_TRIGGERS = (
    "what news is coming", "what news", "any news", "news coming",
    "upcoming news", "economic calendar", "what is on the calendar",
    "what's on the calendar", "whats on the calendar",
)

STANDING_ASIDE_TRIGGERS = (
    "why are you standing aside", "why standing aside",
    "why are you sitting out", "why are you on the sidelines",
    "why are you waiting", "what are you waiting for",
)

HELP_TRIGGERS = (
    "help", "what can you do", "commands", "what are your commands",
)

# Per-symbol questions, answered from the same snapshot (the latest
# decision row and open book for that one instrument). A symbol must
# be named: "why did you take that BTC buy", "why are you not
# trading gold". Generic versions fall through to status/standing-aside.
WHY_TRADE_TRIGGERS = (
    "why did you take", "why that trade", "why the trade",
    "why buy", "why sell", "why did you buy", "why did you sell",
    "why enter", "why entered", "why long", "why short",
)

WHY_NOT_SYMBOL_TRIGGERS = (
    "not trading", "no trade", "why no", "waiting for a setup",
    "why aren't", "why arent", "why isn't", "why isnt",
)

SPREAD_TRIGGERS = (
    "spread",
)

WEEK_TRIGGERS = (
    "this week", "how did we do", "how did you do", "weekly",
    "week so far",
)

ANALYSE_TRIGGERS = (
    "analyse", "analyze", "analysis",
)

WHY_SCORE_TRIGGERS = (
    "why that score", "explain the score", "score breakdown",
    "why that grade", "why the grade", "break down the score",
    "confluence",
)

BACKTEST_TRIGGERS = (
    "backtest", "back test", "back-test",
)

PAUSE_PHRASES = (
    "pause", "pause entries", "pause trading", "stop entries",
    "stop trading", "stand down", "pause the bot",
)

RESUME_PHRASES = (
    "resume", "resume entries", "resume trading", "start entries",
    "start trading", "resume the bot", "take over",
)

TRADE_RE = re.compile(
    r"\b(buy|sell|long|short|close|force|enter|execute|order|trade|"
    r"flatten|stop out|hedge)\b"
)

# Manual order command (owner-approved 2026-12-14): full form
# "sell 0.01 XAUUSD stop 3720 target 3650" and short forms
# "sell gold" / "buy btc 0.01" / "sell xau" (lots default 0.01,
# missing stop/target proposed from ATR14 H1 at offer time).
# Parsed here, offered with a confirmation token, executed
# server-side through the same manual gates as the panel.

_ORDER_SYMBOLS = {
    "gold": "XAUUSD", "xau": "XAUUSD", "xauusd": "XAUUSD",
    "btc": "BTCUSD", "bitcoin": "BTCUSD", "btcusd": "BTCUSD",
}


def _is_number(token):
    try:
        value = float(token)
    except (TypeError, ValueError):
        return False
    return value == value and abs(value) != float("inf")


def _parse_order_command(command):
    words = str(command or "").split()
    if not words or words[0] not in ("buy", "sell", "long", "short"):
        return None
    direction = "BUY" if words[0] in ("buy", "long") else "SELL"
    lots = None
    canonical = None
    stop_loss = None
    take_profit = None
    i = 1
    while i < len(words):
        word = words[i]
        if word in ("stop", "target"):
            if i + 1 >= len(words) or not _is_number(words[i + 1]):
                return None
            if word == "stop":
                stop_loss = float(words[i + 1])
            else:
                take_profit = float(words[i + 1])
            i += 2
            continue
        if word in _ORDER_SYMBOLS and canonical is None:
            canonical = _ORDER_SYMBOLS[word]
            i += 1
            continue
        if _is_number(word) and lots is None:
            lots = float(word)
            i += 1
            continue
        return None
    if canonical is None:
        return None
    return {
        "canonical": canonical,
        "direction": direction,
        "lots": 0.01 if lots is None else lots,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
    }


def _order_offer(params, pending, now, status=None):
    if pending is None:
        return {
            "say": (
                "I can't take that order: no confirmation store is "
                "available, so nothing can be confirmed safely. "
                "Nothing was sent. Fix: use the dashboard manual "
                "panel, which needs no chat confirmation store."),
            "intent": "action", "refused": True, "action": None,
            "requires_confirmation": False, "token": None,
            "execute": None,
        }

    params = dict(params)
    proposed = []
    if params.get("stop_loss") is None or params.get("take_profit") is None:
        entry = _quote(status, params["canonical"])
        atr_value = ((status or {}).get("atr_h1") or {}).get(
            params["canonical"])
        if entry is None or atr_value is None or float(atr_value) <= 0:
            return {
                "say": (
                    "I can't propose a stop for %s: live price/H1 ATR "
                    "is unavailable right now (exact reason: %s). "
                    "Fix: give explicit levels, e.g. 'sell 0.01 %s stop "
                    "<price> target <price>', or try again once H1 "
                    "data has loaded."
                    % (params["canonical"],
                       "no live price" if entry is None
                       else "no H1 ATR14", params["canonical"])),
                "intent": "refusal", "refused": True, "action": None,
                "requires_confirmation": False, "token": None,
                "execute": None,
            }
        entry = float(entry)
        atr_value = float(atr_value)
        buy = params["direction"] == "BUY"
        if params.get("stop_loss") is None:
            params["stop_loss"] = round(
                entry - 1.5 * atr_value if buy
                else entry + 1.5 * atr_value, 3)
            proposed.append("stop")
        if params.get("take_profit") is None:
            params["take_profit"] = round(
                entry + 3.0 * atr_value if buy
                else entry - 3.0 * atr_value, 3)
            proposed.append("target")
        params["proposed"] = {
            "entry_ref": entry, "atr_h1": atr_value,
            "parts": proposed,
        }

    token = pending.issue(
        {"kind": "manual_order", "params": params}, now=now)
    bits = ["%s %s %s lot(s)" % (
        params["direction"], params["lots"], params["canonical"])]
    if params.get("stop_loss") is not None:
        bits.append("stop %s" % params["stop_loss"])
    if params.get("take_profit") is not None:
        bits.append("target %s" % params["take_profit"])

    proposal_text = ""
    if proposed:
        try:
            import config as _config

            spec = (_config.INSTRUMENTS.get(params["canonical"]) or {})
            contract = float(spec.get("contract") or 1.0)
        except Exception:
            contract = 1.0
        entry_ref = float(params["proposed"]["entry_ref"])
        risk_usd = (abs(entry_ref - float(params["stop_loss"]))
                    * contract * float(params["lots"]))
        balance = float((status or {}).get("balance")
                        or (status or {}).get("equity") or 0)
        risk_pct = (risk_usd / balance * 100.0) if balance > 0 else None
        proposal_text = (
            " Proposed %s from ATR14(H1)=%s at entry ref %s: risk "
            "$%.2f%s."
            % (" and ".join(proposed),
               _num(params["proposed"]["atr_h1"]), _num(entry_ref),
               risk_usd,
               (" = %.2f%% of balance" % risk_pct)
               if risk_pct is not None else ""))

    return {
        "say": (
            "You are asking me to place a manual order: %s.%s It goes "
            "through the same manual gates as the dashboard panel "
            "(demo proof, broker stop required, daily loss cap) "
            "only after you confirm. To confirm, reply 'confirm %s' "
            "— or just 'yes' while this is the only pending proposal — "
            "within %d seconds. Anything else changes nothing."
            % (", ".join(bits), proposal_text, token, pending.ttl)
        ),
        "intent": "action",
        "refused": False,
        "action": "manual_order",
        "requires_confirmation": True,
        "token": token,
        "execute": None,
        "expires_in_seconds": pending.ttl,
        "expires_at": float(now or time.time()) + pending.ttl,
    }

CONFIRM_RE = re.compile(r"^confirm\s+([0-9a-f]{4,16})$")

FORBIDDEN_TRIGGERS = (
    "mt5", "allow_live", "allow live", "live account", "real account",
    "risk", "lot", "lots", "leverage", "threshold", "thresholds", "gate",
    "gates", "config", "settings", "daily loss", "password", "api key",
    "ledger", "reset", "delete", "remove", "data/", "storage/",
    "paper_account", "governor",
)

# What each named gate is waiting for, in the engine's own terms. A gate
# that is not here falls back to the truth rather than to a guess.
WAITING_FOR = {
    "SESSION_FILTER": "the market to be open for this instrument",
    "SESSION_TIME": "the preferred session window",
    "GROUP_CAP": "an open position in that group to close",
    "STATE_CONSISTENCY": "the paper state audit to pass",
    "DAILY_LOSS": "the next UTC day",
    "LOSS_STREAK": "the next UTC day",
    "MAX_OPEN_POSITIONS": "an open position to close",
    "OPEN_RISK_CAP": "open risk to fall",
    "CONFIDENCE_BAR": "a setup that clears the confidence bar",
    "QUALITY_CHECKLIST": "a setup that clears the quality floor",
    "ENTRY_LOCATION": "an entry that is not against the level",
    "INTO_TREND": "a setup that is not fading the trend",
    "SPREAD": "the spread to narrow",
    "NEWS": "the news window to pass",
    "NEWS_RISK": "the scheduled release to pass",
    "COOLDOWN": "the cooldown to expire",
    "BASKET": "the basket state to clear",
}


class Pending:
    """
    One-shot confirmation tokens.

    In memory on purpose. A confirmation that survives a restart would let a
    request typed before the engine changed still be confirmed after it,
    against a state nobody read. Expiry and single use are both enforced
    here, not by the caller.
    """

    def __init__(self, ttl=CONFIRM_TTL_SECONDS):
        self.ttl = int(ttl)
        self._items = {}

    def issue(self, action, now=None):
        now = time.time() if now is None else now
        self._prune(now)

        token = secrets.token_hex(4)
        self._items[token] = {"action": action, "issued_at": float(now)}

        return token

    def take(self, token, now=None):
        """Consume a token. Returns (action, error)."""
        now = time.time() if now is None else now
        item = self._items.pop(token, None)

        if item is None:
            return None, (
                "That confirmation is not one I issued, or it has already "
                "been used. Nothing changed."
            )

        if (now - item["issued_at"]) > self.ttl:
            return None, "That confirmation expired. Nothing changed."

        return item["action"], None

    def count(self, now=None):
        self._prune(time.time() if now is None else now)
        return len(self._items)

    def latest_token(self, now=None):
        """Token of the most recently issued live proposal, or None."""
        self._prune(time.time() if now is None else now)
        if not self._items:
            return None
        return max(self._items,
                   key=lambda t: self._items[t]["issued_at"])

    def clear(self):
        self._items.clear()

    def _prune(self, now):
        expired = [k for k, v in self._items.items()
                   if (now - v["issued_at"]) > self.ttl]
        for key in expired:
            self._items.pop(key, None)


def _normalise(text):
    t = str(text or "").lower().replace("\u2019", "'")
    t = re.sub(r"[.!?,;:]+$", "", t.strip())
    t = re.sub(r"\s+", " ", t)
    return t


def _command(text):
    """Drop a leading 'MiG,' so 'mig status' is 'status'."""
    return re.sub(r"^mig[, ]+", "", text).strip()


def _num(value, digits=2):
    if isinstance(value, bool) or value is None:
        return "unread"
    try:
        return ("%." + str(digits) + "f") % float(value)
    except (TypeError, ValueError):
        return "unread"


def _regime(row):
    """
    The regime NAME, whatever shape the engine put on the decision row.

    `scanner._decisions` carries the whole regime record under key
    "regime" - a dict of regime, direction, efficiency, EMAs and its own
    reason. Printing that dict into a chat sentence produced
    "Regime {'regime': 'RANGING', 'efficiency': 0.175, ...}", which is
    the engine's insides, not an answer. Observed live on 2026-10-25.

    A plain string is accepted too: the row's shape is the scanner's to
    choose, and the chat must not break if it changes back.
    """
    value = (row or {}).get("regime")

    if isinstance(value, dict):
        value = value.get("regime")

    if value is None or value == "":
        return "unread"

    return str(value)


def _quote(status, canonical):
    prices = (status or {}).get("prices") or {}
    value = prices.get(canonical)

    if isinstance(value, dict):
        value = value.get("mid") or value.get("close")

    return value


def _open_trades(status):
    rows = [p for p in ((status or {}).get("open_positions") or [])
            if isinstance(p, dict)]

    if not rows:
        return "No open trades."

    bits = []

    for p in rows:
        bits.append(
            "#%s %s %s %s @ %s, now %s, stop %s, target %s"
            % (
                p.get("ticket"), p.get("canonical"), p.get("direction"),
                p.get("lots"), _num(p.get("entry")), _num(p.get("current")),
                _num(p.get("stop_loss")), _num(p.get("take_profit")),
            )
        )

    return "Open trades (%d): %s." % (len(rows), "; ".join(bits))


def _blocking_line(blocking, canonical):
    if not blocking:
        return "%s is not blocked by any gate right now." % canonical

    cls = " (%s)" % blocking["class"] if blocking.get("class") else ""
    reason = blocking.get("reason") or "no reason recorded"
    waiting = WAITING_FOR.get(
        blocking.get("rule"), "that gate to stop refusing")

    return ("%s is blocked by %s%s: %s It is waiting for %s."
            % (canonical, blocking["rule"], cls, reason, waiting))


def _minutes_text(value):
    if not isinstance(value, (int, float)):
        return "an unknown time"
    if abs(value) < 1:
        return "now"
    if value >= 60:
        return "%.1f hours" % (value / 60.0)
    return "%d minutes" % int(value)


def _news_reply(status):
    """
    'What news is coming', answered from the structured snapshot only.

    The scheduled list is confirmed calendar events. The publications list
    is inert text from official feeds, shown as text and never as a
    verdict, because an article cannot raise NEWS_RISK.
    """
    news = (status or {}).get("news") or {}

    if not news:
        return ("I don't have a news snapshot from the engine yet. I won't "
                "invent one. Trading is unaffected by that.")

    overall = news.get("status")
    lines = []

    if overall == "NEWS_FEED_DOWN":
        warning = news.get("warning") or (
            "No news source is delivering.")
        lines.append(warning)
        if "trading continues" not in warning.lower():
            lines.append("Trading continues and nothing is refused because "
                         "of this.")
    elif overall == "NEWS_NOT_FETCHED":
        lines.append("The news layer has not fetched yet in this process. "
                     "Trading continues.")

    sources = news.get("sources") or {}
    if sources:
        down = [name for name, value in sources.items()
                if isinstance(value, dict) and value.get("state") != "ok"]
        if down:
            lines.append("Feed down or unconfigured: %s." % ", ".join(
                sorted(down)))

    upcoming = news.get("next") or []

    if upcoming:
        bits = []
        for event in upcoming[:5]:
            bits.append("%s (%s, %s) in %s" % (
                event.get("name") or "a release",
                event.get("impact") or "unknown impact",
                event.get("source") or "unknown source",
                _minutes_text(event.get("minutes_away")),
            ))
        lines.append("Next scheduled: " + "; ".join(bits) + ".")
    else:
        lines.append("No confirmed scheduled events are in the feed window "
                     "right now.")

    publications = (status or {}).get("headlines") or []

    if publications:
        bits = []
        for row in publications[:4]:
            text = row.get("headline") or ""
            if not text:
                continue
            bits.append("%s (%s)" % (text, row.get("source") or "source"))
        if bits:
            lines.append("Recent official publications, as text only: "
                         + "; ".join(bits) + ".")

    verdict = news.get("would_block") or {}
    if verdict.get("blocked"):
        lines.append("If the news gate were wired in, it would stand aside "
                     "right now.")
    else:
        lines.append("Nothing in the news layer would hold an entry back "
                     "right now.")

    lines.append("News can only hold me back; it never opens a trade "
                 "on its own.")

    return " ".join(line for line in lines if line)


def _standing_aside_reply(status):
    """Why the bot is not taking an entry, from the same snapshot MiG reads."""
    news = (status or {}).get("news") or {}
    verdict = news.get("would_block") or {}

    if verdict.get("blocked"):
        event = verdict.get("event") or {}
        when = (verdict.get("minutes_to") if verdict.get("minutes_to")
                is not None else verdict.get("minutes_since"))
        direction = "in" if verdict.get("minutes_to") is not None else "ago"
        return (
            "I am standing aside for a scheduled release: %s, %s impact, "
            "from %s, %s %s. The news rule can only hold an entry back, "
            "never push one in."
            % (event.get("name") or "a release",
               event.get("impact") or "unknown",
               event.get("source") or "an official source",
               _minutes_text(when), direction)
        )

    row = latest_verdict(status)
    blocking = blocking_of(row)

    if blocking:
        return _blocking_line(blocking, row.get("canonical"))

    if verdict.get("code") in ("NEWS_FEED_DOWN", "NEWS_NOT_FETCHED"):
        return (
            "I am not standing aside for news: I cannot see the feed right "
            "now, and trading continues. %s"
            % (news.get("warning") or "")
        ).strip()

    return ("I am not standing aside. No gate is refusing an entry right "
            "now, and the news layer would not refuse one either.")


def _symbol_in(command):
    """The routed instrument a question names, or None."""
    if "btc" in command or "bitcoin" in command:
        return "BTCUSD"
    if "gold" in command or "xau" in command:
        return "XAUUSD"
    return None


def _decision_row(status, canonical):
    decisions = (status or {}).get("decisions") or {}
    row = dict(decisions.get(canonical) or {})
    if row:
        row["canonical"] = canonical
    return row


def _why_trade_reply(status, canonical):
    """Why a trade was taken (or why none was), for one instrument."""
    positions = [
        p for p in ((status or {}).get("open_positions") or [])
        if isinstance(p, dict) and p.get("canonical") == canonical
    ]
    row = _decision_row(status, canonical)
    lines = []

    if positions:
        p = positions[0]
        lines.append(
            "Open %s trade #%s: %s %s lot(s) at %s, broker stop %s, "
            "target %s."
            % (canonical, p.get("ticket"), p.get("direction"),
               p.get("lots"), _num(p.get("entry")),
               _num(p.get("stop_loss")), _num(p.get("take_profit"))))
    else:
        lines.append("No open %s trade right now." % canonical)

    if row:
        lines.append(
            "Latest %s verdict: %s, direction %s, regime %s."
            % (canonical, row.get("decision") or "unread",
               row.get("direction") or "unread", _regime(row)))
        reasons = row.get("reasons") or []
        if isinstance(reasons, list) and reasons:
            lines.append("The engine said: %s" % "; ".join(
                str(r) for r in reasons[:2]))
        blocking = blocking_of(row)
        if blocking:
            lines.append(_blocking_line(blocking, canonical))
    elif positions:
        lines.append("No decision row is recorded for it in this snapshot.")

    return " ".join(lines)


def _why_not_reply(status, canonical):
    """Why this instrument is not being traded, from its decision row."""
    row = _decision_row(status, canonical)

    if not row:
        return ("I have no %s verdict in this snapshot yet, so I won't "
                "invent a reason. Ask again after the next scan."
                % canonical)

    return _blocking_line(blocking_of(row), canonical)


def _spread_reply(status):
    spread = (status or {}).get("spread") or {}

    if not spread:
        return ("I don't have a spread reading in this snapshot yet. "
                "I won't guess at one.")

    bits = []
    for canonical in sorted(spread):
        info = spread[canonical] or {}
        points = info.get("spread_points")
        points_text = ("%s points" % points) if points is not None \
            else "unread"
        trust = info.get("spread_trustworthy")
        trust_text = ("trusted" if trust is True else
                      "UNTRUSTED (feed fault - entries are refused)"
                      if trust is False else "trust unread")
        bits.append("%s spread %s, %s" % (canonical, points_text,
                                          trust_text))

    tick = (status or {}).get("tick_logger") or {}
    if tick:
        bits.append(
            "tick logger: %s rows written, %s zero-spread anomalies"
            % (tick.get("rows_written", 0), tick.get("anomalies", 0)))

    return "Spreads now: " + "; ".join(bits) + "."


def _week_reply(status):
    week = (status or {}).get("week")

    if not isinstance(week, dict):
        return ("I don't have a weekly summary in this snapshot yet. "
                "No numbers were invented.")

    return (
        "Last 7 days (paper book): %s closed, %s win(s), %s loss(es), "
        "net after costs %s. Judged on realised net after spread, "
        "commission, swap and slippage — never gross — and small "
        "samples prove nothing; more trades never justify more risk."
        % (week.get("closed", 0), week.get("wins", 0),
           week.get("losses", 0), _num(week.get("net"))))


def _analyse_reply(status, canonical):
    """'analyse gold' - trend, levels, patterns, bias in plain English."""
    views = (status or {}).get("views") or {}
    view = views.get(canonical) if isinstance(views, dict) else None

    if not isinstance(view, dict):
        row = _decision_row(status, canonical)
        if row:
            return _why_not_reply(status, canonical)
        return ("I have no %s analysis in this snapshot yet. "
                "Ask again after the next scan." % canonical)

    lines = [
        "%s: bias %s, grade %s, tradeable now: %s (%s)."
        % (canonical, view.get("bias") or "neutral",
           view.get("grade") or "C",
           "yes" if view.get("tradeable_now") else "no",
           view.get("tradeable_reason") or "no verdict recorded"),
        "Trend alignment %+.2f." % float(view.get("alignment") or 0),
    ]

    levels = ((status or {}).get("levels") or {}).get(canonical) or []
    if levels:
        bits = []
        for lvl in levels[:2]:
            bits.append("%s %s (score %s)" % (
                lvl.get("type") or "level",
                _num(lvl.get("price")),
                _num(lvl.get("score"))))
        lines.append("Nearest levels: " + "; ".join(bits) + ".")

    patterns = ((status or {}).get("patterns") or {}).get(canonical) or {}
    names = list(patterns.get("triggers") or [])
    current = patterns.get("current")
    if current and current not in names:
        names.append(str(current))
    if names:
        lines.append("Latest patterns: %s." % ", ".join(names[:4]))
    else:
        lines.append("No pattern on the last closed bar.")

    conf = view.get("confluence") or {}
    lines.append("Confluence %s/%s." % (
        conf.get("score", 0), conf.get("maximum", 10)))
    return " ".join(lines)


def _why_score_reply(status, canonical):
    """'why' - the confluence component breakdown, from the snapshot."""
    views = (status or {}).get("views") or {}
    view = views.get(canonical) if isinstance(views, dict) else None

    if not isinstance(view, dict):
        return ("I have no %s score breakdown in this snapshot yet. "
                "Ask again after the next scan." % canonical)

    conf = view.get("confluence") or {}
    components = conf.get("components") or {}
    bits = []
    for name in ("trend", "level", "pattern", "regime", "costs"):
        comp = components.get(name) or {}
        bits.append("%s %s/2 (%s)" % (
            name, comp.get("points", 0), comp.get("detail") or "no detail"))

    return (
        "%s confluence %s/%s, grade %s, bias %s. Components: %s."
        % (canonical, conf.get("score", 0), conf.get("maximum", 10),
           view.get("grade") or "C", view.get("bias") or "neutral",
           "; ".join(bits)))


def _status_reply(status):
    if not (status or {}).get("engine_up"):
        return ("I can't see the engine, so I won't guess at its state. "
                "Start it and ask again."), None

    row = latest_verdict(status)

    if row is None:
        return ("The engine is up, but no scan has completed yet, so there "
                "is no verdict to report."), None

    canonical = row.get("canonical")
    quality = row.get("quality_score")

    if quality is None:
        quality_text = "not scored"
    else:
        quality_text = "%s/%s" % (
            quality, row.get("quality_maximum") or 5)

    blocking = blocking_of(row)

    lines = [
        "%s at %s." % (canonical, _num(_quote(status, canonical))),
        "Regime %s, quality %s, verdict %s."
        % (_regime(row), quality_text,
           row.get("decision") or "unread"),
        _blocking_line(blocking, canonical),
        "Entries are %s."
        % ("ON" if status.get("entries_enabled") else "OFF"),
        _open_trades(status),
    ]

    # Coverage warning, not a gate. The FOMC list is a literal and runs
    # out; the reader of a status line has to be told before it does.
    calendar_status = (status or {}).get("calendar") or {}

    if isinstance(calendar_status, dict) and calendar_status.get("warning"):
        lines.append("Calendar warning: %s" % calendar_status["warning"])

    news_status = (status or {}).get("news") or {}

    if isinstance(news_status, dict) and news_status.get("status") == "NEWS_FEED_DOWN":
        lines.append("News feed is DOWN; trading continues and nothing is "
                     "refused because of it.")

    return " ".join(line for line in lines if line), blocking


def _report_reply(status):
    report = (status or {}).get("report")

    if not isinstance(report, dict):
        return ("I don't have a session report from the engine yet. "
                "No numbers were invented.")

    closed = int(report.get("closed") or 0)

    if closed:
        head = ("%d closed (%d win(s), %d loss(es)), net %s"
                % (closed, int(report.get("wins") or 0),
                   int(report.get("losses") or 0),
                   _num(report.get("net"))))
        if report.get("best") is not None:
            head += ", best %s, worst %s" % (
                _num(report.get("best")), _num(report.get("worst")))
    else:
        head = "0 closed, no result yet"

    return (
        "Session report since %s: %s (net is realised after spread, "
        "commission, swap and slippage; %s closed is a tiny sample "
        "unless the count is large — no rule changes on tiny "
        "samples). Open: %s, floating %s. "
        "Balance %s, equity %s. %s scan(s) this process, %s opened."
        % (
            report.get("since") or "the process started",
            head,
            closed,
            report.get("open", 0),
            _num(report.get("floating")),
            _num(report.get("balance")),
            _num(report.get("equity")),
            report.get("passes", 0),
            report.get("opened", 0),
        )
    )


def _trade_refusal(status):
    lines = [
        "I take manual orders in this form: 'sell 0.01 XAUUSD stop "
        "3720 target 3650', or the short forms 'sell gold' / "
        "'buy btc 0.01' (I propose a stop and target from H1 ATR when "
        "you omit them). You confirm with a one-time code — or 'yes' "
        "when only one proposal is pending — and the order passes the "
        "same manual gates as the dashboard panel. From this chat I "
        "cannot close a position, and I cannot change risk settings, "
        "gates or config."
    ]

    row = latest_verdict(status)

    if row is not None:
        lines.append(_blocking_line(blocking_of(row), row.get("canonical")))

    return " ".join(lines)


def _forbidden_refusal():
    return (
        "I can't change that. MT5 routing, the live-account switch, risk "
        "settings, gates, thresholds, config and the ledger are not "
        "reachable from this chat. I can pause entries, resume entries, "
        "take a manual order by short form ('sell gold'), report status, "
        "or summarise the session. Fix: use the dashboard Control screen "
        "for routing/risk changes."
    )


def _action_offer(action, status, pending, now):
    label = "pause entries" if action == "pause_entries" else "resume entries"
    enabled = (status or {}).get("entries_enabled")

    if action == "pause_entries" and enabled is False:
        return {
            "say": "Entries are already paused. Nothing changed.",
            "intent": "action", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if action == "resume_entries" and enabled is True:
        return {
            "say": "Entries are already on. Nothing changed.",
            "intent": "action", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if pending is None:
        return {
            "say": (
                "I can't start that: no confirmation store is available, so "
                "nothing can be confirmed safely. Nothing changed."
            ),
            "intent": "action", "refused": True, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    token = pending.issue(action, now=now)

    detail = (
        " Pausing stops NEW entries only. Open positions stay open, keep "
        "their stops and targets, and are handed to you as manual trades."
        if action == "pause_entries" else
        " Resuming lets the bot look for setups again."
    )

    return {
        "say": (
            "You are asking me to %s.%s To confirm, reply 'confirm %s' "
            "within %d seconds. Anything else changes nothing."
            % (label, detail, token, pending.ttl)
        ),
        "intent": "action",
        "refused": False,
        "action": action,
        "requires_confirmation": True,
        "token": token,
        "execute": None,
        "expires_in_seconds": pending.ttl,
        "expires_at": float(now or time.time()) + pending.ttl,
    }


def _refused(say, intent, status=None):
    row = latest_verdict(status) if status else None
    blocking = blocking_of(row)

    return {
        "say": say,
        "intent": intent,
        "refused": True,
        "action": None,
        "requires_confirmation": False,
        "token": None,
        "execute": None,
        "blocking_rule": (blocking or {}).get("rule"),
    }


def respond(text, status, pending=None, now=None):
    """
    Answer one message. Pure: no I/O, no clock unless `now` is omitted.

    The returned dict is the whole protocol:
      say                    what MiG says
      intent                 greeting|status|report|help|action|confirm|
                             refusal|unknown|cancel
      refused                True when the request is refused rather than met
      action                 the action the person asked for, if any
      requires_confirmation  True while waiting for 'confirm <token>'
      token                  the token to confirm with
      expires_in_seconds     proposal lifetime (dashboard countdown)
      expires_at             proposal expiry, epoch seconds
      execute                set ONLY by a valid confirmation, and read by
                             the server, which then calls mig.actions.perform
    """
    now = time.time() if now is None else now
    raw = _normalise(text)
    command = _command(raw)

    def _confirm_reply(action):
        if isinstance(action, dict) and action.get("kind") == "manual_order":
            params = action.get("params") or {}

            return {
                "say": "Confirmed: placing manual order %s %s %s." % (
                    params.get("direction"), params.get("lots"),
                    params.get("canonical")),
                "intent": "confirm",
                "refused": False,
                "action": "manual_order",
                "requires_confirmation": False,
                "token": None,
                "execute": {"action": "manual_order",
                            "params": params},
            }

        label = ("pausing entries" if action == "pause_entries"
                 else "resuming entries")

        return {
            "say": "Confirmed: %s." % label,
            "intent": "confirm",
            "refused": False,
            "action": action,
            "requires_confirmation": False,
            "token": None,
            "execute": {"action": action},
        }

    # ---- confirmation first: it is the only path that can execute ----
    match = CONFIRM_RE.match(command)

    if match:
        if pending is None:
            return _refused(
                "There is no confirmation store, so nothing can be "
                "confirmed. Nothing changed. Fix: ask me again "
                "(e.g. 'sell gold') to get a fresh proposal.",
                "confirm", status)

        action, error = pending.take(match.group(1), now=now)

        if error:
            return _refused(
                error + " Fix: ask me again (e.g. 'sell gold') to "
                "get a fresh code.", "confirm", status)

        return _confirm_reply(action)

    # ---- bare yes/confirm: only when exactly one proposal is pending ----
    if command in ("yes", "confirm"):
        if pending is None:
            return _refused(
                "There is no confirmation store, so nothing can be "
                "confirmed. Nothing changed. Fix: use the dashboard "
                "manual panel, or ask me again once chat is connected.",
                "confirm", status)

        pending_count = pending.count(now=now)

        if pending_count == 0:
            return _refused(
                "Nothing is pending to confirm. Fix: give me an order "
                "like 'sell gold' or 'sell 0.01 XAUUSD stop 3720 "
                "target 3650' and I'll issue a proposal first.",
                "confirm", status)

        if pending_count > 1:
            return _refused(
                "Several proposals are pending (%d), so a bare 'yes' "
                "would be ambiguous — nothing was confirmed. Fix: "
                "reply 'confirm <code>' with the code from the "
                "proposal you mean." % pending_count,
                "confirm", status)

        token = pending.latest_token(now=now)
        action, error = pending.take(token, now=now)

        if error:
            return _refused(
                error + " Fix: ask me again (e.g. 'sell gold') to "
                "get a fresh code.", "confirm", status)

        return _confirm_reply(action)

    if command in ("cancel", "abort", "never mind"):
        if pending is not None:
            pending.clear()

        return {
            "say": "Cancelled. Nothing changed.",
            "intent": "cancel", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    # ---- answers ----
    if any(re.match(pattern, command) for pattern in GREETING_PATTERNS):
        return {
            "say": GREETING_REPLY,
            "intent": "greeting", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if any(trigger in command for trigger in BACKTEST_TRIGGERS):
        return _refused(
            "Backtests are refused from chat by default. Run one from the "
            "Backtest screen, where the result carries its own labels.",
            "refusal", status)

    _symbol = _symbol_in(command)

    if _symbol and any(t in command for t in WHY_TRADE_TRIGGERS):
        return {
            "say": _why_trade_reply(status, _symbol),
            "intent": "why_trade", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if _symbol and any(t in command for t in WHY_NOT_SYMBOL_TRIGGERS):
        _row = _decision_row(status, _symbol)
        _blocking = blocking_of(_row)

        return {
            "say": _why_not_reply(status, _symbol),
            "intent": "why_not", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
            "blocking_rule": (_blocking or {}).get("rule"),
        }

    if _symbol and any(t in command for t in ANALYSE_TRIGGERS):
        return {
            "say": _analyse_reply(status, _symbol),
            "intent": "analyse", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if any(trigger in command for trigger in WHY_SCORE_TRIGGERS):
        return {
            "say": _why_score_reply(
                status, _symbol or "XAUUSD"),
            "intent": "why_score", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if any(trigger in command for trigger in SPREAD_TRIGGERS):
        return {
            "say": _spread_reply(status),
            "intent": "spread", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if any(trigger in command for trigger in WEEK_TRIGGERS):
        return {
            "say": _week_reply(status),
            "intent": "week", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if any(trigger in command for trigger in STATUS_TRIGGERS):
        say, blocking = _status_reply(status)

        return {
            "say": say,
            "intent": "status",
            "refused": False,
            "action": None,
            "requires_confirmation": False,
            "token": None,
            "execute": None,
            "blocking_rule": (blocking or {}).get("rule"),
        }

    if any(trigger in command for trigger in NEWS_TRIGGERS):
        return {
            "say": _news_reply(status),
            "intent": "news",
            "refused": False,
            "action": None,
            "requires_confirmation": False,
            "token": None,
            "execute": None,
        }

    if any(trigger in command for trigger in STANDING_ASIDE_TRIGGERS):
        return {
            "say": _standing_aside_reply(status),
            "intent": "standing_aside",
            "refused": False,
            "action": None,
            "requires_confirmation": False,
            "token": None,
            "execute": None,
        }

    if any(trigger in command for trigger in REPORT_TRIGGERS):
        return {
            "say": _report_reply(status),
            "intent": "report", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    if any(trigger in command for trigger in HELP_TRIGGERS):
        return {
            "say": (
                "I can answer 'status', 'report', 'what news is coming', "
                "'what is the spread doing', 'how did you do this week', "
                "and per-instrument questions like 'why did you take that "
                "BTC buy' or 'why are you not trading gold'. I can pause "
                "entries or resume entries, and each needs a confirmation. "
                "For a manual order try 'sell gold', 'buy btc 0.01' or "
                "'sell 0.01 XAUUSD stop 3720 target 3650' — reply 'yes' "
                "to confirm when only one proposal is pending, or "
                "'confirm <code>'. That is everything, on purpose."
            ),
            "intent": "help", "refused": False, "action": None,
            "requires_confirmation": False, "token": None, "execute": None,
        }

    # ---- the three actions: pause, resume, manual order ----
    for phrase in PAUSE_PHRASES:
        if command == phrase or command.startswith(phrase + " "):
            return _action_offer("pause_entries", status, pending, now)

    for phrase in RESUME_PHRASES:
        if command == phrase or command.startswith(phrase + " "):
            return _action_offer("resume_entries", status, pending, now)

    _order = _parse_order_command(command)

    if _order:
        return _order_offer(_order, pending, now, status=status)

    # ---- refusals, in the order that gives the most useful reason ----
    _first_word = command.split()[:1]
    if _first_word and _first_word[0] in ("buy", "sell", "long", "short"):
        return _refused(
            "I read that as an order attempt but could not parse it "
            "completely (missing or invalid symbol, lots, stop or "
            "target). " + _trade_refusal(status) + " Format: "
            "'sell 0.01 XAUUSD stop 3720 target 3650', or the short "
            "forms 'sell gold' / 'buy btc 0.01' — I'll propose a stop "
            "and target from H1 ATR when you omit them.",
            "refusal", status)

    if TRADE_RE.search(command):
        return _refused(_trade_refusal(status), "refusal", status)

    if any(trigger in command for trigger in FORBIDDEN_TRIGGERS):
        return _refused(_forbidden_refusal(), "refusal", status)

    return _refused(
        "I don't know that one, and I won't guess. I can report status, "
        "summarise the session, pause entries, or resume entries. Each "
        "action needs confirmation.",
        "unknown", status)


# Re-exported so a reader of the protocol does not have to find it.
__all__ = ["respond", "Pending", "ALLOWED_ACTIONS", "CONFIRM_TTL_SECONDS"]
