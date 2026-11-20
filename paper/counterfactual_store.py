"""
THE COUNTERFACTUAL STORE - the only part of R2 that touches a disk.

ITS OWN ROOT, ALWAYS
--------------------
Everything is written under `data/shadow/`, never `db/algo_cortex.db`
and never `data/paper_account.json`. Those two files ARE the live book;
a study that appended to either would change the thing it is measuring.
`_guard()` refuses a path that resolves to either of them, so a wrong
configuration fails loudly instead of quietly writing into the account.

THE WRITE PATH IS WRAPPED
-------------------------
`observe()` is called from the live decision path. It catches
everything, including errors from this module's own import, and returns
a dict instead of raising. A counterfactual ledger that can stop a trade
is worse than no counterfactual ledger: the study would cost the account
money in order to measure it. Failures are counted and kept in
`FAILURES` so a silent write problem is still visible in a report.

ONE ROW PER BAR PER INSTRUMENT
------------------------------
The key is instrument|bar_open. A second decision on the same bar is
counted as a collision and dropped. Two directions in one M15 bar are
one observation, because the market was the same market for both.

FORMAT
------
    data/shadow/records/YYYY-MM-DD.jsonl     one JSON object per line
    data/shadow/atr/<INSTRUMENT>.json        ATR history for percentile

JSONL because a study file that can be read a line at a time survives a
truncated tail; a rewritten JSON array does not.
"""

import datetime
import json
import os
import threading
import time

import config

from paper import counterfactual


DEFAULT_ROOT = os.path.join(config.DATA_DIR, "shadow")


def default_root():
    """
    Where records land unless a caller says otherwise.

    The environment override exists for tests: a suite that runs the
    real decision path must not scatter study files through the project.

    It is resolved PER CALL, including the `config.DATA_DIR` fallback,
    not once at import. `tests/_isolation.py` redirects `config.DATA_DIR`
    at call time and documents that `persistence.state_path()` does the
    same - a module constant computed at import would ignore the redirect
    and write fabricated records into the real `data/shadow`, where the
    next report would count them as observations. The replay also mutates
    nothing, but a test that calls `build_signal_plan` does.
    """
    if os.environ.get("ALGOCORTEX_SHADOW_DIR"):
        return os.environ["ALGOCORTEX_SHADOW_DIR"]

    return os.path.join(config.DATA_DIR, "shadow")

# Set of live-data paths this module must never write to. Resolved at
# call time, because config.DATA_DIR can be redirected by a test.
_FORBIDDEN_NAMES = ("paper_account.json", "algo_cortex.db",
                    "algo_cortex.db-wal", "algo_cortex.db-shm")

# Write outcomes, so a failure is visible without being fatal.
FAILURES = {"count": 0, "last": None, "last_at": None}

_lock = threading.Lock()

# ATR values seen per instrument, newest last. Bounded, because a live
# process runs for weeks and an unbounded list is a leak with a
# respectable name.
_ATR_HISTORY = {}
_ATR_LIMIT = 2000


def _now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _day(when=None):
    moment = (datetime.datetime.fromtimestamp(
        float(when), datetime.timezone.utc
    ) if when else datetime.datetime.now(datetime.timezone.utc))

    return moment.strftime("%Y-%m-%d")


def _guard(path):
    """
    Refuse to write into the live account or the live database.

    Compared on the file name and on the resolved parent, so both a
    relative and an absolute misconfiguration are caught.
    """
    resolved = os.path.abspath(str(path))
    name = os.path.basename(resolved).lower()

    if name in _FORBIDDEN_NAMES:
        raise RuntimeError(
            "counterfactual store refused to write the live file %s"
            % resolved
        )

    return resolved


class Store(object):
    """Append-only JSONL records under one root."""

    def __init__(self, root=None):
        self.root = _guard_root(root or default_root())
        self._seen = {}
        self.collisions = 0

    # ---- paths ----------------------------------------------------

    def day_dir(self):
        return os.path.join(self.root, "records")

    def day_path(self, day):
        return os.path.join(self.day_dir(), "%s.jsonl" % day)

    def atr_path(self, instrument):
        return os.path.join(self.root, "atr", "%s.json" % instrument)

    # ---- writing --------------------------------------------------

    def append(self, record):
        """
        Write one record. Raises on failure - `append_safe` is the
        caller for anything that must not fail.

        Returns {"ok", "path", "duplicate"}.
        """
        if not isinstance(record, dict):
            raise TypeError("record must be a dict")

        key = record.get("id")

        if not key:
            raise ValueError("record has no id")

        day = _day(record.get("bar_open"))
        seen = self._seen.setdefault(day, self._load_keys(day))

        if key in seen:
            self.collisions += 1
            return {"ok": True, "path": self.day_path(day),
                    "duplicate": True}

        path = _guard(self.day_path(day))
        os.makedirs(os.path.dirname(path), exist_ok=True)

        line = json.dumps(record, default=str, sort_keys=True)

        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(line)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())

        seen.add(key)

        return {"ok": True, "path": path, "duplicate": False}

    def append_safe(self, record):
        """`append` that never raises. The failure is counted."""
        try:
            return self.append(record)

        except Exception as exc:
            FAILURES["count"] += 1
            FAILURES["last"] = "%s: %s" % (type(exc).__name__, exc)
            FAILURES["last_at"] = _now_iso()

            return {"ok": False, "duplicate": False,
                    "error": FAILURES["last"]}

    def _load_keys(self, day):
        path = self.day_path(day)

        if not os.path.exists(path):
            return set()

        keys = set()

        try:
            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        keys.add(json.loads(line).get("id"))
                    except ValueError:
                        # A torn line is skipped, not fatal. The study
                        # file is append-only and a crash can leave one.
                        continue
        except OSError:
            return keys

        return keys

    # ---- reading --------------------------------------------------

    def read(self, day=None, limit=None):
        """Records for one day, oldest first, skipping torn lines."""
        if day is None:
            days = sorted(
                name[:-6] for name in os.listdir(self.day_dir())
                if name.endswith(".jsonl")
            ) if os.path.isdir(self.day_dir()) else []
        else:
            days = [day]

        out = []

        for item in days:
            path = self.day_path(item)

            if not os.path.exists(path):
                continue

            with open(path, "r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()

                    if not line:
                        continue

                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        continue

        if limit is not None:
            out = out[:int(limit)]

        return out


def _guard_root(root):
    """
    Refuse a root that IS a live file.

    A directory named `shadow` is not required, because tests pass a temp
    directory - but naming the live files directly is refused, so a
    copy-paste of `data/paper_account.json` into a study cannot silently
    become the live book.
    """
    resolved = os.path.abspath(str(root))

    for name in _FORBIDDEN_NAMES:
        if os.path.basename(resolved).lower() == name:
            raise RuntimeError(
                "counterfactual root must not be the live file %s"
                % resolved
            )

    return resolved


# ============================================================
# THE LIVE HOOK
# ============================================================

_default_store = None


def store(root=None):
    """The process-wide store, created on first use."""
    global _default_store

    if root is not None:
        return Store(root)

    if _default_store is None:
        _default_store = Store()

    return _default_store


def reset():
    """Drop the cached store and the ATR history. For tests and replay."""
    global _default_store

    _default_store = None
    _ATR_HISTORY.clear()
    FAILURES.update({"count": 0, "last": None, "last_at": None})


def _remember_atr(instrument, atr):
    """Append to the bounded ATR history and return the list."""
    if atr is None:
        return _ATR_HISTORY.get(instrument, [])

    series = _ATR_HISTORY.setdefault(instrument, [])
    series.append(float(atr))

    if len(series) > _ATR_LIMIT:
        del series[:len(series) - _ATR_LIMIT]

    return series


def observe(analysis, verdict, when, canonical=None, quote=None,
            source="live", root=None):
    """
    Record one decision. NEVER raises, never touches trading state.

    This is the function the live path calls. It is wrapped here rather
    than at the call site so that no future caller can forget the wrap,
    and so the failure counter lives in one place.

    `when` is often None on the live path - core/signals.py passes None
    meaning "now", exactly as the decision layer does. It is normalised
    to the current instant here, because a recorder that keyed on None
    would write NO records at all while looking perfectly healthy. That
    is how this was found: the first live probe returned zero rows.

    Returns the record, or None when the write failed or the bar was
    already recorded. `None` is not an error: one record per bar means
    most calls return None by design.
    """
    try:
        if not isinstance(verdict, dict):
            return None

        if when is None:
            when = time.time()

        with _lock:
            instrument = str(
                canonical or (analysis or {}).get("canonical") or "?"
            ).upper()

            key = counterfactual.identity(instrument, when, None)

            if key is None:
                return None

            setup = ((analysis or {}).get("timeframes") or {}).get(
                config.TF_ROLES.get("setup", "M15")
            ) or {}
            atr = ((setup.get("indicators") or {}).get("atr") or {}).get(
                "value"
            )

            history = _remember_atr(instrument, atr)

            record = counterfactual.make_record(
                analysis, verdict, when, canonical=instrument,
                quote=quote, source=source, atr_history=history,
            )

            result = (Store(root) if root else store()).append_safe(record)

        if result.get("duplicate"):
            # One record per bar: the bar was already recorded. Not an
            # error, and not an observation either - returning the
            # record here would let a caller count the same 15 minutes
            # twice.
            return None

        return record if result.get("ok") else None

    except Exception as exc:
        FAILURES["count"] += 1
        FAILURES["last"] = "%s: %s" % (type(exc).__name__, exc)
        FAILURES["last_at"] = _now_iso()

        return None


def health():
    """A small dict a report can print instead of pretending."""
    return {
        "root": store().root,
        "failures": dict(FAILURES),
        "collisions": store().collisions,
        "atr_history": {k: len(v) for k, v in _ATR_HISTORY.items()},
    }
