"""HTTP tests for refreshing a virtual container's known-ID file."""

import os
import unittest
from contextlib import nullcontext
from unittest.mock import patch

import requests
import transaction
from plone.namedfile.file import NamedBlobFile
from ZODB.blob import Blob
from ZODB.POSException import ConflictError

from eea.virtualpages import resolver
from eea.virtualpages.refresh import refresh_known_ids
from eea.virtualpages.testing import (
    FakeDiscodata,
    FakeDiscodataResponse,
    PloneTestClient,
    VirtualPagesHttpBase,
    create_virtual_container,
)


def _paged_responder(column, rows):
    def responder(call):
        page = int(call.data.get("p", 1))
        size = int(call.data.get("nrOfHits", len(rows) or 1))
        start = (page - 1) * size
        return {"results": [{column: value} for value in rows[start : start + size]]}

    return responder


class TestKnownIdsRefreshHttp(VirtualPagesHttpBase):
    """Verify @virtual-ids-refresh over the real HTTP seam."""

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

    def test_editor_refresh_writes_known_id_file_across_pages(self):
        fake = FakeDiscodata(responder=_paged_responder("id_eunis", [2000, 1435, 3000]))
        page_env = patch.dict(os.environ, {"DISCODATA_DISTINCT_PAGE_SIZE": "2"})
        with fake, page_env:
            resp = self.editor.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 200)
        body = resp.json
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["id_count"], 3)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual([c.data["p"] for c in fake.calls], [1, 2, 3])
        self.assertEqual([c.data["nrOfHits"] for c in fake.calls], [2, 2, 2])
        self.assertIn("SELECT DISTINCT id_eunis", fake.calls[0].query)
        self.assertIn("ORDER BY id_eunis", fake.calls[0].query)

        self.assertEqual(self.container.virtual_known_ids.data, b"1435\n2000\n3000\n")
        status = self.manager.api_get("/species/@virtual-ids-status").json
        self.assertEqual(status["last_success_count"], 3)
        self.assertTrue(status["last_success_at"])

        # Visitor requests now resolve against the written known-ID file.
        with FakeDiscodata(rows=[{"id_eunis": "1435"}]) as visitor_fake:
            self.assertEqual(self.client.api_get("/species/9999").status_code, 404)
            self.assertEqual(len(visitor_fake.calls), 0)
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)

    def test_service_account_can_trigger_refresh(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435"])):
            resp = self.service_account.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json["id_count"], 1)
        self.assertEqual(self.container.virtual_known_ids.data, b"1435\n")

    def test_anonymous_and_member_are_refused_with_zero_discodata_calls(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435"])) as fake:
            anon_resp = self.client.api_post("/species/@virtual-ids-refresh")
            member_resp = self.member.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(anon_resp.status_code, 401)
        self.assertIn(member_resp.status_code, (401, 403))
        self.assertEqual(len(fake.calls), 0)
        self.assertIsNone(getattr(self.container, "virtual_known_ids", None))

    def test_failed_refresh_keeps_previous_file_and_records_reason(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "2000"])):
            ok_resp = self.editor.api_post("/species/@virtual-ids-refresh")
        self.assertEqual(ok_resp.status_code, 200)
        initial_status = self.manager.api_get("/species/@virtual-ids-status").json
        initial_file = self.container.virtual_known_ids.data

        cases = [
            (
                "transport_error",
                lambda call: requests.ConnectionError("refused"),
                502,
                None,
            ),
            ("timeout", lambda call: requests.ReadTimeout("timed out"), 504, None),
            (
                "http_500",
                lambda call: FakeDiscodataResponse(status_code=500, text="boom"),
                502,
                None,
            ),
            (
                "malformed_json",
                lambda call: FakeDiscodataResponse(
                    text="not json", json_error=ValueError("bad json")
                ),
                502,
                None,
            ),
            (
                "discodata_errors",
                lambda call: {"errors": ["Invalid object name"]},
                502,
                None,
            ),
            ("empty_result", lambda call: {"results": []}, 502, None),
            (
                "over_cap",
                _paged_responder("id_eunis", ["1", "2", "3"]),
                422,
                2,
            ),
        ]

        for label, responder, expected_status, cap in cases:
            with self.subTest(case=label):
                cap_patch = (
                    patch.object(resolver, "MAX_KNOWN_IDS", cap)
                    if cap is not None
                    else nullcontext()
                )
                with FakeDiscodata(responder=responder), cap_patch:
                    resp = self.editor.api_post("/species/@virtual-ids-refresh")

                self.assertEqual(resp.status_code, expected_status)
                self.assertEqual(resp.json["status"], "error")
                self.assertTrue(resp.json["reason"])

                self.assertEqual(self.container.virtual_known_ids.data, initial_file)
                status = self.manager.api_get("/species/@virtual-ids-status").json
                self.assertEqual(
                    status["last_success_at"], initial_status["last_success_at"]
                )
                self.assertEqual(status["last_success_count"], 2)
                self.assertTrue(status["last_failure_at"])
                self.assertEqual(status["last_failure_reason"], resp.json["reason"])

                with FakeDiscodata(rows=[{"id_eunis": "1435"}]) as visitor_fake:
                    self.assertEqual(
                        self.client.api_get("/species/9999").status_code, 404
                    )
                    self.assertEqual(len(visitor_fake.calls), 0)
                    self.assertEqual(
                        self.client.api_get("/species/1435").status_code, 200
                    )

    def test_refresh_updates_resolver_without_restart(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "2000"])):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )

        rows = [{"id_eunis": "1435"}, {"id_eunis": "2000"}, {"id_eunis": "3000"}]
        with FakeDiscodata(rows=rows) as visitor_fake:
            self.assertEqual(self.client.api_get("/species/3000").status_code, 404)
            self.assertEqual(len(visitor_fake.calls), 0)
            self.assertEqual(self.client.api_get("/species/2000").status_code, 200)

        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "3000"])):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )

        with FakeDiscodata(rows=rows) as visitor_fake:
            self.assertEqual(self.client.api_get("/species/2000").status_code, 404)
            self.assertEqual(len(visitor_fake.calls), 0)
            self.assertEqual(self.client.api_get("/species/3000").status_code, 200)
            self.assertEqual(self.client.api_get("/species/1435").status_code, 200)

    def test_each_refresh_logs_one_line_with_outcome(self):
        fake_ok = FakeDiscodata(
            responder=_paged_responder("id_eunis", ["1435", "2000"])
        )
        ok_cap = self.assertLogs("eea.virtualpages.refresh", level="INFO")
        with fake_ok, ok_cap as ok_logs:
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )

        self.assertEqual(len(ok_logs.records), 1)
        ok_msg = ok_logs.records[0].getMessage()
        self.assertIn("outcome=success", ok_msg)
        self.assertIn("count=2", ok_msg)
        self.assertIn("changed=true", ok_msg)
        self.assertIn("duration=", ok_msg)

        fake_err = FakeDiscodata(
            responder=lambda call: requests.ReadTimeout("timed out")
        )
        err_cap = self.assertLogs("eea.virtualpages.refresh", level="INFO")
        with fake_err, err_cap as err_logs:
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 504
            )

        self.assertEqual(len(err_logs.records), 1)
        err_msg = err_logs.records[0].getMessage()
        self.assertIn("outcome=failure", err_msg)
        self.assertIn("duration=", err_msg)
        self.assertIn("reason=", err_msg)

    def test_unexpected_refresh_exception_returns_500_records_reason_and_keeps_file(
        self,
    ):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "2000"])):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )
        initial_status = self.manager.api_get("/species/@virtual-ids-status").json
        initial_file = self.container.virtual_known_ids.data

        with patch(
            "eea.virtualpages.refresh.distinct_column_values",
            side_effect=RuntimeError("unexpected failure"),
        ):
            resp = self.editor.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json["status"], "error")
        self.assertEqual(resp.json["reason"], "unexpected failure")
        self.assertEqual(self.container.virtual_known_ids.data, initial_file)
        status = self.manager.api_get("/species/@virtual-ids-status").json
        self.assertEqual(status["last_success_at"], initial_status["last_success_at"])
        self.assertEqual(status["last_success_count"], 2)
        self.assertTrue(status["last_failure_at"])
        self.assertEqual(status["last_failure_reason"], "unexpected failure")

    def test_unchanged_refresh_keeps_file_object_and_changed_refresh_replaces_it(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "2000"])):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )
        first_file = self.container.virtual_known_ids
        first_file._p_activate()
        first_revision = (first_file._p_oid, first_file._p_serial)
        first_status = self.manager.api_get("/species/@virtual-ids-status").json

        # Same IDs: keeps the same ZODB file object, updates last_success_at.
        same_fake = FakeDiscodata(
            responder=_paged_responder("id_eunis", ["2000", "1435"])
        )
        log_cap = self.assertLogs("eea.virtualpages.refresh", level="INFO")
        with same_fake, log_cap as unchanged_logs:
            resp = self.editor.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 200)
        same_file = self.container.virtual_known_ids
        same_file._p_activate()
        self.assertEqual((same_file._p_oid, same_file._p_serial), first_revision)
        second_status = self.manager.api_get("/species/@virtual-ids-status").json
        self.assertNotEqual(
            second_status["last_success_at"], first_status["last_success_at"]
        )
        self.assertEqual(second_status["last_success_count"], 2)
        self.assertIn("changed=false", unchanged_logs.records[0].getMessage())

        # Hand-uploaded file replaced even when next refresh returns the original IDs.
        self.container.virtual_known_ids = NamedBlobFile(
            data=b"9999\n",
            contentType="text/plain",
            filename="manual.txt",
        )
        transaction.commit()
        overwrite_fake = FakeDiscodata(
            responder=_paged_responder("id_eunis", ["1435", "2000"])
        )
        log_cap = self.assertLogs("eea.virtualpages.refresh", level="INFO")
        with overwrite_fake, log_cap as overwritten:
            resp = self.editor.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(self.container.virtual_known_ids.data, b"1435\n2000\n")
        self.assertIn("changed=true", overwritten.records[0].getMessage())

        # Different IDs: writes a new file object and logs changed=true.
        before_change = self.container.virtual_known_ids
        before_change._p_activate()
        before_revision = (before_change._p_oid, before_change._p_serial)
        change_fake = FakeDiscodata(
            responder=_paged_responder("id_eunis", ["1435", "3000"])
        )
        log_cap = self.assertLogs("eea.virtualpages.refresh", level="INFO")
        with change_fake, log_cap as changed_logs:
            resp = self.editor.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 200)
        new_file = self.container.virtual_known_ids
        new_file._p_activate()
        self.assertNotEqual((new_file._p_oid, new_file._p_serial), before_revision)
        self.assertEqual(new_file.data, b"1435\n3000\n")
        self.assertIn("changed=true", changed_logs.records[0].getMessage())

    def test_failed_stored_digest_read_is_logged_and_recorded(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "2000"])):
            self.assertEqual(
                self.editor.api_post("/species/@virtual-ids-refresh").status_code, 200
            )
        initial_status = self.manager.api_get("/species/@virtual-ids-status").json

        fake = FakeDiscodata(responder=_paged_responder("id_eunis", ["1435", "2000"]))
        blob_err = patch.object(Blob, "open", side_effect=OSError("blob read failed"))
        log_cap = self.assertLogs("eea.virtualpages.refresh", level="ERROR")
        with fake, blob_err, log_cap as logs:
            resp = self.editor.api_post("/species/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 500)
        self.assertEqual(resp.json["status"], "error")
        self.assertEqual(resp.json["reason"], "blob read failed")
        msg = logs.records[0].getMessage()
        self.assertIn("outcome=failure", msg)
        self.assertIn("blob read failed", msg)
        status = self.manager.api_get("/species/@virtual-ids-status").json
        self.assertEqual(status["last_success_at"], initial_status["last_success_at"])
        self.assertEqual(status["last_failure_reason"], "blob read failed")

    def test_conflict_error_propagates_without_recording_failure(self):
        conflict_patch = patch(
            "eea.virtualpages.refresh.distinct_column_values",
            side_effect=ConflictError("write conflict"),
        )
        with conflict_patch, self.assertRaises(ConflictError):
            refresh_known_ids(self.container)

        status = self.manager.api_get("/species/@virtual-ids-status").json
        self.assertIsNone(status["last_failure_at"])
        self.assertIsNone(status["last_failure_reason"])

    def test_refresh_on_virtual_page_returns_405(self):
        with FakeDiscodata(responder=_paged_responder("id_eunis", ["1435"])) as fake:
            resp = self.editor.api_post("/species/1435/@virtual-ids-refresh")

        self.assertEqual(resp.status_code, 405)
        self.assertEqual(resp.headers.get("Allow"), "POST")
        self.assertEqual(len(fake.calls), 0)


def test_suite():
    """Test suite."""
    return unittest.defaultTestLoader.loadTestsFromName(__name__)
