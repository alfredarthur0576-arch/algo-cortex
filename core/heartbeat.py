"""
External dead-man's switch client (Healthchecks.io).

Choice research (2026-12-13): Healthchecks.io free ("Hobbyist")
tier allows 20 monitored jobs with 100 ping-log entries each,
no credit card (official pricing page, fetched today). We need
exactly one job pinged every minute, so the free tier is far
more than enough; the 100-entry log simply rolls (about 100
minutes at 1-minute pings) which is fine for a liveness signal.

Contract: the monitor thread pings the check's success URL
every HEARTBEAT_INTERVAL_SECONDS while the system is healthy,
and the /fail URL when a health condition is violated (scanner
stalled, MT5 dropped, stale ticks in market hours, RED sync).
If this PC loses power or the process dies, pings stop and
Healthchecks alerts the owner after the check's grace period -
even with the PC off. That is the whole point of an EXTERNAL
dead-man's switch; a local-only watchdog cannot do that.

URL comes from HEALTHCHECKS_PING_URL (.env / environment);
empty = dormant (self-test reports it, nothing is faked).
"""

import os
import urllib.request

import config


def _dotenv_value(key):
    path = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env")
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
        pass
    return ""


def healthchecks_url(env=None):
    env = os.environ if env is None else env
    url = (env.get("HEALTHCHECKS_PING_URL")
           or getattr(config, "HEALTHCHECKS_PING_URL", "")
           or _dotenv_value("HEALTHCHECKS_PING_URL") or "")
    return url.strip()


def _default_ping(url, timeout=10):
    request = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status


class HealthchecksPinger:
    """Ping transport is injectable for tests."""

    def __init__(self, url=None, transport=None):
        self._url = healthchecks_url() if url is None else url
        self._transport = transport or _default_ping
        self.last_ping_at = None
        self.last_error = None
        self.pings_sent = 0

    @property
    def configured(self):
        return bool(self._url)

    def _ping(self, suffix):
        if not self.configured:
            return False
        try:
            self._transport(self._url.rstrip("/") + suffix)
        except Exception as error:
            self.last_error = str(error)
            return False
        self.last_ping_at = __import__("time").time()
        self.last_error = None
        self.pings_sent += 1
        return True

    def ping_ok(self):
        return self._ping("")

    def ping_fail(self):
        return self._ping("/fail")

    def ping_start(self):
        return self._ping("/start")
