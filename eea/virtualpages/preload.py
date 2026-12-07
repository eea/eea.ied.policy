"""Entity-row loading via eea.api.dataconnector's connector-data expander."""

from contextlib import contextmanager

from Acquisition import aq_base
from plone.restapi.interfaces import IExpandableElement
from zope.component import getMultiAdapter

from eea.api.dataconnector.interfaces import IConnectorDataProvider

_MISSING = object()


def is_connector_container(container):
    """Return True when ``container`` is configured as a Discodata connector."""
    return bool(
        IConnectorDataProvider.providedBy(container)
        and getattr(aq_base(container), "sql_query", None)
    )


def needs_cold_start_fallback(container):
    """Return True when an undecided container opted into the cold-start fallback.

    Opt-in rule: the container has an ID pattern, has no known-ID file yet,
    and is configured as a Discodata connector.
    """
    raw = aq_base(container)
    return bool(
        getattr(raw, "virtual_id_pattern", None)
        and getattr(raw, "virtual_id_parameter", None)
        and getattr(raw, "virtual_known_ids", None) is None
        and is_connector_container(container)
    )


@contextmanager
def _isolated_request(request):
    # Isolate the row lookup so incoming query params cannot alter it and
    # PATCH/POST bodies stay intact.
    form, body = request.form, request.other.get("BODY", _MISSING)
    request.form, request.other["BODY"] = {}, b""
    try:
        yield
    finally:
        request.form = form
        if body is _MISSING:
            del request.other["BODY"]
        else:
            request.other["BODY"] = body


def load_entity_row(virtual, request):
    """Load the entity row through the connector-data expander and store preload.

    Returns the ``connector-data`` dict when at least one row is found, or
    ``None`` when the query returns no rows. Upstream gateway errors propagate.
    """
    connector = getMultiAdapter(
        (virtual, request), IExpandableElement, name="connector-data"
    )
    with _isolated_request(request):
        connector_data = connector(expand=True)["connector-data"]

    if not connector_data["data"]["results"]:
        return None

    aq_base(virtual).connector_data = connector_data
    return connector_data
