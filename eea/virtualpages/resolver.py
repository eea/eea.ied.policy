"""Default entity resolver using an optional ID pattern and known-ID set."""

import csv
import hashlib
import json
import logging
import os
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
from eea.virtualpages.providers import is_csv_container

try:
    from eea.api.dataconnector.behavior import _row_to_dict
    from eea.api.dataconnector.io_csv import iter_csv_rows
    from eea.api.dataconnector.queryfilter import allow as queryfilter_allow
except ImportError:
    _row_to_dict = None
    iter_csv_rows = None
    queryfilter_allow = None

logger = logging.getLogger(__name__)

DEFAULT_MAX_KNOWN_IDS = 2_000_000

_UTF8_BOM = b"\xef\xbb\xbf"
_index_cache = {}
_index_lock = Lock()
_build_lock = Lock()


def _load_max_known_ids():
    raw = os.environ.get("VIRTUALPAGES_MAX_KNOWN_IDS", "").strip()
    if raw.isascii() and raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_KNOWN_IDS


MAX_KNOWN_IDS = _load_max_known_ids()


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


def _build_index(id_bytes):
    hashes = array("Q", (_hash_id(raw) for raw in id_bytes))
    return KnownIdIndex(array("Q", (h for h, _ in groupby(sorted(hashes)))))


def _warn_csv_fallback(container_path, reason):
    logger.warning(
        "CSV on %s cannot be indexed (%s); falling back to undecided",
        container_path,
        reason,
    )


def _stored_non_id_filters(raw, column):
    stored = getattr(raw, "data_query", None) or ()
    excluded = {column} | set(getattr(raw, "virtual_derived_parameters", None) or ())
    return [
        row
        for row in stored
        if isinstance(row, dict) and row.get("i") and row.get("i") not in excluded
    ]


def _filters_digest(filters):
    if not filters:
        return b""
    encoded = json.dumps(filters, sort_keys=True, default=str).encode("utf-8")
    return hashlib.blake2b(encoded, digest_size=8).digest()


def _iter_csv_ids(rows, header_row, col_idx, filters):
    keys = set(header_row) if filters else None
    filter_active = bool(
        filters and queryfilter_allow is not None and _row_to_dict is not None
    )
    for row in rows:
        if filter_active and not queryfilter_allow(
            filters, _row_to_dict(header_row, row), keys
        ):
            continue
        if col_idx < len(row) and row[col_idx] is not None:
            raw_id = str(row[col_idx]).encode("utf-8")
            if raw_id:
                yield raw_id


def _build_csv_index(csv_file, column, filters, container_path):
    if iter_csv_rows is None:
        return None
    try:
        rows = iter_csv_rows(csv_file)
        header_row = next(rows, None) if rows is not None else None
        if not header_row:
            _warn_csv_fallback(container_path, "unreadable")
            return None
        if not column or column not in header_row:
            _warn_csv_fallback(container_path, f"missing column {column or '<unset>'}")
            return None
        index = _build_index(
            _iter_csv_ids(rows, header_row, header_row.index(column), filters)
        )
    except (csv.Error, UnicodeDecodeError, OSError):
        _warn_csv_fallback(container_path, "unreadable")
        return None

    if len(index) > MAX_KNOWN_IDS:
        _warn_csv_fallback(container_path, f"over cap {MAX_KNOWN_IDS}")
        return None
    return index


def _file_revision(blob_file):
    oid = blob_file._p_oid
    if oid is None:
        return None
    # Activate a ZODB ghost before reading _p_serial, which otherwise reads zero.
    blob_file._p_activate()
    return oid, blob_file._p_serial


def _get_index(container_path, revision, build_index):
    if revision is None:
        return build_index()

    with _index_lock:
        cached = _index_cache.get(container_path)
        if cached is not None and cached[0] == revision:
            return cached[1]

    with _build_lock:
        with _index_lock:
            cached = _index_cache.get(container_path)
            if cached is not None and cached[0] == revision:
                return cached[1]
        index = build_index()
        with _index_lock:
            _index_cache[container_path] = (revision, index)
        return index


def _known_ids_index(container_path, known_ids_file):
    return _get_index(
        container_path,
        _file_revision(known_ids_file),
        lambda: _build_index(_iter_known_id_lines(known_ids_file)),
    )


def _csv_ids_index(container_path, csv_file, column, filters):
    file_revision = _file_revision(csv_file)
    revision = (
        (*file_revision, column, _filters_digest(filters))
        if file_revision is not None
        else None
    )
    return _get_index(
        container_path,
        revision,
        lambda: _build_csv_index(csv_file, column, filters, container_path),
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
    container_path = "/".join(container.getPhysicalPath())
    return len(_known_ids_index(container_path, known_ids_file))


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

        container_path = "/".join(self.context.getPhysicalPath())
        if is_csv_container(self.context):
            if not pattern:
                counters.record("undecided")
                return Resolution.UNDECIDED
            column = getattr(raw, "virtual_id_parameter", None)
            filters = _stored_non_id_filters(raw, column)
            index = _csv_ids_index(container_path, raw.file, column, filters)
            if index is None:
                counters.record("undecided")
                return Resolution.UNDECIDED
        else:
            known_ids_file = getattr(raw, "virtual_known_ids", None)
            if known_ids_file is None:
                counters.record("undecided")
                return Resolution.UNDECIDED
            index = _known_ids_index(container_path, known_ids_file)

        if virtual_id in index:
            counters.record("known")
            return Resolution.KNOWN
        counters.record("unknown")
        return Resolution.UNKNOWN
