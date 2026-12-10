"""Periodic per-process counters for entity-resolver outcomes."""

import logging
import os
import time
from threading import Lock

logger = logging.getLogger(__name__)

DEFAULT_LOG_INTERVAL = 300.0
_OUTCOMES = ("known", "unknown", "malformed", "undecided")


def _load_log_interval():
    raw = os.environ.get("VIRTUALPAGES_RESOLVER_LOG_INTERVAL")
    if raw is None:
        return DEFAULT_LOG_INTERVAL
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_LOG_INTERVAL
    return value if value >= 0 else DEFAULT_LOG_INTERVAL


LOG_INTERVAL = _load_log_interval()

_lock = Lock()
_counts = dict.fromkeys(_OUTCOMES, 0)
_last_flushed = time.monotonic()


def record(outcome):
    """Increment ``outcome`` and emit a summary log line once ``LOG_INTERVAL`` elapses."""
    global _last_flushed
    snapshot = None
    with _lock:
        _counts[outcome] += 1
        now = time.monotonic()
        if now - _last_flushed >= LOG_INTERVAL:
            snapshot = dict(_counts)
            for key in _OUTCOMES:
                _counts[key] = 0
            _last_flushed = now
    if snapshot is not None:
        logger.info(
            "Entity resolver counts: known=%d unknown=%d malformed=%d undecided=%d",
            snapshot["known"],
            snapshot["unknown"],
            snapshot["malformed"],
            snapshot["undecided"],
        )


def reset():
    """Reset the process-local counters and flush timestamp."""
    global _last_flushed
    with _lock:
        for key in _OUTCOMES:
            _counts[key] = 0
        _last_flushed = time.monotonic()
