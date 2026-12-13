"""
Print Telegram chat ids for your bot — NEVER prints the token.

Reads TELEGRAM_BOT_TOKEN from the environment or the repo
.env (via core.alerts.telegram_credentials), calls the
getUpdates API, and prints only the distinct chat ids of
conversations that have messaged the bot. Message the bot
(/start) first or there is nothing to list. Errors are
reported generically: exception text can embed the request
URL (which contains the token), so it is never printed.

Usage:
    python tools/get_chat_id.py
Then put the printed id in .env as TELEGRAM_CHAT_ID=<id>.
"""

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))


def fetch_chat_ids(token, opener=None):
    """Chat ids from getUpdates. opener(url) -> parsed dict."""
    if opener is None:
        def opener(url):
            with urllib.request.urlopen(url, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8", "ignore"))
    url = "https://api.telegram.org/bot%s/getUpdates" % token
    payload = opener(url)
    return chat_ids_from_payload(payload)


def chat_ids_from_payload(payload):
    ids = set()
    for update in (payload or {}).get("result") or []:
        if not isinstance(update, dict):
            continue
        for key in ("message", "channel_post"):
            message = update.get(key) or {}
            chat = message.get("chat") or {}
            chat_id = chat.get("id")
            if chat_id is not None:
                ids.add(chat_id)
    return sorted(ids)


def main(argv=None):
    from core.alerts import telegram_credentials

    token, _chat = telegram_credentials()
    if not token:
        print("TELEGRAM_BOT_TOKEN is not set (env or .env). "
              "Create a bot with @BotFather first.")
        return 2
    try:
        ids = fetch_chat_ids(token)
    except Exception:
        print("getUpdates failed. Check the token is correct "
              "and that you have messaged the bot at least once.")
        return 1
    if not ids:
        print("No chats yet. Send your bot a /start message, "
              "then run this again.")
        return 1
    for chat_id in ids:
        print(chat_id)
    return 0


if __name__ == "__main__":
    sys.exit(main())
