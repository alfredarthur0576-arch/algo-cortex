"""
Append-only JSONL log for news and calendar records.

WHERE IT GOES
-------------

`logs/news/`, and nowhere else. It is deliberately not under `data/` or
`storage/`, so a research job reading the trading ledger cannot confuse
news with account state.

APPEND ONLY
-----------

`MODE` is "a". There is no truncate, no rewrite, no delete in this
module. A record that was seen once stays in the day file it was seen on.
Keeping the history is the point: after weeks it is the only evidence
for whether standing aside around a release would have helped.

`logged_at` is when the record was first written. `event_at` is when the
event happens. They are different questions, and collapsing them is how
a log stops being able to answer either.
"""
import json
import os
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import config

MODE = "a"
ENCODING = "utf-8"
FILE_PREFIX = "events-"
FILE_SUFFIX = ".jsonl"
SEEN_DAYS = 3


def log_dir():
    """
    The directory news logs live in.

    NEWS_LOG_DIR can redirect it, which tests use. The default is
    `config.LOG_DIR / "news"` - never `config.DATA_DIR`.
    """
    override = os.environ.get("NEWS_LOG_DIR")

    if override:
        return Path(override)

    return Path(config.LOG_DIR) / "news"


def day_path(when=None, directory=None):
    when = when or datetime.now(timezone.utc)

    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)

    stamp = when.astimezone(timezone.utc).strftime("%Y-%m-%d")
    return Path(directory or log_dir()) / (FILE_PREFIX + stamp + FILE_SUFFIX)


def _clean(value, limit=2000):
    """One line in, one line out. Keeps JSONL line-oriented."""
    text = str(value or "")
    text = text.replace("\r", " ").replace("\n", " ")
    text = " ".join(text.split())
    return text[:limit]


def _line(record, logged_at):
    row = dict(record)
    row["logged_at"] = logged_at
    row["headline"] = _clean(row.get("headline"))
    row["name"] = _clean(row.get("name"), 300)
    row["url"] = _clean(row.get("url"), 1000)
    return json.dumps(row, ensure_ascii=False, sort_keys=True)


class JsonlStore:
    """One writer, append-only, dedupe by event_id within a process."""

    def __init__(self, directory=None):
        self.directory = Path(directory) if directory else log_dir()
        self._lock = threading.Lock()
        self._seen = set()
        self._loaded = False
        self.last_error = None

    def _load_seen(self):
        """Read the last few day files so a restart does not re-log them."""
        if self._loaded:
            return

        self._loaded = True
        now = datetime.now(timezone.utc)

        for offset in range(SEEN_DAYS):
            path = day_path(now - timedelta(days=offset), self.directory)

            try:
                with open(path, "r", encoding=ENCODING) as handle:
                    for line in handle:
                        try:
                            row = json.loads(line)
                        except ValueError:
                            continue
                        if row.get("event_id"):
                            self._seen.add(str(row["event_id"]))
            except FileNotFoundError:
                continue
            except OSError:
                continue

    def append(self, records, when=None):
        """
        Append records that have not been logged before.

        Returns the number of lines written. A store failure is reported
        to the caller rather than raised: the feed being unable to write
        its log must not take the status down with it.
        """
        records = list(records or [])

        if not records:
            return 0

        when = when or datetime.now(timezone.utc)
        logged_at = when.astimezone(timezone.utc).isoformat()
        path = day_path(when, self.directory)
        written = 0

        with self._lock:
            self._load_seen()

            fresh = []
            for record in records:
                event_id = str(record.get("event_id") or "")

                if not event_id or event_id in self._seen:
                    continue

                self._seen.add(event_id)
                fresh.append(record)

            if not fresh:
                self.last_error = None
                return 0

            try:
                self.directory.mkdir(parents=True, exist_ok=True)

                with open(path, MODE, encoding=ENCODING, newline="\n") as out:
                    for record in fresh:
                        out.write(_line(record, logged_at) + "\n")
                        written += 1

            except OSError as error:
                self.last_error = str(error)
                # The ids were claimed above; release them so the next
                # refresh can try again instead of silently dropping them.
                for record in fresh:
                    self._seen.discard(str(record.get("event_id") or ""))
                return 0

        self.last_error = None
        return written
