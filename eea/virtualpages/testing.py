"""Shared Plone functional test layer, HTTP client and fake Discodata endpoint."""

import copy
import json
import socket
import unittest
from dataclasses import dataclass
from unittest.mock import patch
from urllib.parse import urlencode

from AccessControl.SecurityManagement import getSecurityManager, setSecurityManager
from plone import api
from plone.app.testing import (
    PLONE_FIXTURE,
    SITE_OWNER_NAME,
    SITE_OWNER_PASSWORD,
    TEST_USER_ID,
    FunctionalTesting,
    PloneSandboxLayer,
    applyProfile,
    login,
    setRoles,
)
from plone.memoize.interfaces import ICacheChooser
from plone.namedfile.file import NamedBlobFile
from plone.testing import zope
from webtest import TestApp
from zope.component import queryUtility
from zope.component.hooks import getSite, setSite
from zope.configuration import xmlconfig
from ZPublisher.httpexceptions import HTTPExceptionHandler
from ZPublisher.utils import basic_auth_encode
from ZPublisher.WSGIPublisher import publish_module

from eea.api.dataconnector import breaker
from eea.virtualpages import counters
from eea.virtualpages.resolver import clear_index_cache

ADAPTER_POST = "eea.api.dataconnector.adapter.requests.post"
DEFAULT_DISCODATA_ENDPOINT = "https://discodata.eea.europa.eu/sql"
CONTAINER_BEHAVIORS = (
    "eea.virtualpages.virtualpages",
    "discodata.connector",
    "dataprovider.files",
    "eea.virtualpages.filefield",
    "eea.restapi.parameters",
)


class NetworkBlockedError(RuntimeError):
    """Raised if any test tries to open an outbound network connection."""


def _block_network(sock, *args, **kwargs):
    sock.close()
    raise NetworkBlockedError(
        "Outbound network access is disabled in tests; use FakeDiscodata."
    )


def _enable_container_behaviors(portal, portal_type="Document"):
    fti = portal["portal_types"][portal_type]
    behaviors = list(fti.behaviors)
    for name in CONTAINER_BEHAVIORS:
        if name not in behaviors:
            behaviors.append(name)
    fti.behaviors = tuple(behaviors)


def clear_connector_cache():
    """Clear connector-data RAM cache and Discodata circuit breakers."""
    breaker.reset()
    chooser = queryUtility(ICacheChooser)
    if chooser is None:
        return
    cache = chooser("eea.api.dataconnector.api.dataconnector._expand_connector_data")
    if hasattr(cache, "ramcache"):
        cache.ramcache.invalidateAll()


def known_ids_file(ids, filename="known-ids.txt"):
    """Build a plain-text NamedBlobFile containing one virtual ID per line."""
    return NamedBlobFile(
        data=("\n".join(ids) + "\n").encode("utf-8"),
        contentType="text/plain",
        filename=filename,
    )


def create_virtual_container(
    portal,
    container_id,
    *,
    title="Virtual container",
    virtual_pages_enabled=True,
    virtual_id_parameter=None,
    virtual_id_pattern=None,
    virtual_known_ids=None,
    virtual_derived_parameters=None,
    file=None,
    sql_query=None,
    parameters=None,
    endpoint_url=DEFAULT_DISCODATA_ENDPOINT,
    publish=True,
):
    """Create and configure a Document acting as a virtual container."""
    container = api.content.create(
        container=portal,
        type="Document",
        id=container_id,
        title=title,
    )
    container.virtual_pages_enabled = virtual_pages_enabled
    container.virtual_id_parameter = virtual_id_parameter
    if virtual_id_pattern is not None:
        container.virtual_id_pattern = virtual_id_pattern
    if virtual_known_ids is not None:
        container.virtual_known_ids = virtual_known_ids
    if virtual_derived_parameters is not None:
        container.virtual_derived_parameters = list(virtual_derived_parameters)
    if file is not None:
        container.file = file
    if sql_query is not None:
        container.sql_query = sql_query
        container.endpoint_url = endpoint_url
    if parameters is not None:
        container.parameters = list(parameters)
    if publish:
        api.content.transition(obj=container, transition="publish")
    return container


class VirtualPagesLayer(PloneSandboxLayer):
    """Throwaway Plone site with plone.restapi, eea.api.dataconnector and eea.virtualpages."""

    defaultBases = (PLONE_FIXTURE,)

    def setUp(self):
        self._network_patches = [
            patch.object(socket.socket, "connect", _block_network),
            patch.object(socket.socket, "connect_ex", _block_network),
        ]
        for active in self._network_patches:
            active.start()
        try:
            super().setUp()
            # Trigger Plone's one-time lazy portlet annotation writes in the base
            # layer so per-test ZODB write assertions observe only request writes.
            with zope.zopeApp() as app:
                PloneTestClient(app, portal_id="plone").get("/")
        except Exception:
            for active in reversed(self._network_patches):
                active.stop()
            raise

    def tearDown(self):
        try:
            super().tearDown()
        finally:
            for active in reversed(self._network_patches):
                active.stop()

    def setUpZope(self, app, configurationContext):
        import collective.folderishtypes
        import plone.app.contenttypes
        import plone.restapi
        import plone.volto

        import eea.api.dataconnector
        import eea.schema.slate
        import eea.virtualpages

        for package in (
            plone.app.contenttypes,
            plone.restapi,
            plone.volto,
            collective.folderishtypes,
            eea.schema.slate,
            eea.api.dataconnector,
            eea.virtualpages,
        ):
            xmlconfig.file("configure.zcml", package, context=configurationContext)

        zope.installProduct(app, "plone.restapi")
        zope.installProduct(app, "eea.virtualpages")

    def setUpPloneSite(self, portal):
        portal.acl_users.userFolderAddUser(
            SITE_OWNER_NAME, SITE_OWNER_PASSWORD, ["Manager"], []
        )
        login(portal, SITE_OWNER_NAME)
        setRoles(portal, TEST_USER_ID, ["Manager"])

        portal["portal_workflow"].setDefaultChain("simple_publication_workflow")
        applyProfile(portal, "plone.app.contenttypes:default")
        applyProfile(portal, "plone.restapi:default")
        applyProfile(portal, "plone.volto:default")
        applyProfile(portal, "eea.api.dataconnector:default")
        applyProfile(portal, "eea.virtualpages:default")
        _enable_container_behaviors(portal, "Document")


VIRTUALPAGES_FIXTURE = VirtualPagesLayer()
VIRTUALPAGES_FUNCTIONAL_TESTING = FunctionalTesting(
    bases=(VIRTUALPAGES_FIXTURE,),
    name="VirtualPagesLayer:Functional",
)


class VirtualPagesHttpBase(unittest.TestCase):
    """Shared functional test fixture with HTTP clients and clean caches."""

    layer = VIRTUALPAGES_FUNCTIONAL_TESTING

    def setUp(self):
        self.app = self.layer["app"]
        self.portal = self.layer["portal"]
        self.db = self.layer["zodbDB"]
        self.client = PloneTestClient(self.app, portal_id=self.portal.getId())
        self.manager = PloneTestClient(
            self.app,
            portal_id=self.portal.getId(),
            auth=(SITE_OWNER_NAME, SITE_OWNER_PASSWORD),
        )
        clear_connector_cache()
        clear_index_cache()
        counters.reset()
        self.addCleanup(clear_connector_cache)
        self.addCleanup(clear_index_cache)
        self.addCleanup(counters.reset)


class _ZopeWSGICaller:
    """Drive Zope's real WSGI publisher in-process without opening sockets."""

    def __init__(self, app):
        self.app = app
        self._wsgi = HTTPExceptionHandler(publish_module)

    def __call__(self, environ, start_response):
        sm, site = getSecurityManager(), getSite()
        try:
            result = self._wsgi(environ, start_response)
            self.app._p_jar.sync()
            return result
        finally:
            setSecurityManager(sm)
            setSite(site)


class PloneTestClient:
    """Minimal HTTP client over the Zope publisher for functional tests."""

    def __init__(self, app, portal_id="plone", auth=None):
        self._test_app = TestApp(_ZopeWSGICaller(app))
        self._portal_prefix = f"/{portal_id}"
        self._auth = auth

    def _url(self, path, params=None):
        path = path if path.startswith("/") else f"/{path}"
        if (
            not path.startswith(f"{self._portal_prefix}/")
            and path != self._portal_prefix
        ):
            path = f"{self._portal_prefix}{path}"
        if params:
            sep = "&" if "?" in path else "?"
            path = f"{path}{sep}{urlencode(params, doseq=True)}"
        return path

    def _headers(self, accept=None):
        headers = {}
        if accept is not None:
            headers["Accept"] = accept
        if self._auth:
            headers["Authorization"] = basic_auth_encode(self._auth[0], self._auth[1])
        return headers

    def request(
        self, method, path, *, params=None, json_body=None, accept=None, headers=None
    ):
        req_headers = self._headers(accept=accept)
        if headers:
            req_headers.update(headers)
        payload = None
        if json_body is not None:
            payload = json.dumps(json_body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        return self._test_app.request(
            self._url(path, params=params),
            method=method.upper(),
            headers=req_headers,
            body=payload,
            expect_errors=True,
        )

    def get(self, path, **kwargs):
        return self.request("GET", path, **kwargs)

    def post(self, path, **kwargs):
        return self.request("POST", path, **kwargs)

    def patch(self, path, **kwargs):
        return self.request("PATCH", path, **kwargs)

    def api_get(self, path, **kwargs):
        path = path if path.startswith("/") else f"/{path}"
        return self.get(f"/++api++{path}", accept="application/json", **kwargs)

    def api_post(self, path, **kwargs):
        path = path if path.startswith("/") else f"/{path}"
        return self.post(f"/++api++{path}", accept="application/json", **kwargs)


@dataclass
class DiscodataCall:
    """One recorded POST sent to the Discodata endpoint."""

    endpoint: str
    data: dict

    @property
    def query(self):
        return self.data.get("query", "")


class FakeDiscodataResponse:
    """Minimal requests.Response stand-in returned by FakeDiscodata."""

    def __init__(self, status_code=200, payload=None, text="", json_error=None):
        self.status_code = status_code
        self.payload = payload
        self.text = text
        self.json_error = json_error

    def json(self):
        if self.json_error is not None:
            raise self.json_error
        return copy.deepcopy(self.payload)


class FakeDiscodata:
    """The sole test double: replaces Discodata's HTTP POST and records every query."""

    def __init__(self, rows=None, responder=None):
        self.rows = list(rows or [])
        self.responder = responder
        self.calls = []
        self._patcher = None

    def __call__(self, endpoint, data=None, timeout=None):
        sent = copy.deepcopy(dict(data or {}))
        call = DiscodataCall(endpoint=endpoint, data=sent)
        self.calls.append(call)
        if self.responder is not None:
            reply = self.responder(call)
            if isinstance(reply, BaseException):
                raise reply
            if isinstance(reply, FakeDiscodataResponse):
                return reply
            if isinstance(reply, dict):
                return FakeDiscodataResponse(payload=reply)
            return FakeDiscodataResponse(payload={"results": list(reply)})
        return FakeDiscodataResponse(payload={"results": copy.deepcopy(self.rows)})

    @property
    def queries(self):
        return [call.query for call in self.calls]

    def start(self):
        clear_connector_cache()
        self._patcher = patch(ADAPTER_POST, side_effect=self)
        self._patcher.start()
        return self

    def stop(self):
        if self._patcher is not None:
            self._patcher.stop()
            self._patcher = None
        clear_connector_cache()

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.stop()
