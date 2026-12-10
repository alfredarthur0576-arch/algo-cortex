"""
Signal feed - Telegram sender
=============================

Strong setups only, and only the message is sent. Nothing here can
trade: there is no broker import, no order function and no return path
into the route.

Credentials come from the process environment, never from config.py and
never from a file in the repository:

    SIGNAL_FEED_TELEGRAM_TOKEN       bot token
    SIGNAL_FEED_TELEGRAM_CHAT_ID     destination chat

`TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are accepted as fallbacks
so an existing environment does not need a second copy.

The sender is deliberately stdlib-only (`urllib.request`) so the feed
adds no package to the application.
"""

import os
import urllib.parse
import urllib.request


def token():
    return (
        os.environ.get("SIGNAL_FEED_TELEGRAM_TOKEN")
        or os.environ.get("TELEGRAM_BOT_TOKEN")
        or ""
    ).strip()


def chat_id():
    return (
        os.environ.get("SIGNAL_FEED_TELEGRAM_CHAT_ID")
        or os.environ.get("TELEGRAM_CHAT_ID")
        or ""
    ).strip()


def configured():
    return bool(token() and chat_id())


def _arrow(value):
    if value == "UP":
        return "↑"
    if value == "DOWN":
        return "↓"
    return "?"


def _session_label(value):
    return {
        "london": "London",
        "newyork": "New York",
        "overlap": "London/New York",
    }.get(value or "", "out of session")


def format_alert(event):
    """
    A message that says what happened, never what to do.

    The label is STRONG SETUP. It is not BUY or SELL, because the feed
    is not an instruction and the tier is a context label rather than a
    proven edge.
    """
    context = event.get("context") or {}
    prices = event.get("prices") or {}
    level = context.get("nearest_level") or {}

    close = prices.get("c")
    close_text = (
        "%.2f" % float(close) if close is not None else "—"
    )

    context_bits = [
        "D1%s H4%s H1%s" % (
            _arrow(context.get("d1")),
            _arrow(context.get("h4")),
            _arrow(context.get("h1")),
        ),
    ]

    if level:
        context_bits.append("H1 %s %s (%.2f ATR)" % (
            level.get("kind") or "level",
            level.get("price"),
            float(level.get("distance_atr") or 0.0),
        ))

    context_bits.append(_session_label(context.get("session")))
    context_bits.append(
        "news clear" if context.get("news_clear") else "news blackout"
    )

    lines = [
        "STRONG SETUP — %s %s" % (
            event.get("symbol") or "XAUUSD",
            event.get("timeframe") or "?",
        ),
        "%s · %s · close %s" % (
            event.get("pattern") or "pattern",
            event.get("direction") or "NEUTRAL",
            close_text,
        ),
        " · ".join(context_bits),
        "Alert-only. No order was placed. Hit rate is not proven.",
        "Follow-through is being logged at 4/8/16 candles.",
    ]

    return "\n".join(lines)


def send(text, transport=None, timeout=10):
    """
    Send one message. Returns (ok, detail) and never raises.

    `transport` is an injection point for tests: a callable that takes
    the text and returns True, a (bool, detail) pair, or raises.
    """
    if not text:
        return False, "empty"

    if transport is not None:
        try:
            result = transport(text)

            if isinstance(result, tuple):
                return bool(result[0]), str(result[1])

            return bool(result), "sent" if result else "failed"

        except Exception as error:
            return False, "%s: %s" % (type(error).__name__, error)

    bot_token = token()
    destination = chat_id()

    if not bot_token or not destination:
        return False, "not_configured"

    payload = urllib.parse.urlencode({
        "chat_id": destination,
        "text": text,
        "disable_web_page_preview": "true",
    }).encode("utf-8")

    request = urllib.request.Request(
        "https://api.telegram.org/bot%s/sendMessage" % bot_token,
        data=payload,
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            status = response.status
            body = response.read().decode("utf-8", "replace")

    except Exception as error:
        return False, "%s: %s" % (type(error).__name__, error)

    ok = status == 200 and '"ok":true' in body.replace(" ", "").lower()

    return ok, "sent" if ok else body[:300]
