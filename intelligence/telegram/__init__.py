"""
Telegram package
================

Read-only access to selected channels, and nothing else.

    credentials   where an API id and hash come from
    client        the read-only client and the chat reference
    sanitize      treating post text as data rather than orders

The division that matters is between this package and the rest of
the project. Nothing in intelligence/ is imported by core/signals.py,
risk/, scanner.py or execution/, so there is no import path from a
Telegram message to an order. test_telegram_intel.py asserts that
rather than trusting this docstring.
"""

from intelligence.telegram.client import (
    ChatRef,
    ReadOnlyTelegramClient,
    ReadOnlyViolation,
    TelegramUnavailable,
    READ_ONLY_METHODS,
)
from intelligence.telegram.credentials import (
    CredentialsMissing,
    TelegramCredentials,
    load,
    display,
    inspect_session_file,
)
from intelligence.telegram.sanitize import (
    classify,
    fence,
    normalise,
    find_injection,
    find_urls,
    sanitised_preview,
    ADVERSARIAL,
    DATA,
    NOISE,
    OPERATIONAL,
)

__all__ = [
    "ChatRef",
    "ReadOnlyTelegramClient",
    "ReadOnlyViolation",
    "TelegramUnavailable",
    "READ_ONLY_METHODS",
    "CredentialsMissing",
    "TelegramCredentials",
    "load",
    "display",
    "inspect_session_file",
    "classify",
    "fence",
    "normalise",
    "find_injection",
    "find_urls",
    "sanitised_preview",
    "ADVERSARIAL",
    "DATA",
    "NOISE",
    "OPERATIONAL",
]
