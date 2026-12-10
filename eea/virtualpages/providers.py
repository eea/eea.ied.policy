"""Data-provider kind helpers for virtual containers."""

from Acquisition import aq_base

try:
    from eea.api.dataconnector.providers import provider_kind as _provider_kind
except ImportError:
    _provider_kind = None


def container_provider_kind(container):
    """Return ``'file'``, ``'connector'``, or ``None`` for a virtual container."""
    if _provider_kind is None:
        return None
    raw = aq_base(container)
    kind = _provider_kind(container)
    if kind == "file":
        return "file" if getattr(raw, "file", None) is not None else None
    if kind == "connector":
        return "connector" if getattr(raw, "sql_query", None) else None
    return None


def is_csv_container(container):
    """Return True when ``container`` is backed by an uploaded CSV file."""
    return container_provider_kind(container) == "file"


def is_discodata_container(container):
    """Return True when ``container`` is backed by a Discodata SQL query."""
    return container_provider_kind(container) == "connector"
