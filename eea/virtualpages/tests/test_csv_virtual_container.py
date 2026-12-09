"""HTTP tests for CSV-backed virtual containers."""

import unittest
from unittest.mock import patch

import transaction
from plone.namedfile.file import NamedBlobFile
from ZODB.blob import Blob

from eea.virtualpages.testing import (
    VirtualPagesHttpBase,
    create_virtual_container,
)

BOOKS_CSV = (
    b"book_id,title,author,genre\n"
    b"BK0001,Pride and Prejudice,Jane Austen,Romance\n"
    b"BK0002,Moby-Dick,Herman Melville,Adventure\n"
)

BOOKS_CSV_UPDATED = (
    b"book_id,title,author,genre\n"
    b"BK0002,Moby-Dick,Herman Melville,Adventure\n"
    b"BK0003,Frankenstein,Mary Shelley,Gothic\n"
)


def _csv_file(data, filename="books.csv"):
    return NamedBlobFile(data=data, contentType="text/csv", filename=filename)


def _known_ids_file(ids):
    return NamedBlobFile(
        data=("\n".join(ids) + "\n").encode("utf-8"),
        contentType="text/plain",
        filename="known-ids.txt",
    )


class TestCsvVirtualContainerHttp(VirtualPagesHttpBase):
    """Verify entity resolution, preload, and guards on CSV-backed containers."""

    def _create_books(
        self,
        *,
        container_id="books",
        pattern=r"BK\d{4}",
        param="book_id",
        csv_bytes=BOOKS_CSV,
        known_ids=None,
        derived=None,
    ):
        container = create_virtual_container(
            self.portal,
            container_id,
            title="Books",
            virtual_id_parameter=param,
            virtual_id_pattern=pattern,
            virtual_known_ids=_known_ids_file(known_ids)
            if known_ids is not None
            else None,
            virtual_derived_parameters=derived,
            file=_csv_file(csv_bytes),
        )
        transaction.commit()
        return container

    def test_csv_known_unknown_and_malformed_ids_across_all_shapes(self):
        # Known-ID file on a CSV container must be ignored in favour of the CSV.
        self._create_books(pattern=r"[A-Za-z0-9]+", known_ids=["BK0099"])

        self.assertEqual(self.client.get("/books/BK0001").status_code, 200)
        self.assertEqual(self.client.api_get("/books/BK0001").status_code, 200)
        data_resp = self.client.api_get("/books/BK0001/@connector-data")
        self.assertEqual(data_resp.status_code, 200)
        self.assertEqual(
            data_resp.json["data"]["results"],
            {
                "book_id": ["BK0001"],
                "title": ["Pride and Prejudice"],
                "author": ["Jane Austen"],
                "genre": ["Romance"],
            },
        )

        # Missing from CSV (even though present in virtual_known_ids) and wrong case.
        for path in (
            "/books/BK0099",
            "/++api++/books/BK0099",
            "/++api++/books/BK0099/@connector-data",
            "/++api++/books/bk0001",
        ):
            self.assertEqual(self.client.get(path).status_code, 404)

        # Malformed ID rejected by pattern without reading the CSV blob.
        with patch.object(Blob, "open", side_effect=AssertionError("blob read")):
            self.assertEqual(self.client.get("/books/bad-id").status_code, 404)
            self.assertEqual(self.client.api_get("/books/bad-id").status_code, 404)
            self.assertEqual(
                self.client.api_get("/books/bad-id/@connector-data").status_code, 404
            )

    def test_csv_known_id_preloads_row_and_applies_derived_parameters(self):
        container = self._create_books(derived=["genre", "author"])
        container.data_query = [
            {
                "i": "genre",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["Stale"],
            }
        ]
        transaction.commit()

        resp = self.client.api_get("/books/BK0001", params={"expand": "connector-data"})

        self.assertEqual(resp.status_code, 200)
        body = resp.json
        expected_query = [
            {
                "i": "book_id",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["BK0001"],
            },
            {
                "i": "genre",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["Romance"],
            },
            {
                "i": "author",
                "o": "plone.app.querystring.operation.selection.is",
                "v": ["Jane Austen"],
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
                "book_id": ["BK0001"],
                "title": ["Pride and Prejudice"],
                "author": ["Jane Austen"],
                "genre": ["Romance"],
            },
        )

    def test_csv_index_reused_across_requests_and_rebuilt_when_csv_replaced(self):
        container = self._create_books()

        self.assertEqual(self.client.api_get("/books/BK0001").status_code, 200)
        self.assertEqual(self.client.api_get("/books/BK0099").status_code, 404)

        container.file._p_invalidate()
        container.file._p_deactivate()
        self.db.cacheMinimize()

        with patch.object(Blob, "open", side_effect=AssertionError("blob re-read")):
            self.assertEqual(self.client.api_get("/books/BK0001").status_code, 200)
            self.assertEqual(self.client.api_get("/books/BK0099").status_code, 404)

        container.file = _csv_file(BOOKS_CSV_UPDATED, filename="books-v2.csv")
        transaction.commit()

        self.assertEqual(self.client.api_get("/books/BK0001").status_code, 404)
        updated = self.client.api_get(
            "/books/BK0003", params={"expand": "connector-data"}
        )
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(
            updated.json["@components"]["connector-data"]["data"]["results"]["title"],
            ["Frankenstein"],
        )

    def test_csv_missing_id_column_treats_all_ids_as_unknown_and_warns_once(self):
        self._create_books(param="missing_col")

        with self.assertLogs("eea.virtualpages.resolver", level="WARNING") as logs:
            self.assertEqual(self.client.api_get("/books/BK0001").status_code, 404)
            self.assertEqual(self.client.api_get("/books/BK0002").status_code, 404)

        self.assertEqual(len(logs.records), 1)
        msg = logs.records[0].getMessage()
        self.assertIn("/plone/books", msg)
        self.assertIn("missing_col", msg)

    def test_csv_container_without_pattern_keeps_legacy_behaviour(self):
        self._create_books(pattern=None)

        self.assertEqual(self.client.api_get("/books/BK9999").status_code, 200)

    def test_refresh_and_status_on_csv_container_return_400(self):
        self._create_books()

        refresh_resp = self.manager.api_post("/books/@virtual-ids-refresh")
        status_resp = self.manager.api_get("/books/@virtual-ids-status")

        self.assertEqual(refresh_resp.status_code, 400)
        self.assertIn("CSV", refresh_resp.json["error"]["message"])
        self.assertEqual(status_resp.status_code, 400)
        self.assertIn("CSV", status_resp.json["error"]["message"])

    def test_csv_visitor_requests_commit_no_database_writes(self):
        self._create_books(derived=["genre"])
        before = self.db.lastTransaction()

        self.assertEqual(
            self.client.api_get(
                "/books/BK0001", params={"expand": "connector-data"}
            ).status_code,
            200,
        )
        self.assertEqual(self.client.api_get("/books/BK0099").status_code, 404)
        self.assertEqual(self.client.api_get("/books/bad-id").status_code, 404)

        self.assertEqual(self.db.lastTransaction(), before)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
