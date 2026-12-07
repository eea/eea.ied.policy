"""HTTP tests for the virtual container entity resolver (pattern and known-ID file)."""

import json
import unittest
from unittest.mock import patch

import transaction
from plone.namedfile.file import NamedBlobFile
from ZODB.blob import Blob
from zope.component import adapter, getGlobalSiteManager
from zope.interface import alsoProvides, implementer

from eea.virtualpages.interfaces import (
    IEntityResolver,
    IVirtualPagesContainer,
    Resolution,
)
from eea.virtualpages.testing import (
    FakeDiscodata,
    VirtualPagesHttpBase,
    create_virtual_container,
)


class ICustomResolverContainer(IVirtualPagesContainer):
    """Marker used to verify custom IEntityResolver overrides."""


def _known_ids_file(ids):
    payload = ("\n".join(ids) + "\n").encode("utf-8")
    return NamedBlobFile(
        data=payload,
        filename="known-ids.txt",
        contentType="text/plain",
    )


class TestEntityResolverHttp(VirtualPagesHttpBase):
    """Verify entity resolution through the HTTP seam."""

    def _create_species(self, *, pattern=None, known_ids=None):
        container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_id_pattern=pattern,
            virtual_known_ids=_known_ids_file(known_ids)
            if known_ids is not None
            else None,
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=["id_eunis"],
        )
        transaction.commit()
        return container

    def test_unknown_id_returns_404_with_zero_discodata_calls_for_all_shapes(self):
        self._create_species(known_ids=["1435", "2000"])
        fake = FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Lynx lynx"}])

        with fake:
            page_resp = self.client.get("/species/bogus")
            connector_resp = self.client.get(
                "/species/bogus/@connector-data", accept="application/json"
            )
            api_connector_resp = self.client.api_get("/species/bogus/@connector-data")
            api_resp = self.client.api_get("/species/bogus")

        self.assertEqual(page_resp.status_code, 404)
        self.assertEqual(connector_resp.status_code, 404)
        self.assertEqual(api_connector_resp.status_code, 404)
        self.assertEqual(api_resp.status_code, 404)
        self.assertEqual(fake.calls, [])

    def test_malformed_id_returns_404_without_reading_known_id_file(self):
        self._create_species(pattern=r"\d+", known_ids=["1435", "2000"])

        with patch.object(Blob, "open", side_effect=AssertionError("blob read")):
            page_resp = self.client.get("/species/not-digits")
            api_resp = self.client.api_get("/species/not-digits")
            connector_resp = self.client.api_get("/species/not-digits/@connector-data")

        self.assertEqual(page_resp.status_code, 404)
        self.assertEqual(api_resp.status_code, 404)
        self.assertEqual(connector_resp.status_code, 404)

    def test_known_id_returns_same_response_as_before(self):
        self._create_species(pattern=r"\d+", known_ids=["1435", "2000"])
        fake = FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Lynx lynx"}])

        with fake:
            page_resp = self.client.get("/species/1435")
            api_resp = self.client.api_get("/species/1435")
            connector_resp = self.client.api_get("/species/1435/@connector-data")

        self.assertEqual(page_resp.status_code, 200)
        self.assertIn("Species - 1435", page_resp.text)

        self.assertEqual(api_resp.status_code, 200)
        body = api_resp.json
        self.assertTrue(body["is_virtual"])
        self.assertEqual(body["virtual_id"], "1435")
        self.assertEqual(body["title"], "Species - 1435")
        self.assertEqual(
            body["data_query"],
            [
                {
                    "i": "id_eunis",
                    "o": "plone.app.querystring.operation.selection.is",
                    "v": ["1435"],
                }
            ],
        )

        self.assertEqual(connector_resp.status_code, 200)
        self.assertEqual(
            connector_resp.json["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("1435", fake.queries[0])

    def test_matching_is_exact_and_case_sensitive(self):
        self._create_species(
            pattern=r"[A-Za-z0-9_.-]+",
            known_ids=["EE0010173", "EUNIS2012_B2.2"],
        )

        with FakeDiscodata(
            rows=[{"id_eunis": "EE0010173"}, {"id_eunis": "EUNIS2012_B2.2"}]
        ):
            self.assertEqual(self.client.api_get("/species/EE0010173").status_code, 200)
            self.assertEqual(self.client.api_get("/species/ee0010173").status_code, 404)
            self.assertEqual(self.client.api_get("/species/Ee0010173").status_code, 404)
            self.assertEqual(
                self.client.api_get("/species/EUNIS2012_B2.2").status_code, 200
            )
            self.assertEqual(
                self.client.api_get("/species/eunis2012_b2.2").status_code, 404
            )

    def test_replacing_known_id_file_takes_effect_without_restart(self):
        container = self._create_species(known_ids=["1435"])

        with FakeDiscodata(rows=[{"id_eunis": "1435"}, {"id_eunis": "2000"}]):
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)
            self.assertEqual(self.client.api_get("/species/2000").status_code, 404)

            # Subsequent lookups reuse the in-memory index without reopening the blob.
            with patch.object(Blob, "open", side_effect=AssertionError("blob re-read")):
                self.assertEqual(self.client.api_get("/species/1435").status_code, 200)
                self.assertEqual(self.client.api_get("/species/2000").status_code, 404)

            container.virtual_known_ids = _known_ids_file(["2000"])
            transaction.commit()

            self.assertEqual(self.client.api_get("/species/1435").status_code, 404)
            self.assertEqual(self.client.api_get("/species/2000").status_code, 200)

    def test_ghost_eviction_does_not_rebuild_known_id_index(self):
        container = self._create_species(known_ids=["1435"])

        with FakeDiscodata(rows=[{"id_eunis": "1435"}]):
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)

            container.virtual_known_ids._p_invalidate()
            container.virtual_known_ids._p_deactivate()
            self.db.cacheMinimize()

            with patch.object(Blob, "open", side_effect=AssertionError("blob re-read")):
                self.assertEqual(self.client.api_get("/species/1435").status_code, 200)
                self.assertEqual(self.client.api_get("/species/2000").status_code, 404)

    def test_pattern_only_container_rejects_malformed_and_passes_matching_ids(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_id_pattern=r"\d+",
            sql_query="",
        )
        transaction.commit()

        self.assertEqual(self.client.api_get("/species/not-digits").status_code, 404)
        self.assertEqual(self.client.api_get("/species/1435").status_code, 200)

    def test_unconfigured_container_is_undecided_and_behaves_as_before(self):
        self._create_species()

        self.assertEqual(self.client.get("/species/anything-goes").status_code, 200)
        self.assertEqual(self.client.api_get("/species/anything-goes").status_code, 200)

    def test_visitor_requests_commit_no_database_writes(self):
        self._create_species(pattern=r"\d+", known_ids=["1435", "2000"])
        before_tid = self.db.storage.changes.lastTransaction()

        with FakeDiscodata(rows=[{"id_eunis": "1435"}]):
            self.assertEqual(self.client.get("/species/1435").status_code, 200)
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)
            self.assertEqual(self.client.api_get("/species/9999").status_code, 404)
            self.assertEqual(self.client.api_get("/species/bad-id").status_code, 404)
        self.assertEqual(self.db.storage.changes.lastTransaction(), before_tid)

    def test_new_fields_are_virtual_overrides_for_patch_and_types(self):
        self._create_species(pattern=r"\d+", known_ids=["1435"])

        schema_resp = self.manager.api_get("/species/1435/@types/Document")
        self.assertEqual(schema_resp.status_code, 200)
        properties = json.loads(schema_resp.text)["properties"]
        self.assertNotIn("virtual_id_pattern", properties)
        self.assertNotIn("virtual_known_ids", properties)

        patch_resp = self.manager.patch(
            "/++api++/species/1435",
            accept="application/json",
            json_body={
                "description": "Edited via virtual URL",
                "virtual_id_pattern": "hacked",
                "virtual_known_ids": None,
            },
        )
        self.assertEqual(patch_resp.status_code, 204)

        container_data = self.manager.api_get("/species").json
        self.assertEqual(container_data["description"], "Edited via virtual URL")
        self.assertEqual(container_data["virtual_id_pattern"], r"\d+")
        self.assertIsNotNone(container_data["virtual_known_ids"])

    def test_known_id_file_is_restricted_to_editors(self):
        self._create_species(known_ids=["1435", "2000"])

        anon_container = self.client.api_get("/species")
        self.assertEqual(anon_container.status_code, 200)
        self.assertNotIn("virtual_known_ids", anon_container.json)

        anon_download = self.client.get("/species/@@download/virtual_known_ids")
        self.assertIn(anon_download.status_code, (302, 401, 403, 404))
        self.assertNotIn(b"1435", anon_download.body)

        manager_container = self.manager.api_get("/species")
        self.assertEqual(manager_container.status_code, 200)
        self.assertIsNotNone(manager_container.json["virtual_known_ids"])

        manager_download = self.manager.get("/species/@@download/virtual_known_ids")
        self.assertEqual(manager_download.status_code, 200)
        self.assertEqual(manager_download.body, b"1435\n2000\n")

    def test_custom_entity_resolver_adapter_overrides_default(self):
        @implementer(IEntityResolver)
        @adapter(ICustomResolverContainer)
        class CustomResolver:
            def __init__(self, context):
                self.context = context

            def resolve(self, virtual_id):
                if virtual_id == "allowed":
                    return Resolution.KNOWN
                return Resolution.UNKNOWN

        container = self._create_species()
        alsoProvides(container, ICustomResolverContainer)
        transaction.commit()

        sm = getGlobalSiteManager()
        sm.registerAdapter(CustomResolver, (ICustomResolverContainer,), IEntityResolver)
        self.addCleanup(
            sm.unregisterAdapter,
            CustomResolver,
            (ICustomResolverContainer,),
            IEntityResolver,
        )

        with FakeDiscodata(rows=[{"id_eunis": "allowed"}]):
            self.assertEqual(self.client.api_get("/species/allowed").status_code, 200)
            self.assertEqual(self.client.api_get("/species/denied").status_code, 404)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
