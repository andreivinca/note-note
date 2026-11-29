"""Synthetic tests for the changes OneDrive reports: no account or network."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

WORK = tempfile.TemporaryDirectory(prefix="note-note-onenote-changes-")
for variable, subdir in (("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
                         ("XDG_CONFIG_HOME", "config"), ("NOTE_NOTE_RATE_DIR", "rate")):
    os.environ[variable] = str(Path(WORK.name) / subdir)

import onenote  # noqa: E402
import ratelimit  # noqa: E402
import section_changes as changes  # noqa: E402

DELTA = onenote.msgraph.GRAPH + "/me/drive/root/delta"
OWNED = {"id": "0-ABCDEF0123456789!100", "userRole": "Owner"}
SHARED = {"id": "0-1111111111111111!7", "userRole": "Contributor"}
READ = {"id": "0-2222222222222222!3", "userRole": "Reader"}
WORK_NOTEBOOK = {"id": "1-work-notebook", "userRole": "Owner"}
FIRST, SECOND = "0-ABCDEF0123456789!101", "0-ABCDEF0123456789!102"
THEIRS, READ_ONLY, AT_WORK = "0-1111111111111111!8", "0-2222222222222222!4", "1-work-section"
SECTIONS = [{"id": FIRST, "notebookId": OWNED["id"]}, {"id": SECOND, "notebookId": OWNED["id"]},
            {"id": THEIRS, "notebookId": SHARED["id"]}, {"id": READ_ONLY, "notebookId": READ["id"]},
            {"id": AT_WORK, "notebookId": WORK_NOTEBOOK["id"]}]
NOTEBOOKS = [OWNED, SHARED, READ, WORK_NOTEBOOK]
TRACKED = [FIRST, SECOND]
THEIR_FILE = "/drives/1111111111111111/items/1111111111111111%218?$select=id,eTag,cTag"


class Graph:
    """Answers each request with the next response, and keeps the URLs asked for."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.urls = []

    def __call__(self, method, url, max_bytes=None):
        self.urls.append(url)
        return self.responses.pop(0)


def page(items, next_link=None, delta_link=None):
    body = {"value": [{"id": item} for item in items]}
    if next_link:
        body["@odata.nextLink"] = next_link
    if delta_link:
        body["@odata.deltaLink"] = delta_link
    return 200, body


def file(etag, ctag="c1", item="1111111111111111!8"):
    return 200, {"id": item, "eTag": etag, "cTag": ctag}


class ReadTests(unittest.TestCase):
    def test_only_sections_of_owned_personal_notebooks_are_tracked(self):
        sections = SECTIONS + [{"id": "1-not-personal", "notebookId": OWNED["id"]}]
        self.assertEqual(changes.tracked(NOTEBOOKS, sections), TRACKED)

    def test_sections_of_personal_notebooks_shared_with_the_account_are_watchable(self):
        sections = SECTIONS + [{"id": "1-not-personal", "notebookId": SHARED["id"]}]
        self.assertEqual(changes.watchable(NOTEBOOKS, sections), [THEIRS, READ_ONLY])

    def test_a_first_round_starts_at_now_and_counts_every_section_as_changed(self):
        graph = Graph(page([], delta_link=DELTA + "?token=now"))
        self.assertEqual(changes.read(graph, None, TRACKED),
                         changes.Round(TRACKED, DELTA + "?token=now", restarted=True))
        self.assertEqual(graph.urls, [changes.START])

    def test_a_round_names_the_tracked_sections_whose_files_changed(self):
        graph = Graph(page(["abcdef0123456789!102", "ABCDEF0123456789!999"], next_link=DELTA + "?token=b"),
                      page(["1111111111111111!8", "ABCDEF0123456789!100"], delta_link=DELTA + "?token=c"))
        self.assertEqual(changes.read(graph, DELTA + "?token=a", TRACKED), changes.Round([SECOND], DELTA + "?token=c"))
        self.assertEqual(graph.urls, [DELTA + "?token=a", DELTA + "?token=b"])

    def test_an_expired_cursor_starts_again_and_counts_every_section_as_changed(self):
        graph = Graph((410, {"error": {"code": "resyncRequired"}}), page([], delta_link=DELTA + "?token=new"))
        self.assertEqual(changes.read(graph, DELTA + "?token=old", TRACKED),
                         changes.Round(TRACKED, DELTA + "?token=new", restarted=True))

    def test_a_long_round_keeps_its_place_for_the_next_and_says_it_has_more_to_read(self):
        responses = [page(["ABCDEF0123456789!101"], next_link=DELTA + "?token=%d" % index)
                     for index in range(changes.MAX_PAGES)]
        graph = Graph(*responses)
        self.assertEqual(changes.read(graph, DELTA + "?token=start", TRACKED),
                         changes.Round([FIRST], DELTA + "?token=%d" % (changes.MAX_PAGES - 1), caught_up=False))
        self.assertEqual(len(graph.urls), changes.MAX_PAGES)

    def test_a_cursor_must_continue_a_graph_drive_delta(self):
        for url in ("https://graph.microsoft.com.evil.example/v1.0/drives/a/root/delta",
                    onenote.msgraph.GRAPH + "/me/onenote/pages", "http://graph.microsoft.com/v1.0/drives/a/root/delta",
                    None, 7):
            with self.subTest(url=url):
                self.assertEqual(changes.cursor_url(url), "")
        graph = Graph(page([], delta_link=DELTA + "?token=now"))
        self.assertTrue(changes.read(graph, onenote.msgraph.GRAPH + "/me/onenote/pages", TRACKED).restarted)
        self.assertEqual(graph.urls, [changes.START])

    def test_a_failed_round_or_a_round_without_a_cursor_is_an_error(self):
        for response in ((503, {}), (200, {"value": "not a list"}), page(["ABCDEF0123456789!101"])):
            with self.subTest(response=response), self.assertRaises(onenote.msgraph.GraphError):
                changes.read(Graph(response), DELTA + "?token=a", TRACKED)

    def test_a_watched_files_marker_is_read_from_its_owners_drive(self):
        graph = Graph(file("e1", "c1"))
        self.assertEqual(changes.marker(graph, THEIRS), "e1 c1")
        self.assertEqual(graph.urls, [THEIR_FILE])
        # A drive ID keeps the leading zeros its items' IDs drop.
        graph = Graph(file("e1", item="15CAE1537A887F1!126"))
        changes.marker(graph, "0-15CAE1537A887F1!126")
        self.assertTrue(graph.urls[0].startswith("/drives/015CAE1537A887F1/items/15CAE1537A887F1%21126?"))

    def test_a_file_onedrive_does_not_show_the_account_has_no_marker(self):
        for status in (403, 404):
            with self.subTest(status=status):
                self.assertIsNone(changes.marker(Graph((status, {"error": {}})), THEIRS))

    def test_an_answer_that_is_not_the_file_is_an_error(self):
        for response in ((503, {}), (200, []), file("e1", item="1111111111111111!9"), (200, {"id": "1111111111111111!8"})):
            with self.subTest(response=response), self.assertRaises(onenote.msgraph.GraphError):
                changes.marker(Graph(response), THEIRS)


class LedgerTests(unittest.TestCase):
    """Times are seconds on a clock the test holds."""

    def followed(self, now=1000.0):
        """A ledger that has followed both tracked sections since long ago."""
        ledger = changes.Ledger({}, now)
        ledger.record_round(now - 10000, TRACKED, changes.Round(TRACKED, "cursor", restarted=True))
        ledger.record_round(now, TRACKED, changes.Round([], "cursor"))
        return ledger

    def due(self, ledger, now, section=FIRST, own=True, read_at=None):
        """Whether the open page is due: one whose read has no known time,
        unless `read_at` gives it."""
        return ledger.check_due(now, section, own, read_at)

    def test_a_state_that_is_not_a_ledgers_reads_as_an_empty_one(self):
        for state in (None, [], {"changed": [], "owed": "soon", "written": 3, "watched": None}):
            with self.subTest(state=state):
                ledger = changes.Ledger(state, 1000.0)
                self.assertIsNone(ledger.cursor)
                self.assertTrue(self.due(ledger, 1000.0))

    def test_what_a_damaged_state_holds_that_is_no_time_is_left_out(self):
        # Each of these once stopped the command that met it.
        state = {"cursor": 7, "roundAt": "noon",
                 "changed": {FIRST: "yesterday", SECOND: 900.0, 3: 900.0},
                 "owed": {FIRST: None, SECOND: True}, "written": {FIRST: [1], SECOND: float("nan")},
                 "watched": {THEIRS: "x", READ_ONLY: {"marker": 5, "at": 900.0}}}
        ledger = changes.Ledger(state, 1000.0)
        self.assertEqual(ledger.state, {"changed": {SECOND: 900.0}, "owed": {}, "written": {}, "watched": {}})
        self.assertTrue(self.due(ledger, 1000.0))
        self.assertTrue(self.due(ledger, 1000.0, THEIRS, own=False))
        self.assertFalse(ledger.current(1000.0, SECOND, True))
        ledger.record_marker(1000.0, THEIRS, "e1 c1")

    def test_a_time_ahead_of_the_clock_is_left_out(self):
        # The clock was set back an hour after these were written.
        ledger = self.followed(20000.0)
        ledger.record_write(20000.0, FIRST)
        ledger.record_marker(20000.0, THEIRS, "e1 c1")
        back = changes.Ledger(json.loads(json.dumps(ledger.state)), 1400.0)
        self.assertEqual(back.state, {"changed": {}, "owed": {}, "written": {}, "watched": {}, "cursor": "cursor"})
        self.assertFalse(back.current(1400.0, FIRST, True), "a round in the future has not looked")
        # The round that follows meets its sections again, and no write
        # this clock never saw explains what it reports.
        back.record_round(1400.0, TRACKED, changes.Round([], "cursor"))
        self.assertFalse(back.unchanged_since(FIRST, 1400.0))
        self.assertTrue(self.due(back, 1400.0))
        # The check owed after a write is the one time that lies ahead.
        owing = changes.Ledger({"owed": {FIRST: 1400.0 + changes.SETTLE, SECOND: 1401.0 + changes.SETTLE}}, 1400.0)
        self.assertEqual(owing.state["owed"], {FIRST: 1400.0 + changes.SETTLE})

    def test_a_new_cursor_counts_every_tracked_section_as_changed(self):
        ledger = changes.Ledger({}, 1000.0)
        ledger.record_round(1000.0, TRACKED, changes.Round(TRACKED, "cursor", restarted=True))
        self.assertEqual(ledger.cursor, "cursor")
        self.assertTrue(self.due(ledger, 1000.0))
        self.assertFalse(ledger.unchanged_since(FIRST, 1000.0 + changes.SETTLE - 1))
        self.assertTrue(ledger.unchanged_since(FIRST, 1000.0 + changes.SETTLE))

    def test_a_section_met_for_the_first_time_counts_as_changed(self):
        ledger = self.followed()
        new = "0-ABCDEF0123456789!103"
        ledger.record_round(1060.0, TRACKED + [new], changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, 1060.0, new))
        self.assertFalse(self.due(ledger, 1060.0))

    def test_a_quiet_section_is_not_due_and_its_pages_stand(self):
        ledger = self.followed()
        self.assertFalse(self.due(ledger, 1000.0))
        self.assertFalse(self.due(ledger, 1000.0, read_at=500.0))
        self.assertTrue(ledger.unchanged_since(FIRST, 500.0))

    def test_a_change_from_elsewhere_is_due_while_graph_catches_up(self):
        ledger = self.followed()
        ledger.record_round(1060.0, TRACKED, changes.Round([FIRST], "cursor"))
        self.assertTrue(self.due(ledger, 1060.0))
        ledger.record_round(1120.0, TRACKED, changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, 1120.0))
        self.assertFalse(self.due(ledger, 1120.0, SECOND))
        late = 1060.0 + changes.SETTLE
        ledger.record_round(late, TRACKED, changes.Round([], "cursor"))
        self.assertFalse(self.due(ledger, late))
        # A page read before the change, or while Graph may still show the
        # page from before it, is no longer known to be the page.
        self.assertFalse(ledger.unchanged_since(FIRST, 1000.0))
        self.assertFalse(ledger.unchanged_since(FIRST, late - 1))
        self.assertTrue(ledger.unchanged_since(FIRST, late))
        self.assertTrue(ledger.unchanged_since(SECOND, 1000.0))

    def test_a_changed_section_is_due_until_its_page_is_read_once_graph_shows_the_change(self):
        ledger = self.followed()
        ledger.record_round(1060.0, TRACKED, changes.Round([FIRST], "cursor"))
        settled = 1060.0 + changes.SETTLE
        # Read every minute meanwhile, so the change shows as soon as Graph has it.
        for read_at in (1000.0, 1061.0, settled - 1):
            self.assertTrue(self.due(ledger, read_at + 1, read_at=read_at), read_at)
        # A check that was put off made no read: the page stays due however
        # long ago the section changed.
        ledger.record_round(settled + 600, TRACKED, changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, settled + 600, read_at=settled - 1))
        self.assertFalse(self.due(ledger, settled + 600, read_at=settled))
        # A page read once the change had settled was never due.
        self.assertFalse(self.due(ledger, settled + 600, read_at=settled + 300))

    def test_the_report_of_this_apps_own_write_owes_one_check_once_graph_has_caught_up(self):
        ledger = self.followed()
        ledger.record_write(1030.0, FIRST)
        ledger.record_round(1060.0, TRACKED, changes.Round([FIRST], "cursor"))
        self.assertFalse(self.due(ledger, 1060.0, read_at=1030.0))
        ledger.record_round(1120.0, TRACKED, changes.Round([], "cursor"))
        self.assertFalse(self.due(ledger, 1120.0, read_at=1030.0))
        due = 1060.0 + changes.SETTLE
        ledger.record_round(due, TRACKED, changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, due, read_at=1030.0))
        # The write does not unsettle the pages kept of its section.
        self.assertTrue(ledger.unchanged_since(FIRST, 500.0))

    def test_an_owed_check_is_owed_until_a_read_makes_it(self):
        ledger = self.followed()
        ledger.record_write(1030.0, FIRST)
        ledger.record_round(1060.0, TRACKED, changes.Round([FIRST], "cursor"))
        due = 1060.0 + changes.SETTLE
        ledger.record_round(due, TRACKED, changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, due))
        self.assertTrue(self.due(ledger, due), "asking does not make the check")
        # A read from before it was due is not the check.
        ledger.record_read(due - 1, FIRST)
        ledger.record_round(due + 60, TRACKED, changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, due + 60))
        ledger.record_read(due + 60, SECOND)
        self.assertTrue(self.due(ledger, due + 60), "nor is a read of another section")
        ledger.record_read(due + 60, FIRST)
        self.assertFalse(self.due(ledger, due + 60), "the owed check is made once")
        ledger.record_read(due + 61, FIRST)

    def test_saves_that_keep_coming_keep_the_owed_check_for_when_they_stop(self):
        ledger = self.followed()
        for now in (1060.0, 1120.0, 1180.0, 1240.0):
            ledger.record_write(now - 20, FIRST)
            ledger.record_round(now, TRACKED, changes.Round([FIRST], "cursor"))
            self.assertFalse(self.due(ledger, now), now)
        due = 1240.0 + changes.SETTLE
        ledger.record_round(due, TRACKED, changes.Round([], "cursor"))
        self.assertTrue(self.due(ledger, due))

    def test_a_report_long_after_a_write_is_a_change_from_elsewhere(self):
        ledger = self.followed()
        ledger.record_write(1000.0, FIRST)
        late = 1000.0 + changes.ECHO
        ledger.record_round(late, TRACKED, changes.Round([FIRST], "cursor"))
        self.assertTrue(self.due(ledger, late))
        self.assertFalse(ledger.unchanged_since(FIRST, late))

    def test_a_write_from_long_ago_explains_no_report(self):
        # The ledger looked a minute ago, so the report covers that minute
        # alone: the write is older than any report of it could be.
        ledger = self.followed()
        ledger.record_write(1000.0 - changes.ECHO, FIRST)
        ledger.record_round(1060.0, TRACKED, changes.Round([FIRST], "cursor"))
        self.assertTrue(self.due(ledger, 1060.0))
        self.assertFalse(ledger.unchanged_since(FIRST, 1060.0))

    def test_a_report_that_reaches_back_further_than_a_write_can_explain_is_a_change_from_elsewhere(self):
        # The window was hidden for hours, and a phone edited the section
        # meanwhile. The first round after it covers all of that time: this
        # app's save, moments before it, explains none of it.
        ledger = self.followed()
        hours_later = 1000.0 + 7200
        ledger.record_write(hours_later - 20, FIRST)
        ledger.record_round(hours_later, TRACKED, changes.Round([FIRST], "cursor"))
        self.assertTrue(self.due(ledger, hours_later))
        self.assertFalse(ledger.unchanged_since(FIRST, hours_later - 20))

    def test_a_round_that_did_not_reach_the_end_of_the_feed_leaves_the_ledger_stale(self):
        ledger = self.followed()
        ledger.record_round(1060.0, TRACKED, changes.Round([FIRST], "more", caught_up=False))
        self.assertEqual(ledger.cursor, "more")
        self.assertFalse(ledger.unchanged_since(FIRST, 1000.0), "what it found is recorded")
        self.assertTrue(ledger.current(1000.0 + changes.CURRENT, SECOND, True))
        late = 1000.0 + changes.CURRENT + 1
        self.assertFalse(ledger.current(late, SECOND, True), "the sections it did not name are not vouched for")
        self.assertTrue(self.due(ledger, late, SECOND))
        # The round that reads the rest finds the write's report within reach.
        ledger.record_write(1100.0, SECOND)
        ledger.record_round(1120.0, TRACKED, changes.Round([SECOND], "end"))
        self.assertFalse(ledger.unchanged_since(SECOND, 1120.0),
                         "its report reaches back to the last round that caught up")

    def test_a_write_explains_no_change_of_another_section(self):
        ledger = self.followed()
        ledger.record_write(1030.0, FIRST)
        ledger.record_round(1060.0, TRACKED, changes.Round([SECOND], "cursor"))
        self.assertTrue(self.due(ledger, 1060.0, SECOND))

    def test_a_new_cursor_is_never_taken_for_a_writes_echo(self):
        ledger = self.followed()
        ledger.record_write(1030.0, FIRST)
        ledger.record_round(1060.0, TRACKED, changes.Round(TRACKED, "new", restarted=True))
        self.assertTrue(self.due(ledger, 1060.0))
        self.assertFalse(ledger.unchanged_since(FIRST, 1060.0))

    def test_a_ledger_that_has_not_looked_lately_says_so(self):
        ledger = self.followed()
        self.assertTrue(ledger.current(1000.0 + changes.CURRENT, FIRST, True))
        self.assertFalse(ledger.current(1000.0 + changes.CURRENT + 1, FIRST, True))
        self.assertTrue(self.due(ledger, 1000.0 + changes.CURRENT + 1))
        self.assertFalse(ledger.current(1000.0, "0-ABCDEF0123456789!999", True))
        self.assertFalse(ledger.unchanged_since("0-ABCDEF0123456789!999", 1000.0))

    def test_a_watched_file_changes_when_its_marker_does(self):
        ledger = changes.Ledger({}, 1000.0)
        self.assertTrue(self.due(ledger, 1000.0, THEIRS, own=False))
        ledger.record_marker(1000.0, THEIRS, "e1 c1")
        self.assertTrue(self.due(ledger, 1000.0, THEIRS, own=False), "a first look says nothing of what came before")
        settled = 1000.0 + changes.SETTLE
        ledger.record_marker(settled, THEIRS, "e1 c1")
        self.assertFalse(self.due(ledger, settled, THEIRS, own=False))
        self.assertTrue(ledger.unchanged_since(THEIRS, settled))
        ledger.record_marker(settled + 60, THEIRS, "e2 c1")
        self.assertTrue(self.due(ledger, settled + 60, THEIRS, own=False))
        self.assertFalse(ledger.unchanged_since(THEIRS, settled))
        # The account's own round says nothing of a file in another drive.
        self.assertFalse(ledger.current(settled + 60, THEIRS, True))
        self.assertFalse(ledger.current(settled + 60 + changes.CURRENT + 1, THEIRS, False))

    def test_a_watched_files_own_write_owes_one_check(self):
        ledger = changes.Ledger({}, 1000.0)
        ledger.record_marker(1000.0, THEIRS, "e1 c1")
        ledger.record_marker(1990.0, THEIRS, "e1 c1")
        ledger.record_write(2000.0, THEIRS)
        ledger.record_marker(2030.0, THEIRS, "e2 c2")
        self.assertFalse(self.due(ledger, 2030.0, THEIRS, own=False))
        due = 2030.0 + changes.SETTLE
        ledger.record_marker(due, THEIRS, "e2 c2")
        self.assertTrue(self.due(ledger, due, THEIRS, own=False))

    def test_a_watched_file_not_looked_at_for_long_is_not_explained_by_a_write(self):
        ledger = changes.Ledger({}, 1000.0)
        ledger.record_marker(1000.0, THEIRS, "e1 c1")
        ledger.record_write(9000.0, THEIRS)
        ledger.record_marker(9030.0, THEIRS, "e2 c2")
        self.assertTrue(self.due(ledger, 9030.0, THEIRS, own=False))
        self.assertFalse(ledger.unchanged_since(THEIRS, 9000.0))

    def test_only_the_sections_lately_watched_are_kept(self):
        ledger = changes.Ledger({}, 1000.0)
        for index in range(changes.MAX_WATCHED + 3):
            ledger.record_marker(1000.0 + index, "0-1111111111111111!%d" % index, "e")
        ledger.record_marker(2000.0, "0-1111111111111111!3", "e")
        ledger.keep([])
        watched = list(ledger.state["watched"])
        self.assertEqual(len(watched), changes.MAX_WATCHED)
        self.assertEqual(watched[-1], "0-1111111111111111!3")
        self.assertNotIn("0-1111111111111111!0", ledger.state["changed"])
        ledger.forget("0-1111111111111111!3")
        self.assertFalse(ledger.current(2000.0, "0-1111111111111111!3", False))

    def test_what_is_kept_of_a_section_goes_when_nothing_follows_it(self):
        ledger = self.followed()
        ledger.record_write(1000.0, SECOND)
        ledger.keep([FIRST])
        self.assertNotIn(SECOND, ledger.state["changed"])
        self.assertNotIn(SECOND, ledger.state["written"])
        self.assertIn(FIRST, ledger.state["changed"])


class CommandTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=WORK.name)
        self.addCleanup(self.temp.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(onenote, "ONENOTE_CHANGES", str(Path(self.temp.name) / "changes.json")).start()
        patch.object(onenote, "load_listing", return_value={"notebooks": NOTEBOOKS, "sections": SECTIONS}).start()
        self.granted = patch.object(onenote, "files_read_granted", return_value=True).start()
        self.clock = patch.object(onenote.time, "time", return_value=1000.0).start()

    def run_command(self, graph, section="", page=""):
        output = io.StringIO()
        with patch.object(onenote, "graph", graph), contextlib.redirect_stdout(output):
            try:
                onenote.cmd_changes(section, page)
            except SystemExit:
                pass
        return json.loads(output.getvalue())

    def ledger(self):
        return onenote.read_ledger()

    def quiet_round(self):
        return page([], delta_link=DELTA + "?token=next")

    def follow(self, section=FIRST):
        """Rounds until the section is followed and settled."""
        self.run_command(Graph(page([], delta_link=DELTA + "?token=a")), section)
        self.clock.return_value += changes.SETTLE
        self.assertEqual(self.run_command(Graph(self.quiet_round()), section), {"check": False})

    def test_without_onedrive_consent_nothing_is_asked_and_the_page_is_checked(self):
        self.granted.return_value = False
        graph = Graph()
        self.assertEqual(self.run_command(graph, FIRST), {"check": True})
        self.assertEqual(graph.urls, [])
        self.assertIsNone(self.ledger().cursor)

    def test_a_section_nothing_follows_is_checked_every_time(self):
        for section in (AT_WORK, "", "0-ABCDEF0123456789!unlisted"):
            with self.subTest(section=section):
                self.assertEqual(self.run_command(Graph(self.quiet_round()), section), {"check": True})

    def test_a_round_keeps_its_cursor_and_says_whether_the_open_section_is_due(self):
        self.follow()
        self.clock.return_value += 60
        graph = Graph(page(["ABCDEF0123456789!102"], delta_link=DELTA + "?token=b"))
        self.assertEqual(self.run_command(graph, FIRST), {"check": False})
        self.assertEqual(graph.urls, [DELTA + "?token=next"])
        self.assertEqual(self.ledger().cursor, DELTA + "?token=b")
        self.clock.return_value += 60
        graph = Graph(page(["ABCDEF0123456789!101"], delta_link=DELTA + "?token=c"))
        self.assertEqual(self.run_command(graph, FIRST), {"check": True})

    def test_this_apps_own_write_is_not_checked_until_graph_has_caught_up(self):
        self.follow()
        with onenote.writing(FIRST):
            self.clock.return_value += 5
        self.clock.return_value += 30
        changed = page(["ABCDEF0123456789!101"], delta_link=DELTA + "?token=next")
        self.assertEqual(self.run_command(Graph(changed), FIRST), {"check": False})
        self.clock.return_value += changes.SETTLE
        self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST), {"check": True})
        # Asked for, the check may still be put off: it is owed until a
        # read of a page of the section makes it.
        self.clock.return_value += 60
        self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST), {"check": True})
        with patch.object(onenote, "cached_resource", return_value={"sectionId": FIRST}):
            onenote.read_from_onenote("page", self.clock.return_value)
        self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST), {"check": False})

    def test_the_open_page_is_due_until_it_was_read_once_the_change_had_settled(self):
        self.follow()
        self.clock.return_value += 60
        changed_at = self.clock.return_value
        changed = page(["ABCDEF0123456789!101"], delta_link=DELTA + "?token=next")
        with patch.object(onenote, "kept_page", return_value={"readAt": changed_at - 60}) as kept:
            self.assertEqual(self.run_command(Graph(changed), FIRST, "page"), {"check": True})
            kept.assert_called_once_with("page")
            # Every check since was put off: the page on screen is still
            # the one read before the change.
            self.clock.return_value += changes.SETTLE + 600
            self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST, "page"), {"check": True})
            kept.return_value = {"readAt": changed_at + changes.SETTLE}
            self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST, "page"), {"check": False})
        # A page not kept has no time for its read: it is due while Graph catches up.
        with patch.object(onenote, "kept_page", return_value=None):
            self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST, "page"), {"check": False})
            self.clock.return_value += 60
            self.assertEqual(self.run_command(Graph(changed), FIRST, "page"), {"check": True})
            self.clock.return_value += changes.SETTLE
            self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST, "page"), {"check": False})

    def test_asking_whether_a_page_is_due_does_not_write_the_ledger(self):
        self.follow()
        with patch.object(onenote.msgraph, "save_for_session", side_effect=AssertionError("written")), \
                patch.object(onenote, "follow_changes"):
            self.assertEqual(self.run_command(Graph(), FIRST), {"check": False})

    def test_a_write_to_a_section_nothing_follows_is_not_recorded(self):
        self.follow()
        with onenote.writing(AT_WORK):
            pass
        with onenote.writing(FIRST):
            pass
        self.assertEqual(list(self.ledger().state["written"]), [FIRST])

    def test_what_is_kept_of_a_section_goes_when_it_leaves_the_listing(self):
        self.follow()
        with onenote.writing(FIRST):
            pass
        onenote.load_listing.return_value = {"notebooks": NOTEBOOKS, "sections": SECTIONS[1:]}
        self.clock.return_value += 60
        self.run_command(Graph(self.quiet_round()), SECOND)
        self.assertNotIn(FIRST, self.ledger().state["changed"])
        self.assertNotIn(FIRST, self.ledger().state["written"])
        # Listed again, it is met for the first time: what changed while it
        # was away is unknown.
        onenote.load_listing.return_value = {"notebooks": NOTEBOOKS, "sections": SECTIONS}
        self.clock.return_value += 60
        self.assertEqual(self.run_command(Graph(self.quiet_round()), FIRST), {"check": True})

    def test_a_watched_section_no_longer_followed_is_forgotten_by_an_account_that_owns_none(self):
        onenote.load_listing.return_value = {"notebooks": [SHARED], "sections": [SECTIONS[2]]}
        self.run_command(Graph(file("e1")), THEIRS)
        with onenote.change_ledger() as ledger:
            ledger.state["changed"]["0-1111111111111111!gone"] = 900.0
        self.clock.return_value += 60
        self.run_command(Graph(file("e1")), THEIRS)
        self.assertEqual(list(self.ledger().state["changed"]), [THEIRS])

    def test_a_shared_notebooks_open_section_is_watched_by_its_file(self):
        graph = Graph(page([], delta_link=DELTA + "?token=a"), file("e1"))
        self.assertEqual(self.run_command(graph, THEIRS), {"check": True})
        self.assertEqual(graph.urls, [changes.START, THEIR_FILE])
        self.clock.return_value += changes.SETTLE
        self.assertEqual(self.run_command(Graph(self.quiet_round(), file("e1")), THEIRS), {"check": False})
        self.clock.return_value += 60
        self.assertEqual(self.run_command(Graph(self.quiet_round(), file("e2")), THEIRS), {"check": True})

    def test_a_shared_notebook_is_watched_by_an_account_that_owns_none(self):
        onenote.load_listing.return_value = {"notebooks": [SHARED], "sections": [SECTIONS[2]]}
        graph = Graph(file("e1"))
        self.assertEqual(self.run_command(graph, THEIRS), {"check": True})
        self.assertEqual(graph.urls, [THEIR_FILE])
        self.clock.return_value += changes.SETTLE
        self.assertEqual(self.run_command(Graph(file("e1")), THEIRS), {"check": False})

    def test_a_file_onedrive_does_not_show_is_checked_as_before_and_the_round_is_kept(self):
        self.follow()
        self.clock.return_value += 60
        graph = Graph(page([], delta_link=DELTA + "?token=kept"), (403, {"error": {}}))
        self.assertEqual(self.run_command(graph, READ_ONLY), {"check": True})
        self.assertEqual(self.ledger().cursor, DELTA + "?token=kept")
        self.assertNotIn(READ_ONLY, self.ledger().state["watched"])

    def test_a_failed_look_at_a_watched_file_keeps_the_round_before_it(self):
        graph = Graph(page([], delta_link=DELTA + "?token=kept"), (503, {}))
        result = self.run_command(graph, THEIRS)
        self.assertIn("error", result)
        self.assertNotIn("kind", result)
        self.assertEqual(self.ledger().cursor, DELTA + "?token=kept")

    def test_a_paused_round_is_deferred_and_keeps_the_old_cursor(self):
        self.follow()
        for pause in (ratelimit.Deferred(12), ratelimit.Throttled(300)):
            def graph(method, url, max_bytes=None):
                raise pause
            with self.subTest(pause=type(pause).__name__):
                self.assertEqual(self.run_command(graph, FIRST), {"deferred": True, "retryAfter": pause.retry_after})
                self.assertEqual(self.ledger().cursor, DELTA + "?token=next")

    def test_a_failed_round_is_not_run_again_and_keeps_the_old_cursor(self):
        self.follow()
        result = self.run_command(Graph((503, {})), FIRST)
        self.assertIn("error", result)
        self.assertNotIn("kind", result)
        self.assertEqual(self.ledger().cursor, DELTA + "?token=next")

    def test_a_ledger_that_cannot_be_written_does_not_fail_the_write_or_the_read_it_records(self):
        with patch.object(onenote, "change_ledger", side_effect=OSError("disk full")) as ledger:
            with onenote.writing(FIRST):
                pass
            with patch.object(onenote, "cached_resource", return_value={"sectionId": FIRST}):
                onenote.read_from_onenote("page", 1000.0)
        self.assertEqual(ledger.call_count, 3)

    def test_another_accounts_ledger_is_not_read(self):
        self.follow()
        with patch.object(onenote.msgraph, "current_session", return_value="someone else"):
            self.assertIsNone(self.ledger().cursor)


if __name__ == "__main__":
    unittest.main()
