"""Which of the account's OneNote sections changed, and when, from OneDrive.

A OneNote section is a .one file in its notebook's OneDrive folder, and a
change to any of its pages - made here, in OneNote's apps or by someone the
notebook is shared with - changes that file. OneDrive says so in two ways,
both official Graph APIs (OneNote has no change feed of its own):

- **The account's own drive** has a delta: one request lists the files
  changed since a cursor, so one round covers every notebook the account
  owns (`tracked`, `read`).
- **A notebook shared with the account** lives in its owner's drive, which
  that cursor does not follow. One of its sections is watched by its file's
  change marker instead, one request for the one file (`watchable`,
  `marker`).

Either names the section, never the page. What they report is kept in a
ledger (`Ledger`): when each section was last seen to change, and which
reports follow this app's own writes. From it the provider answers the two
questions it has: whether the open page is due a check, and whether a page
read earlier is still what OneNote holds. See docs/onenote-changes.md.
"""
from dataclasses import dataclass
import urllib.parse

import msgraph
from onenote_web import PERSONAL_ID, drive_of

# A cursor at "now" costs one request, where one from the start would list
# every file the drive holds first. A section's ID holds its file's item ID
# (PERSONAL_ID), so the item ID is all a change needs to carry.
START = "/me/drive/root/delta?token=latest&$select=id"
# The pages one round follows before it keeps its place for the next: a
# drive busy with other files, a phone uploading photos, can list thousands.
MAX_PAGES = 10
MAX_BODY = 4 * 1024 * 1024
# Seconds Graph's OneNote API may take to show a change OneDrive already
# reports: about a minute and a half, measured (docs/onenote-changes.md). A
# page read sooner after a report may be the page from before it.
SETTLE = 150
# Seconds after this app wrote to a section in which OneDrive's report of a
# change there is taken for that write's own: a round runs every minute, and
# showed a change ten to twenty seconds after the file took it. The report
# must also cover no more than this: one that reaches further back may hold
# anyone's change.
ECHO = 120
# Seconds the ledger's last look at a section stands for now: the minute
# between two rounds, and the time one takes.
CURRENT = 90
# The sections watched in other accounts' drives: the ones lately open.
MAX_WATCHED = 16


def tracked(notebooks, sections):
    """The IDs of the sections whose files are in the account's own drive."""
    owned = {notebook.get("id") for notebook in notebooks
             if str(notebook.get("userRole", "")).lower() == "owner"
             and PERSONAL_ID.fullmatch(str(notebook.get("id", "")))}
    return [section["id"] for section in sections
            if section.get("notebookId") in owned and PERSONAL_ID.fullmatch(str(section.get("id", "")))]


def watchable(notebooks, sections):
    """The IDs of the sections whose files are in another account's personal
    drive: those of a personal notebook shared with this account."""
    shared = {notebook.get("id") for notebook in notebooks
              if str(notebook.get("userRole", "")).lower() != "owner"
              and PERSONAL_ID.fullmatch(str(notebook.get("id", "")))}
    return [section["id"] for section in sections
            if section.get("notebookId") in shared and PERSONAL_ID.fullmatch(str(section.get("id", "")))]


def cursor_url(url):
    """`url` when it continues a drive delta, otherwise "". A cursor arrives
    in a response, so it is remote content: it must be a Graph URL for a
    drive, which also keeps it on the provider's OneDrive budget."""
    if not isinstance(url, str) or not msgraph.graph_url(url):
        return ""
    return url if urllib.parse.urlsplit(url).path.startswith(msgraph.DRIVE_PATHS) else ""


def start(graph):
    """A new cursor at now."""
    status, body = graph("GET", START, max_bytes=MAX_BODY)
    cursor = cursor_url(body.get("@odata.deltaLink")) if status == 200 and isinstance(body, dict) else ""
    if not cursor:
        raise msgraph.GraphError("OneDrive did not start a change cursor (HTTP %s)" % status)
    return cursor


@dataclass
class Round:
    """What one round of the account's drive found: the tracked sections
    whose files changed and the cursor for the next round. `restarted`: this
    round started the cursor, before which nothing is known, so every
    tracked section counts as changed. `caught_up`: it read the feed to its
    end; one that stopped at MAX_PAGES has more to read, and says nothing of
    the sections it did not name."""
    changed: list
    cursor: str
    restarted: bool = False
    caught_up: bool = True


def read(graph, cursor, sections):
    """One round from `cursor` over the tracked `sections`.

    Without a cursor, or with one OneDrive no longer keeps (410), a new one
    starts at now. A round follows at most MAX_PAGES pages and keeps its
    place in the rest, so what it read is answered now and the rest in the
    next round.
    """
    by_item = {PERSONAL_ID.fullmatch(section).group(1).casefold(): section for section in sections}
    url = cursor_url(cursor)
    if not url:
        return Round(list(sections), start(graph), restarted=True)
    changed = set()
    for _ in range(MAX_PAGES):
        status, body = graph("GET", url, max_bytes=MAX_BODY)
        if status == 410:
            return Round(list(sections), start(graph), restarted=True)
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("value"), list):
            raise msgraph.GraphError("OneDrive did not list the changed files (HTTP %s)" % status)
        for item in body["value"]:
            section = by_item.get(str(item.get("id", "")).casefold()) if isinstance(item, dict) else None
            if section:
                changed.add(section)
        url = cursor_url(body.get("@odata.nextLink"))
        if not url:
            following = cursor_url(body.get("@odata.deltaLink"))
            if not following:
                raise msgraph.GraphError("OneDrive returned no change cursor")
            return Round(sorted(changed), following)
    return Round(sorted(changed), url, caught_up=False)


def marker(graph, section_id):
    """The change marker of a watchable section's file, in its owner's
    drive: a text that differs whenever the file has changed. None when
    OneDrive does not show this account the file, which leaves the section
    unwatched."""
    item_id = PERSONAL_ID.fullmatch(section_id).group(1)
    path = "/drives/%s/items/%s?$select=id,eTag,cTag" % (drive_of(item_id), urllib.parse.quote(item_id, safe=""))
    status, item = graph("GET", path, max_bytes=MAX_BODY)
    if status in (403, 404):
        return None
    if (status != 200 or not isinstance(item, dict) or str(item.get("id", "")).casefold() != item_id.casefold()
            or not isinstance(item.get("eTag"), str) or not item["eTag"]):
        raise msgraph.GraphError("OneDrive did not describe the section's file (HTTP %s)" % status)
    return "%s %s" % (item["eTag"], item.get("cTag", ""))


def is_time(at, latest):
    """Whether `at` is a time, in epoch seconds, no later than `latest`."""
    return type(at) in (int, float) and 0 <= at <= latest


def times(entries, latest):
    """The section -> time entries of `entries` that are times no later
    than `latest`."""
    if not isinstance(entries, dict):
        return {}
    return {key: at for key, at in entries.items() if isinstance(key, str) and is_time(at, latest)}


class Ledger:
    """When each section was last seen to change, over a state the caller
    keeps (onenote.py, change_ledger): read, changed here and written back
    under one lock, never across a request.

    The state: `cursor` and `roundAt`, the account's drive delta and when a
    round last read it to its end; `changed`, section -> when it was last
    seen to change in a way no write of this app explains; `owed`, section
    -> when the one check that follows this app's own write is due;
    `written`, section -> when this app last wrote there; `watched`, section
    -> the marker last seen for a file in another drive, and when it was
    looked at. Times are epoch seconds.

    The state comes from a file, read at `now`: what is not a ledger's is
    left out, and so is a time ahead of the clock, which was set back since
    it was written. A section that loses its times that way is met again,
    and counts as changed.
    """

    def __init__(self, state, now):
        state = state if isinstance(state, dict) else {}
        watched = state.get("watched") if isinstance(state.get("watched"), dict) else {}
        self.state = {
            "changed": times(state.get("changed"), now),
            "owed": times(state.get("owed"), now + SETTLE),
            "written": times(state.get("written"), now),
            "watched": {key: seen for key, seen in watched.items()
                        if isinstance(key, str) and isinstance(seen, dict)
                        and isinstance(seen.get("marker"), str) and is_time(seen.get("at"), now)},
        }
        if isinstance(state.get("cursor"), str):
            self.state["cursor"] = state["cursor"]
        if is_time(state.get("roundAt"), now):
            self.state["roundAt"] = state["roundAt"]

    @property
    def cursor(self):
        return self.state.get("cursor")

    def record_write(self, now, section_id):
        """This app is writing, or has just written, to the section."""
        self.state["written"][section_id] = now

    def record_read(self, at, section_id):
        """A page of the section was read from OneNote at `at`: that is the
        check this app's write left owed, when it was due by then."""
        owed = self.state["owed"].get(section_id)
        if owed is not None and owed <= at:
            del self.state["owed"][section_id]

    def _seen_changed(self, now, section_id, since):
        """OneDrive shows the section changed some time after `since`, when
        the ledger last heard of it (None when it never had). The change is
        taken for this app's own write when both that write and `since` are
        within ECHO: nothing to check now, and one check owed once Graph can
        show whatever came with it. A report that reaches further back may
        hold anyone's change, however lately this app wrote, and is a change
        from elsewhere, as every other is."""
        def lately(at):
            return at is not None and now - at < ECHO

        if lately(self.state["written"].get(section_id)) and lately(since):
            self.state["owed"][section_id] = now + SETTLE
        else:
            self.state["changed"][section_id] = now

    def record_round(self, now, sections, result):
        """Take in a round of the account's drive over the tracked
        `sections` (`read`). A section the ledger meets for the first time
        counts as changed, as every section does when the cursor is new:
        what changed before it was followed is unknown. A round that did not
        read the feed to its end records what it found and leaves the ledger
        as stale as it was."""
        since = None if result.restarted else self.state.get("roundAt")
        self.state["cursor"] = result.cursor
        if result.caught_up:
            self.state["roundAt"] = now
        for section_id in sections:
            first = section_id not in self.state["changed"]
            if result.restarted or first or section_id in result.changed:
                self._seen_changed(now, section_id, None if first else since)

    def record_marker(self, now, section_id, seen):
        """Take in the marker just read for a watched section's file
        (`marker`): a first look, or a marker that differs from the last,
        is a change."""
        last = self.state["watched"].get(section_id)
        if last is None or last["marker"] != seen:
            self._seen_changed(now, section_id, None if last is None else last["at"])
        watched = dict(self.state["watched"])
        watched.pop(section_id, None)
        watched[section_id] = {"marker": seen, "at": now}
        self.state["watched"] = dict(list(watched.items())[-MAX_WATCHED:])

    def forget(self, section_id):
        """OneDrive no longer shows this account the section's file."""
        self.state["watched"].pop(section_id, None)

    def keep(self, sections):
        """Drop what is kept of sections no longer followed: the tracked
        ones and the watched ones stay."""
        followed = set(sections) | set(self.state["watched"])
        for name in ("changed", "owed", "written"):
            self.state[name] = {key: value for key, value in self.state[name].items() if key in followed}

    def looked(self, section_id, own):
        """When the ledger last heard from OneDrive about the section: the
        last round for one in the account's own drive, the last look at its
        file otherwise. None when it never has."""
        if section_id not in self.state["changed"]:
            return None
        return self.state.get("roundAt") if own else self.state["watched"].get(section_id, {}).get("at")

    def current(self, now, section_id, own):
        """Whether the ledger's word on the section stands for now."""
        looked = self.looked(section_id, own)
        return looked is not None and now - looked <= CURRENT

    def unchanged_since(self, section_id, read_at):
        """Whether a page of the section read at `read_at` is the page as
        OneNote holds it, as far as the ledger has heard: no change from
        elsewhere was seen later than SETTLE before the read. For a ledger
        that is `current` this is the answer; for one that is not, it is
        the answer as of its last look."""
        changed = self.state["changed"].get(section_id)
        return changed is not None and changed <= read_at - SETTLE

    def check_due(self, now, section_id, own, read_at):
        """Whether the page on screen, of the section, should be read again
        now. `read_at` is when OneNote held what is shown, or None when
        that is not known.

        A section the ledger does not follow is always due: nothing says it
        is unchanged. One seen to change is due until the page has been read
        SETTLE after the change, when Graph shows it: every minute till
        then, so the change is on screen as soon as Graph has it, and once
        more after, since a read made sooner may be the page from before.
        Without a time for the read, it is due for SETTLE after the change.
        One this app wrote to is due from when the check its write left
        owed comes up, until a read makes that check (record_read): a check
        that was asked for and put off is still owed."""
        if not self.current(now, section_id, own):
            return True
        owed = self.state["owed"].get(section_id)
        if owed is not None and owed <= now:
            return True
        settled = self.state["changed"][section_id] + SETTLE
        return (now if read_at is None else read_at) < settled
