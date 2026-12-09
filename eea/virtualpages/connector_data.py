"""Auto-expanding connector-data adapter for virtual containers."""

from Acquisition import aq_base

from eea.api.dataconnector.api.dataconnector import ConnectorData
from eea.virtualpages.interfaces import IVirtualPage, IVirtualPagesContainer
from eea.virtualpages.providers import is_csv_container, is_discodata_container


def _has_stored_id_filter(context, param):
    stored = getattr(aq_base(context), "data_query", None) or ()
    return any(isinstance(row, dict) and row.get("i") == param for row in stored)


def _should_auto_expand(context, request):
    if request.get("REQUEST_METHOD", "GET") != "GET":
        return False
    if not IVirtualPagesContainer.providedBy(context):
        return False
    raw = aq_base(context)
    if not getattr(raw, "virtual_pages_enabled", False):
        return False
    vparam = getattr(raw, "virtual_id_parameter", None)
    if not vparam:
        return False
    if IVirtualPage.providedBy(context):
        # Known/cold-start/facility virtual pages already carry a preload
        # (returned by ConnectorData regardless of expand). Avoid querying
        # Discodata on unconfigured legacy virtual pages.
        return is_csv_container(context)
    if is_csv_container(context):
        return True
    if is_discodata_container(context):
        return _has_stored_id_filter(context, vparam)
    return False


class VirtualContainerConnectorData(ConnectorData):
    """Expand connector-data automatically on virtual container GET pages."""

    def __call__(self, expand=False):
        if not expand and _should_auto_expand(self.context, self.request):
            expand = True
        return super().__call__(expand=expand)
