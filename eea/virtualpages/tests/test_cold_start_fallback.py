"""HTTP tests for the cold-start entity-row fallback in traversal."""

import os
import unittest
from unittest.mock import patch

import requests
import transaction
from plone.namedfile.file import NamedBlobFile

from eea.virtualpages.testing import (
    FakeDiscodata,
    FakeDiscodataResponse,
    VirtualPagesHttpBase,
    clear_connector_cache,
    create_virtual_container,
)


def _species_responder(call):
    if "'1435'" in call.query:
        return {"results": [{"id_eunis": "1435", "name": "Lynx lynx"}]}
    return {"results": []}


class TestColdStartFallbackHttp(VirtualPagesHttpBase):
    """Verify cold-start row-query fallback through the real HTTP seam."""

    def setUp(self):
        super().setUp()
        self.container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_id_pattern=r"\d+",
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

    def test_cold_start_row_returns_200_and_no_row_returns_404_with_virtual_id_filter(
        self,
    ):
        with FakeDiscodata(responder=_species_responder) as fake:
            found = self.client.api_get("/species/1435")
            missing = self.client.api_get("/species/9999")
            missing_data = self.client.api_get("/species/9999/@connector-data")

        self.assertEqual(found.status_code, 200)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing_data.status_code, 404)
        self.assertIn("id_eunis = '1435'", fake.queries[0])
        self.assertIn("id_eunis = '9999'", fake.queries[1])

    def test_cold_start_row_is_served_as_preload_without_second_discodata_call(self):
        with FakeDiscodata(responder=_species_responder) as fake:
            expanded = self.client.api_get(
                "/species/1435", params={"expand": "connector-data"}
            )
            self.assertEqual(expanded.status_code, 200)
            self.assertEqual(
                expanded.json["@components"]["connector-data"]["data"]["results"],
                {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
            )
            self.assertEqual(len(fake.calls), 1)
            self.assertIn("id_eunis = '1435'", fake.queries[0])

        clear_connector_cache()
        with FakeDiscodata(responder=_species_responder) as fake:
            endpoint = self.client.api_get("/species/1435/@connector-data")
            self.assertEqual(endpoint.status_code, 200)
            self.assertEqual(
                endpoint.json["data"]["results"],
                {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
            )
            self.assertEqual(len(fake.calls), 1)

    def test_cold_start_timeout_and_error_return_504_502_uncached_and_recover(self):
        outcomes = [
            requests.ReadTimeout("timed out"),
            FakeDiscodataResponse(status_code=500, text="upstream error"),
            {"results": [{"id_eunis": "1435", "name": "Lynx lynx"}]},
        ]

        def responder(call):
            return outcomes.pop(0)

        with (
            FakeDiscodata(responder=responder) as fake,
            patch.dict(os.environ, {"DISCODATA_CIRCUIT_COOLDOWN": "0"}),
        ):
            timed_out = self.client.api_get("/species/1435")
            bad_gateway = self.client.api_get("/species/1435")
            recovered = self.client.api_get(
                "/species/1435", params={"expand": "connector-data"}
            )

        self.assertEqual(timed_out.status_code, 504)
        self.assertEqual(bad_gateway.status_code, 502)
        self.assertEqual(recovered.status_code, 200)
        self.assertEqual(
            recovered.json["@components"]["connector-data"]["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(len(fake.calls), 3)

    def test_cold_start_discodata_errors_answer_returns_502_not_404(self):
        with FakeDiscodata(responder=lambda call: {"errors": ["Invalid column"]}):
            resp = self.client.api_get("/species/1435")

        self.assertEqual(resp.status_code, 502)

    def test_malformed_id_returns_404_with_zero_discodata_calls(self):
        with FakeDiscodata(responder=_species_responder) as fake:
            self.assertEqual(self.client.get("/species/not-digits").status_code, 404)
            self.assertEqual(
                self.client.api_get("/species/not-digits").status_code, 404
            )
            self.assertEqual(
                self.client.api_get("/species/not-digits/@connector-data").status_code,
                404,
            )

        self.assertEqual(fake.calls, [])

    def test_once_known_id_file_exists_fallback_is_not_used(self):
        self.container.virtual_known_ids = NamedBlobFile(
            data=b"1435\n",
            contentType="text/plain",
            filename="species-known-ids.txt",
        )
        transaction.commit()

        with FakeDiscodata(responder=_species_responder) as fake:
            self.assertEqual(self.client.api_get("/species/9999").status_code, 404)
            self.assertEqual(
                self.client.api_get("/species/9999/@connector-data").status_code, 404
            )
            self.assertEqual(fake.calls, [])

        # On a known ID's @connector-data subpath, cold-start check is skipped.
        with FakeDiscodata(responder=_species_responder) as fake:
            resp = self.client.api_get("/species/1435/@connector-data")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(len(fake.calls), 1)

    def test_container_without_id_pattern_keeps_legacy_undecided_behaviour(self):
        create_virtual_container(
            self.portal,
            "legacy",
            title="Legacy",
            virtual_id_parameter="id_eunis",
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        with FakeDiscodata(responder=_species_responder) as fake:
            resp = self.client.api_get("/legacy/9999")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(fake.calls, [])

    def test_visitor_requests_during_cold_start_commit_no_database_writes(self):
        before = self.db.lastTransaction()
        with (
            FakeDiscodata(responder=_species_responder),
            patch.dict(os.environ, {"DISCODATA_CIRCUIT_COOLDOWN": "0"}),
        ):
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)
            self.assertEqual(self.client.api_get("/species/9999").status_code, 404)
            self.assertEqual(
                self.client.api_get("/species/not-digits").status_code, 404
            )

        with (
            FakeDiscodata(responder=lambda call: requests.ReadTimeout("timed out")),
            patch.dict(os.environ, {"DISCODATA_CIRCUIT_COOLDOWN": "0"}),
        ):
            self.assertEqual(self.client.api_get("/species/1435").status_code, 504)

        self.assertEqual(self.db.lastTransaction(), before)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
