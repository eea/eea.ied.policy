"""Entity-row preloading and derived-parameter injection via eea.api.dataconnector."""

import logging
from contextlib import contextmanager

from Acquisition import aq_base
from plone.restapi.interfaces import IExpandableElement
from zExceptions import NotFound
from zope.component import getMultiAdapter

from eea.virtualpages.interfaces import Resolution
from eea.virtualpages.providers import container_provider_kind, is_discodata_container
from eea.virtualpages.subscribers import DATA_QUERY_OPERATION

try:
    from eea.api.dataconnector.exceptions import BadGateway
except ImportError:
    BadGateway = None

logger = logging.getLogger(__name__)

_MISSING = object()


def needs_cold_start_fallback(container):
    raw = aq_base(container)
    return bool(
        getattr(raw, "virtual_id_pattern", None)
        and getattr(raw, "virtual_known_ids", None) is None
        and is_discodata_container(container)
    )


def _is_plain_page_request(request):
    if request.get("REQUEST_METHOD", "GET") != "GET":
        return False
    return not (request.get("TraversalRequestNameStack") or ())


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


def _set_data_query(virtual, entries):
    raw_virtual = aq_base(virtual)
    raw_virtual.data_query = entries
    raw_virtual._v_virtual_overrides = getattr(
        raw_virtual, "_v_virtual_overrides", frozenset()
    ) | {"data_query"}


def _drop_derived_filters(virtual):
    raw_virtual = aq_base(virtual)
    derived = set(getattr(raw_virtual, "virtual_derived_parameters", None) or ())
    current = getattr(raw_virtual, "data_query", None)
    if not derived or not current:
        return
    cleaned = [entry for entry in current if entry.get("i") not in derived]
    if len(cleaned) != len(current):
        _set_data_query(virtual, cleaned)


def load_entity_row(virtual, request, *, store_preload=True):
    """Load the entity row through the connector-data expander."""
    connector = getMultiAdapter(
        (virtual, request), IExpandableElement, name="connector-data"
    )
    with _isolated_request(request):
        connector_data = connector(expand=True)["connector-data"]

    if connector_data["data"]["metadata"].get("discodata_errors"):
        error_cls = BadGateway or RuntimeError
        raise error_cls(f"Discodata reported errors for virtual ID {virtual.id!r}")

    if not connector_data["data"]["results"]:
        return None

    if store_preload:
        aq_base(virtual).connector_data = connector_data
    return connector_data


def _apply_derived_parameters(container, virtual, connector_data):
    columns = getattr(aq_base(container), "virtual_derived_parameters", None) or ()
    if not columns:
        return

    results = connector_data["data"]["results"]
    additions = []
    for col in columns:
        value = (results.get(col) or [None])[0]
        if value is not None and value != "":
            additions.append(
                {
                    "i": col,
                    "o": DATA_QUERY_OPERATION,
                    "v": [value],
                }
            )

    if not additions:
        return

    raw_virtual = aq_base(virtual)
    replaced = {entry["i"] for entry in additions}
    rebuilt = [
        entry
        for entry in (getattr(raw_virtual, "data_query", None) or ())
        if entry.get("i") not in replaced
    ] + additions
    _set_data_query(virtual, rebuilt)
    # Keep the preload's echoed data_query aligned with virtual.data_query
    # so volto-datablocks hashes match the preloaded entry on SSR.
    connector_data["payload"]["data_query"] = list(rebuilt)


def preload_entity_row(container, virtual, request, resolution):
    """Load and attach the entity row during traversal when applicable."""
    kind = container_provider_kind(container)
    if not kind or not getattr(aq_base(container), "virtual_id_parameter", None):
        return

    _drop_derived_filters(virtual)
    plain_page = _is_plain_page_request(request)

    if resolution is Resolution.KNOWN:
        if not plain_page:
            return
        connector_data = load_entity_row(virtual, request, store_preload=True)
        if connector_data is None:
            logger.warning(
                "Known virtual ID %r on %s returned no entity row; known-ID set is stale",
                virtual.id,
                "/".join(container.getPhysicalPath()),
            )
            raise NotFound(container, virtual.id, request)
        _apply_derived_parameters(container, virtual, connector_data)
        return

    if resolution is Resolution.UNDECIDED and needs_cold_start_fallback(container):
        connector_data = load_entity_row(virtual, request, store_preload=plain_page)
        if connector_data is None:
            raise NotFound(container, virtual.id, request)
        if plain_page:
            _apply_derived_parameters(container, virtual, connector_data)
