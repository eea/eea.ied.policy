"""Default entity resolver using an optional ID pattern and known-ID file."""

import hashlib
import logging
import re
from array import array
from bisect import bisect_left
from functools import lru_cache
from io import BytesIO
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

_ZODB_INITIAL_SERIAL = b"\x00" * 8
_UTF8_BOM = b"\xef\xbb\xbf"
_index_cache = {}
_index_lock = Lock()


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
        if not isinstance(virtual_id, str) or not virtual_id:
            return False
        target = _hash_id(virtual_id.encode("utf-8"))
        pos = bisect_left(self._hashes, target)
        return pos < len(self._hashes) and self._hashes[pos] == target


def _open_known_ids_stream(known_ids_file):
    opener = getattr(known_ids_file, "open", None)
    if callable(opener):
        return opener("r")
    data = getattr(known_ids_file, "data", b"") or b""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return BytesIO(data)


def _build_index(known_ids_file):
    hashes = set()
    with _open_known_ids_stream(known_ids_file) as stream:
        for idx, raw_line in enumerate(stream):
            if isinstance(raw_line, str):
                raw_line = raw_line.encode("utf-8")
            if idx == 0 and raw_line.startswith(_UTF8_BOM):
                raw_line = raw_line[len(_UTF8_BOM) :]
            line = raw_line.rstrip(b"\r\n")
            if line:
                hashes.add(_hash_id(line))
    return KnownIdIndex(sorted(hashes))


def _committed_serial(obj):
    serial = getattr(obj, "_p_serial", None)
    if not serial or serial == _ZODB_INITIAL_SERIAL:
        return None
    return serial


def _file_revision(known_ids_file):
    """Return a revision token for a committed file without opening its blob."""
    file_serial = _committed_serial(known_ids_file)
    blob = getattr(known_ids_file, "_blob", None)
    blob_serial = _committed_serial(blob) if blob is not None else None
    if file_serial is None and blob_serial is None:
        return None
    return (
        getattr(known_ids_file, "_p_oid", None),
        file_serial,
        getattr(blob, "_p_oid", None) if blob is not None else None,
        blob_serial,
        getattr(known_ids_file, "_modified", None),
    )


def _container_key(container):
    get_path = getattr(container, "getPhysicalPath", None)
    if callable(get_path):
        return "/".join(get_path())
    return None


def _get_index(container, known_ids_file):
    key = _container_key(container)
    revision = _file_revision(known_ids_file)
    if key is None or revision is None:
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
                return Resolution.UNKNOWN

        known_ids_file = getattr(raw, "virtual_known_ids", None)
        if known_ids_file is None:
            return Resolution.UNDECIDED

        index = _get_index(self.context, known_ids_file)
        if virtual_id in index:
            return Resolution.KNOWN
        return Resolution.UNKNOWN
