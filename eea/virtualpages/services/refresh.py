"""REST service to refresh a virtual container's known-ID file."""

from plone.protect.interfaces import IDisableCSRFProtection
from plone.restapi.services import Service
from zope.interface import alsoProvides

from eea.api.dataconnector.exceptions import (
    DiscodataProviderError,
    GatewayTimeout,
    TooManyValuesError,
)
from eea.virtualpages.interfaces import IVirtualPage
from eea.virtualpages.refresh import format_failure_reason, refresh_known_ids
from eea.virtualpages.services.content import _allow_header


class VirtualIdsRefreshPost(Service):
    """POST @virtual-ids-refresh on a virtual container."""

    def reply(self):
        if IVirtualPage.providedBy(self.context):
            self.request.response.setStatus(405)
            _allow_header(self.request.response)
            return {
                "error": {
                    "type": "MethodNotAllowed",
                    "message": "POST @virtual-ids-refresh is not allowed on a virtual page.",
                }
            }

        alsoProvides(self.request, IDisableCSRFProtection)
        try:
            count = refresh_known_ids(self.context)
        except (DiscodataProviderError, ValueError) as err:
            if isinstance(err, GatewayTimeout):
                http_status = 504
            elif isinstance(err, DiscodataProviderError):
                http_status = 502
            elif isinstance(err, TooManyValuesError):
                http_status = 422
            else:
                http_status = 400
            self.request.response.setStatus(http_status)
            return {"status": "error", "reason": format_failure_reason(err)}

        return {"status": "ok", "id_count": count}
