"""Default entity resolver using an optional ID pattern and known-ID file."""

import hashlib
import logging
import math
import os
import re
import time
from array import array
from bisect import bisect_left
from functools import lru_cache
from threading import Lock

from Acquisition import aq_base
from zope.component import adapter
from zope.interface import implementer

from eea.virtualpages.interfaces import (
    IEntityResolver,
    IVirtualPagesContainer,
    Resolution,
)

logger = logging.getLogger(__name__)

_UTF8_BOM = b"\xef\xbb\xbf"
_index_cache = {}
_index_lock = Lock()

DEFAULT_COUNTER_LOG_INTERVAL = 300.0
COUNTER_LOG_INTERVAL_ENV = "VIRTUALPAGES_RESOLVER_LOG_INTERVAL"
_COUNTER_NAMES = ("known", "unknown", "malformed", "undecided")
_counter_lock = Lock()
_counters = dict.fromkeys(_COUNTER_NAMES, 0)
_counters_last_flushed = time.monotonic()


def _hash_id(raw_bytes):
    digest = hashlib.blake2b(raw_bytes, digest_size=8).digest()
    return int.from_bytes(digest, "big")


class KnownIdIndex:
    """Compact sorted 64-bit hash index (~8 bytes per virtual ID)."""

    def __init__(self, sorted_hashes):
        self._hashes = array("Q", sorted_hashes)

    def __len__(self):
        return len(self._hashes)

    def __contains__(self, virtual_id):
        target = _hash_id(virtual_id.encode("utf-8"))
        pos = bisect_left(self._hashes, target)
        return pos < len(self._hashes) and self._hashes[pos] == target


def _build_index(known_ids_file):
    hashes = set()
    with known_ids_file.open() as stream:
        for idx, raw_line in enumerate(stream):
            if idx == 0 and raw_line.startswith(_UTF8_BOM):
                raw_line = raw_line[len(_UTF8_BOM) :]
            line = raw_line.rstrip(b"\r\n")
            if line:
                hashes.add(_hash_id(line))
    return KnownIdIndex(sorted(hashes))


def _file_revision(known_ids_file):
    oid = known_ids_file._p_oid
    if oid is None:
        return None
    return oid, known_ids_file._p_serial


def _get_index(container, known_ids_file):
    key = "/".join(container.getPhysicalPath())
    revision = _file_revision(known_ids_file)
    if revision is None:
        return _build_index(known_ids_file)

    with _index_lock:
        cached = _index_cache.get(key)
        if cached is not None and cached[0] == revision:
            return cached[1]

    index = _build_index(known_ids_file)
    with _index_lock:
        _index_cache[key] = (revision, index)
    return index


def clear_index_cache():
    """Clear the process-local known-ID index cache."""
    with _index_lock:
        _index_cache.clear()


def known_id_count(container):
    """Return the number of distinct IDs in the container's known-ID file, or None."""
    known_ids_file = getattr(aq_base(container), "virtual_known_ids", None)
    if known_ids_file is None:
        return None
    return len(_get_index(container, known_ids_file))


def _counter_log_interval():
    raw = os.environ.get(COUNTER_LOG_INTERVAL_ENV)
    if raw is None:
        return DEFAULT_COUNTER_LOG_INTERVAL
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_COUNTER_LOG_INTERVAL
    if not math.isfinite(value) or value < 0:
        return DEFAULT_COUNTER_LOG_INTERVAL
    return value


def _record_resolution(outcome):
    global _counters_last_flushed
    interval = _counter_log_interval()
    snapshot = None
    with _counter_lock:
        _counters[outcome] += 1
        now = time.monotonic()
        if now - _counters_last_flushed >= interval:
            snapshot = dict(_counters)
            for key in _COUNTER_NAMES:
                _counters[key] = 0
            _counters_last_flushed = now
    if snapshot is not None:
        logger.info(
            "Entity resolver counts: known=%d unknown=%d malformed=%d undecided=%d",
            snapshot["known"],
            snapshot["unknown"],
            snapshot["malformed"],
            snapshot["undecided"],
        )


def reset_counters():
    """Reset the process-local resolver counters and flush timestamp."""
    global _counters_last_flushed
    with _counter_lock:
        for key in _COUNTER_NAMES:
            _counters[key] = 0
        _counters_last_flushed = time.monotonic()


@lru_cache(maxsize=256)
def _compile_pattern(pattern):
    try:
        return re.compile(pattern)
    except re.error:
        logger.error("Invalid virtual_id_pattern %r; ignoring pattern check", pattern)
        return None


@implementer(IEntityResolver)
@adapter(IVirtualPagesContainer)
class EntityResolver:
    """Resolve virtual IDs from a container's ID pattern and known-ID file."""

    def __init__(self, context):
        self.context = context

    def resolve(self, virtual_id):
        raw = aq_base(self.context)
        pattern = getattr(raw, "virtual_id_pattern", None)
        if pattern:
            compiled = _compile_pattern(pattern)
            if compiled is not None and compiled.fullmatch(virtual_id) is None:
                _record_resolution("malformed")
                return Resolution.UNKNOWN

        known_ids_file = getattr(raw, "virtual_known_ids", None)
        if known_ids_file is None:
            _record_resolution("undecided")
            return Resolution.UNDECIDED

        index = _get_index(self.context, known_ids_file)
        if virtual_id in index:
            _record_resolution("known")
            return Resolution.KNOWN
        _record_resolution("unknown")
        return Resolution.UNKNOWN
