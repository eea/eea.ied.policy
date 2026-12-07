"""Entity-row loading via eea.api.dataconnector's connector-data expander."""

from Acquisition import aq_base
from plone.restapi.interfaces import IExpandableElement
from zope.component import queryMultiAdapter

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


def load_entity_row(virtual, request):
    """Load the entity row through the connector-data expander and store preload.

    Returns the ``connector-data`` dict when at least one row is found, or
    ``None`` when the query returns no rows. Upstream gateway errors propagate.
    """
    connector = queryMultiAdapter(
        (virtual, request), IExpandableElement, name="connector-data"
    )
    if connector is None:
        return None

    # Isolate the entity-row lookup from incoming request form/body so query
    # parameters cannot alter the row check and PATCH/POST bodies stay intact.
    saved_body = request.get("BODY", _MISSING)
    saved_form = getattr(request, "form", None)
    if saved_body is not _MISSING:
        request["BODY"] = ""
    if saved_form is not None:
        request.form = {}
    try:
        result = connector(expand=True)
    finally:
        if saved_body is _MISSING:
            other = getattr(request, "other", None)
            if isinstance(other, dict):
                other.pop("BODY", None)
        else:
            request["BODY"] = saved_body
        if saved_form is not None:
            request.form = saved_form

    connector_data = result.get("connector-data") if isinstance(result, dict) else None
    results = (
        connector_data.get("data", {}).get("results")
        if isinstance(connector_data, dict)
        else None
    )
    if not results:
        return None

    aq_base(virtual).connector_data = connector_data
    return connector_data
