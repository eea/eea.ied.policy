"""Read-only status service for a virtual container's entity resolver."""

from plone.restapi.services import Service

from eea.virtualpages.services.content import discodata_only
from eea.virtualpages.status import build_virtual_ids_status


class VirtualIdsStatusGet(Service):
    """GET @virtual-ids-status on a virtual container."""

    def reply(self):
        error = discodata_only(self, "GET @virtual-ids-status", allow="GET")
        if error is not None:
            return error

        return build_virtual_ids_status(self.context)
