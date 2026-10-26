"""
Source plumbing: one transport, two failure words, no hidden network.

The transport is injected. Tests pass a fake that returns recorded
payloads, so no test opens a socket. The default is urllib, used only by
the background loop in a running engine.

`SourceUnconfigured` is deliberately distinct from `SourceError`. A
source without a key is not broken - it is absent, and the status should
say so rather than reporting a lie about a dead feed.
"""
import urllib.request


class SourceError(RuntimeError):
    """The source was reachable in principle but did not deliver."""


class SourceUnconfigured(SourceError):
    """The source needs a key or a switch that is not present."""


class UrllibTransport:
    """The only place in the news package that opens a connection."""

    def __init__(self, timeout=8.0, user_agent=None):
        self.timeout = float(timeout)
        self.user_agent = user_agent or "ALgO-CORTEX news/1.0 (paper)"

    def get(self, url, timeout=None, headers=None):
        request_headers = {"User-Agent": self.user_agent,
                           "Accept": "application/json, application/rss+xml, "
                                     "application/xml, text/xml, */*"}
        request_headers.update(headers or {})

        request = urllib.request.Request(url, headers=request_headers)

        try:
            with urllib.request.urlopen(
                request, timeout=timeout or self.timeout
            ) as response:
                return response.read().decode("utf-8", "replace")
        except Exception as error:
            raise SourceError("%s: %s" % (type(error).__name__, error)) from error


class Source:
    """What a source must provide."""

    name = "source"
    requires_key = False

    def fetch(self, now=None):
        raise NotImplementedError
