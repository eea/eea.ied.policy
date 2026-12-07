"""Out-of-band refresh of a virtual container's known-ID file."""

import logging
import os
import time

from Acquisition import aq_base
from plone.namedfile.file import NamedBlobFile

from eea.api.dataconnector.adapter import distinct_column_values
from eea.api.dataconnector.exceptions import DiscodataProviderError
from eea.virtualpages.status import record_refresh_failure, record_refresh_success

logger = logging.getLogger(__name__)

DEFAULT_MAX_KNOWN_IDS = 2_000_000
MAX_KNOWN_IDS_ENV = "VIRTUALPAGES_MAX_KNOWN_IDS"
REASON_LIMIT = 500


def get_max_known_ids():
    """Return the configured maximum number of known IDs per container."""
    raw = os.environ.get(MAX_KNOWN_IDS_ENV, "").strip()
    if raw.isascii() and raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_KNOWN_IDS


def format_failure_reason(err):
    """Return a bounded human-readable failure reason for ``err``."""
    return str(err)[:REASON_LIMIT] or type(err).__name__


def refresh_known_ids(container):
    """Refresh ``virtual_known_ids`` on ``container`` and return the ID count.

    Only a successful, non-empty, within-cap refresh replaces the stored file.
    Records outcome metadata in a container annotation, logs one line, and
    re-raises on failure.
    """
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
    except (DiscodataProviderError, ValueError) as err:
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

    payload = ("\n".join(ids) + "\n").encode("utf-8")
    container.virtual_known_ids = NamedBlobFile(
        data=payload,
        contentType="text/plain",
        filename=f"{container.getId()}-known-ids.txt",
    )

    duration = time.monotonic() - started
    count = len(ids)
    record_refresh_success(container, count)
    logger.info(
        "Known-ID refresh for %s: outcome=success count=%d duration=%.3fs",
        container_path,
        count,
        duration,
    )
    return count
