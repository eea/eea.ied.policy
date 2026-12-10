"""Auto-expanding connector-data adapter for virtual containers."""

import logging

from Acquisition import aq_base
from plone.restapi.services.content.get import ContentGet
from ZODB.POSException import ConflictError

from eea.api.dataconnector.api.dataconnector import ConnectorData
from eea.api.dataconnector.exceptions import DiscodataProviderError
from eea.virtualpages.interfaces import IVirtualPage, IVirtualPagesContainer
from eea.virtualpages.providers import is_csv_container, is_discodata_container

try:
    from mo_parsing.exceptions import ParseException
except ImportError:
    ParseException = ()

logger = logging.getLogger(__name__)


def _is_published_container(context, request):
    published = request.get("PUBLISHED")
    view = getattr(published, "__self__", published)
    return isinstance(view, ContentGet) and aq_base(view.context) is aq_base(context)


def _has_stored_id_filter(context, param):
    stored = getattr(aq_base(context), "data_query", None) or ()
    for row in stored:
        if not isinstance(row, dict) or row.get("i") != param:
            continue
        val = row.get("v")
        if isinstance(val, list):
            if any(item not in (None, "") for item in val):
                return True
        elif val not in (None, ""):
            return True
    return False


def _should_auto_expand(context, request):
    if request.get("REQUEST_METHOD", "GET") != "GET":
        return False
    if IVirtualPage.providedBy(context):
        return False
    if not IVirtualPagesContainer.providedBy(context):
        return False
    if not _is_published_container(context, request):
        return False
    raw = aq_base(context)
    if not getattr(raw, "virtual_pages_enabled", False):
        return False
    vparam = getattr(raw, "virtual_id_parameter", None)
    if not vparam:
        return False
    if is_csv_container(context):
        return True
    if is_discodata_container(context):
        return _has_stored_id_filter(context, vparam)
    return False


class VirtualContainerConnectorData(ConnectorData):
    """Expand connector-data automatically on virtual container GET pages."""

    def __call__(self, expand=False):
        if not expand and _should_auto_expand(self.context, self.request):
            try:
                return super().__call__(expand=True)
            except ConflictError:
                raise
            except (DiscodataProviderError, ValueError, ParseException) as err:
                logger.warning(
                    "Auto-expanding connector-data failed on %s: %s",
                    "/".join(self.context.getPhysicalPath()),
                    err,
                )
                return super().__call__(expand=False)
        return super().__call__(expand=expand)
