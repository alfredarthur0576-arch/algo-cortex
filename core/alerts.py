"""
Telegram alerts (reliability layer, observe-first).

Token and chat id come from the environment or the repo-root
.env file (TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID) - never from
code, and never written to logs. Every outbound message is
prefixed with the strategy version + live logic version so an
alert always says which logic produced it.

Alerting is best-effort by design: send() never raises into the
trading path. If credentials are missing the alerter is dormant
(configured == False) and sends are silent no-ops - the startup
self-test reports that state instead of pretending otherwise.

Transport is injectable for tests (mock Telegram).
"""

import json
import os
import urllib.request

import config

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API_BASE = "https://api.telegram.org"


def _dotenv_value(key, path):
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() == key:
                    return value.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


def telegram_credentials(env=None, dotenv_path=None):
    """(token, chat_id) from env first, then repo-root .env."""
    env = os.environ if env is None else env
    path = dotenv_path or os.path.join(ROOT, ".env")
    token = (env.get("TELEGRAM_BOT_TOKEN")
             or _dotenv_value("TELEGRAM_BOT_TOKEN", path) or "")
    chat_id = (env.get("TELEGRAM_CHAT_ID")
               or _dotenv_value("TELEGRAM_CHAT_ID", path) or "")
    return token.strip(), chat_id.strip()


def _default_transport(url, payload, timeout=10):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = response.read().decode("utf-8", "ignore")
    try:
        return json.loads(body)
    except ValueError:
        return {"ok": True}


def _fmt_usd(value):
    try:
        return "%+.2f" % float(value)
    except (TypeError, ValueError):
        return "0.00"


class TelegramAlerter:
    """
    Sends reliability alerts to one Telegram chat.

    transport(url, payload_dict) -> dict performs the HTTP POST;
    tests inject a mock. version_provider() -> str supplies the
    prefix (strategy_version + logic version); defaults to the
    config tags read at call time.
    """

    def __init__(self, transport=None, token=None, chat_id=None,
                 enabled=None, version_provider=None):
        if token is None or chat_id is None:
            found_token, found_chat = telegram_credentials()
            token = found_token if token is None else token
            chat_id = found_chat if chat_id is None else chat_id
        self._token = token or ""
        self._chat_id = chat_id or ""
        self._transport = transport or _default_transport
        self._enabled = (getattr(config, "TELEGRAM_ALERTS_ENABLED", True)
                         if enabled is None else enabled)
        self._version_provider = version_provider
        self.sent_count = 0
        self.last_error = None

    @property
    def configured(self):
        return bool(self._token and self._chat_id)

    def version_prefix(self):
        if self._version_provider is not None:
            try:
                return str(self._version_provider() or "")
            except Exception:
                return ""
        return "%s / %s" % (
            getattr(config, "STRATEGY_VERSION_TAG", "?"),
            getattr(config, "LIVE_LOGIC_VERSION", "?"))

    def redact(self, text):
        """Belt-and-braces: the token must never appear in a message."""
        text = str(text)
        if self._token:
            text = text.replace(self._token, "***")
        return text

    def send(self, text):
        """Best-effort send. Returns True on apparent success."""
        if not self._enabled or not self.configured:
            return False
        payload = {
            "chat_id": self._chat_id,
            "text": self.redact(text)[:4000],
            "disable_web_page_preview": True,
        }
        url = "%s/bot%s/sendMessage" % (API_BASE, self._token)
        try:
            result = self._transport(url, payload)
        except Exception as error:  # never disturb the trading path
            self.last_error = self.redact(str(error))
            return False
        if isinstance(result, dict) and result.get("ok") is False:
            self.last_error = self.redact(str(result.get("description", "")))
            return False
        self.sent_count += 1
        self.last_error = None
        return True

    # -- message builders (pure; tests assert on these) ------------

    def _head(self, title):
        prefix = self.version_prefix()
        return "[ALgO-CORTEX %s] %s" % (prefix, title) if prefix else title

    def fmt_opened(self, symbol, direction, lots, entry, ticket,
                   stop=None, target=None, mode=None, regime_note=None):
        lines = [
            self._head("Position opened"),
            "%s %s %s lots @ %s (ticket %s)"
            % (direction, symbol, lots, entry, ticket),
        ]
        if stop:
            lines.append("Broker SL %s%s" % (
                stop, " / TP %s" % target if target else ""))
        if mode:
            lines.append("Mode: %s" % mode)
        if regime_note:
            lines.append(str(regime_note))
        return "\n".join(lines)

    def fmt_closed(self, symbol, direction, lots, net_pnl, reason,
                   ticket=None, mode=None):
        lines = [
            self._head("Position closed"),
            "%s %s %s lots (ticket %s): NET %s USD"
            % (direction, symbol, lots, ticket, _fmt_usd(net_pnl)),
            "Rule: %s" % (reason or "unspecified"),
        ]
        if mode:
            lines.append("Mode: %s" % mode)
        return "\n".join(lines)

    def fmt_rejection(self, symbol, reason):
        return "\n".join([
            self._head("Order refused"),
            "%s: %s" % (symbol or "order", reason or "no reason given"),
        ])

    def fmt_red_sync(self, message):
        return "\n".join([
            self._head("RED sync light"),
            str(message or "MT5 book does not match the ledger."),
        ])

    def fmt_tier(self, tier, dd_pct, reason):
        return "\n".join([
            self._head("Drawdown tier: %s" % str(tier).upper()),
            "Realised drawdown %.2f%% of account. %s"
            % (float(dd_pct or 0.0), reason or ""),
        ])

    def fmt_daily_summary(self, lines):
        body = "\n".join(str(x) for x in (lines or []))
        return self._head("Daily summary") + ("\n" + body if body else "")

    def fmt_emergency_stop(self, ticket=None, symbol=None,
                           direction=None, magic=None, stop=None,
                           atr_h1=None, ok=True):
        lines = [
            self._head(
                "EMERGENCY STOP PLACED" if ok
                else "EMERGENCY STOP FAILED"),
            "Ticket %s (%s %s, magic %s) had NO broker stop."
            % (ticket, direction or "?", symbol or "?", magic),
        ]
        if stop:
            lines.append(
                "Broker SL placed at %s (1.5xATR14(H1)=%s from "
                "current price)." % (stop, atr_h1))
        return "\n".join(lines)

    def fmt_heartbeat_incident(self, message):
        return "\n".join([
            self._head("Health alert"),
            str(message or ""),
        ])

    # -- send_* convenience wrappers -------------------------------

    def alert_opened(self, **kw):
        return self.send(self.fmt_opened(**kw))

    def alert_closed(self, **kw):
        return self.send(self.fmt_closed(**kw))

    def alert_rejection(self, **kw):
        return self.send(self.fmt_rejection(**kw))

    def alert_red_sync(self, message):
        return self.send(self.fmt_red_sync(message))

    def alert_tier(self, tier, dd_pct, reason):
        return self.send(self.fmt_tier(tier, dd_pct, reason))

    def alert_daily_summary(self, lines):
        return self.send(self.fmt_daily_summary(lines))

    def alert_health(self, message):
        return self.send(self.fmt_heartbeat_incident(message))

    def alert_emergency_stop(self, **kw):
        return self.send(self.fmt_emergency_stop(**kw))


class TelegramCommandPoller:
    """
    Handles inbound /status and /resume commands via getUpdates.

    get_updates_fn(offset) -> (updates, new_offset) is injectable;
    on_status() -> str and on_resume() -> str callbacks supply the
    reply text and perform the resume. Unknown commands get a
    short help reply. Polling failures are swallowed by the
    caller's loop; poll_once itself never raises.
    """

    def __init__(self, alerter, get_updates_fn=None, on_status=None,
                 on_resume=None):
        self._alerter = alerter
        self._get_updates = get_updates_fn or self._default_get_updates
        self._on_status = on_status
        self._on_resume = on_resume
        self.offset = None

    def _default_get_updates(self, offset):
        token = self._alerter._token
        params = "timeout=0&limit=20"
        if offset is not None:
            params += "&offset=%s" % offset
        url = "%s/bot%s/getUpdates?%s" % (API_BASE, token, params)
        with urllib.request.urlopen(url, timeout=15) as response:
            data = json.loads(response.read().decode("utf-8", "ignore"))
        updates = data.get("result") or []
        new_offset = offset
        for update in updates:
            uid = update.get("update_id")
            if uid is not None:
                new_offset = int(uid) + 1
        return updates, new_offset

    def poll_once(self):
        """Process pending updates; returns the number handled."""
        if not self._alerter.configured:
            return 0
        try:
            updates, new_offset = self._get_updates(self.offset)
        except Exception:
            return 0
        self.offset = new_offset
        handled = 0
        for update in updates or []:
            handled += self._handle(update)
        return handled

    def _handle(self, update):
        message = (update or {}).get("message") or {}
        text = str(message.get("text") or "").strip()
        if not text.startswith("/"):
            return 0
        command = text.split()[0].split("@")[0].lower()
        if command == "/status":
            reply = self._on_status() if self._on_status else "No status handler."
            self._alerter.send(str(reply))
            return 1
        if command == "/resume":
            reply = self._on_resume() if self._on_resume else "No resume handler."
            self._alerter.send(str(reply))
            return 1
        self._alerter.send(
            "Commands: /status (mode, positions, today, heartbeat), "
            "/resume (resume entries after a RED drawdown pause).")
        return 1
