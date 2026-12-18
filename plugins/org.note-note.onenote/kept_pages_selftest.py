"""Synthetic tests for the pages kept on this device: no account or network.

A page behind the scripted Graph of merge_selftest.py, opened, checked and
saved through the provider's commands, with OneDrive's reports scripted
beside it."""
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from merge_selftest import SaveFixture, note, page_html  # sets the private environment before importing onenote
import onenote
import section_changes as changes

DELTA = onenote.msgraph.GRAPH + "/me/drive/root/delta"
NOTEBOOK = {"id": "0-ABCDEF0123456789!100", "userRole": "Owner"}
SECTION = {"id": "0-ABCDEF0123456789!101", "notebookId": NOTEBOOK["id"]}
SHARED = {"id": "0-1111111111111111!7", "userRole": "Contributor"}
THEIR_SECTION = {"id": "0-1111111111111111!8", "notebookId": SHARED["id"]}


class KeptPageTests(SaveFixture):
    def setUp(self):
        super().setUp()
        self.pages_kept.stop()
        self.listing = {"notebooks": [NOTEBOOK, SHARED], "sections": [SECTION, THEIR_SECTION],
                        "pages": [{"id": "page", "sectionId": SECTION["id"], "modified": "m1"},
                                  {"id": "theirs", "sectionId": THEIR_SECTION["id"], "modified": "m1"}]}
        patch.object(onenote, "load_listing", side_effect=lambda default=None: self.listing).start()
        self.granted = patch.object(onenote, "files_read_granted", return_value=True).start()
        self.clock = patch.object(onenote.time, "time", return_value=100000.0).start()
        self.drive = []          # OneDrive's answers, in order
        self.drive_urls = []
        patch.object(onenote, "graph", self.onedrive).start()

    def onedrive(self, method, url, max_bytes=None):
        self.drive_urls.append(url)
        answer = self.drive.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def round(self, *items):
        """A round of the account's drive naming `items` as changed."""
        return 200, {"value": [{"id": item} for item in items], "@odata.deltaLink": DELTA + "?token=next"}

    def page_reads(self):
        return [call for call in self.calls if call[0] == "GET"]

    def cached(self, page_id="page"):
        return self.invoke(onenote.cmd_onenote_page_cached, page_id)

    def follow(self):
        """Rounds until the section is followed, settled and just looked at."""
        self.drive.append((200, {"value": [], "@odata.deltaLink": DELTA + "?token=first"}))
        onenote.follow_changes()
        self.clock.return_value += changes.SETTLE
        self.drive.append(self.round())
        onenote.follow_changes()

    def test_nothing_kept_is_a_miss_and_asks_nothing(self):
        self.assertEqual(self.cached(), {"miss": True})
        self.assertEqual(self.calls, [])
        self.assertEqual(self.drive_urls, [])

    def test_tables_cached_by_a_flattening_converter_are_read_again(self):
        self.remote = ('<html><head><title>Title</title></head><body><table id="table:work">'
                       '<tr><td><p id="p:one">First</p><p id="p:two">Second</p></td></tr></table></body></html>')
        self.load()
        path = Path(onenote.kept_page_path("page"))
        entry = json.loads(path.read_text())
        del entry["cellBlocks"]
        entry["body"] = "| FirstSecond |\n|---|"
        path.write_text(json.dumps(entry))
        self.assertEqual(self.cached(), {"miss": True})
        self.assertIn("<p>First</p><p>Second</p>", self.load()["body"])
        self.assertIn("<p>First</p><p>Second</p>", self.cached()["body"])

    def test_a_page_read_is_kept_and_opens_again_without_a_request_while_its_section_is_quiet(self):
        self.follow()
        loaded = self.load()
        self.assertEqual(len(self.page_reads()), 1)
        self.clock.return_value += 60
        self.drive.append(self.round())
        onenote.follow_changes()
        again = self.load()
        self.assertEqual(len(self.page_reads()), 1)
        self.assertEqual((again["title"], again["body"], again["editable"]),
                         (loaded["title"], loaded["body"], loaded["editable"]))
        self.assertNotEqual(again["view"], loaded["view"])
        offline = self.cached()
        self.assertTrue(offline["current"])
        self.assertEqual(offline["body"], loaded["body"])
        self.assertEqual(len(self.page_reads()), 1)

    def test_a_change_from_elsewhere_has_the_page_read_again(self):
        self.follow()
        self.load()
        self.remote = page_html(note("edited on the phone"))
        self.clock.return_value += 60
        self.drive.append(self.round("ABCDEF0123456789!101"))
        onenote.follow_changes()
        self.assertFalse(self.cached()["current"])
        self.assertEqual(self.load()["body"], "edited on the phone")
        self.assertEqual(len(self.page_reads()), 2)

    def test_a_page_read_while_graph_may_lag_a_change_is_read_again_once_it_cannot(self):
        self.follow()
        self.clock.return_value += 60
        self.drive.append(self.round("ABCDEF0123456789!101"))
        onenote.follow_changes()
        self.clock.return_value += 40
        self.load()                      # Graph may still show the page from before the change
        self.clock.return_value += 50
        self.drive.append(self.round())
        onenote.follow_changes()
        self.assertFalse(self.cached()["current"])
        self.remote = page_html(note("what Graph shows by now"))
        self.clock.return_value += changes.SETTLE
        self.drive.append(self.round())
        self.assertEqual(self.load()["body"], "what Graph shows by now")
        self.assertEqual(len(self.page_reads()), 2)

    def test_after_a_while_onedrive_is_asked_before_onenote(self):
        self.follow()
        loaded = self.load()
        self.clock.return_value += 86400          # the app was closed for a day
        cached = self.cached()
        self.assertFalse(cached["current"])
        self.assertEqual(cached["body"], loaded["body"])
        self.assertEqual(self.drive, [], "opening from this device asks nothing")
        self.drive.append(self.round())
        self.drive_urls.clear()
        self.assertEqual(self.load()["body"], loaded["body"])
        self.assertEqual(self.drive_urls, [DELTA + "?token=next"])
        self.assertEqual(len(self.page_reads()), 1, "OneDrive vouched for the kept page")
        self.assertTrue(self.cached()["current"])

    def test_a_round_that_fails_or_is_put_off_leaves_the_page_to_be_read(self):
        self.follow()
        self.load()
        for answer in ((503, {}), onenote.ratelimit.Throttled(600)):
            with self.subTest(answer=answer):
                reads = len(self.page_reads())
                self.clock.return_value += 86400
                self.remote = page_html(note("read at %d" % self.clock.return_value))
                self.drive.append(answer)
                self.assertEqual(self.load()["body"], "read at %d" % self.clock.return_value)
                self.assertEqual(len(self.page_reads()), reads + 1)

    def test_where_onedrive_follows_the_section_a_listed_timestamp_that_moved_reads_nothing(self):
        # This app's own save moves the timestamp too, and OneDrive already
        # says whether anyone else changed the section.
        self.follow()
        self.load()
        self.clock.return_value += 60
        self.drive.append(self.round())
        onenote.follow_changes()
        self.listing["pages"][0]["modified"] = "m2"
        self.assertTrue(self.cached()["current"])
        self.load()
        self.assertEqual(len(self.page_reads()), 1)

    def test_where_nothing_follows_the_section_the_listed_timestamp_decides_as_before(self):
        self.granted.return_value = False
        self.load()
        self.clock.return_value += 86400
        self.assertTrue(self.cached()["current"])
        self.load()
        self.assertEqual(len(self.page_reads()), 1)
        self.assertEqual(self.drive_urls, [])
        self.listing["pages"][0]["modified"] = "m2"
        self.assertFalse(self.cached()["current"])
        self.load()
        self.assertEqual(len(self.page_reads()), 2)

    def test_a_shared_notebooks_page_is_vouched_for_by_its_sections_file(self):
        self.listing["notebooks"], self.listing["sections"] = [SHARED], [THEIR_SECTION]
        marker = (200, {"id": "1111111111111111!8", "eTag": "e1", "cTag": "c1"})
        self.drive.append(marker)
        onenote.follow_changes(THEIR_SECTION["id"])
        self.clock.return_value += changes.SETTLE
        loaded = self.load("theirs")
        self.clock.return_value += 86400
        self.drive.append(marker)
        self.assertEqual(self.load("theirs")["body"], loaded["body"])
        self.assertEqual(len(self.page_reads()), 1)
        self.clock.return_value += 86400
        self.remote = page_html(note("changed by its owner"))
        self.drive.append((200, {"id": "1111111111111111!8", "eTag": "e2", "cTag": "c2"}))
        self.assertEqual(self.load("theirs")["body"], "changed by its owner")
        self.assertEqual(len(self.page_reads()), 2)

    def test_a_save_keeps_the_note_it_wrote_and_its_own_report_does_not_unsettle_it(self):
        self.follow()
        loaded = self.load()
        self.clock.return_value += 300
        self.drive.append(self.round())          # the minute's round, before the save
        onenote.follow_changes()
        self.clock.return_value += 20
        saved = self.save(note("written here"), loaded["view"])
        self.assertTrue(saved["ok"], saved)
        reads = len(self.page_reads())
        self.clock.return_value += 40
        self.drive.append(self.round("ABCDEF0123456789!101"))     # OneDrive reports the save
        onenote.follow_changes()
        cached = self.cached()
        self.assertTrue(cached["current"])
        self.assertEqual(cached["body"], "written here")
        self.assertEqual(self.load()["body"], "written here")
        self.assertEqual(len(self.page_reads()), reads)
        # The view a kept page opens under saves on from the saved note.
        later = self.save(note("written here\n\nand more"), cached["view"])
        self.assertTrue(later["ok"], later)
        self.assertFalse(later["merged"])

    def test_a_save_that_fails_after_its_first_write_keeps_no_page(self):
        loaded = self.load()
        self.assertTrue(self.stage(note("written before the failure", "New"), loaded["view"]).get("ok"))
        with patch.object(onenote, "write_title", side_effect=onenote.msgraph.GraphError("the connection dropped")):
            failed = self.invoke(onenote.run, ["onenote.py", "update", "page", self.update_payload(loaded["view"])])
        self.assertIn("the connection dropped", failed["error"])
        self.assertIn("written before the failure", self.remote)
        self.assertEqual(self.cached()["recovered"], True)
        with self.store() as journal:
            journal._state["draft"] = None     # as if the draft were resolved elsewhere
            journal._persist()
        self.assertEqual(self.cached(), {"miss": True}, "the page from before the write is not kept")

    def test_a_save_reported_long_after_it_was_made_has_the_page_read_again(self):
        # The window went away right after the save, and the next round, a
        # day later, reports a change that may hold anyone's.
        self.follow()
        loaded = self.load()
        self.assertTrue(self.save(note("written here"), loaded["view"])["ok"])
        reads = len(self.page_reads())
        self.clock.return_value += 86400
        self.assertFalse(self.cached()["current"])
        self.remote = page_html(note("written here\n\nand on the phone"))
        self.drive.append(self.round("ABCDEF0123456789!101"))
        self.assertEqual(self.load()["body"], "written here  \nand on the phone")
        self.assertEqual(len(self.page_reads()), reads + 1)

    def test_a_read_that_came_back_in_part_takes_the_page_kept_before_with_it(self):
        # Showing the kept page again after such a read would put back what
        # the read just replaced on screen, and ask for it again, for ever.
        self.follow()
        self.load()
        self.clock.return_value += 60
        self.drive.append(self.round("ABCDEF0123456789!101"))
        onenote.follow_changes()
        with patch.object(onenote, "read_list_levels", side_effect=onenote.onenote_web.WebError("no answer")):
            again = self.load()
        self.assertFalse(again["editable"])
        self.assertEqual(self.cached(), {"miss": True})
        self.assertTrue(self.load()["editable"])
        self.assertFalse(self.cached().get("miss"))
        with patch.object(onenote, "read_list_levels", side_effect=onenote.onenote_web.WebError("no answer")):
            self.clock.return_value += 60
            self.assertFalse(self.invoke(onenote.cmd_onenote_page_check, "page")["editable"])
        self.assertEqual(self.cached(), {"miss": True})

    def test_a_page_the_listing_does_not_hold_is_not_known_current(self):
        self.granted.return_value = False
        self.listing["pages"] = []
        self.load()
        self.assertTrue(self.cached()["current"], "just read")
        self.clock.return_value += 60
        self.assertFalse(self.cached()["current"])

    def test_a_conflict_writes_nothing_and_keeps_the_page_as_read(self):
        loaded = self.load()
        self.remote = page_html(note("PHONE\n\nmiddle\n\nthree"))
        self.clock.return_value += onenote.RECENT_READ
        result = self.save(note("APP\n\nmiddle\n\nthree"), loaded["view"])
        self.assertTrue(result["conflict"])
        self.assertTrue(os.path.isfile(onenote.kept_page_path("page")))

    def test_a_draft_is_recovered_from_this_device_before_any_kept_page(self):
        loaded = self.load()
        self.assertTrue(self.stage(note("typed and not saved"), loaded["view"]).get("ok"))
        self.calls.clear()
        cached = self.cached()
        self.assertTrue(cached["recovered"] and cached["current"])
        self.assertEqual(cached["body"], "typed and not saved")
        self.assertEqual(self.calls, [])

    def test_a_check_reads_the_page_again_and_keeps_it(self):
        self.follow()
        self.load()
        self.remote = page_html(note("edited on the phone"))
        self.clock.return_value += 60
        checked = self.invoke(onenote.cmd_onenote_page_check, "page")
        self.assertEqual(checked["body"], "edited on the phone")
        self.assertNotIn("view", checked)
        self.assertEqual(len(self.page_reads()), 2)
        # The reload that follows shows what the check read, without reading it again.
        self.clock.return_value += 2
        self.assertEqual(self.cached()["body"], "edited on the phone")
        self.assertTrue(self.cached()["current"])
        self.assertEqual(self.invoke(onenote.cmd_onenote_page_check, "page")["body"], "edited on the phone")
        self.assertEqual(len(self.page_reads()), 2)

    def test_a_check_is_optional_work(self):
        self.load()
        self.clock.return_value += 60
        seen = []
        original = self.graph

        def reading(method, path, data=None, content_type=None, **options):
            seen.append(onenote.msgraph.settings.background_reserve)
            return original(method, path, data, content_type, **options)

        with patch.object(onenote, "graph_raw", reading):
            self.invoke(onenote.cmd_onenote_page_check, "page")
        self.assertEqual(seen, [20])

    def test_a_page_whose_pictures_left_the_cache_is_read_again(self):
        picture = Path(self.temp.name) / "picture.png"
        picture.write_bytes(b"png")
        onenote.keep_page("page", {"title": "T", "body": "![alt](%s)" % picture.as_uri(), "editable": True}, 100000.0)
        self.assertEqual(self.cached()["body"], "![alt](%s)" % picture.as_uri())
        picture.unlink()
        self.assertEqual(self.cached(), {"miss": True})

    def test_a_page_read_only_for_now_is_not_kept(self):
        with patch.object(onenote, "read_list_levels", side_effect=onenote.onenote_web.WebError("no answer")):
            loaded = self.load()
        self.assertFalse(loaded["editable"])
        self.assertEqual(self.cached(), {"miss": True})

    def test_a_kept_page_is_read_only_where_the_notebook_is_now(self):
        self.load()
        self.assertTrue(self.cached()["editable"])
        self.listing["notebooks"][0] = dict(NOTEBOOK, userRole="Reader")
        cached = self.cached()
        self.assertFalse(cached["editable"])
        self.assertEqual(cached["reason"], onenote.READ_ONLY_REASON)

    def test_a_page_too_large_to_keep_is_read_each_time(self):
        self.load()
        with patch.object(onenote, "MAX_KEPT_PAGE", 64):
            onenote.keep_page("page", {"title": "T", "body": "x" * 200, "editable": True}, 100000.0)
        self.assertEqual(self.cached(), {"miss": True})

    def test_only_this_accounts_pages_are_opened_and_what_is_not_a_kept_page_is_a_miss(self):
        self.load()
        path = Path(onenote.kept_page_path("page"))
        with patch.object(onenote.msgraph, "current_session", return_value="someone else"):
            self.assertIsNone(onenote.kept_page("page"))
        entry = json.loads(path.read_text())
        # A read stamped ahead of the clock, which was set back since, would
        # pass for a page just read for as long as the clock was moved.
        for broken in (dict(entry, page="another"), dict(entry, body=7), dict(entry, editable="yes"),
                       dict(entry, readAt="soon"), dict(entry, readAt=entry["readAt"] + 1),
                       dict(entry, readAt=float("inf")), dict(entry, readAt=True),
                       {key: entry[key] for key in entry if key != "modified"}):
            with self.subTest(broken=sorted(broken)):
                path.write_text(json.dumps(broken))
                self.assertIsNone(onenote.kept_page("page"))

    def test_a_page_that_could_not_be_kept_takes_the_one_kept_before_with_it(self):
        self.load()
        self.remote = page_html(note("edited on the phone"))
        self.clock.return_value += 600
        with patch.object(onenote.msgraph, "save_for_session", side_effect=OSError("disk full")):
            self.assertEqual(self.invoke(onenote.cmd_onenote_page_check, "page")["body"], "edited on the phone")
        # The page kept before is not the page any more: shown again, it
        # would be confirmed, found to differ and shown again, over and over.
        self.assertEqual(self.cached(), {"miss": True})

    def test_a_ledger_that_cannot_be_kept_leaves_the_page_to_be_read(self):
        self.follow()
        self.load()
        self.clock.return_value += 600
        self.drive.append(self.round())
        with patch.object(onenote, "change_ledger", side_effect=OSError("disk full")):
            self.assertNotIn("error", self.load())
        self.assertEqual(len(self.page_reads()), 2)

    def test_the_check_a_save_left_owed_is_made_by_the_read_that_follows_it(self):
        self.follow()
        loaded = self.load()
        self.clock.return_value += 300
        self.drive.append(self.round())
        onenote.follow_changes()
        self.clock.return_value += 20
        self.assertTrue(self.save(note("written here"), loaded["view"])["ok"])
        self.clock.return_value += 40

        def due(*answers):
            self.drive.extend(answers)
            return self.invoke(onenote.cmd_changes, SECTION["id"], "page")

        self.assertEqual(due(self.round("ABCDEF0123456789!101")), {"check": False})
        self.clock.return_value += changes.SETTLE
        self.assertEqual(due(self.round()), {"check": True})
        # The check is asked for and put off: nothing was read, and it is owed still.
        with patch.object(onenote, "read_page", side_effect=onenote.ratelimit.Deferred(30)):
            with self.assertRaises(onenote.ratelimit.Deferred):
                onenote.cmd_onenote_page_check("page")
        self.clock.return_value += 60
        self.assertEqual(due(self.round()), {"check": True})
        self.invoke(onenote.cmd_onenote_page_check, "page")
        self.assertEqual(due(self.round()), {"check": False})

    def test_a_new_page_is_kept_and_its_report_is_this_apps_own(self):
        self.follow()
        made = {"id": "new", "title": "Fresh", "lastModifiedDateTime": "2026-01-01T00:00:00Z"}
        with patch.object(onenote, "graph_raw", return_value=(201, json.dumps(made))), \
                patch.object(onenote, "read_payload", return_value={"title": "Fresh"}), \
                patch.object(onenote, "merge_account", return_value="client:account"), \
                patch.object(onenote, "save_listing"), patch.object(onenote, "content_index"):
            created = self.invoke(onenote.cmd_onenote_create, SECTION["id"], "-")
        self.assertTrue(created["ok"], created)
        self.listing["pages"].append({"id": "new", "sectionId": SECTION["id"], "modified": created["page"]["modified"]})
        opened = self.cached("new")
        self.assertEqual((opened["title"], opened["body"], opened["current"]), ("Fresh", "", True))
        self.assertEqual(onenote.read_ledger().state["written"], {SECTION["id"]: self.clock.return_value})

    def test_pages_that_are_gone_are_no_longer_kept(self):
        self.load()
        with patch.object(onenote, "content_index"):
            onenote.discard_pages(["page"])
        self.assertFalse(os.path.exists(onenote.kept_page_path("page")))

    def test_deleting_a_page_and_clearing_the_cache_take_the_kept_page(self):
        self.follow()
        self.load()
        with patch.object(onenote, "graph_raw", return_value=(204, "")), patch.object(onenote, "save_listing"), \
                patch.object(onenote, "content_index"):
            self.assertTrue(self.invoke(onenote.cmd_onenote_delete, "page")["ok"])
        self.assertFalse(os.path.exists(onenote.kept_page_path("page")))
        self.assertEqual(onenote.read_ledger().state["written"], {SECTION["id"]: self.clock.return_value},
                         "the delete's report is this app's own")
        self.listing["pages"].append({"id": "page", "sectionId": SECTION["id"], "modified": "m1"})
        self.load()
        self.assertTrue(os.path.exists(onenote.kept_page_path("page")))
        self.invoke(onenote.main, ["onenote.py", "clear-cache"])
        self.assertFalse(os.path.exists(onenote.ONENOTE_PAGES_DIR))

    def test_the_pages_kept_are_bounded(self):
        with patch.object(onenote, "MAX_KEPT_PAGES", 3):
            for index in range(5):
                self.clock.return_value += 1
                onenote.keep_page("page-%d" % index, {"title": "T", "body": "b", "editable": True}, self.clock.return_value)
                os.utime(onenote.kept_page_path("page-%d" % index), (index, index))
        self.assertEqual(len(os.listdir(onenote.ONENOTE_PAGES_DIR)), 3)
        self.assertFalse(os.path.exists(onenote.kept_page_path("page-0")))
        self.assertTrue(os.path.exists(onenote.kept_page_path("page-4")))


if __name__ == "__main__":
    unittest.main()
