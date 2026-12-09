"""Default entity resolver using an optional ID pattern and known-ID set."""

import hashlib
import logging
import re
from array import array
from bisect import bisect_left
from functools import lru_cache
from itertools import groupby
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

try:
    from eea.api.dataconnector.io_csv import iter_csv_rows
    from eea.api.dataconnector.providers import provider_kind as _provider_kind
except ImportError:
    iter_csv_rows = None
    _provider_kind = None

logger = logging.getLogger(__name__)

_UTF8_BOM = b"\xef\xbb\xbf"
_index_cache = {}
_index_lock = Lock()
_build_lock = Lock()


def container_provider_kind(container):
    """Return ``'file'``, ``'connector'``, or ``None`` for a virtual container."""
    if _provider_kind is None:
        return None
    raw = aq_base(container)
    kind = _provider_kind(container)
    if kind == "file":
        return "file" if getattr(raw, "file", None) is not None else None
    if kind == "connector":
        return "connector" if getattr(raw, "sql_query", None) else None
    return None


def _hash_id(raw_bytes):
    digest = hashlib.blake2b(raw_bytes, digest_size=8).digest()
    return int.from_bytes(digest, "big")


class KnownIdIndex:
    """Compact sorted 64-bit hash index (~8 bytes per virtual ID)."""

    def __init__(self, hashes):
        self._hashes = hashes

    def __len__(self):
        return len(self._hashes)

    def __contains__(self, virtual_id):
        target = _hash_id(virtual_id.encode("utf-8"))
        pos = bisect_left(self._hashes, target)
        return pos < len(self._hashes) and self._hashes[pos] == target


def _iter_known_id_lines(known_ids_file):
    with known_ids_file.open() as stream:
        for idx, raw_line in enumerate(stream):
            if idx == 0 and raw_line.startswith(_UTF8_BOM):
                raw_line = raw_line[len(_UTF8_BOM) :]
            line = raw_line.rstrip(b"\r\n")
            if line:
                yield line


def _iter_csv_ids(csv_file, column, container_path):
    rows = iter_csv_rows(csv_file)
    header_row = next(rows, None) if rows is not None else None
    if not header_row or not column or column not in header_row:
        logger.warning(
            "CSV on %s has no column %r; all virtual IDs will resolve as unknown",
            container_path,
            column,
        )
        return
    col_idx = header_row.index(column)
    for row in rows:
        if col_idx < len(row) and row[col_idx] is not None:
            raw_id = str(row[col_idx]).encode("utf-8")
            if raw_id:
                yield raw_id


def _build_index(id_bytes):
    hashes = array("Q", (_hash_id(raw) for raw in id_bytes))
    return KnownIdIndex(array("Q", (h for h, _ in groupby(sorted(hashes)))))


def _file_revision(blob_file):
    oid = blob_file._p_oid
    if oid is None:
        return None
    # Activate a ZODB ghost before reading _p_serial, which otherwise reads zero.
    blob_file._p_activate()
    return oid, blob_file._p_serial


def _get_index(container, revision, build_ids):
    key = "/".join(container.getPhysicalPath())
    if revision is None:
        return _build_index(build_ids())

    with _index_lock:
        cached = _index_cache.get(key)
        if cached is not None and cached[0] == revision:
            return cached[1]

    with _build_lock:
        with _index_lock:
            cached = _index_cache.get(key)
            if cached is not None and cached[0] == revision:
                return cached[1]
        index = _build_index(build_ids())
        with _index_lock:
            _index_cache[key] = (revision, index)
        return index


def _known_ids_index(container, known_ids_file):
    return _get_index(
        container,
        _file_revision(known_ids_file),
        lambda: _iter_known_id_lines(known_ids_file),
    )


def _csv_ids_index(container, csv_file, column):
    rev = _file_revision(csv_file)
    revision = (*rev, column) if rev is not None else None
    container_path = "/".join(container.getPhysicalPath())
    return _get_index(
        container,
        revision,
        lambda: _iter_csv_ids(csv_file, column, container_path),
    )


def clear_index_cache():
    """Clear the process-local known-ID index cache."""
    with _index_lock:
        _index_cache.clear()


def known_id_count(container):
    """Return the number of distinct IDs in the container's known-ID file, or None."""
    known_ids_file = getattr(aq_base(container), "virtual_known_ids", None)
    if known_ids_file is None:
        return None
    return len(_known_ids_index(container, known_ids_file))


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
    """Resolve virtual IDs from a container's ID pattern and known-ID source."""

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

        if container_provider_kind(self.context) == "file":
            if not pattern:
                counters.record("undecided")
                return Resolution.UNDECIDED
            column = getattr(raw, "virtual_id_parameter", None)
            index = _csv_ids_index(self.context, raw.file, column)
        else:
            known_ids_file = getattr(raw, "virtual_known_ids", None)
            if known_ids_file is None:
                counters.record("undecided")
                return Resolution.UNDECIDED
            index = _known_ids_index(self.context, known_ids_file)

        if virtual_id in index:
            counters.record("known")
            return Resolution.KNOWN
        counters.record("unknown")
        return Resolution.UNKNOWN
