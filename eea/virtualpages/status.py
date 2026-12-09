"""Refresh status annotation helpers for virtual containers."""

from datetime import UTC, datetime

from Acquisition import aq_base
from persistent.mapping import PersistentMapping
from zope.annotation.interfaces import IAnnotations

from eea.virtualpages.resolver import known_id_count

REFRESH_STATUS_KEY = "eea.virtualpages.refresh_status"


def get_refresh_status(container):
    """Return a plain dict copy of the container's refresh status without writing."""
    stored = IAnnotations(container).get(REFRESH_STATUS_KEY)
    return dict(stored) if stored is not None else {}


def _status_mapping(container):
    annotations = IAnnotations(container)
    stored = annotations.get(REFRESH_STATUS_KEY)
    if stored is None:
        stored = PersistentMapping()
        annotations[REFRESH_STATUS_KEY] = stored
    return stored


def record_refresh_success(container, count, digest=None):
    """Record a successful refresh timestamp, ID count, and payload digest."""
    status = _status_mapping(container)
    status["last_success_at"] = datetime.now(UTC).isoformat()
    status["last_success_count"] = count
    if digest is not None:
        status["last_success_digest"] = digest


def record_refresh_failure(container, reason):
    """Record a failed refresh timestamp and reason on ``container``."""
    status = _status_mapping(container)
    status["last_failure_at"] = datetime.now(UTC).isoformat()
    status["last_failure_reason"] = reason


def build_virtual_ids_status(container):
    """Build the read-only resolver status payload for a virtual container."""
    raw = aq_base(container)
    pattern = getattr(raw, "virtual_id_pattern", None) or None
    known_ids_file = getattr(raw, "virtual_known_ids", None)
    file_size = known_ids_file.getSize() if known_ids_file is not None else None
    refresh = get_refresh_status(container)

    return {
        "configured": bool(pattern or known_ids_file is not None),
        "id_pattern": pattern,
        "known_id_file_size": file_size,
        "id_count": known_id_count(container),
        "last_success_at": refresh.get("last_success_at"),
        "last_success_count": refresh.get("last_success_count"),
        "last_failure_at": refresh.get("last_failure_at"),
        "last_failure_reason": refresh.get("last_failure_reason"),
    }
