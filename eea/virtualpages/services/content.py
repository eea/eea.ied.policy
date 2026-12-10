"""Content services for virtual pages.

* `VirtualPageGet`  — adds ETag/If-None-Match support on top of the
                      standard ContentGet.
* `VirtualPagePost` / `VirtualPageDelete` — return 405 because writes
                      to a transient proxy are nonsensical; redirect
                      message points at the real template.
"""

import json
from hashlib import sha1

from Acquisition import aq_base, aq_inner, aq_parent
from plone.restapi.services import Service
from plone.restapi.services.content.get import ContentGet

from eea.virtualpages.interfaces import IVirtualPage
from eea.virtualpages.providers import is_csv_container


def _allow_header(response, allow="GET, PATCH"):
    response.setHeader("Allow", allow)


def virtual_page_not_allowed(response, name):
    """Return 405 for container-only services called on a virtual page."""
    response.setStatus(405)
    _allow_header(response, "")
    return {
        "error": {
            "type": "MethodNotAllowed",
            "message": f"{name} is not allowed on a virtual page.",
        }
    }


def csv_container_not_supported(response, name):
    """Return 400 for Discodata-only services called on a CSV container."""
    response.setStatus(400)
    return {
        "error": {
            "type": "BadRequest",
            "message": f"{name} is not applicable: container resolves from its CSV file.",
        }
    }


def discodata_only(service, name):
    """Return an error body for Discodata-only services called elsewhere."""
    if IVirtualPage.providedBy(service.context):
        return virtual_page_not_allowed(service.request.response, name)
    if is_csv_container(service.context):
        return csv_container_not_supported(service.request.response, name)
    return None


def _method_not_allowed(service, method):
    template_url = aq_parent(aq_inner(service.context)).absolute_url()
    service.request.response.setStatus(405)
    _allow_header(service.request.response)
    return {
        "error": {
            "type": "MethodNotAllowed",
            "message": (
                f"{method} is not allowed on a virtual page. "
                f"Edit the template directly: {template_url}"
            ),
        }
    }


def _compute_etag(virtual):
    """Deterministic ETag for a virtual proxy.

    Made of the template's ZODB serial (changes whenever the template
    is edited), the virtual id, and the sorted overrides set (changes
    when subscriber logic changes which fields are virtualized).
    """
    base = aq_base(virtual)
    template = aq_parent(aq_inner(virtual))
    template_serial = getattr(aq_base(template), "_p_serial", b"") or b""
    overrides = getattr(base, "_v_virtual_overrides", ()) or ()
    parts = [
        template_serial.hex()
        if isinstance(template_serial, bytes)
        else str(template_serial),
        getattr(base, "id", ""),
        ",".join(sorted(overrides)),
    ]
    preloaded = getattr(base, "connector_data", None)
    if isinstance(preloaded, dict):
        results = (preloaded.get("data") or {}).get("results")
        if results is not None:
            parts.append(json.dumps(results, sort_keys=True, default=str))
    digest = sha1("|".join(parts).encode("utf-8")).hexdigest()
    return f'"{digest}"'


class VirtualPageGet(ContentGet):
    """GET on a virtual proxy: ETag / 304."""

    def reply(self):
        # ETag / 304 short-circuit (RFC 9110 §15.4.5: include ETag on 304 too).
        etag = _compute_etag(self.context)
        self.request.response.setHeader("ETag", etag)
        if self.request.getHeader("If-None-Match") == etag:
            return self.reply_no_content(status=304)

        return super().reply()


class VirtualPagePost(Service):
    """POST on a virtual page: 405."""

    def reply(self):
        return _method_not_allowed(self, "POST")


class VirtualPageDelete(Service):
    """DELETE on a virtual page: 405."""

    def reply(self):
        return _method_not_allowed(self, "DELETE")
