"""Read-only status service for a virtual container's entity resolver."""

from plone.restapi.services import Service

from eea.virtualpages.interfaces import IVirtualPage
from eea.virtualpages.services.content import virtual_page_not_allowed
from eea.virtualpages.status import build_virtual_ids_status


class VirtualIdsStatusGet(Service):
    """GET @virtual-ids-status on a virtual container."""

    def reply(self):
        if IVirtualPage.providedBy(self.context):
            return virtual_page_not_allowed(
                self.request.response, "GET @virtual-ids-status"
            )

        return build_virtual_ids_status(self.context)
