"""Out-of-band refresh of a virtual container's known-ID file."""

import hashlib
import logging
import time

from Acquisition import aq_base
from plone.namedfile.file import NamedBlobFile

from eea.api.dataconnector.adapter import distinct_column_values
from eea.virtualpages.resolver import (
    DEFAULT_MAX_KNOWN_IDS,
    MAX_KNOWN_IDS_ENV,
    get_max_known_ids,
)
from eea.virtualpages.status import record_refresh_failure, record_refresh_success

__all__ = [
    "DEFAULT_MAX_KNOWN_IDS",
    "MAX_KNOWN_IDS_ENV",
    "REASON_LIMIT",
    "format_failure_reason",
    "get_max_known_ids",
    "refresh_known_ids",
]

logger = logging.getLogger(__name__)

REASON_LIMIT = 500


def format_failure_reason(err):
    """Return a bounded human-readable failure reason for ``err``."""
    return str(err)[:REASON_LIMIT] or type(err).__name__


def _stored_digest(container):
    known_ids_file = getattr(aq_base(container), "virtual_known_ids", None)
    if known_ids_file is None:
        return None
    hasher = hashlib.sha256()
    with known_ids_file.open() as stream:
        for chunk in iter(lambda: stream.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def refresh_known_ids(container):
    """Refresh ``virtual_known_ids`` on ``container`` and return the ID count."""
    started = time.monotonic()
    container_path = "/".join(container.getPhysicalPath())

    try:
        column = getattr(aq_base(container), "virtual_id_parameter", None)
        if not column:
            raise ValueError("Container has no virtual_id_parameter configured")

        ids = distinct_column_values(
            container,
            column,
            max_values=get_max_known_ids(),
        )
        payload = ("\n".join(ids) + "\n").encode("utf-8")
        digest = hashlib.sha256(payload).hexdigest()
        changed = digest != _stored_digest(container)
        if changed:
            container.virtual_known_ids = NamedBlobFile(
                data=payload,
                contentType="text/plain",
                filename=f"{container.getId()}-known-ids.txt",
            )
    except Exception as err:
        duration = time.monotonic() - started
        reason = format_failure_reason(err)
        record_refresh_failure(container, reason)
        logger.error(
            "Known-ID refresh for %s: outcome=failure count=0 duration=%.3fs reason=%s",
            container_path,
            duration,
            reason,
        )
        raise

    duration = time.monotonic() - started
    count = len(ids)
    record_refresh_success(container, count)
    logger.info(
        "Known-ID refresh for %s: outcome=success count=%d changed=%s duration=%.3fs",
        container_path,
        count,
        "true" if changed else "false",
        duration,
    )
    return count
