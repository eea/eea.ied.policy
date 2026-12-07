"""Refresh status annotation helpers for virtual containers."""

from datetime import UTC, datetime

from persistent.mapping import PersistentMapping
from zope.annotation.interfaces import IAnnotations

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


def record_refresh_success(container, count):
    """Record a successful refresh timestamp and ID count on ``container``."""
    status = _status_mapping(container)
    status["last_success_at"] = datetime.now(UTC).isoformat()
    status["last_success_count"] = count


def record_refresh_failure(container, reason):
    """Record a failed refresh timestamp and reason on ``container``."""
    status = _status_mapping(container)
    status["last_failure_at"] = datetime.now(UTC).isoformat()
    status["last_failure_reason"] = reason
