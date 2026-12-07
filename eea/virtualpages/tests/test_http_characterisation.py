"""HTTP characterisation tests for eea.virtualpages through the Zope publisher."""

import unittest
from pathlib import Path

import requests
import transaction
from plone import api
from plone.app.testing import SITE_OWNER_NAME, SITE_OWNER_PASSWORD
from zope.component import adapter, getGlobalSiteManager

from eea.virtualpages.events import IVirtualPageBuiltEvent
from eea.virtualpages.services.content import VirtualPageGet
from eea.virtualpages.testing import (
    DEFAULT_DISCODATA_ENDPOINT,
    VIRTUALPAGES_FUNCTIONAL_TESTING,
    FakeDiscodata,
    NetworkBlockedError,
    PloneTestClient,
    clear_connector_cache,
    create_virtual_container,
    zodb_transaction_count,
)
from eea.virtualpages.traversal import _build_virtual


class VirtualPagesHttpBase(unittest.TestCase):
    """Shared functional test fixture with HTTP client and clean connector caches."""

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
        self.addCleanup(clear_connector_cache)


class TestOfflineNetworkGuard(VirtualPagesHttpBase):
    """The functional test layer blocks any accidental outbound network call."""

    def test_unmocked_outbound_request_is_blocked(self):
        with self.assertRaises(NetworkBlockedError):
            requests.post(DEFAULT_DISCODATA_ENDPOINT, data={"query": "SELECT 1"})

    def test_fake_discodata_answers_offline_and_records_queries(self):
        container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=["id_eunis"],
        )
        transaction.commit()

        fake = FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Lynx lynx"}])
        with fake:
            response = self.client.api_get(f"/{container.getId()}/1435/@connector-data")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(fake.calls[0].endpoint, DEFAULT_DISCODATA_ENDPOINT)
        self.assertIn("id_eunis", fake.queries[0])
        self.assertIn("1435", fake.queries[0])


class TestVirtualContainerHttpCharacterisation(VirtualPagesHttpBase):
    """Pin today's HTTP behaviour of a virtual container through ZPublisher."""

    def setUp(self):
        super().setUp()
        self.container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
        )
        self.real_child = api.content.create(
            container=self.container,
            type="Document",
            id="real-child",
            title="Real Child Page",
        )
        api.content.transition(obj=self.real_child, transition="publish")
        transaction.commit()

    def test_any_virtual_id_returns_200_for_page_and_api_shapes(self):
        page_resp = self.client.get("/species/any-unknown-id-42")
        api_resp = self.client.api_get("/species/any-unknown-id-42")

        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("Species - any-unknown-id-42", page_resp.text)

        self.assertEqual(api_resp.status_code, 200)
        body = api_resp.json
        self.assertTrue(body["is_virtual"])
        self.assertEqual(body["virtual_id"], "any-unknown-id-42")
        self.assertEqual(body["id"], "any-unknown-id-42")
        self.assertEqual(body["title"], "Species - any-unknown-id-42")
        self.assertTrue(body["@id"].endswith("/species/any-unknown-id-42"))
        self.assertEqual(
            body["data_query"],
            [
                {
                    "i": "id_eunis",
                    "o": "plone.app.querystring.operation.selection.is",
                    "v": ["any-unknown-id-42"],
                }
            ],
        )

    def test_reserved_names_and_real_children_are_published_normally(self):
        # Real persistent child wins over virtual traversal.
        child_api = self.client.api_get("/species/real-child")
        self.assertEqual(child_api.status_code, 200)
        self.assertNotIn("is_virtual", child_api.json)
        self.assertEqual(child_api.json["title"], "Real Child Page")

        # Reserved @endpoint, ++view++, edit, and REST verb on the container itself.
        types_resp = self.manager.api_get("/species/@types")
        self.assertEqual(types_resp.status_code, 200)
        self.assertIsInstance(types_resp.json, list)

        workflow_resp = self.manager.api_get("/species/@workflow")
        self.assertEqual(workflow_resp.status_code, 200)
        self.assertIn("state", workflow_resp.json)

        api_traversal_resp = self.client.get(
            "/species/++api++", accept="application/json"
        )
        self.assertEqual(api_traversal_resp.status_code, 200)
        self.assertNotIn("is_virtual", api_traversal_resp.json)
        self.assertEqual(api_traversal_resp.json["title"], "Species")

        # REST verbs on the container (plone.rest traverses GET_*/PATCH_* internally).
        rest_get_resp = self.client.get("/species", accept="application/json")
        self.assertEqual(rest_get_resp.status_code, 200)
        self.assertNotIn("is_virtual", rest_get_resp.json)
        self.assertEqual(rest_get_resp.json["title"], "Species")

        rest_patch_resp = self.manager.patch(
            "/++api++/species",
            accept="application/json",
            json_body={"description": "Updated container"},
        )
        self.assertEqual(rest_patch_resp.status_code, 204)
        self.assertEqual(
            self.client.api_get("/species").json["description"],
            "Updated container",
        )

        # Reserved edit view opens the container's real edit form (which locks it).
        edit_resp = self.manager.get("/species/edit")
        self.assertEqual(edit_resp.status_code, 200)
        self.assertNotIn("Species - edit", edit_resp.text)

        # Literal HTTP_METHOD_PREFIXES segments are reserved, never virtual IDs.
        bogus_verb_resp = self.client.get("/species/GET_application_json_missing")
        self.assertEqual(bogus_verb_resp.status_code, 404)

    def test_visitor_requests_to_virtual_pages_commit_no_database_writes(self):
        before_count = zodb_transaction_count(self.db)
        before_tid = self.db.storage.changes.lastTransaction()
        before_serial = self.container._p_serial

        page_resp = self.client.get("/species/1435")
        api_resp = self.client.api_get("/species/1435")
        another_resp = self.client.api_get("/species/9999")

        self.assertEqual(page_resp.status_code, 200)
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(another_resp.status_code, 200)
        self.assertEqual(zodb_transaction_count(self.db), before_count)
        self.assertEqual(self.db.storage.changes.lastTransaction(), before_tid)
        self.assertEqual(self.container._p_serial, before_serial)
        self.assertEqual(self.container.title, "Species")


class TestFacilityContainerCharacterisation(VirtualPagesHttpBase):
    """Pin today's IED facility container behaviour through HTTP."""

    def setUp(self):
        super().setUp()
        self.facility = create_virtual_container(
            self.portal,
            "facility",
            title="Facility",
            virtual_id_parameter="facilityLocalId",
            sql_query="SELECT * FROM [IED].[latest].[facility]",
            parameters=["facilityLocalId"],
        )
        transaction.commit()

    def _responder(self, call):
        if "5000671" in call.query:
            return [
                {
                    "facilityLocalId": "5000671",
                    "siteInspireID": "DE.SITE.42",
                    "facilityName": "Demo Plant",
                }
            ]
        return []

    def test_existing_facility_injects_site_inspire_id_and_preloads_connector_data(
        self,
    ):
        fake = FakeDiscodata(responder=self._responder)
        with fake:
            response = self.client.api_get(
                "/facility/5000671",
                params={"expand": "connector-data"},
            )

        self.assertEqual(response.status_code, 200)
        body = response.json
        self.assertTrue(body["is_virtual"])
        self.assertEqual(body["virtual_id"], "5000671")
        self.assertEqual(
            body["data_query"],
            [
                {
                    "i": "facilityLocalId",
                    "o": "plone.app.querystring.operation.selection.is",
                    "v": ["5000671"],
                },
                {
                    "i": "siteInspireID",
                    "o": "plone.app.querystring.operation.selection.is",
                    "v": ["DE.SITE.42"],
                },
            ],
        )
        connector_data = body["@components"]["connector-data"]
        self.assertEqual(
            connector_data["data"]["results"],
            {
                "facilityLocalId": ["5000671"],
                "siteInspireID": ["DE.SITE.42"],
                "facilityName": ["Demo Plant"],
            },
        )
        # Preload served by the expander without querying Discodata a second time.
        self.assertEqual(len(fake.calls), 1)

    def test_missing_facility_returns_404_after_discodata_query(self):
        fake = FakeDiscodata(responder=self._responder)
        with fake:
            api_resp = self.client.api_get("/facility/nonexistent-999")
            page_resp = self.client.get("/facility/nonexistent-999")

        self.assertEqual(api_resp.status_code, 404)
        self.assertEqual(page_resp.status_code, 404)
        self.assertGreaterEqual(len(fake.calls), 1)
        self.assertIn("nonexistent-999", fake.queries[0])


class TestSingleNotFoundFlag(VirtualPagesHttpBase):
    """One volatile flag (_v_not_found) drives 404 in traversal, GET service and docs."""

    def setUp(self):
        super().setUp()
        self.container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
        )
        transaction.commit()

    def _register_subscriber(self, handler):
        sm = getGlobalSiteManager()
        sm.registerHandler(handler, (IVirtualPageBuiltEvent,))
        self.addCleanup(sm.unregisterHandler, handler, (IVirtualPageBuiltEvent,))

    def test_subscriber_setting_not_found_flag_returns_404_through_traversal(self):
        @adapter(IVirtualPageBuiltEvent)
        def mark_missing(event):
            if event.container.id == "species" and event.name == "missing-entity":
                event.virtual._v_not_found = True

        self._register_subscriber(mark_missing)

        self.assertEqual(self.client.get("/species/missing-entity").status_code, 404)
        self.assertEqual(
            self.client.api_get("/species/missing-entity").status_code, 404
        )
        self.assertEqual(
            self.client.api_get("/species/missing-entity/@connector-data").status_code,
            404,
        )
        self.assertEqual(
            self.client.api_get("/species/present-entity").status_code, 200
        )

    def test_get_service_returns_404_for_not_found_flag_and_ignores_removed_flag(self):
        request = self.layer["request"]
        virtual = _build_virtual(self.container, "missing-entity", request)
        virtual._v_not_found = True

        service = VirtualPageGet()
        service.context = virtual
        service.request = request
        payload = service.reply()

        self.assertEqual(request.response.getStatus(), 404)
        self.assertEqual(
            payload,
            {"type": "NotFound", "message": "Virtual page not found."},
        )

        # The old unused flag name must no longer trigger 404 in VirtualPageGet.
        request.response.setStatus(200)
        other = _build_virtual(self.container, "still-there", request)
        other._v_virtual_missing = True
        service.context = other
        service.reply()
        self.assertEqual(request.response.getStatus(), 200)

    def test_docs_describe_only_the_single_not_found_flag(self):
        package_root = Path(__file__).resolve().parents[3]
        doc_paths = [
            package_root / "eea" / "virtualpages" / "events.py",
            package_root / "docs" / "subscribers.md",
            package_root / "docs" / "architecture.md",
            package_root / "docs" / "services.md",
            package_root / "FUTURE.md",
        ]
        for path in doc_paths:
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path.relative_to(package_root))):
                self.assertIn("_v_not_found", text)
                self.assertNotIn("_v_virtual_missing", text)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
