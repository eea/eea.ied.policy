"""HTTP tests for @virtual-ids-status and periodic resolver counters."""

import unittest
from unittest.mock import patch

import requests
import transaction
from plone.namedfile.file import NamedBlobFile
from ZODB.blob import Blob

from eea.virtualpages import counters
from eea.virtualpages.testing import (
    FakeDiscodata,
    PloneTestClient,
    VirtualPagesHttpBase,
    create_virtual_container,
)


class TestVirtualIdsStatusAndCountersHttp(VirtualPagesHttpBase):
    """Verify @virtual-ids-status and resolver log counters over HTTP."""

    def setUp(self):
        super().setUp()
        self.container = create_virtual_container(
            self.portal,
            "species",
            title="Species",
            virtual_id_parameter="id_eunis",
            sql_query="SELECT * FROM [BISE].[DB_VERSION].[species]",
        )
        acl = self.portal.acl_users
        acl.userFolderAddUser("editor", "editor-pw", ["Editor"], [])
        acl.userFolderAddUser("refresh-bot", "bot-pw", ["Site Administrator"], [])
        acl.userFolderAddUser("member", "member-pw", ["Member"], [])
        transaction.commit()

        self.editor = PloneTestClient(
            self.app, portal_id=self.portal.getId(), auth=("editor", "editor-pw")
        )
        self.service_account = PloneTestClient(
            self.app, portal_id=self.portal.getId(), auth=("refresh-bot", "bot-pw")
        )
        self.member = PloneTestClient(
            self.app, portal_id=self.portal.getId(), auth=("member", "member-pw")
        )

    def test_status_on_unconfigured_container_is_read_only_with_null_defaults(self):
        before = self.db.lastTransaction()
        resp = self.editor.api_get("/species/@virtual-ids-status")
        after = self.db.lastTransaction()

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(
            resp.json,
            {
                "configured": False,
                "id_pattern": None,
                "known_id_file_size": None,
                "id_count": None,
                "last_success_at": None,
                "last_success_count": None,
                "last_failure_at": None,
                "last_failure_reason": None,
            },
        )
        self.assertEqual(after, before)

    def test_status_after_successful_refresh_shows_count_file_size_and_time(self):
        self.container.virtual_id_pattern = r"\d+"
        transaction.commit()

        rows = [{"id_eunis": "1435"}, {"id_eunis": "2000"}, {"id_eunis": "3000"}]
        with FakeDiscodata(rows=rows):
            refresh = self.editor.api_post("/species/@virtual-ids-refresh")
        self.assertEqual(refresh.status_code, 200)

        for client in (self.editor, self.service_account):
            resp = client.api_get("/species/@virtual-ids-status")
            self.assertEqual(resp.status_code, 200)
            body = resp.json
            self.assertTrue(body["configured"])
            self.assertEqual(body["id_pattern"], r"\d+")
            self.assertEqual(body["id_count"], 3)
            self.assertEqual(body["known_id_file_size"], len(b"1435\n2000\n3000\n"))
            self.assertEqual(body["last_success_count"], 3)
            self.assertTrue(body["last_success_at"])
            self.assertIsNone(body["last_failure_at"])
            self.assertIsNone(body["last_failure_reason"])

    def test_status_counts_hand_uploaded_known_id_file(self):
        self.container.virtual_known_ids = NamedBlobFile(
            data=b"1435\n2000\n",
            contentType="text/plain",
            filename="species-known-ids.txt",
        )
        transaction.commit()

        resp = self.editor.api_get("/species/@virtual-ids-status")
        self.assertEqual(resp.status_code, 200)
        body = resp.json
        self.assertTrue(body["configured"])
        self.assertEqual(body["id_count"], 2)
        self.assertEqual(body["known_id_file_size"], len(b"1435\n2000\n"))
        self.assertIsNone(body["last_success_at"])
        self.assertIsNone(body["last_success_count"])

    def test_status_after_failed_refresh_keeps_last_success_and_records_failure(self):
        with FakeDiscodata(rows=[{"id_eunis": "1435"}, {"id_eunis": "2000"}]):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )
        ok_status = self.editor.api_get("/species/@virtual-ids-status").json

        with FakeDiscodata(responder=lambda call: requests.ReadTimeout("timed out")):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 504
            )

        resp = self.editor.api_get("/species/@virtual-ids-status")
        self.assertEqual(resp.status_code, 200)
        body = resp.json
        self.assertEqual(body["id_count"], 2)
        self.assertEqual(body["last_success_count"], 2)
        self.assertEqual(body["last_success_at"], ok_status["last_success_at"])
        self.assertTrue(body["last_failure_at"])
        self.assertIn("timeout", body["last_failure_reason"].lower())

    def test_anonymous_and_member_cannot_read_status(self):
        self.assertEqual(
            self.client.api_get("/species/@virtual-ids-status").status_code, 401
        )
        self.assertIn(
            self.member.api_get("/species/@virtual-ids-status").status_code, (401, 403)
        )

    def test_status_on_virtual_page_returns_405(self):
        resp = self.editor.api_get("/species/1435/@virtual-ids-status")
        self.assertEqual(resp.status_code, 405)
        self.assertEqual(resp.headers.get("Allow"), "GET")

    def test_status_survives_unreadable_known_id_file_and_keeps_failure(self):
        with FakeDiscodata(rows=[{"id_eunis": "1435"}]):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )
        with FakeDiscodata(responder=lambda call: requests.ReadTimeout("timed out")):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 504
            )

        blob_err = patch.object(Blob, "open", side_effect=OSError("blob missing"))
        log_cap = self.assertLogs("eea.virtualpages.status", level="WARNING")
        with blob_err, log_cap:
            resp = self.editor.api_get("/species/@virtual-ids-status")

        self.assertEqual(resp.status_code, 200)
        body = resp.json
        self.assertTrue(body["configured"])
        self.assertIsNone(body["id_count"])
        self.assertIsNone(body["known_id_file_size"])
        self.assertTrue(body["last_failure_at"])
        self.assertIn("timeout", body["last_failure_reason"].lower())

    def test_periodic_counters_log_known_unknown_malformed_and_undecided_and_reset(
        self,
    ):
        self.container.virtual_id_pattern = r"\d+"
        self.container.virtual_known_ids = NamedBlobFile(
            data=b"1435\n2000\n",
            contentType="text/plain",
            filename="species-known-ids.txt",
        )
        create_virtual_container(
            self.portal,
            "unconfigured",
            title="Unconfigured",
            virtual_id_parameter="id_eunis",
        )
        transaction.commit()

        no_logs = self.assertNoLogs("eea.virtualpages.counters", level="INFO")
        with FakeDiscodata(rows=[{"id_eunis": "1435"}]), no_logs:
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)
            self.assertEqual(self.client.api_get("/species/9999").status_code, 404)
            self.assertEqual(
                self.client.api_get("/species/not-a-number").status_code, 404
            )

        zero_interval = patch.object(counters, "LOG_INTERVAL", 0.0)
        log_cap = self.assertLogs("eea.virtualpages.counters", level="INFO")
        with FakeDiscodata(), zero_interval, log_cap as logs:
            self.assertEqual(self.client.api_get("/unconfigured/abc").status_code, 200)

        self.assertEqual(len(logs.records), 1)
        msg = logs.records[0].getMessage()
        self.assertIn("known=1", msg)
        self.assertIn("unknown=1", msg)
        self.assertIn("malformed=1", msg)
        self.assertIn("undecided=1", msg)

        fake = FakeDiscodata(rows=[{"id_eunis": "1435"}])
        log_cap = self.assertLogs("eea.virtualpages.counters", level="INFO")
        with fake, zero_interval, log_cap as next_logs:
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)

        self.assertEqual(len(next_logs.records), 1)
        next_msg = next_logs.records[0].getMessage()
        self.assertIn("known=1", next_msg)
        self.assertIn("unknown=0", next_msg)
        self.assertIn("malformed=0", next_msg)
        self.assertIn("undecided=0", next_msg)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
