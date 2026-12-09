"""HTTP tests for stored filters and auto-expanded connector-data on virtual containers."""

import unittest

import transaction
from plone.namedfile.file import NamedBlobFile

from eea.virtualpages.testing import (
    FakeDiscodata,
    VirtualPagesHttpBase,
    create_virtual_container,
    known_ids_file,
)

BOOKS_CSV = (
    b"book_id,language,genre,title\n"
    b"BK0001,English,Romance,Pride and Prejudice\n"
    b"BK0002,French,Romance,Madame Bovary\n"
    b"BK0007,English,Adventure,Moby-Dick\n"
    b"BK0008,English,Romance,Emma\n"
)

BOOKS_ROWS = (
    {
        "book_id": "BK0001",
        "language": "English",
        "genre": "Romance",
        "title": "Pride and Prejudice",
    },
    {
        "book_id": "BK0002",
        "language": "French",
        "genre": "Romance",
        "title": "Madame Bovary",
    },
    {
        "book_id": "BK0007",
        "language": "English",
        "genre": "Adventure",
        "title": "Moby-Dick",
    },
    {
        "book_id": "BK0008",
        "language": "English",
        "genre": "Romance",
        "title": "Emma",
    },
)


def _qrow(index, value):
    return {
        "i": index,
        "o": "plone.app.querystring.operation.selection.is",
        "v": [value],
    }


def _books_responder(call):
    sql = call.query
    rows = list(BOOKS_ROWS)
    for col in ("book_id", "language", "genre"):
        for val in (
            "BK0001",
            "BK0002",
            "BK0007",
            "BK0008",
            "English",
            "French",
            "Romance",
            "Adventure",
        ):
            if f"{col} = '{val}'" in sql:
                rows = [r for r in rows if r[col] == val]
    return {"results": rows}


class TestStoredFiltersAndAutoExpandHttp(VirtualPagesHttpBase):
    """Verify stored filter merge table, auto-expand guard, and payload hash match."""

    def _post_data(self, path, data_query=None):
        body = {} if data_query is None else {"data_query": data_query}
        return self.client.request(
            "POST",
            f"/++api++{path}",
            accept="application/json",
            json_body=body,
        )

    def _create_csv_books(self, container_id="books", stored_query=None):
        container = create_virtual_container(
            self.portal,
            container_id,
            title="Books",
            virtual_id_parameter="book_id",
            virtual_id_pattern=r"BK\d{4}",
            file=NamedBlobFile(
                data=BOOKS_CSV, contentType="text/csv", filename="books.csv"
            ),
        )
        if stored_query is not None:
            container.data_query = list(stored_query)
        transaction.commit()
        return container

    def _create_discodata_books(self, container_id="books", stored_query=None):
        container = create_virtual_container(
            self.portal,
            container_id,
            title="Books",
            virtual_id_parameter="book_id",
            virtual_id_pattern=r"BK\d{4}",
            virtual_known_ids=known_ids_file(["BK0001", "BK0002", "BK0007", "BK0008"]),
            sql_query="SELECT * FROM [BISE].[latest].[books]",
            parameters=["language", "genre"],
        )
        if stored_query is not None:
            container.data_query = list(stored_query)
        transaction.commit()
        return container

    def test_csv_six_table_cells_auto_expand_and_payload_consistency(self):
        stored = [_qrow("book_id", "BK0001"), _qrow("language", "English")]
        self._create_csv_books(stored_query=stored)

        # Six table cells: container endpoint vs virtual page endpoint.
        c_bare = self.client.api_get("/books/@connector-data")
        c_romance = self._post_data(
            "/books/@connector-data", [_qrow("genre", "Romance")]
        )
        c_bk0007 = self._post_data(
            "/books/@connector-data", [_qrow("book_id", "BK0007")]
        )
        v_bare = self.client.api_get("/books/BK0001/@connector-data")
        v_romance = self._post_data(
            "/books/BK0001/@connector-data", [_qrow("genre", "Romance")]
        )
        v_adventure = self._post_data(
            "/books/BK0001/@connector-data", [_qrow("genre", "Adventure")]
        )
        v_bk0007 = self._post_data(
            "/books/BK0001/@connector-data", [_qrow("book_id", "BK0007")]
        )

        self.assertEqual(
            c_bare.json["data"]["results"]["book_id"], ["BK0001", "BK0007", "BK0008"]
        )
        self.assertEqual(
            c_romance.json["data"]["results"]["book_id"], ["BK0001", "BK0008"]
        )
        self.assertEqual(c_bk0007.json["data"]["results"]["book_id"], ["BK0007"])
        self.assertEqual(v_bare.json["data"]["results"]["book_id"], ["BK0001"])
        self.assertEqual(v_romance.json["data"]["results"]["book_id"], ["BK0001"])
        self.assertEqual(v_adventure.json["data"]["results"], {})
        self.assertEqual(v_bk0007.json["data"]["results"]["book_id"], ["BK0001"])

        # Replacing stored preset works on endpoints.
        c_french = self._post_data(
            "/books/@connector-data", [_qrow("language", "French")]
        )
        self.assertEqual(c_french.json["data"]["results"]["book_id"], ["BK0002"])

        # Container page and virtual page auto-expand without ?expand=connector-data.
        c_page = self.client.api_get("/books").json
        v_page = self.client.api_get("/books/BK0001").json
        c_comp = c_page["@components"]["connector-data"]
        v_comp = v_page["@components"]["connector-data"]
        self.assertEqual(c_comp["data"]["results"]["book_id"], ["BK0001"])
        self.assertEqual(v_comp["data"]["results"]["book_id"], ["BK0001"])

        # Block POST with each page's own data_query matches payload and data.
        c_block = self._post_data("/books/@connector-data", c_page["data_query"]).json
        v_block = self._post_data(
            "/books/BK0001/@connector-data", v_page["data_query"]
        ).json
        self.assertEqual(c_block["payload"], c_comp["payload"])
        self.assertEqual(c_block["data"], c_comp["data"])
        self.assertEqual(v_block["payload"], v_comp["payload"])
        self.assertEqual(v_block["data"], v_comp["data"])

    def test_discodata_six_table_cells_auto_expand_and_payload_consistency(self):
        stored = [_qrow("book_id", "BK0001"), _qrow("language", "English")]
        self._create_discodata_books(stored_query=stored)
        fake = FakeDiscodata(responder=_books_responder)

        with fake:
            c_bare = self.client.api_get("/books/@connector-data")
            c_romance = self._post_data(
                "/books/@connector-data", [_qrow("genre", "Romance")]
            )
            c_bk0007 = self._post_data(
                "/books/@connector-data", [_qrow("book_id", "BK0007")]
            )
            v_bare = self.client.api_get("/books/BK0001/@connector-data")
            v_romance = self._post_data(
                "/books/BK0001/@connector-data", [_qrow("genre", "Romance")]
            )
            v_bk0007 = self._post_data(
                "/books/BK0001/@connector-data", [_qrow("book_id", "BK0007")]
            )

        self.assertEqual(
            c_bare.json["data"]["results"]["book_id"], ["BK0001", "BK0007", "BK0008"]
        )
        self.assertNotIn("book_id", fake.queries[0])
        self.assertIn("language = 'English'", fake.queries[0])

        self.assertEqual(
            c_romance.json["data"]["results"]["book_id"], ["BK0001", "BK0008"]
        )
        self.assertNotIn("book_id", fake.queries[1])
        self.assertIn("language = 'English'", fake.queries[1])
        self.assertIn("genre = 'Romance'", fake.queries[1])

        self.assertEqual(c_bk0007.json["data"]["results"]["book_id"], ["BK0007"])
        self.assertIn("book_id = 'BK0007'", fake.queries[2])
        self.assertIn("language = 'English'", fake.queries[2])

        self.assertEqual(v_bare.json["data"]["results"]["book_id"], ["BK0001"])
        self.assertIn("book_id = 'BK0001'", fake.queries[3])
        self.assertIn("language = 'English'", fake.queries[3])

        self.assertEqual(v_romance.json["data"]["results"]["book_id"], ["BK0001"])
        self.assertIn("book_id = 'BK0001'", fake.queries[4])
        self.assertIn("language = 'English'", fake.queries[4])
        self.assertIn("genre = 'Romance'", fake.queries[4])

        # v_bk0007 pins BK0001 and hits v_bare's cache entry.
        self.assertEqual(v_bk0007.json["data"], v_bare.json["data"])
        self.assertEqual(len(fake.calls), 5)

        # Container page and virtual page auto-expand without ?expand=connector-data,
        # and a block POST with each page's data_query matches payload and data.
        with FakeDiscodata(responder=_books_responder) as page_fake:
            c_page = self.client.api_get("/books").json
            v_page = self.client.api_get("/books/BK0001").json
            c_block = self._post_data(
                "/books/@connector-data", c_page["data_query"]
            ).json
            v_block = self._post_data(
                "/books/BK0001/@connector-data", v_page["data_query"]
            ).json

        c_comp = c_page["@components"]["connector-data"]
        v_comp = v_page["@components"]["connector-data"]
        self.assertEqual(c_comp["data"]["results"]["book_id"], ["BK0001"])
        self.assertEqual(v_comp["data"]["results"]["book_id"], ["BK0001"])
        self.assertEqual(c_block["payload"], c_comp["payload"])
        self.assertEqual(c_block["data"], c_comp["data"])
        self.assertEqual(v_block["payload"], v_comp["payload"])
        self.assertEqual(v_block["data"], v_comp["data"])
        # 1 query for container page (c_block hits its cache) + 1 for virtual page
        # (v_block hits its cache).
        self.assertEqual(len(page_fake.calls), 2)
        for sql in page_fake.queries:
            self.assertIn("book_id = 'BK0001'", sql)
            self.assertIn("language = 'English'", sql)

    def test_discodata_container_without_id_default_is_not_auto_expanded(self):
        self._create_discodata_books(
            container_id="unguarded",
            stored_query=[_qrow("language", "English")],
        )
        fake = FakeDiscodata(responder=_books_responder)

        with fake:
            page = self.client.api_get("/unguarded").json
            expanded = self.client.api_get(
                "/unguarded", params={"expand": "connector-data"}
            ).json

        self.assertNotIn("data", page["@components"]["connector-data"])
        self.assertEqual(
            expanded["@components"]["connector-data"]["data"]["results"]["book_id"],
            ["BK0001", "BK0007", "BK0008"],
        )
        self.assertEqual(len(fake.calls), 1)

    def test_non_virtual_connector_page_is_not_auto_expanded_and_keeps_replace_rule(
        self,
    ):
        plain = create_virtual_container(
            self.portal,
            "plain-books",
            title="Plain Books",
            virtual_pages_enabled=False,
            virtual_id_parameter=None,
            file=NamedBlobFile(
                data=BOOKS_CSV, contentType="text/csv", filename="books.csv"
            ),
        )
        plain.data_query = [_qrow("language", "English")]
        transaction.commit()

        page = self.client.api_get("/plain-books").json
        self.assertNotIn("data", page["@components"]["connector-data"])

        # Request filter replaces stored language=English rather than merging.
        romance = self._post_data(
            "/plain-books/@connector-data", [_qrow("genre", "Romance")]
        ).json
        self.assertEqual(
            romance["data"]["results"]["book_id"], ["BK0001", "BK0002", "BK0008"]
        )


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
