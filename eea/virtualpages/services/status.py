"""Read-only status service for a virtual container's entity resolver."""

from plone.restapi.services import Service

from eea.virtualpages.interfaces import IVirtualPage
from eea.virtualpages.services.content import _allow_header
from eea.virtualpages.status import build_virtual_ids_status


class VirtualIdsStatusGet(Service):
    """GET @virtual-ids-status on a virtual container."""

    def reply(self):
        if IVirtualPage.providedBy(self.context):
            self.request.response.setStatus(405)
            _allow_header(self.request.response)
            return {
                "error": {
                    "type": "MethodNotAllowed",
                    "message": "GET @virtual-ids-status is not allowed on a virtual page.",
                }
            }

        return build_virtual_ids_status(self.context)
