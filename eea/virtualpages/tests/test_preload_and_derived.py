"""HTTP tests for known-ID entity-row preload and derived parameters."""

import json
import os
import unittest
from unittest.mock import patch

import requests
import transaction

from eea.virtualpages.testing import (
    FakeDiscodata,
    FakeDiscodataResponse,
    VirtualPagesHttpBase,
    create_virtual_container,
    known_ids_file,
)


class TestPreloadAndDerivedParametersHttp(VirtualPagesHttpBase):
    """Verify entity-row preload, preload scope, and virtual_derived_parameters."""

    def test_known_id_preloads_entity_row_and_expander_serves_without_second_call(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        fake = FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Lynx lynx"}])
        with fake:
            resp = self.client.api_get(
                "/species/1435", params={"expand": "connector-data"}
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json["@components"]["connector-data"]["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("id_eunis = '1435'", fake.queries[0])

    def test_derived_parameters_copied_into_data_query_and_preload_payload(self):
        container = create_virtual_container(
            self.portal,
            "habitats",
            title="Habitats",
            virtual_id_parameter="habitat_unique_id",
            virtual_known_ids=known_ids_file(["ANNEX1_8240"]),
            virtual_derived_parameters=["code_2000", "site_name"],
            sql_query="SELECT * FROM [BISE].[latest].[Habitat_Information]",
            parameters=[],
        )
        container.data_query = [
            {
                "i": "code_2000",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["stale"],
            },
            {
                "i": "year",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["2024"],
            },
        ]
        transaction.commit()

        fake = FakeDiscodata(
            rows=[
                {
                    "habitat_unique_id": "ANNEX1_8240",
                    "code_2000": "8240",
                    "name": "Limestone pavements",
                }
            ]
        )
        with fake:
            resp = self.client.api_get(
                "/habitats/ANNEX1_8240", params={"expand": "connector-data"}
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(fake.calls), 1)
        body = resp.json
        expected_query = [
            {
                "i": "year",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["2024"],
            },
            {
                "i": "habitat_unique_id",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["ANNEX1_8240"],
            },
            {
                "i": "code_2000",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["8240"],
            },
        ]
        self.assertEqual(body["data_query"], expected_query)
        self.assertEqual(
            body["@components"]["connector-data"]["payload"]["data_query"],
            expected_query,
        )
        self.assertEqual(
            body["@components"]["connector-data"]["data"]["results"],
            {
                "habitat_unique_id": ["ANNEX1_8240"],
                "code_2000": ["8240"],
                "name": ["Limestone pavements"],
            },
        )

    def test_known_id_with_no_row_returns_404_and_logs_stale_warning(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        log_cap = self.assertLogs("eea.virtualpages.preload", level="WARNING")
        with FakeDiscodata(rows=[]), log_cap as logs:
            resp = self.client.api_get("/species/1435")

        self.assertEqual(resp.status_code, 404)
        self.assertEqual(len(logs.records), 1)
        msg = logs.records[0].getMessage()
        self.assertIn("/plone/species", msg)
        self.assertIn("1435", msg)
        self.assertIn("known-ID set is stale", msg)

    def test_known_id_discodata_errors_answer_returns_502(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        with FakeDiscodata(responder=lambda call: {"errors": ["Invalid column"]}):
            resp = self.client.api_get("/species/1435")

        self.assertEqual(resp.status_code, 502)

    def test_known_id_discodata_failure_returns_502_504_uncached_and_recovers(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        outcomes = [
            requests.ReadTimeout("timed out"),
            FakeDiscodataResponse(status_code=500, text="boom"),
            {"results": [{"id_eunis": "1435", "name": "Lynx lynx"}]},
        ]
        cooldown = patch.dict(os.environ, {"DISCODATA_CIRCUIT_COOLDOWN": "0"})
        with FakeDiscodata(responder=lambda call: outcomes.pop(0)) as fake, cooldown:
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

    def test_preload_not_stored_on_connector_data_subpath_for_known_and_cold_start(
        self,
    ):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=["region"],
        )
        create_virtual_container(
            self.portal,
            "cold",
            title="Cold",
            virtual_id_parameter="id_eunis",
            virtual_id_pattern=r"\d+",
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=["region"],
        )
        transaction.commit()

        def responder(call):
            if "'9999'" in call.query:
                return {"results": []}
            if "'North'" in call.query:
                return {"results": [{"id_eunis": "1435", "region": "North"}]}
            return {"results": [{"id_eunis": "1435", "region": "All"}]}

        # KNOWN ID: @connector-data skips preload and runs its own filtered/paged query.
        with FakeDiscodata(responder=responder) as known_fake:
            resp = self.client.api_post(
                "/species/1435/@connector-data",
                json_body={"form": {"region": "North", "p": 2, "nrOfHits": 5}},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(known_fake.calls), 1)
        self.assertIn("region = 'North'", known_fake.queries[0])
        self.assertEqual(known_fake.calls[0].data["p"], 2)
        self.assertEqual(known_fake.calls[0].data["nrOfHits"], 5)
        self.assertEqual(
            resp.json["data"]["results"], {"id_eunis": ["1435"], "region": ["North"]}
        )

        # Cold-start UNDECIDED: existence check runs, but preload is not stored so
        # @connector-data still executes its own filtered/paged query.
        with FakeDiscodata(responder=responder) as cold_fake:
            resp = self.client.api_post(
                "/cold/1435/@connector-data",
                json_body={"form": {"region": "North", "p": 2, "nrOfHits": 5}},
            )
            missing = self.client.api_post(
                "/cold/9999/@connector-data",
                json_body={"form": {"region": "North"}},
            )

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(len(cold_fake.calls), 3)
        self.assertNotIn("region", cold_fake.queries[0])
        self.assertIn("region = 'North'", cold_fake.queries[1])
        self.assertEqual(cold_fake.calls[1].data["p"], 2)
        self.assertEqual(
            resp.json["data"]["results"], {"id_eunis": ["1435"], "region": ["North"]}
        )

    def test_stale_derived_filters_dropped_on_connector_data_for_known_and_cold_start(
        self,
    ):
        stale_query = [
            {
                "i": "code_2000",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["stale"],
            }
        ]
        known = create_virtual_container(
            self.portal,
            "habitats",
            title="Habitats",
            virtual_id_parameter="habitat_unique_id",
            virtual_known_ids=known_ids_file(["ANNEX1_8240"]),
            virtual_derived_parameters=["code_2000"],
            sql_query="SELECT * FROM [BISE].[latest].[Habitat_Information]",
            parameters=["code_2000"],
        )
        known.data_query = list(stale_query)
        cold = create_virtual_container(
            self.portal,
            "cold-habitats",
            title="Cold Habitats",
            virtual_id_parameter="habitat_unique_id",
            virtual_id_pattern=r"ANNEX1_\d+",
            virtual_derived_parameters=["code_2000"],
            sql_query="SELECT * FROM [BISE].[latest].[Habitat_Information]",
            parameters=["code_2000"],
        )
        cold.data_query = list(stale_query)
        transaction.commit()

        row = {"habitat_unique_id": "ANNEX1_8240", "code_2000": "8240"}
        with FakeDiscodata(rows=[row]) as fake:
            known_resp = self.client.api_get("/habitats/ANNEX1_8240/@connector-data")
            cold_resp = self.client.api_get(
                "/cold-habitats/ANNEX1_8240/@connector-data"
            )

        self.assertEqual(known_resp.status_code, 200)
        self.assertEqual(cold_resp.status_code, 200)
        self.assertEqual(
            known_resp.json["data"]["results"],
            {"habitat_unique_id": ["ANNEX1_8240"], "code_2000": ["8240"]},
        )
        self.assertEqual(
            cold_resp.json["data"]["results"],
            {"habitat_unique_id": ["ANNEX1_8240"], "code_2000": ["8240"]},
        )
        for sql in fake.queries:
            self.assertNotIn("stale", sql)

    def test_virtual_derived_parameters_is_virtual_override_for_patch_and_types(self):
        create_virtual_container(
            self.portal,
            "habitats",
            title="Habitats",
            virtual_id_parameter="habitat_unique_id",
            virtual_known_ids=known_ids_file(["ANNEX1_8240"]),
            virtual_derived_parameters=["code_2000"],
            sql_query="SELECT * FROM [BISE].[latest].[Habitat_Information]",
        )
        transaction.commit()

        with FakeDiscodata() as fake:
            schema_resp = self.manager.api_get("/habitats/ANNEX1_8240/@types/Document")
            patch_resp = self.manager.patch(
                "/++api++/habitats/ANNEX1_8240",
                accept="application/json",
                json_body={
                    "description": "Updated via virtual URL",
                    "virtual_derived_parameters": ["hacked"],
                },
            )

        self.assertEqual(fake.calls, [])
        self.assertEqual(schema_resp.status_code, 200)
        self.assertNotIn(
            "virtual_derived_parameters",
            json.loads(schema_resp.text)["properties"],
        )
        self.assertEqual(patch_resp.status_code, 204)
        container_data = self.manager.api_get("/habitats").json
        self.assertEqual(container_data["description"], "Updated via virtual URL")
        self.assertEqual(container_data["virtual_derived_parameters"], ["code_2000"])

    def test_visitor_requests_with_preload_and_derived_commit_no_database_writes(self):
        create_virtual_container(
            self.portal,
            "habitats",
            title="Habitats",
            virtual_id_parameter="habitat_unique_id",
            virtual_known_ids=known_ids_file(["ANNEX1_8240"]),
            virtual_derived_parameters=["code_2000"],
            sql_query="SELECT * FROM [BISE].[latest].[Habitat_Information]",
        )
        transaction.commit()

        before = self.db.lastTransaction()
        with FakeDiscodata(
            rows=[{"habitat_unique_id": "ANNEX1_8240", "code_2000": "8240"}]
        ):
            self.assertEqual(
                self.client.api_get(
                    "/habitats/ANNEX1_8240", params={"expand": "connector-data"}
                ).status_code,
                200,
            )

        self.assertEqual(self.db.lastTransaction(), before)

    def test_etag_changes_when_preloaded_upstream_row_changes(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        with FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Lynx lynx"}]):
            first = self.client.api_get("/species/1435")
            etag1 = first.headers["ETag"]
            not_modified = self.client.request(
                "GET",
                "/++api++/species/1435",
                accept="application/json",
                headers={"If-None-Match": etag1},
            )

        self.assertEqual(first.status_code, 200)
        self.assertEqual(not_modified.status_code, 304)
        self.assertEqual(not_modified.headers.get("ETag"), etag1)

        with FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Eurasian lynx"}]):
            updated = self.client.request(
                "GET",
                "/++api++/species/1435",
                accept="application/json",
                headers={"If-None-Match": etag1},
            )

        self.assertEqual(updated.status_code, 200)
        self.assertNotEqual(updated.headers["ETag"], etag1)
        self.assertEqual(
            updated.json["@components"]["connector-data"]["data"]["results"]["name"],
            ["Eurasian lynx"],
        )

    def test_extra_path_segment_skips_preload_while_query_string_still_preloads(self):
        create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            virtual_known_ids=known_ids_file(["1435"]),
            sql_query="SELECT * FROM [BISE].[latest].[species]",
            parameters=[],
        )
        transaction.commit()

        with FakeDiscodata(rows=[{"id_eunis": "1435", "name": "Lynx lynx"}]) as fake:
            subpath_resp = self.client.get("/species/1435/wp-login.php")
            api_subpath_resp = self.client.api_get("/species/1435/wp-login.php")
            self.assertEqual(subpath_resp.status_code, 404)
            self.assertEqual(api_subpath_resp.status_code, 404)
            self.assertEqual(fake.calls, [])

            with_qs = self.client.api_get("/species/1435", params={"x": "y"})
            self.assertEqual(with_qs.status_code, 200)
            self.assertEqual(
                with_qs.json["@components"]["connector-data"]["data"]["results"][
                    "name"
                ],
                ["Lynx lynx"],
            )
            self.assertEqual(len(fake.calls), 1)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
