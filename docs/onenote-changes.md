# OneNote changes from OneDrive

OneNote has no change feed: Graph's OneNote API offers no delta query and no
notifications a desktop app can receive, and a page's `lastModifiedDateTime`
does not move reliably. The provider used to find changes by asking every
minute for the open page and its section's page list: 120 of OneNote's 400
requests an hour while a page sat open and nothing changed. And it read
every page from OneNote again after a restart, whether or not it had changed.

A OneNote section is a `.one` file in its notebook's OneDrive folder, and any
change to its pages changes that file. OneDrive says when a file changes,
through official Graph v1.0 APIs and on OneDrive's own budget. The provider
keeps what it says in a ledger, and asks OneNote only for what the ledger
cannot vouch for.

## What OneDrive is asked

- **The account's own drive** has a
  [delta](https://learn.microsoft.com/en-us/graph/api/driveitem-delta?view=graph-rest-1.0):
  one request lists the files changed since a cursor, so one round covers
  every notebook the account owns. A section is tracked this way when its
  notebook's `userRole` is `Owner` and both IDs are personal OneDrive IDs. A
  personal section's ID is `0-` followed by its file's item ID, so a changed
  item names its section with no further request.
- **A personal notebook shared with the account** lives in its owner's drive,
  which that cursor does not follow. Its section is watched by its file's
  change marker instead: `GET /drives/{drive}/items/{item}?$select=id,eTag,cTag`,
  one request for the one file, asked only for the section of the open page
  and of a page being opened. A marker that differs from the last one seen is
  a change. A file OneDrive does not show the account (403, 404) leaves the
  section unwatched.
- **Nothing follows** a section of a work or school notebook, or any section
  without OneDrive consent. It is polled as before.

Either way OneDrive names the section, never the page.

## The ledger

`section_changes.Ledger`, kept for the signed-in account in
`note-note-onenote-changes.json`, records for each section:

- when it was last seen to **change from elsewhere**;
- when this app last **wrote** to it;
- the one **check owed** after such a write (below);
- for a watched section, the marker last seen and when it was looked at.

It also keeps the delta cursor and when a round last read it, so a restart
continues where the last run stopped. The first round starts a cursor with
`token=latest`: one request, instead of listing every file in the drive. What
changed before a section was followed is unknown, so a new cursor, one
OneDrive no longer keeps (HTTP 410), a section met for the first time and a
first look at a watched file each count as a change. A round follows at most
ten pages of the feed and keeps its place in the rest, so a drive full of
other activity (photos uploading) is read over several minutes. Until a
round reaches the end of the feed the ledger does not count as having
looked: what it found is recorded, and the sections it did not name are
neither vouched for nor spared their checks.

The ledger is a file, and its times were written by a clock. What a damaged
file holds that is not a ledger's is left out as it is read, and so is a
time ahead of the clock, which was set back since: the sections concerned
are met again, and count as changed.

The ledger is changed under a lock, never across a request, so a round and
a page being opened can run side by side.

### Graph lags OneDrive

Graph's OneNote API shows a change up to about a minute and a half after
OneDrive reports it. So a page read within 2.5 minutes after a report
(`SETTLE`) may be the page from before the change: the section counts as
changing for that long, and a page read in that time is not vouched for.

### This app's own writes

A save here changes the section's file too, and OneDrive reports it like any
other change. It used to be followed by about three checks of the page, each
two OneNote requests, to learn what the save itself had just read and
written. Every command that writes to a section (a save, a new page, a
delete, a page order, a section rename) now tells the ledger as it starts
and as it ends. A report is taken for the write's own when it comes within
two minutes of the write (`ECHO`) *and* covers no more than two minutes,
that is, when the ledger last looked within that time: it starts no checks
and does not unsettle the pages kept of the section. It leaves **one check
owed**, 2.5 minutes after the report, in case someone else changed the
section in the same minutes. Saves that keep coming keep moving that check,
so a page written steadily is checked once, after the writing stops, and
each save reads the page fresh anyway. The check is owed until a page of
the section is read from OneNote, when it is due or later: one that was
asked for and put off, the budget being low, was not made.

A report says a section changed since the ledger last looked, not when or
how often. So one that covers longer is a change from elsewhere however
lately this app wrote: when the window was hidden for an hour, the first
round after it reports everything that happened in that hour, and a save
made just before it explains none of it. The same goes for a save made just
before the window goes away: its report arrives with the next round,
whenever that is, and the saved page is then read again when it is opened.

Within the two minutes, a report cannot be told apart from another device's
change. For the open page the owed check finds it. For another page of the
section, it is found when the section next changes or when that page is
saved, which reads it fresh and merges.

## What the ledger answers

**Is the open page due a check?** `onenote.py changes <sectionId> <pageId>`,
once a minute while a OneNote page is open, runs a round (and a look at the
section's file, for a shared one) as optional work on the
`graph-onenote-drive` budget, then answers `{"check": bool}`. The page is
due:

- after its section changed from elsewhere, until the page has been read
  2.5 minutes after the change or later: every minute till then, so the
  change is on screen as soon as Graph has it, and once more after, since a
  read made sooner may be the page from before. The page kept on the device
  says when it was read; one that is not kept is due for the 2.5 minutes;
- when a check is owed;
- always where nothing follows the section.

A check that was put off made no read, so the page stays due. A paused
round answers `deferred` and a failed one is not run again (the next minute
is its retry); the provider checks the page after either, as it did before
OneDrive was asked. A check reads the page and lists its section.

A check or a confirmation that finds another page than the one on screen
tells the host, which loads the note again only when nothing is in the way:
no edit unsaved, no save or load under way. The provider tells it again
each minute, asking nothing, until it has.

**Is a page kept on this device still the page OneNote holds?** Every page
read from OneNote, and every note a save wrote, is kept in
`note-note-onenote-pages/` with the time OneNote held it. Opening a page:

1. `onenote.py page <id> --cached` answers from the device alone, with no
   request and outside the lane: a draft to recover, else the kept page, with
   `current` saying whether it is known to be the page OneNote holds. The
   note is on screen at once, and stays readable while OneNote is throttled.
2. Unless it was current, the provider opens the page again through its lane
   (`onenote.py page <id>`). That brings the ledger up to now if it has not
   looked in the last 90 seconds (`CURRENT`), and answers the kept page when
   the ledger vouches for it, or reads the page from OneNote. The note is
   shown again only if what came back differs. Until OneNote or the ledger
   has answered for the page it stays unconfirmed, and the minute's poll
   asks again in place of its round: a confirmation can fail, or be dropped
   when the window is hidden. A look at OneDrive that fails, or that
   OneDrive's own budget puts off, never keeps a page from opening: the page
   is read from OneNote instead.

A kept page is vouched for when its section was last seen to change from
elsewhere at least 2.5 minutes before the page was read. A page read in the
last 30 seconds is not read again. Where nothing follows the section, the
page's listed timestamp decides, as it did before pages were kept, and the
minute's check corrects what it misses; a page the listing does not hold has
no timestamp, and is confirmed.

A save drops the kept page before its first write and keeps the saved note
once the save is whole, so a save that fails partway leaves no stale copy. A
read that comes back without its list levels or a picture is not kept, and
takes the page kept before with it: that page opens read-only for now, and
showing the kept one again would undo it. A page whose pictures have left
the image cache and one larger than 4 MiB are not kept either. A page that
could not be written to the device (the disk is full) likewise takes the
one kept before with it, and one stamped ahead of the clock is not opened:
nothing says how old it is. The pages kept are the account's own, at most
500 and 64 MiB, private files like the other caches, and are removed at
sign-out.

## Costs

OneNote requests for one open page, in an hour without changes:

| | OneNote | OneDrive |
|---|---:|---:|
| Before OneDrive was asked | 120 | 0 |
| Section in the account's drive | 0 | 60 |
| Section of a shared personal notebook | 0 | 120 |
| Section nothing follows | 120 | 60 |

After a burst of saves, one check (two requests) where there were about
three. A change from elsewhere to the open page's section costs up to four:
three while Graph catches up, and the one after. Opening a page of a quiet section costs OneNote nothing, across
restarts; it used to cost the page, its list levels and any picture not
cached, every time the app started. A page saved here is such a page too,
once a round has seen the save's report: the window has to stay open about
a minute after the last save for that.

## Limits

- **Section, not page.** A change anywhere in a section unsettles every page
  kept of it, and which page changed is still found by comparing the open
  page's text.
- **Any change counts.** Someone the notebook is shared with, or a OneNote
  app syncing, can change a file without a visible edit. Such a report costs
  one check that finds nothing, and one read of each page of the section
  opened afterwards.
- **Work or school accounts** are not followed and are polled as before.
- **Other sections** of the sidebar come back with the periodic listing or
  Refresh, as before; only the open page's section is checked.

## Verification

On 2026-10-14, on a personal account with four owned notebooks and 38
sections:

- One root cursor covered every notebook. `token=latest` returned it in one
  request.
- Edits on OneNote for the web, the OneNote phone app and in Note Note
  (Graph PATCH, a list indent and a page reorder through the revision
  service) each changed the section file. Each appeared at the next poll,
  10 to 20 seconds after the file changed.
- A feed page held the changed file, its two parent folders and its
  notebook's package; nothing else from the drive in six minutes.
- The notebook package's `eTag` stayed the same across every change, so a
  change is read from the section file, not the notebook.
- A title typed on the web at 21:57 was not in Graph's page list at 21:58:21
  and was at 21:58:37. No edited page's `lastModifiedDateTime` changed.
- A section changed while nobody edited it, presumably a OneNote app syncing
  or another member of the notebook.

**Not yet verified on a live account:** the change marker of a section in a
notebook shared *with* the account (that the file's `eTag` and `cTag` are
readable through the owner's drive, and move with every page edit, as the
delta's reports say they do for an owned one). The tests cover it against
scripted answers. Until it is seen live, a marker that never moves would
show as a shared page that is not checked: verify on a receiving account by
editing a shared page elsewhere and watching `onenote.py changes <sectionId> <pageId>`
answer `{"check": true}` within the minute.
