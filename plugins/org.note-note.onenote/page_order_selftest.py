"""Page identity, conditional revisions, hierarchy preservation and write failures."""
import copy
import contextlib
import http.client
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import urllib.error
from unittest.mock import Mock, patch

# Private state and cache, set before the provider is imported: no test reads
# or writes the user's own.
WORK = tempfile.TemporaryDirectory(prefix="note-note-onenote-page-order-")
os.environ["NOTE_NOTE_STATE_DIR"] = WORK.name + "/state"
os.environ["NOTE_NOTE_CACHE_DIR"] = WORK.name + "/cache"
sys.path.insert(0, str(Path(__file__).resolve().parent))
import onenote  # noqa: E402
import page_order as ordering  # noqa: E402
import revision_objects as revisions  # noqa: E402
import onenote_web as web  # noqa: E402


def guid(number):
    return "00000000-0000-0000-0000-%012d" % number


def ref(number):
    return "{%s}{1}" % guid(number)


def obj(number, kind, properties):
    return {"ObjectId": guid(number) + "|1", "ClassId": kind, "Properties": properties}


def fixture():
    root = obj(1, revisions.SECTION, [revisions.CHILDREN, ref(2) + "," + ref(3), 123, "preserve me"])
    objects = [root,
               obj(2, revisions.PAGE_SERIES, [revisions.PAGE_CELLS, ref(10) + "," + ref(11),
                                           revisions.PAGE_METADATA_REFS, ref(20) + "," + ref(21)]),
               obj(3, revisions.PAGE_SERIES, [revisions.PAGE_CELLS, ref(12), revisions.PAGE_METADATA_REFS, ref(22)])]
    pages = []
    for index, level in enumerate((0, 1, 0)):
        objects.append(obj(20 + index, revisions.PAGE_METADATA,
                           [revisions.ENTITY_GUID, guid(100 + index), revisions.PAGE_LEVEL, str(level + 1)]))
        pages.append({"id": "opaque-%d" % index, "clientId": guid(100 + index), "level": level,
                      "title": "note %d" % index, "order": index})
    state = {"RootCellId": guid(50) + "|1", "LatestRevisionId": guid(60) + "|1", "ClientKnowledge": "known",
             "RevisionList": [{"Id": guid(60) + "|1", "BaseId": web.NIL,
                               "RootObjectDescriptors": [{"RootId": revisions.CONTENT_ROOT, "ObjectId": root["ObjectId"]}],
                               "ObjectGroups": [{"Id": guid(61) + "|1", "Objects": objects}]}]}
    return state, pages


class StructureTests(unittest.TestCase):
    def test_native_page_query_and_public_identity(self):
        url = onenote.section_pages_url("section", "https://graph.microsoft.com/v1.0/users/owner/onenote/sections/s/pages")
        self.assertIn("pagelevel=true", url)
        self.assertIn("$orderby=order", url)
        self.assertIn("order,level,links", url)
        raw = {"id": "opaque", "order": 42, "level": 1,
               "links": {"oneNoteClientUrl": {"href": "onenote:https://example.test/#Title&page-id={%s}&end" % guid(10)}}}
        page = onenote.page_record(raw, {"id": "section"})
        self.assertEqual((page["order"], page["level"], page["clientId"]), (42, 1, guid(10)))
        self.assertNotIn("order", onenote.page_record({"id": "p", "order": True}, {"id": "s"}))
        self.assertIsNone(revisions.client_guid({"links": {"oneNoteClientUrl": {"href": "https://evil.test/?page-id=x"}}}))

    def test_parent_order_preserves_subpages_and_all_other_properties(self):
        state, pages = fixture()
        before = copy.deepcopy(state)
        order = ordering.SectionOrder(state, pages)
        root = order.arranged_root(["opaque-0", "opaque-2"], ["opaque-2", "opaque-0"])
        self.assertEqual(root["Properties"], [revisions.CHILDREN, ref(3) + "," + ref(2), 123, "preserve me"])
        self.assertEqual([page["id"] for page in order.arranged_pages(pages, ["opaque-2", "opaque-0"])],
                         ["opaque-2", "opaque-0", "opaque-1"])
        self.assertEqual(state, before)

    def test_inherited_revisions_follow_only_latest_ancestry(self):
        state, pages = fixture()
        latest = {"Id": guid(70) + "|1", "BaseId": state["LatestRevisionId"], "ObjectGroups": [{"Objects": [
            obj(1, revisions.SECTION, [revisions.CHILDREN, ref(2) + "," + ref(3), 123, "updated"]) ]}]}
        unrelated = {"Id": guid(71) + "|1", "BaseId": web.NIL, "ObjectGroups": [{"Objects": [
            obj(1, revisions.SECTION, [revisions.CHILDREN, "bad"])]}]}
        state["RevisionList"] = [latest, unrelated] + state["RevisionList"]
        state["LatestRevisionId"] = latest["Id"]
        order = ordering.SectionOrder(state, pages)
        self.assertEqual(revisions.properties(order.root)[123], "updated")

    def test_metadata_listed_twice_joins_each_cell_to_the_next_distinct_page(self):
        state, pages = fixture()
        objects = state["RevisionList"][0]["ObjectGroups"][0]["Objects"]
        objects.append(obj(23, revisions.PAGE_METADATA,
                           [revisions.ENTITY_GUID, guid(102), revisions.PAGE_LEVEL, "1"]))
        objects[2]["Properties"][3] = ref(22) + "," + ref(23)
        self.assertEqual(ordering.SectionOrder(state, pages).parents, ["opaque-0", "opaque-2"])

    def test_concurrent_order_partial_membership_and_duplicates_are_rejected(self):
        state, pages = fixture()
        order = ordering.SectionOrder(state, pages)
        for expected, wanted in ((["opaque-2", "opaque-0"], ["opaque-0", "opaque-2"]),
                                 (["opaque-0", "opaque-2"], ["opaque-0"]),
                                 (["opaque-0", "opaque-2"], ["opaque-0", "opaque-0"]),
                                 (["opaque-0", "opaque-2"], ["opaque-1", "opaque-0"])):
            with self.subTest(wanted=wanted), self.assertRaises(web.WebError):
                order.arranged_root(expected, wanted)
        with self.assertRaises(web.WebError):
            ordering.SectionOrder(state, pages[::-1])

    def test_invalid_histories_and_metadata_cannot_be_written(self):
        for damage in ("missing-base", "cycle", "duplicate-revision", "operations", "missing-page", "wrong-level", "duplicate-guid"):
            state, pages = fixture()
            revision = state["RevisionList"][0]
            if damage == "missing-base":
                revision["BaseId"] = "missing"
            elif damage == "cycle":
                revision["BaseId"] = revision["Id"]
            elif damage == "duplicate-revision":
                state["RevisionList"].append(copy.deepcopy(revision))
            elif damage == "operations":
                revision["Ops"] = ["unknown incremental operation"]
            elif damage == "missing-page":
                pages.pop()
            elif damage == "wrong-level":
                pages[1]["level"] = 0
            elif damage == "duplicate-guid":
                pages[1]["clientId"] = pages[0]["clientId"]
            with self.subTest(damage=damage), self.assertRaises(web.WebError):
                ordering.SectionOrder(state, pages)

    def test_write_contains_only_section_root_and_is_not_read_back(self):
        state, pages = fixture()
        session = Mock()
        session.read_section.return_value = state
        arranged = ordering.reorder(session, pages, ["opaque-0", "opaque-2"], ["opaque-2", "opaque-0"])
        self.assertEqual([page["id"] for page in arranged], ["opaque-2", "opaque-0", "opaque-1"])
        session.read_section.assert_called_once()
        session.write_section.assert_called_once()
        current, root = session.write_section.call_args.args
        self.assertIs(current, state)
        self.assertEqual(root["ObjectId"], state["RevisionList"][0]["ObjectGroups"][0]["Objects"][0]["ObjectId"])

    def test_old_cached_page_lists_stay_complete_until_their_section_is_opened(self):
        section = {"id": "s", "modified": "unchanged"}
        old = {"sections": [section], "pages": [{"id": "p", "sectionId": "s"}],
               "sectionPages": {"s": {"modified": "unchanged"}},
               "sectionProgress": {"s": {"url": "old cursor"}}}
        listing = onenote.Listing(old, [section])
        self.assertEqual(listing.pages(), old["pages"])
        self.assertEqual(listing.pending(), [])
        self.assertEqual(listing.outdated(), ["s"])
        self.assertEqual(listing.progress, {})
        listing.record(section, old["pages"])
        self.assertEqual(listing.outdated(), [])


class TransportTests(unittest.TestCase):
    def setUp(self):
        self.session = web.Session({"WOPIsrc": "https://example.test", "access_token": "private", "access_token_ttl": 999})

    def response(self, kind, code=0, **kwargs):
        return json.dumps({"Responses": [[kind, dict(StatusCode=code, **kwargs)]]}).encode()

    def test_preview_and_frame_identity_validation(self):
        item = "0123456789ABCDEF!123"
        url = "https://my.microsoftpersonalcontent.com/personal/0123456789abcdef/_layouts/15/embed.aspx?access_token=private#view"
        self.assertFalse(web.preview_url(url).endswith("#view"))
        for bad in (url.replace("my.microsoftpersonalcontent.com", "evil.test"),
                    url.replace("https://", "http://"), url.replace("embed.aspx", "Doc.aspx"),
                    url.replace("https://", "https://user@")):
            with self.subTest(url=bad), self.assertRaises(web.WebError):
                web.preview_url(bad)
        info = {"wopiSrc": "https://my.microsoftpersonalcontent.com/personal/0123456789abcdef/_vti_bin/wopi.ashx/files/" + item,
                "wopiTokenAppAndUser": "private", "wopiTokenAppAndUserTtl": int((time.time() + 60) * 1000)}
        raw = ("var g_fileInfo = " + json.dumps(info) + ";").encode()
        self.assertEqual(web.frame_info(raw, item)["access_token"], "private")
        with self.assertRaises(web.WebError):
            web.frame_info(raw, "0123456789ABCDEF!456")

    def test_a_section_file_is_found_in_its_owners_drive(self):
        """A notebook shared with the account is reached by the owner's drive,
        whether OneDrive numbered the section's file or gave it a GUID ID, and
        when the item ID leaves out the drive ID's leading zero."""
        drive = "0123456789ABCDEF"
        for item in (drive + "!123", drive + "!s0123456789abcdef0123456789abcdef",
                     "123456789ABCDEF!s0123456789abcdef0123456789abcdef"):
            path = "/drives/%s/items/%s" % (drive, item.replace("!", "%21"))
            metadata = {"id": item, "name": "Section.one", "file": {},
                        "parentReference": {"driveId": "0123456789abcdef", "driveType": "personal"}}
            info = {"wopiSrc": "https://my.microsoftpersonalcontent.com/personal/0123456789abcdef/_vti_bin/wopi.ashx/files/" + item,
                    "wopiTokenAppAndUser": "private", "wopiTokenAppAndUserTtl": int((time.time() + 60) * 1000)}
            frame = ("var g_fileInfo = " + json.dumps(info) + ";").encode()
            preview = {"getUrl": "https://my.microsoftpersonalcontent.com/personal/0123456789abcdef/_layouts/15/embed.aspx?access_token=private"}
            graph = Mock(side_effect=[(200, metadata), (200, preview)])
            with self.subTest(item=item), patch.object(web.Transport, "request", return_value=(200, frame, {})):
                session = web.Session.for_section({"id": "0-" + item}, graph)
            self.assertEqual([call.args[:2] for call in graph.call_args_list],
                             [("GET", path + "?$select=id,name,file,parentReference"), ("POST", path + "/preview")])
            self.assertEqual(session.headers["X-AccessToken"], "private")
            for parent in ({"driveId": "FEDCBA9876543210", "driveType": "personal"},
                           {"driveId": "0123456789ABCDEF", "driveType": "business"}, None):
                graph = Mock(return_value=(200, dict(metadata, parentReference=parent)))
                with self.subTest(item=item, parent=parent), self.assertRaises(web.WebError):
                    web.Session.for_section({"id": "0-" + item}, graph)
                graph.assert_called_once()

    def test_only_personal_item_ids_reach_the_revision_service(self):
        graph = Mock()
        for section in ("1-business-id", "0-0123456789ABCDEF!s0123", "0-0123456789ABCDEF!x" + "0" * 32,
                        "0-0123456789ABCDEF0!123", "0-0123456789ABCDEF!12a"):
            with self.subTest(section=section), self.assertRaises(web.WebError):
                web.Session.for_section({"id": section}, graph)
        graph.assert_not_called()

    def test_read_discovers_version_and_retries_rejected_key_challenge(self):
        with patch.object(self.session, "request", side_effect=[
                (503, b"", {"X-OfficeVersion": "current"}),
                (412, b"", {"X-NewKey": "challenge"}),
                (200, self.response(2), {})]) as request:
            self.session.read_section()
        self.assertEqual(request.call_count, 3)
        self.assertEqual(self.session.headers["X-OfficeVersion"], "current")
        self.assertEqual(self.session.headers["X-Key"], "challenge")

    def test_uncertain_write_is_never_replayed(self):
        state, _ = fixture()
        root = state["RevisionList"][0]["ObjectGroups"][0]["Objects"][0]
        with patch.object(self.session, "request", return_value=(503, b"", {"X-OfficeVersion": "current"})) as request:
            with self.assertRaises(web.WebError) as caught:
                self.session.write_section(state, root)
        self.assertEqual(request.call_count, 1)
        self.assertIsNone(caught.exception.kind)

    def test_write_uses_fresh_base_revision_and_only_one_root_object(self):
        state, _ = fixture()
        root = state["RevisionList"][0]["ObjectGroups"][0]["Objects"][0]
        with patch.object(self.session, "request", return_value=(200, self.response(3), {})) as request:
            self.session.write_section(state, root)
        sent = json.loads(request.call_args.args[2])["srs"][0][1]
        self.assertEqual(sent["ExpectedLatestId"], state["LatestRevisionId"])
        self.assertEqual(sent["Revision"]["BaseId"], state["LatestRevisionId"])
        self.assertEqual(sent["Revision"]["ObjectGroups"][0]["Objects"], [root])

    def test_conflicts_and_missing_write_permission_are_visible_failures(self):
        for code in (2, 4, 5, 7):
            with patch.object(self.session, "request", return_value=(200, self.response(3, code), {})) as request:
                with self.assertRaises(web.WebError) as caught:
                    self.session.operation(3, {})
                self.assertEqual(request.call_count, 1)
                self.assertIsNone(caught.exception.kind)

    def test_transport_never_exposes_signed_credentials(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"NOTE_NOTE_RATE_DIR": directory}):
            with patch.object(self.session.opener, "open", side_effect=urllib.error.URLError("url?access_token=private")):
                with self.assertRaises(web.WebError) as caught:
                    self.session.request("POST", web.ENDPOINT, mutation=True)
        self.assertNotIn("private", str(caught.exception))

    def test_the_revision_service_counts_against_its_own_budget(self):
        """The revision service is not OneNote's Graph API: every request is
        admitted under its own rate key, never the provider's, and background
        work leaves notes their share of it."""
        with patch.object(web.ratelimit, "attempt_loop", return_value=(200, b"", {})) as admit:
            self.session.request("POST", web.ENDPOINT)
            with web.msgraph.background_requests():
                self.session.request("GET", "https://my.microsoftpersonalcontent.com/personal/preview")
        self.assertEqual([(call.args[:2], call.kwargs["reserve"]) for call in admit.call_args_list],
                         [(("onenote-web", web.RATE_WINDOWS), 0), (("onenote-web", web.RATE_WINDOWS), 20)])
        self.assertNotEqual(web.RATE_KEY, onenote.msgraph.settings.rate_key)

    def test_broken_response_to_a_write_is_an_uncertain_outcome(self):
        for error in (http.client.IncompleteRead(b"partial"), http.client.BadStatusLine("garbage")):
            with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {"NOTE_NOTE_RATE_DIR": directory}):
                with patch.object(self.session.opener, "open", side_effect=error) as request:
                    with self.subTest(error=type(error).__name__), self.assertRaises(web.WebError) as caught:
                        self.session.request("POST", web.ENDPOINT, mutation=True)
            self.assertEqual(request.call_count, 1)
            self.assertIn("refresh the section", str(caught.exception))


class CommandTests(unittest.TestCase):
    def command(self, stack, cache, pages, listings, arranged=None, error=None, budget_wait=0):
        """cmd_reorder_pages against `cache`, with Graph answering `listings`
        and OneNote's budget leaving notes their share for `budget_wait`."""
        stack.enter_context(patch.object(onenote, "read_payload", return_value={
            "sectionId": "s", "expected": ["opaque-0", "opaque-2"], "order": ["opaque-2", "opaque-0"]}))
        budget = stack.enter_context(patch.object(onenote.ratelimit, "background_delay", return_value=budget_wait))
        stack.enter_context(patch.object(onenote, "cached_resource", return_value={"id": "s"}))
        stack.enter_context(patch.object(onenote, "require_revision_access"))
        collect = stack.enter_context(patch.object(onenote, "collect_section_pages", side_effect=listings))
        stack.enter_context(patch.object(web.Session, "for_section"))
        stack.enter_context(patch.object(ordering, "reorder", return_value=arranged, side_effect=error))
        stack.enter_context(patch.object(onenote, "listing_lock", return_value=contextlib.nullcontext()))
        stack.enter_context(patch.object(onenote, "load_listing", return_value=cache))
        stack.enter_context(patch.object(onenote, "load_order", return_value={}))
        sleep = stack.enter_context(patch.object(onenote.time, "sleep"))
        saved = stack.enter_context(patch.object(onenote, "save_listing"))
        return collect, sleep, saved, budget

    def test_post_write_errors_never_request_job_replay_and_invalidate_the_section(self):
        _, pages = fixture()
        for error in (onenote.msgraph.GraphError("readback failed", kind="transient"),
                      onenote.ratelimit.Throttled(60), http.client.IncompleteRead(b"cut off")):
            cache = {"sections": [{"id": "s"}], "pages": pages,
                     "sectionPages": {"s": {"modified": "unchanged"}}, "pageListSerial": 1,
                     "inventoryComplete": True}
            output = io.StringIO()
            with self.subTest(error=type(error).__name__), contextlib.ExitStack() as stack:
                _, _, saved, _ = self.command(stack, cache, pages, [{"pages": pages}], error=error)
                stack.enter_context(contextlib.redirect_stdout(output))
                with self.assertRaises(SystemExit):
                    onenote.cmd_reorder_pages("-")
            result = json.loads(output.getvalue())
            self.assertIn("error", result)
            self.assertNotIn("kind", result)
            self.assertFalse(saved.call_args.args[0]["inventoryComplete"])
            self.assertNotIn("s", saved.call_args.args[0]["sectionPages"])
            self.assertGreater(saved.call_args.args[0]["pageListSerial"], 1)

    def test_an_order_without_room_beyond_what_notes_keep_fails_before_any_request(self):
        """Page order comes after notes in every budget it spends from:
        when only the share kept for notes is left in any one of them, the
        order fails at once."""
        _, pages = fixture()
        settings = onenote.msgraph.settings
        for full in (settings.rate_key, settings.files_rate_key, web.RATE_KEY):
            cache = {"sections": [{"id": "s"}], "pages": pages, "pageListSerial": 1}
            output = io.StringIO()
            with self.subTest(budget=full), contextlib.ExitStack() as stack:
                collect, _, saved, budget = self.command(stack, cache, pages, [])
                budget.side_effect = lambda key, windows: 30 if key == full else 0
                stack.enter_context(contextlib.redirect_stdout(output))
                with self.assertRaises(SystemExit):
                    onenote.cmd_reorder_pages("-")
                result = json.loads(output.getvalue())
                self.assertEqual(result["error"],
                                 "The order was not saved — OneNote's requests are kept for notes right now")
                self.assertNotIn("kind", result)
                collect.assert_not_called()
                saved.assert_not_called()
        self.assertEqual(len({settings.rate_key, settings.files_rate_key, web.RATE_KEY}), 3)

    def test_a_written_order_is_recorded_without_listing_the_section_again(self):
        """OneNote's answer to the write is the confirmation: the order is
        recorded at once, with no wait and no listing after the write, and
        marked so no refresh lists the section until Graph can show it too."""
        _, pages = fixture()
        arranged = ordering.SectionOrder(fixture()[0], pages).arranged_pages(pages, ["opaque-2", "opaque-0"])
        cache = {"sections": [{"id": "s", "name": "S", "notebookId": "n"}], "pages": pages,
                 "sectionPages": {"s": {"modified": "m"}}, "pageListSerial": 1}
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            collect, sleep, saved, _ = self.command(stack, cache, pages, [{"pages": pages}], arranged=arranged)
            stack.enter_context(contextlib.redirect_stdout(output))
            onenote.cmd_reorder_pages("-")
        answer = json.loads(output.getvalue())
        self.assertTrue(answer["ok"])
        collect.assert_called_once()
        sleep.assert_not_called()
        self.assertEqual([page["id"] for page in saved.call_args.args[0]["pages"]], ["opaque-2", "opaque-0", "opaque-1"])
        self.assertIn("ordered", saved.call_args.args[0]["sectionPages"]["s"])
        self.assertEqual(list(answer["sectionOrderSettlesAt"]), ["s"])

    def test_revisions_require_a_personal_notebook_the_account_can_edit(self):
        personal = "0-0123456789abcdef!12"
        guid = "0-0123456789abcdef!s0123456789abcdef0123456789abcdef"
        for role, notebook, allowed in (("Owner", personal, True), ("owner", personal, True),
                                        ("Contributor", personal, True), ("Reader", personal, False),
                                        ("Owner", guid, True), ("Owner", guid[:-1], False),
                                        ("Owner", "1-business-id", False), (None, personal, False)):
            cache = {"notebooks": [{"id": notebook, "userRole": role}],
                     "sections": [{"id": "s", "notebookId": notebook}]}
            output = io.StringIO()
            with self.subTest(role=role, notebook=notebook), contextlib.ExitStack() as stack:
                stack.enter_context(patch.object(onenote, "load_listing", return_value=cache))
                stack.enter_context(patch.object(web, "write_granted", return_value=True))
                stack.enter_context(contextlib.redirect_stdout(output))
                if allowed:
                    onenote.require_revision_access("sections", "s", "not writable", "not granted")
                else:
                    with self.assertRaises(SystemExit):
                        onenote.require_revision_access("sections", "s", "not writable", "not granted")
            self.assertEqual(output.getvalue() == "", allowed)

    def test_revisions_require_the_write_grant(self):
        cache = {"notebooks": [{"id": "0-0123456789abcdef!12", "userRole": "Owner"}],
                 "sections": [{"id": "s", "notebookId": "0-0123456789abcdef!12"}]}
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(onenote, "load_listing", return_value=cache))
            stack.enter_context(patch.object(web, "write_granted", return_value=False))
            stack.enter_context(contextlib.redirect_stdout(output))
            with self.assertRaises(SystemExit):
                onenote.require_revision_access("sections", "s", "not writable", "not granted")
        self.assertEqual(json.loads(output.getvalue())["error"], "not granted")

    def test_a_created_page_is_recorded_as_a_top_level_page(self):
        created = {"id": "new", "title": "New", "lastModifiedDateTime": "2026-10-06T00:00:00Z",
                   "links": {"oneNoteClientUrl": {"href": "onenote:https://example.test/#New&page-id={%s}&end" % guid(9)}}}
        cache = {"sections": [{"id": "s"}], "pages": [], "pageListSerial": 1}
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(onenote, "require_writable"))
            stack.enter_context(patch.object(onenote, "merge_account", return_value="account"))
            stack.enter_context(patch.object(onenote, "read_payload", return_value={"title": "New", "body": ""}))
            stack.enter_context(patch.object(onenote, "cached_resource", return_value={"id": "s"}))
            stack.enter_context(patch.object(onenote, "graph_raw", return_value=(201, json.dumps(created))))
            stack.enter_context(patch.object(onenote, "listing_lock", return_value=contextlib.nullcontext()))
            stack.enter_context(patch.object(onenote, "load_listing", return_value=cache))
            saved = stack.enter_context(patch.object(onenote, "save_listing"))
            stack.enter_context(patch.object(onenote, "content_index", side_effect=OSError))
            store = stack.enter_context(patch.object(onenote, "merge_store"))
            store.return_value.__enter__.return_value.open.return_value = {"title": "New", "body": ""}
            stack.enter_context(contextlib.redirect_stdout(output))
            onenote.cmd_onenote_create("s", "-")
        page = json.loads(output.getvalue())["page"]
        self.assertEqual((page["level"], page["clientId"]), (0, guid(9)))
        self.assertEqual(saved.call_args.args[0]["pages"], [page])


class SectionFileTests(unittest.TestCase):
    """A section is renamed and deleted through its .one file (rename-section
    and delete-section), and only Graph can say that file is gone: a section
    the saved listing does not hold is left exactly as it is."""
    NOTEBOOK = "0-0123456789abcdef!12"
    ITEM = "/drives/0123456789abcdef/items/0123456789abcdef%2112"

    def listing(self):
        return {"notebooks": [{"id": self.NOTEBOOK, "userRole": "Owner"}],
                "sections": [{"id": "s", "notebookId": self.NOTEBOOK, "name": "Old"},
                             {"id": "t", "notebookId": self.NOTEBOOK, "name": "Other"}],
                "pages": [{"id": "p1", "sectionId": "s"}, {"id": "p2", "sectionId": "t"}],
                "pageListSerial": 1}

    def run_command(self, command, cache, item=ITEM, graph=(200, {}), raw=(204, "")):
        """The command's answer, whether it failed, and the patched calls —
        run against `cache`, Graph finding the file at `item` (or raising
        it) and answering `graph` to a rename and `raw` to a delete."""
        output = io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch.object(onenote, "load_listing", return_value=cache))
            stack.enter_context(patch.object(onenote, "listing_lock", return_value=contextlib.nullcontext()))
            saved = stack.enter_context(patch.object(onenote, "save_listing"))
            stack.enter_context(patch.object(onenote, "content_index"))
            stack.enter_context(patch.object(onenote, "merge_store"))
            stack.enter_context(patch.object(onenote, "read_payload", return_value={"name": "New"}))
            stack.enter_context(patch.object(web, "write_granted", return_value=True))
            if isinstance(item, Exception):
                found = stack.enter_context(patch.object(web, "section_item", side_effect=item))
            else:
                found = stack.enter_context(patch.object(web, "section_item", return_value=item))
            renamed = stack.enter_context(patch.object(onenote, "graph", return_value=graph))
            deleted = stack.enter_context(patch.object(onenote, "graph_raw", return_value=raw))
            stack.enter_context(contextlib.redirect_stdout(output))
            failed = False
            try:
                command()
            except SystemExit:
                failed = True
        calls = {"saved": saved, "found": found, "renamed": renamed, "deleted": deleted}
        return json.loads(output.getvalue()), failed, calls

    def rename(self):
        onenote.cmd_onenote_rename_section("s", "-")

    def delete(self):
        onenote.cmd_onenote_delete_section("s")

    def test_a_rename_renames_the_sections_file(self):
        cache = self.listing()
        answer, failed, calls = self.run_command(self.rename, cache)
        self.assertFalse(failed)
        self.assertEqual((answer["ok"], answer["name"]), (True, "New"))
        calls["renamed"].assert_called_once_with("PATCH", self.ITEM, {"name": "New.one"},
                                                 retry_policy=onenote.msgraph.RetryPolicy.NEVER)
        self.assertEqual([section["name"] for section in cache["sections"]], ["New", "Other"])

    def test_a_rename_onto_a_name_the_notebook_has_is_refused(self):
        cache = self.listing()
        answer, failed, calls = self.run_command(self.rename, cache, graph=(409, {}))
        self.assertTrue(failed)
        self.assertIn("already has a section called", answer["error"])
        self.assertEqual(cache["sections"][0]["name"], "Old")
        calls["saved"].assert_not_called()

    def test_a_rename_of_a_file_gone_takes_the_section_off_the_list(self):
        cache = self.listing()
        answer, failed, calls = self.run_command(self.rename, cache, item=web.SectionGone("gone"))
        self.assertFalse(failed)
        self.assertEqual((answer["gone"], answer["pages"]), (True, ["p1"]))
        calls["renamed"].assert_not_called()
        self.assertEqual([section["id"] for section in cache["sections"]], ["t"])

    def test_a_delete_deletes_the_sections_file(self):
        cache = self.listing()
        answer, failed, calls = self.run_command(self.delete, cache)
        self.assertFalse(failed)
        self.assertEqual((answer["ok"], answer["pages"]), (True, ["p1"]))
        calls["deleted"].assert_called_once_with("DELETE", self.ITEM, max_bytes=onenote.MAX_PAGE_HTML)
        self.assertEqual([section["id"] for section in cache["sections"]], ["t"])

    def test_a_delete_of_a_file_already_gone_is_done_all_the_same(self):
        cache = self.listing()
        answer, failed, calls = self.run_command(self.delete, cache, item=web.SectionGone("gone"))
        self.assertFalse(failed)
        self.assertTrue(answer["ok"])
        calls["deleted"].assert_not_called()
        self.assertEqual([section["id"] for section in cache["sections"]], ["t"])

    def test_a_delete_onedrive_refuses_changes_nothing(self):
        cache = self.listing()
        refusal = (403, json.dumps({"error": {"message": "Access denied"}}))
        answer, failed, calls = self.run_command(self.delete, cache, raw=refusal)
        self.assertTrue(failed)
        self.assertEqual(answer["error"], "Access denied")
        self.assertEqual(len(cache["sections"]), 2)
        calls["saved"].assert_not_called()

    def test_a_section_the_saved_listing_does_not_hold_is_left_alone(self):
        unread, without = None, {"notebooks": [], "sections": [], "pages": []}
        for cache in (unread, without):
            for command in (self.rename, self.delete):
                with self.subTest(cache=cache, command=command.__name__):
                    answer, failed, calls = self.run_command(command, cache)
                    self.assertTrue(failed)
                    self.assertEqual(answer["error"], onenote.SECTION_NOT_LISTED)
                    self.assertNotIn("gone", answer)
                    for name in ("found", "renamed", "deleted", "saved"):
                        calls[name].assert_not_called()


if __name__ == "__main__":
    unittest.main()
