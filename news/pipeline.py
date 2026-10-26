"""
The pipeline: fetch, validate, dedupe, log, and keep a snapshot.

FAILURE IS A STATE, NOT AN EXCEPTION
------------------------------------

Each source runs independently. One dead feed does not stop the others,
and every source failing does not raise to the caller. It produces a
snapshot whose status is NEWS_FEED_DOWN, and the gate treats that as
"trading continues". A news outage must never become a trading outage.

NO FILE IS READ ON THE STATUS PATH
----------------------------------

The snapshot lives in memory. `snapshot()` and `status()` do not touch a
file and do not open a connection. Only `refresh()` fetches, and only the
store writes - append-only, under `logs/news/`.

The background loop is one daemon thread. It is started by the server,
never by an import, so tests and tools cannot accidentally poll.
"""
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone

from .model import dedupe_key, epoch, utc_iso
from .sources import SourceError, SourceUnconfigured, default_sources
from .store import JsonlStore

REFRESH_SECONDS = 900
SNAPSHOT_EVENT_LIMIT = 400
PAST_DAYS = 2
FUTURE_DAYS = 60

STATUS_OK = "OK"
STATUS_DOWN = "NEWS_FEED_DOWN"
STATUS_UNKNOWN = "NEWS_NOT_FETCHED"


class NewsPipeline:
    """One process-wide pipeline. Injectable sources and store for tests."""

    def __init__(self, sources=None, store=None):
        self.sources = list(sources) if sources is not None else default_sources()
        self.store = store or JsonlStore()
        self._lock = threading.Lock()
        self._snapshot = None
        self._refreshing = False
        self._background = None

    # -------------------------------------------------------
    # READ
    # -------------------------------------------------------

    def snapshot(self):
        """The current snapshot, or an honest empty one. No I/O."""
        with self._lock:
            current = self._snapshot

        if current is None:
            return {
                "status": STATUS_UNKNOWN,
                "as_of": None,
                "generated_at": None,
                "sources": {},
                "events": [],
                "counts": {"events": 0, "confirmed": 0, "published": 0},
            }

        return _copy(current)

    def headlines(self, limit=10, since_hours=48, now=None):
        """
        Published text for DISPLAY ONLY.

        This is the one read path that returns the inert text field. It is
        never called by news/gate.py or news/status.py.
        """
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        floor = now.timestamp() - float(since_hours) * 3600.0
        rows = []

        for event in self.snapshot().get("events") or []:
            if event.get("confirmed"):
                continue

            try:
                stamp = epoch(event.get("event_at"))
            except Exception:
                continue

            if stamp < floor:
                continue

            rows.append({
                "event_at": event.get("event_at"),
                "source": event.get("source"),
                "name": event.get("name"),
                "headline": event.get("headline"),
                "url": event.get("url"),
            })

        rows.sort(key=lambda row: row.get("event_at") or "", reverse=True)
        return rows[:int(limit)]

    # -------------------------------------------------------
    # WRITE (FETCH)
    # -------------------------------------------------------

    def refresh(self, now=None):
        """
        Fetch every source once and swap in a new snapshot.

        Never raises because a source failed. A bug in this function is a
        different matter and is allowed to surface in the engine log.
        """
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        statuses = {}
        accepted = []
        rejected_by_source = {}
        rejected = 0

        futures = {}

        if self.sources:
            with ThreadPoolExecutor(max_workers=min(4, len(self.sources))) as pool:
                for source in self.sources:
                    futures[pool.submit(_fetch_one, source, now)] = source

                for future in as_completed(futures):
                    source = futures[future]
                    name = getattr(source, "name", "source")

                    try:
                        result = future.result()
                    except SourceUnconfigured as error:
                        statuses[name] = _state("unconfigured", 0, error)
                        continue
                    except SourceError as error:
                        statuses[name] = _state("down", 0, error)
                        continue
                    except Exception as error:                     # noqa: BLE001
                        statuses[name] = _state("down", 0, error)
                        continue

                    good = []
                    rejected_here = 0

                    for event in result or []:
                        try:
                            good.append(event.to_dict())
                        except Exception:                          # noqa: BLE001
                            rejected_here += 1

                    rejected += rejected_here
                    rejected_by_source[name] = rejected_here
                    accepted.extend(good)
                    statuses[name] = _state("ok", len(good), None)

        # Stable order, regardless of which future finished first.
        ordered = {getattr(s, "name", "source"): statuses.get(
            getattr(s, "name", "source"), _state("down", 0, "no result"))
            for s in self.sources}

        for name, count in rejected_by_source.items():
            if name in ordered:
                ordered[name]["rejected"] = count

        events = _dedupe(accepted, now)

        written = 0
        try:
            written = self.store.append(events, when=now)
        except Exception as error:                                 # noqa: BLE001
            self.store.last_error = str(error)

        healthy = sum(1 for status in ordered.values()
                      if status["state"] == "ok")
        status = STATUS_OK if healthy else STATUS_DOWN

        snapshot = {
            "status": status,
            "as_of": now.timestamp(),
            "generated_at": utc_iso(now),
            "sources": ordered,
            "events": events,
            "counts": {
                "events": len(events),
                "confirmed": sum(1 for e in events if e.get("confirmed")),
                "published": sum(1 for e in events if not e.get("confirmed")),
                "logged": written,
                "rejected": rejected,
            },
        }

        if self.store.last_error:
            snapshot["log_error"] = self.store.last_error

        with self._lock:
            self._snapshot = snapshot

        return _copy(snapshot)

    # -------------------------------------------------------
    # SCHEDULING
    # -------------------------------------------------------

    def ensure_fresh(self, max_age=None):
        """
        Start ONE background refresh if the snapshot is stale.

        Returns immediately with the snapshot that exists now, so a
        request is never held open by a slow feed. The caller that wants
        the new data asks again.
        """
        max_age = REFRESH_SECONDS if max_age is None else float(max_age)
        now = time.time()

        with self._lock:
            current = self._snapshot
            fresh = bool(current) and (now - float(current["as_of"]) < max_age)
            busy = self._refreshing

            if fresh or busy:
                return _copy(current)

            self._refreshing = True

        threading.Thread(
            target=self._refresh_worker, name="news-refresh", daemon=True,
        ).start()

        return _copy(current)

    def _refresh_worker(self):
        try:
            self.refresh()
        except Exception:                                          # noqa: BLE001
            # The previous snapshot remains. It is better than no status.
            pass
        finally:
            with self._lock:
                self._refreshing = False

    def start_background(self, interval=None):
        """Start the single refresh loop. Returns False if already running."""
        interval = REFRESH_SECONDS if interval is None else float(interval)

        with self._lock:
            if self._background is not None:
                return False
            self._background = threading.Thread(
                target=self._background_loop, args=(interval,),
                name="news-poller", daemon=True,
            )
            self._background.start()

        return True

    def _background_loop(self, interval):
        while True:
            try:
                self.refresh()
            except Exception:                                      # noqa: BLE001
                pass
            time.sleep(max(30.0, interval))


def _fetch_one(source, now):
    return source.fetch(now)


def _state(state, count, error):
    return {
        "state": state,
        "count": int(count),
        "error": None if error is None else str(error)[:400],
        "rejected": 0,
    }


def _dedupe(records, now):
    """
    One record per event, and only the window worth keeping.

    Later arrivals replace earlier ones for the same event_id, because a
    source that adds a time is more current than the row that had none.
    The log keeps both lines; the snapshot keeps the newest.
    """
    floor = now.timestamp() - PAST_DAYS * 86400.0
    ceiling = now.timestamp() + FUTURE_DAYS * 86400.0

    by_id = {}

    for record in records:
        try:
            stamp = epoch(record.get("event_at"))
        except Exception:
            continue

        if stamp < floor or stamp > ceiling:
            continue

        by_id[dedupe_key(record)] = record

    return sorted(by_id.values(), key=lambda row: row.get("event_at") or "")


def _copy(snapshot):
    if snapshot is None:
        return None

    copied = dict(snapshot)
    copied["sources"] = {
        name: dict(value) for name, value in (snapshot.get("sources") or {}).items()
    }
    copied["events"] = [dict(event) for event in (snapshot.get("events") or [])]
    copied["counts"] = dict(snapshot.get("counts") or {})
    return copied


_PIPELINE = None
_PIPELINE_LOCK = threading.Lock()


def get_pipeline():
    global _PIPELINE

    with _PIPELINE_LOCK:
        if _PIPELINE is None:
            _PIPELINE = NewsPipeline()
        return _PIPELINE


def reset_pipeline(pipeline=None):
    """Replace the process-wide pipeline. Used by tests; not by the engine."""
    global _PIPELINE

    with _PIPELINE_LOCK:
        _PIPELINE = pipeline
        return _PIPELINE
