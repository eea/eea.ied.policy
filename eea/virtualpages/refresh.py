"""Out-of-band refresh of a virtual container's known-ID file."""

import logging
import os
import time
from datetime import UTC, datetime

from Acquisition import aq_base
from persistent.mapping import PersistentMapping
from plone.namedfile.file import NamedBlobFile
from zope.annotation.interfaces import IAnnotations

logger = logging.getLogger(__name__)

DEFAULT_MAX_KNOWN_IDS = 2_000_000
MAX_KNOWN_IDS_ENV = "VIRTUALPAGES_MAX_KNOWN_IDS"
REFRESH_STATUS_KEY = "eea.virtualpages.refresh_status"
_REASON_LIMIT = 500


def get_max_known_ids():
    """Return the configured maximum number of known IDs per container."""
    raw = os.environ.get(MAX_KNOWN_IDS_ENV, "").strip()
    if raw.isascii() and raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_KNOWN_IDS


def get_refresh_status(container):
    """Return a plain dict copy of the container's refresh status without writing."""
    annotations = IAnnotations(container, None)
    if annotations is None:
        return {}
    stored = annotations.get(REFRESH_STATUS_KEY)
    return dict(stored) if stored is not None else {}


def _status_mapping(container):
    annotations = IAnnotations(container)
    stored = annotations.get(REFRESH_STATUS_KEY)
    if stored is None:
        stored = PersistentMapping()
        annotations[REFRESH_STATUS_KEY] = stored
    return stored


def _now_iso():
    return datetime.now(UTC).isoformat()


def refresh_known_ids(container, *, max_ids=None, page_size=None):
    """Refresh ``virtual_known_ids`` on ``container`` from its own connector SQL.

    Only a successful, non-empty, within-cap refresh replaces the stored file.
    Records outcome metadata in a container annotation and logs one line.
    """
    from eea.api.dataconnector.adapter import distinct_column_values
    from eea.api.dataconnector.exceptions import (
        DiscodataProviderError,
        GatewayTimeout,
        TooManyValuesError,
    )

    started = time.monotonic()
    container_path = "/".join(container.getPhysicalPath())
    cap = max_ids if max_ids is not None else get_max_known_ids()

    try:
        column = getattr(aq_base(container), "virtual_id_parameter", None)
        if not column:
            raise ValueError("Container has no virtual_id_parameter configured")

        ids = distinct_column_values(
            container,
            column,
            page_size=page_size,
            max_values=cap,
        )
    except (DiscodataProviderError, ValueError) as err:
        duration = time.monotonic() - started
        reason = str(err)[:_REASON_LIMIT] or type(err).__name__
        now = _now_iso()

        status = _status_mapping(container)
        status["last_failure_at"] = now
        status["last_failure_reason"] = reason

        logger.error(
            "Known-ID refresh for %s: outcome=failure count=0 duration=%.3fs reason=%s",
            container_path,
            duration,
            reason,
        )

        if isinstance(err, GatewayTimeout):
            http_status = 504
        elif isinstance(err, DiscodataProviderError):
            http_status = 502
        elif isinstance(err, TooManyValuesError):
            http_status = 422
        else:
            http_status = 400

        return {
            "status": "error",
            "http_status": http_status,
            "reason": reason,
            "duration": round(duration, 6),
            "failed_at": now,
        }

    payload = ("\n".join(ids) + "\n").encode("utf-8")
    container.virtual_known_ids = NamedBlobFile(
        data=payload,
        contentType="text/plain",
        filename=f"{container.getId()}-known-ids.txt",
    )

    duration = time.monotonic() - started
    now = _now_iso()
    count = len(ids)

    status = _status_mapping(container)
    status["last_success_at"] = now
    status["last_success_count"] = count

    logger.info(
        "Known-ID refresh for %s: outcome=success count=%d duration=%.3fs",
        container_path,
        count,
        duration,
    )

    return {
        "status": "ok",
        "http_status": 200,
        "id_count": count,
        "duration": round(duration, 6),
        "refreshed_at": now,
    }
