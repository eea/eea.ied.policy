"""HTTP tests for implicit virtual ID parameter handling in eea.api.dataconnector."""

import unittest

import transaction

from eea.virtualpages.testing import (
    FakeDiscodata,
    VirtualPagesHttpBase,
    create_virtual_container,
)


class TestImplicitVirtualIdParameterHttp(VirtualPagesHttpBase):
    """Verify implicit virtual_id_parameter behaviour through the HTTP seam."""

    def _species_responder(self, call):
        if "'1435'" in call.query:
            return [{"id_eunis": "1435", "name": "Lynx lynx"}]
        if "'2000'" in call.query:
            return [{"id_eunis": "2000", "name": "Canis lupus"}]
        return [
            {"id_eunis": "1435", "name": "Lynx lynx"},
            {"id_eunis": "2000", "name": "Canis lupus"},
        ]

    def _create_species(self, *, sql_query=None, parameters=None):
        container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            sql_query=sql_query or "SELECT * FROM [BISE].[latest].[species]",
            parameters=parameters if parameters is not None else [],
        )
        transaction.commit()
        return container

    def test_undeclared_virtual_id_filters_discodata_sql(self):
        self._create_species(parameters=[])
        fake = FakeDiscodata(responder=self._species_responder)

        with fake:
            response = self.client.api_get("/species/1435/@connector-data")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("id_eunis = '1435'", fake.queries[0])

    def test_different_virtual_ids_use_separate_cache_entries(self):
        self._create_species(parameters=[])
        fake = FakeDiscodata(responder=self._species_responder)

        with fake:
            first = self.client.api_get("/species/1435/@connector-data")
            second = self.client.api_get("/species/2000/@connector-data")
            repeat_first = self.client.api_get("/species/1435/@connector-data")
            container_a = self.client.api_get(
                "/species/@connector-data", params={"id_eunis": "1435"}
            )
            container_b = self.client.api_get(
                "/species/@connector-data", params={"id_eunis": "2000"}
            )

        self.assertEqual(
            first.json["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(
            second.json["data"]["results"],
            {"id_eunis": ["2000"], "name": ["Canis lupus"]},
        )
        self.assertEqual(repeat_first.json["data"], first.json["data"])
        self.assertEqual(
            container_a.json["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"]},
        )
        self.assertEqual(
            container_b.json["data"]["results"],
            {"id_eunis": ["2000"], "name": ["Canis lupus"]},
        )
        self.assertEqual(len(fake.calls), 4)

    def test_explicit_table_qualified_declaration_wins(self):
        self._create_species(
            sql_query="SELECT s.* FROM [BISE].[latest].[species] s",
            parameters=["s*id_eunis"],
        )
        fake = FakeDiscodata(responder=self._species_responder)

        with fake:
            response = self.client.api_get("/species/1435/@connector-data")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("s.id_eunis = '1435'", fake.queries[0])

    def test_virtual_id_is_pinned_across_post_body_filters_and_id_overrides(self):
        self._create_species(parameters=["country"])

        def _responder(call):
            sql = call.data.get("query", "")
            rows = [
                {"id_eunis": "1435", "name": "Lynx lynx", "country": "DE"},
                {"id_eunis": "2000", "name": "Canis lupus", "country": "FR"},
            ]
            if "'1435'" in sql:
                rows = [r for r in rows if r["id_eunis"] == "1435"]
            elif "'2000'" in sql:
                rows = [r for r in rows if r["id_eunis"] == "2000"]
            if "'DE'" in sql:
                rows = [r for r in rows if r["country"] == "DE"]
            elif "'FR'" in sql:
                rows = [r for r in rows if r["country"] == "FR"]
            return {"results": rows}

        fake = FakeDiscodata(responder=_responder)

        with fake:
            matching = self.client.request(
                "POST",
                "/++api++/species/1435/@connector-data",
                accept="application/json",
                json_body={
                    "data_query": [
                        {
                            "i": "country",
                            "o": "plone.app.querystring.operation.string.is",
                            "v": "DE",
                        }
                    ]
                },
            )
            non_matching = self.client.request(
                "POST",
                "/++api++/species/1435/@connector-data",
                accept="application/json",
                json_body={
                    "data_query": [
                        {
                            "i": "country",
                            "o": "plone.app.querystring.operation.string.is",
                            "v": "FR",
                        }
                    ]
                },
            )
            other_id = self.client.request(
                "POST",
                "/++api++/species/1435/@connector-data",
                accept="application/json",
                json_body={
                    "data_query": [
                        {
                            "i": "id_eunis",
                            "o": "plone.app.querystring.operation.string.is",
                            "v": "2000",
                        }
                    ]
                },
            )
            empty_body = self.client.request(
                "POST",
                "/++api++/species/1435/@connector-data",
                accept="application/json",
                json_body={},
            )

        self.assertEqual(matching.status_code, 200)
        self.assertEqual(
            matching.json["data"]["results"],
            {"id_eunis": ["1435"], "name": ["Lynx lynx"], "country": ["DE"]},
        )
        self.assertEqual(non_matching.status_code, 200)
        self.assertEqual(non_matching.json["data"]["results"], {})
        self.assertEqual(other_id.status_code, 200)
        self.assertEqual(
            other_id.json["data"]["results"], matching.json["data"]["results"]
        )
        self.assertEqual(empty_body.status_code, 200)
        self.assertEqual(
            empty_body.json["data"]["results"], matching.json["data"]["results"]
        )
        for sql in fake.queries:
            self.assertIn("id_eunis = '1435'", sql)

    def test_unexpanded_container_get_omits_connector_data_placeholder(self):
        self._create_species(parameters=[])
        fake = FakeDiscodata(responder=self._species_responder)

        with fake:
            unexpanded = self.client.api_get("/species")
            expanded = self.client.api_get(
                "/species", params={"expand": "connector-data"}
            )

        self.assertEqual(unexpanded.status_code, 200)
        self.assertNotIn("data", unexpanded.json["@components"]["connector-data"])
        self.assertEqual(expanded.status_code, 200)
        self.assertEqual(
            expanded.json["@components"]["connector-data"]["data"]["results"],
            {"id_eunis": ["1435", "2000"], "name": ["Lynx lynx", "Canis lupus"]},
        )
        self.assertEqual(len(fake.calls), 1)

    def test_container_itself_keeps_virtual_id_optional(self):
        self._create_species(parameters=[])
        fake = FakeDiscodata(responder=self._species_responder)

        with fake:
            response = self.client.api_get("/species/@connector-data")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json["data"]["results"],
            {"id_eunis": ["1435", "2000"], "name": ["Lynx lynx", "Canis lupus"]},
        )
        self.assertEqual(len(fake.calls), 1)
        self.assertNotIn("WHERE", fake.queries[0])


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
