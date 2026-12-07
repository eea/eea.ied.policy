"""REST service to refresh a virtual container's known-ID file."""

from Acquisition import aq_inner, aq_parent
from plone.protect.interfaces import IDisableCSRFProtection
from plone.restapi.services import Service
from zope.interface import alsoProvides

from eea.virtualpages.interfaces import IVirtualPage
from eea.virtualpages.refresh import refresh_known_ids


class VirtualIdsRefreshPost(Service):
    """POST @virtual-ids-refresh on a virtual container."""

    def reply(self):
        if IVirtualPage.providedBy(self.context):
            container_url = aq_parent(aq_inner(self.context)).absolute_url()
            self.request.response.setStatus(405)
            return {
                "error": {
                    "type": "MethodNotAllowed",
                    "message": (
                        "POST @virtual-ids-refresh is not allowed on a virtual page. "
                        f"Refresh the container directly: "
                        f"{container_url}/@virtual-ids-refresh"
                    ),
                }
            }

        alsoProvides(self.request, IDisableCSRFProtection)
        result = refresh_known_ids(self.context)
        self.request.response.setStatus(result.pop("http_status"))
        return result
