"""Default entity resolver using an optional ID pattern and known-ID file."""

import hashlib
import logging
import re
from array import array
from bisect import bisect_left
from functools import lru_cache
from threading import Lock

from Acquisition import aq_base
from zope.component import adapter
from zope.interface import implementer

from eea.virtualpages import counters
from eea.virtualpages.interfaces import (
    IEntityResolver,
    IVirtualPagesContainer,
    Resolution,
)

logger = logging.getLogger(__name__)

_UTF8_BOM = b"\xef\xbb\xbf"
_index_cache = {}
_index_lock = Lock()
_build_lock = Lock()


def _hash_id(raw_bytes):
    digest = hashlib.blake2b(raw_bytes, digest_size=8).digest()
    return int.from_bytes(digest, "big")


class KnownIdIndex:
    """Compact sorted 64-bit hash index (~8 bytes per virtual ID)."""

    def __init__(self, sorted_hashes):
        self._hashes = (
            sorted_hashes
            if isinstance(sorted_hashes, array) and sorted_hashes.typecode == "Q"
            else array("Q", sorted_hashes)
        )

    def __len__(self):
        return len(self._hashes)

    def __contains__(self, virtual_id):
        target = _hash_id(virtual_id.encode("utf-8"))
        pos = bisect_left(self._hashes, target)
        return pos < len(self._hashes) and self._hashes[pos] == target


def _build_index(known_ids_file):
    hashes = array("Q")
    with known_ids_file.open() as stream:
        for idx, raw_line in enumerate(stream):
            if idx == 0 and raw_line.startswith(_UTF8_BOM):
                raw_line = raw_line[len(_UTF8_BOM) :]
            line = raw_line.rstrip(b"\r\n")
            if line:
                hashes.append(_hash_id(line))

    if len(hashes) > 1:
        ordered = sorted(hashes)
        deduped = array("Q")
        prev = None
        for value in ordered:
            if value != prev:
                deduped.append(value)
                prev = value
        hashes = deduped
    return KnownIdIndex(hashes)


def _file_revision(known_ids_file):
    oid = known_ids_file._p_oid
    if oid is None:
        return None
    # Activate a ZODB ghost before reading _p_serial, which otherwise reads zero.
    known_ids_file._p_activate()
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

    with _build_lock:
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
                counters.record("malformed")
                return Resolution.UNKNOWN

        known_ids_file = getattr(raw, "virtual_known_ids", None)
        if known_ids_file is None:
            counters.record("undecided")
            return Resolution.UNDECIDED

        index = _get_index(self.context, known_ids_file)
        if virtual_id in index:
            counters.record("known")
            return Resolution.KNOWN
        counters.record("unknown")
        return Resolution.UNKNOWN
