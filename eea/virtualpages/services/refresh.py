"""REST service to refresh a virtual container's known-ID file."""

from plone.protect.interfaces import IDisableCSRFProtection
from plone.restapi.services import Service
from ZODB.POSException import ConflictError
from zope.interface import alsoProvides

from eea.api.dataconnector.exceptions import (
    DiscodataProviderError,
    GatewayTimeout,
    TooManyValuesError,
)
from eea.virtualpages.refresh import format_failure_reason, refresh_known_ids
from eea.virtualpages.services.content import discodata_only

_ERROR_STATUS = (
    (GatewayTimeout, 504),
    (DiscodataProviderError, 502),
    (TooManyValuesError, 422),
    (ValueError, 400),
)


def _error_status(err):
    for exc_type, status in _ERROR_STATUS:
        if isinstance(err, exc_type):
            return status
    return 500


class VirtualIdsRefreshPost(Service):
    """POST @virtual-ids-refresh on a virtual container."""

    def reply(self):
        error = discodata_only(self, "POST @virtual-ids-refresh", allow="POST")
        if error is not None:
            return error

        alsoProvides(self.request, IDisableCSRFProtection)
        try:
            count = refresh_known_ids(self.context)
        except ConflictError:
            raise
        except Exception as err:  # noqa: BLE001
            self.request.response.setStatus(_error_status(err))
            return {"status": "error", "reason": format_failure_reason(err)}

        return {"status": "ok", "id_count": count}
