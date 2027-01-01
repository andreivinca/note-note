# Testing and development

The aggregate runner exercises all required suites without real accounts or note
contents:

```bash
python3 tests/selftest.py
python3 tests/selftest.py --host   # also compile and instantiate the host on Wayland
```

The standalone host has an additional CMake/CTest entry point, independent
of Omarchy and Quickshell:

```bash
cmake -S . -B build
cmake --build build --parallel
ctest --test-dir build --output-on-failure
```

[GitHub Actions](../.github/workflows/build.yml) runs this entry point on every
push to `master` and every pull request. The aggregate runner needs Quickshell
and the Omarchy shell, and stays a local check.

Theme tests cover desktop precedence, Omarchy surfaces and user overrides,
KDE roles, fallback colors, live file replacement and theme symlink changes.
A fake Settings portal runs on a private D-Bus session to check appearance
signals and service restarts. Other native fixtures disconnect from the
real session bus. The production launcher checks that shared UI colors and
Qt Quick Controls both receive the detected palette.

The suite also checks native clipboard MIME/text/image handling, process stdin,
Unicode, cancellation and limits, the production launcher, a portable
external provider, local saves and a close that goes although a write
failed. It also checks that a close puts the window away at once, that
another launch while its write is still out brings the window back and ends
the close, and that the process exits once an accepted write completes while
a slow OneNote read still runs, using synthetic processes without an
account. A launch while the running instance is leaving waits for it to exit
and starts on its own. Run
`python3 tests/standalone_selftest.py --host` to send the close through
Hyprland's actual window-close dispatcher on Wayland.

The shared transition suites also run through the native host. Run them directly
with `python3 tests/transition_selftest.py --standalone`; the harness
executable defaults to `build/note-note-harness` and can be selected with
`NOTE_NOTE_HARNESS`. `tests/standalone_selftest.py` takes the product binary
and finds the harness beside it (or `--harness`).
See [standalone development](standalone.md) for installed-layout checks.

Provider-defined ordering has two targeted suites:

```bash
python3 tests/ordering_selftest.py
python3 plugins/org.note-note.onenote/page_order_selftest.py
```

`plugins/org.note-note.onenote/blank_lines_selftest.py` covers removing blank
lines through the same revision service ([blank lines](onenote-blank-lines.md)):
exact joins to OneNote's elements, refusals, the page cell join and one
conditional revision.

`plugins/org.note-note.onenote/changes_selftest.py` covers the changes
OneDrive reports ([OneNote changes](onenote-changes.md)): which sections are
tracked or watched, a new or expired cursor, pages kept for the next round,
cursors that are not a Graph drive delta, a shared section's change marker,
and rounds that pause or fail. Its ledger cases run on a clock the test
holds: a change from elsewhere, the one check owed after this app's own
write, saves that keep coming, and a ledger that has not looked lately.

`plugins/org.note-note.onenote/kept_pages_selftest.py` opens, checks and saves
a page through the provider's commands with OneDrive's reports scripted
beside it: a kept page opens without a request while its section is quiet
and is read again when it changed, a save keeps the note it wrote and one
that fails partway keeps none, and what is kept is bounded and the
account's own.

`plugins/org.note-note.onenote/list_edits_selftest.py` checks native list moves,
preserved item and text identities, detached historical containers, duplicate
parents, deep indentation, all marker styles, rich-text runs and stale native
text. Its read fixtures include indentation omitted by Graph.

`merge_selftest.py` saves both ways. Its Graph fixture holds the page as
Graph's HTML, for every edit Graph writes. `NativeSaveTests` holds the page as
OneNote's native objects: Graph exports them, and the revision service reads
and writes them. Lists moved between levels and families, media beside and
between lists, and blank lines beside lists go through the real native writer,
its revision checks and the read that restores omitted levels, and each moved
item must keep its text object. Neither fixture substitutes for live
save-and-reload verification on disposable pages.

The QML fixture sends actual pointer drags through the shared sidebar,
including future tree/subtree groups, scope boundaries,
Escape cancellation and edge scrolling. It then lists a notes tree it builds
through the local provider, with notebooks named `constructor`, `toString`
and `__proto__`: their saved orders are read, rewritten and read back, and an
unreadable one is reported by name — such names once found the properties
every JavaScript object has, and a `.order` in one left the sidebar empty.
The transition suite checks
optimistic projection, refreshes, callbacks, drags while an order is saving,
rollback, legacy compatibility, OneNote's permission/hierarchy declarations,
its drags while a section is listed again, and its queued page order writes,
including ones that wait for a page being made or deleted. The Python suite
checks native Graph metadata, public identity joins, revision ancestry,
conditional writes, subpage preservation and credential boundaries. These tests use no
real tokens. The separate live app-credential round trip and its limitations
are recorded in [OneNote page order](onenote-page-order.md).

It requires Python, Qt's `qml6`, Quickshell (`qs`), `inotifywait`, the Omarchy
shell components and the built native inspector (`sh cpp/build.sh`). Missing
required dependencies, runtime crashes, QML errors and malformed results fail
the run. The offscreen suites use the generic Qt platform theme so desktop
theme integration cannot prevent document tests from starting.

Each transition suite starts a separate Quickshell with a temporary home,
configuration, cache and notebooks. `--host` connects to the current Wayland
compositor to load the host's window types; the host keeps its windows closed.
It neither restarts nor alters the desktop shell.

## Development loop

```bash
ln -s ~/Projects/note-note ~/.config/omarchy/plugins/io.github.andreivinca.note-note
omarchy plugin enable io.github.andreivinca.note-note
```

- **QML changed** → `omarchy-restart-shell` (a `rescanPlugins` will *not*
  reload a `keepLoaded` plugin). Expect ~4 s.
- **Python changed** → nothing; the next call picks it up. That includes the
  editor's converters, which run as a process per conversion.
- Always lint first: `qmllint -I /usr/share/omarchy/shell Workspace.qml design/*.qml design/controls/*.qml hosts/omarchy/*.qml ui/*.qml ui/statusbar/*.qml
  ui/editing/*.qml ui/tools/*.qml plugins/*/Provider.qml plugins/org.note-note.onenote/SearchCache.qml
  plugins/org.note-note.onenote/PageInventory.qml
  plugins/org.note-note.calendar/*.qml services/*/*.qml`, and `python3 -m py_compile` the
  scripts. For Python there is also `uvx ruff check .`, configured in
  `pyproject.toml` — it needs nothing installed and it is narrowed to the
  rules that catch defects (a stale import, an unused local) rather than to
  opinions about a deliberate house style. It should be silent; it found
  three pieces of dead code the first time it was run.
- Native C++ changes need `cmake --build build`; native QML changes need
  only an app restart. Types registered by C++ in `NoteNote.Native` are
  checked by the executable's runtime suites.
- Always check the log after a restart:
  ```bash
  journalctl --user --since "20 sec ago" --no-pager -o cat | grep -iE "Notes\.qml|Provider|NoteEditor"
  ```
  QML errors appear there and nowhere else.

## Driving the app without a keyboard

Every function on the root item is callable over IPC — this is how nearly
everything in this project was verified:

```bash
C="omarchy-shell shell call io.github.andreivinca.note-note"
$C debugState ""                 # currentPath, loading, dirty/saving, status, words, readOnly, conflict, providers
                                 # rows/revision/rowWrites/offset: what the list is doing
$C selectPath "local:/home/you/Notes/x.md"
$C editorTool h1                 # any toolbar tool id
$C editorCursor 42               # move the caret; prints position + in-table
$C runAction setup               # a sidebar action row
$C treeToggle "<id>" / activateSection "onenote/onenote"
$C tabsInfo ""                   # every tab: key, name, colour, count, search hits
$C scrollList 300 / listOffset ""
```

Remember: exactly one argument, so pass `""` when there is none.

**Drive it with the window open.** While it is hidden the local provider has
not listed anything, so its rows are empty and the host deselects the open
note the moment anything rebuilds them — the editor then looks broken, and is
not. `omarchy-shell shell toggle io.github.andreivinca.note-note` first.

For real keystrokes `wtype` works (`wtype "text"`, `wtype -k Return`,
`wtype -M ctrl b -m ctrl`) — but it types into whatever has focus, so never
run it while the user may be using the machine.

## Testing Qt behaviour in isolation

The status bar has a focused suite, `python3 tests/statusbar_selftest.py`, for
registration, left/right layouts, visibility, font sizes, narrow windows and
custom dropdown interaction. See [the component contract](status-bar.md).

Signing out has a focused suite, `python3 tests/signout_selftest.py`, run
in the native harness against stand-ins for `msgraph.py` and `notion.py`: a
Microsoft account and the Notion provider sign out only on a confirmed
`ok`, and a token or secret that could not be removed, a script that
crashed or one that answered nothing keeps the sign-in and says why. CTest
runs it as `native-signout`.

The notebook tabs have a focused suite, `python3 tests/tabstrip_selftest.py`
(`--shell` for Quickshell), for the curve gap on either side of the selected
tab, stable face widths, clicks on overlapping shoulders, and narrow-window
scrolling. It renders at 1×, 1.5× and 2× scale with small and large labels,
including an elided name and a provider logo. CTest also runs it as
`native-tabstrip`.

Faster and safer than testing inside the shell:

```qml
// /tmp/t.qml
import QtQuick
Window { visible: true
  TextEdit { id: a; textFormat: TextEdit.MarkdownText; font.family: "sans-serif"; text: "…" }
  Timer { interval: 50; running: true; onTriggered: {
    console.error("out:", JSON.stringify(a.text)); Qt.exit(0) } }
}
```

```bash
QT_QPA_PLATFORM=offscreen QT_FORCE_STDERR_LOGGING=1 timeout 10 qml6 /tmp/t.qml
```

`console.log` is swallowed by this runner; use `console.error`. `qml6` is the
Qt 6 runner — plain `qml` is Qt 5 and will silently load nothing.

## Testing asynchronous operations and filesystem failures

```bash
python3 tests/test_regressions.py
python3 tests/transition_selftest.py [--standalone]          # every suite, one harness each
python3 tests/transition_selftest.py --suite tools           # one suite
python3 tests/transition_selftest.py --host                  # the core suite, with the Omarchy host
python3 tests/transition_selftest.py --notes [--standalone]  # note sessions, settings drains and OneNote mutations only
```

The transition scenarios come in suites, each run by a harness of its own:
`core` holds the controllers, providers and the host, and the others group
the real-key editor scenarios (`tests/EditorKeys.qml`) — `tools` (every
tool's round trip), `lists`, `blocks`, `toolbar` (menus, panels and the
calendar), `diacritics`, `tables` and `keys` (links, Enter, paste, Delete
and conflicts). Every suite has the same nested deadlines: the QML deadline
(150 s) reports what is unfinished, naming the editor scenario still
running; the runner stops a harness after 180 s; `tests/selftest.py` and
CTest allow 240 s. The longest suite takes about a minute. Editor scenarios
run one per turn of the event loop, and a deadline stops them after the one
it caught and quits then: a scenario waits on its events in a nested event
loop, and Quickshell, made to quit under it, starts the shell over instead.
Their time goes to the converter, which runs a process per conversion; none
waits on a timer the test could shorten.

The Python cases verify complete UTF-8 reads, explicit failures, atomic write
failure, missing notes, nonblocking image reads, lossless Notion text chunks,
adaptive Markdown delimiters and agreement between the document adapters.

The QML cases drive the actual editor, note-session controller, provider
lifecycle, process runner and local provider. They control callback order to
check A → B → A loads, stale formatting/paste callbacks, save failures after
selection changes, failed deletes, and settings changes while writes drain.
Loads, deletes, save conflicts and settings drains finishing in either order
leave the editor exactly as writable as the session's state says, and a
document its provider opened read-only stays read-only. A folder renamed and
renamed back leaves its notes at their own paths, saves included; a row's
rename through the workspace asks for the name in the name dialog, and the
workspace lets go of the note however the provider answers; a menu item its
provider disables is dimmed and cannot be chosen; and only the open note's
stored snapshot is kept.
OneNote creation cases open editable drafts before any network response,
append several pages in creation order, retain them during listings, and
transfer early saves and conversions to the permanent page identity. They
also check stable positions after sync, retained content on creation failure,
and deletion while a page is being created. A sign-out that cancels a
creation keeps the draft reachable and deletable, so it never blocks closing.
A section's menu offers Refresh in every notebook, and rename and delete
only where its file can be written; Refresh asks for the section's pages
ahead of background listings and lets the open note go at once, and is
disabled while a page order just written there may not reach Graph yet.
Optimistic delete cases remove rows and release the editor before the remote
response, keep them hidden during refreshes, and restore failed or cancelled
deletes in their original positions. They retain unsaved text and its editing
baseline and cover multiple deletions with responses arriving out of order,
pages not yet listed, and each failure being reported exactly once.
Real temporary files cover image-save ordering, confirmed mutations, byte
limits and external inotify events immediately after the provider's own saves.
Editing-tool cases add an extra QML file to an isolated tool directory and
verify automatic discovery, toolbar clicks, shortcuts and keyboard help.
They cover the built-in tools' saved Markdown and undo/redo, provider and
document restrictions, and the link panel's captured note/selection context.
Paste cases hold a rich paste to the provider's tools and `canImages`: a
table, a picture or inline code a notebook cannot store goes in as plain
text and the status line says why, a colour without the colour tool comes
off and the rest of the formatting stays, and the local notebook keeps all of
it.
Layout checks rearrange groups and dropdown items, exercise moved buttons
and shortcuts, and verify omitted tools remain accessible. Settings cases
cover malformed or duplicate entries, older configurations, JSON persistence
and failed saves that must preserve the current arrangement.
Submenu cases cover nested settings, hover and click navigation, arrow keys,
Escape, outside clicks, and closing menus when permissions or layouts change.
Diacritics checks cover timezone preselection, choosing another language and
keeping it, regions without an alphabet, regional alphabets and case variants,
mouse and keyboard insertion, selection replacement, pending formatting,
lists, tables, code blocks, saving/reloading, undo/redo and the helperless host.
They also check cancellation and rejection after the caret, note, region or
write permission changes.
Run these cases independently with `python3 tests/transition_selftest.py --suite diacritics`,
or add `--standalone` to use the native harness.
Run `python3 services/platform/selftest.py` for timezone file, override, alias
and missing-data checks.
Text color checks exercise palette clicks, Reset color, pending typing, selection
context, provider restrictions, saving/reloading and undo/redo. Converter cases
include colors in links, quotes, highlights, checklists and tables, including
colors equal to theme ink. OneNote saves verify color changes and resets while
retaining neighbouring checkbox IDs.
Calendar insertion covers locale week starts and labels, leap years,
four-to-six-week months, year boundaries, table permissions, menu clicks,
saving/reloading and undo/redo.
The custom-month picker covers month selection, typed years, confirmation by
button and Enter, cancellation, validation, nested insertion, and rejection
after changing the note, cursor or provider permissions. The current-month
action remains a separate immediate insertion. Shared calendar cases include
years 1–99 and the year-field limits.
Nested-table checks insert ordinary and calendar tables into empty and
populated cells, reload three nesting levels, change inner and outer table
dimensions, and undo keyboard row insertion. Converter fixtures keep nested
structure, inline formatting and block counts through Qt. OneNote tests insert
and edit a nested table while retaining parent and neighbouring element IDs.
They also save deletion of an entire table or the only inner table in a cell.
See [the tool contract](editing-tools.md) when adding a tool.
Offscreen key events exercise double Enter in the last table cell, including
text after the table, multiple tables, empty cells, header-only tables,
paragraphs within cells, keypad Enter, and undo/redo. The `--host` run keeps
this key-event window closed; the default run executes those cases.
Backspace checks remove single, adjacent and nested tables from the position
immediately after them, then save/reload and undo/redo. They also check normal
text deletion, selections, cell boundaries and read-only notes.
Table history checks follow the note session's read-only loading sequence,
then type, Backspace and Delete below filled, empty, adjacent and nested tables.
They verify the exact text and caret through repeated keyboard and API
Undo/Redo, with no load-time edit signals or extra history entries.
Paste history checks type below the top of a note, then paste rich,
several-paragraph and plain text. Each keyboard Undo must put the caret back
where its edit began, and Redo replays both edits. Every tool is also applied
to a word below the top and undone, and the caret must come back to the word
rather than the note's top or end. Ctrl+Y and Ctrl+Shift+Z are checked as redo
keys independently of Qt's desktop key scheme (tests/ShortcutChecks.js).
Right-arrow checks cover empty and multiline code blocks and rules, including
repeated Right, typing into the empty landing paragraph, and undo/redo.
Delete checks cover empty headings and blank fillers before ordered, bullet
and task lists, a single-item list, numbered starts and nested code. They
compare the full document HTML through repeated keyboard and API Undo/Redo,
including ordinary paragraph joins that trigger list-margin normalization.
Nested-list checks compare row positions before and after typing above,
inside and below the list, then save/reload and undo/redo. Enter splits nested
and outer items; the native suite also verifies that normalization leaves
every imported fixture's list margins unchanged.
Conflict-panel checks use the real editor loader and click every action,
including replacing an already-open conflict with fresh data. The review
outlasts the notices cleared over it, keeping its choices, and reopens with
its note. Through the whole workspace, in the native harness, it survives
hiding and summoning the window and a close that goes over the conflicted
draft without asking.
Pointer events check link previews in the view bar, directly opening editable
and read-only links, selecting link text without opening it, and clearing the
preview when the pointer leaves or the note changes. These checks capture
open requests without launching a browser.
Converter checks cover balanced, nested and unmatched parentheses in link
and image destinations, including OneNote notebook links, through saving and
Qt reloads without changing the destinations.
URL cases type new addresses after a linked list item, check their destinations
as they grow and through undo/redo, and cover punctuation, code spans, named
links and plain-text notes. These run the editor in a monospace face the tests
bundle (`tests/fonts/`), so a monospace note face is proved to be prose and
inline code told apart by the dialect's family alone. Direct-click checks cover wrapped URLs
and table cells. Deletion, undo, selection and Markdown checks ensure the
display styling stays outside the saved document.
The `http://google.com` cursor regression compares the last character's advance
with ordinary text and checks mouse placement after `m`, Delete, Backspace,
extending the URL, and continuing with a space. Existing explicit Markdown links
stay unchanged.
Process cases cover startup failure, stdin delivery, malformed output, nonzero
exit, cancellation, deadlines and exactly one callback.

`plugins/org.note-note.onenote/merge_selftest.py` applies PATCH commands to a simulated
element tree with generated IDs. A late phone checkbox update must still find
its original item after an app save. Checks also cover repeated labels,
mixed checkbox/prose edits, bare blank lines, preserved inline formatting,
individual and nested list items, table-cell paragraphs, empty-page appends,
inserts and deletions, missing targets, rejected updates, and invalid
simulations. Legacy-layout cases preserve original images and tables when
their imported representation normalizes whitespace or moves image references.
They also edit bare cells in tables containing only inline text, preserving
the layout and surrounding targets, and reject table replacement when nested
editable elements would lose their identities.
Mobile-table cases merge a pending local edit with an empty
table added remotely and preserve leading/trailing bare breaks, including
breaks in a separate empty layout container. Internal breaks remain part of
the document unless removing the surrounding content makes them boundary
breaks; deleting one, or typing on it, removes it through a simulated revision
service before any Graph command, and a break beside an element without an ID
still keeps the draft. Deletion cases cover the first/last table, the whole page, and a remote
spacing change while table removal is pending. Ordinary, empty and nested table
exports check OneNote's HTML `border` attribute; CSS table borders are unsupported
on input. Calendar cases append a repeated month heading without changing the
existing page, and clear body cells while preserving headers and table structure.
Ambiguous partial deletion of repeated entries still keeps the draft. The
simulated server rejects a whole-page replacement.
Shared-library tests enumerate check-state combinations with simultaneous
prose edits and insertions and exercise alignment with provider-neutral
records. Transition tests deliver OneNote loads out of order and verify
the displayed document, editing baseline, cached result, and captured save.

## Testing the editor's document format

The editor holds HTML and the note is Markdown, so the test that matters is
that the loop closes. It runs offscreen, without the shell:

```bash
python3 services/markdown/qthtml/selftest.py [-v]
```

Each case goes markdown → html → **a real Qt document** → html → markdown and
must come back identical, on both paths the app uses: the save path, and the
path a toolbar action takes when Qt is handed its own HTML again. It also
checks that the document reaches a fixpoint, and that the line → block map
counts blocks the way Qt counts them — the toolbar finds the caret's line
through that map, so a drift there moves edits to the wrong line.

**Add a case to `CASES` for every formatting bug**, in the shape a note has on
disk. It is three lines of work and it is why the awkward cases (a rule alone
in a note, an empty checkbox, a table after a quote, `2 * 3`,
`user_name_field`) stay fixed.

A note the editor cannot write back as it is goes in `UNKEPT` instead, with
what `unkept` must name and what the editor must still show: raw HTML,
anything but paragraphs inside a quote, a callout. Every `CASES` note must
name nothing. The inline sweep styles every selection of a few awkward
texts (`example.com`, `a_b`, `x*y_z`) in each style and in two overlapping
ones, saves it and parses it again: no save may be refused and no
character may come back with other formatting.

## Testing the request queue and the pacer

Both run without the shell, a display or an account, and both are fast.

```bash
python3 lib/ratelimit_selftest.py            # the cross-process pacer
python3 services/requests/selftest.py        # the queue (offscreen qml6)
```

`ratelimit_selftest.py` runs the window and cooldown maths on a **fake clock**
— `slot()` takes its `now` and `sleep` from the caller, so a sixty-second park
costs nothing and every case is exact — and then starts **eight real
processes** on one key to check the two things a fake clock cannot: the rolling
window count was never exceeded, and no more than `MAX_CONCURRENT` holders
existed at once. It also pins the stale-holder reaper (a dead pid, and a slot
older than 90 s), because a process killed mid-request would otherwise hold its
slot for ever.

`services/requests/selftest.py` runs `selftest.qml` under offscreen `qml6`.
Its scheduler half calls `scheduler.js` with the clock as an argument (per-key
FIFO, priority, the round-robin, replace/dedupe, the throttle park and its
backoff, transient retries, pause, `cancelOwner`); its queue half drives a real
`RequestQueue` with real timers, which is the only way to check the property
that matters: **every enqueue is answered exactly once**, including when the
job is superseded, cancelled, answers twice, throws from `start`, or throws
from `settled`.

**Add a case for every queueing bug.** A lost callback is a note that silently
did not save, and it will not show up in any other test.

## Testing the provider scripts

These suites need no shell, a display, an account or the
network — every request is answered by a stub:

```bash
python3 plugins/org.note-note.local/selftest.py       # the listing's order, statx(2), its last line, line endings
python3 plugins/org.note-note.notion/selftest.py      # a page is never emptied or flattened to save it
python3 plugins/org.note-note.sticky/selftest.py      # a cut note opens read-only, never as a partial note
python3 plugins/org.note-note.onenote/selftest.py     # which writes may be run again
python3 lib/notemerge/selftest.py         # shared merging and recovery storage
python3 plugins/org.note-note.onenote/merge_selftest.py # concurrent edits, conflicts and OneNote saves
python3 plugins/org.note-note.onenote/kept_pages_selftest.py # pages kept on the device, and when they are read again
python3 plugins/org.note-note.onenote/order_selftest.py # section order: the OneDrive download, its limits and the join
python3 services/microsoft/selftest.py    # 5xx and 401 classification, downloads, the account id
```

Each pins a bug that shipped, and was found by a review of the Python:

- **`plugins/org.note-note.local/selftest.py`** — notes list oldest-first by **birth
  time**, read through `statx(2)`, because `os.stat()` carries no
  `st_birthtime` on Linux: the old key defaulted to 0 for every note and fell
  through to a tie-break that compared *size as text*, so a note reordered
  itself as it was typed into. It checks the `struct statx` layout as well,
  since an offset wrong by eight bytes still hands back a plausible timestamp.
- **`plugins/org.note-note.local/selftest.py`, the listing's last line** — a listing
  that reaches its byte budget or its deadline ends with `E partial` and
  the reason, a notebook it cannot read is an `X` record rather than an
  empty notebook, and a whole listing ends with `E complete`. The provider
  writes no `.order` from anything else: a cut listing used to look exactly
  like a whole one, and the order file was rewritten without every note it
  had not reached.
- **`plugins/org.note-note.local/selftest.py`, line endings** — a note with
  CRLF or lone-CR line endings, or a UTF-8 byte-order mark, lists, searches,
  loads and saves like one with LF. The format matched a fence only before a
  line feed, so such a note previewed as `title: …` and its first save wrote
  a second front matter above the first, dropping the `tags:` an outside
  editor had written.
- **`plugins/org.note-note.local/selftest.py`, read-only notes** — a note
  holding what the editor cannot write back (raw HTML, a heading inside a
  quote) loads `editable: false` with a reason naming it, and a plain note
  loads editable: the first autosave would write the editor's shorter version
  over the file.
- **`plugins/org.note-note.local/selftest.py`, sections** — the folder walk
  takes 16 levels and 4096 folders and says so when it stops short: a tree
  deeper or wider lists as `E partial`, which keeps the folder menus' delete
  away, and a tree of exactly 4096 folders is whole. Sections are made,
  renamed and deleted with every part of their path checked; a rename onto
  any existing folder is refused, and a folder holding a stray file, a
  hidden folder or a symlink is not deleted, nor anything in it.
- **`plugins/org.note-note.onenote/page_order_selftest.py`, sections** — a
  rename and a delete reach the section's `.one` file; a file Graph no
  longer finds takes the section off the list; a section the saved listing
  does not hold — unread, or another account's — is refused with nothing
  changed, never answered as gone.
- **`plugins/org.note-note.sticky/selftest.py`** — a note longer than the provider's
  256 KiB ceiling is cut to it and says so (`truncatedAt`), and the
  provider opens such a note read-only with the reason. It used to open
  editable, so the next save would have written the first part over the
  whole note.
- **`plugins/org.note-note.notion/selftest.py`** — a save PATCHes the new blocks in
  **before** deleting the old ones. Written the other way round it deleted
  first, so a refused insert — a 400 on a block Notion will not take, or the
  app being killed — left the page permanently empty. The test forces the
  insert to fail and asserts nothing was deleted. It also checks what a save
  may replace: a page holding a block property the writer cannot put back
  (a code caption, a block colour, nested ones too, a toggle heading) opens
  read-only; one that gained such a block in Notion after it opened refuses
  the save with no request that writes; and a body holding what Notion
  cannot keep (a table, a picture, coloured text, HTML) is refused before
  any request at all, for a save and a create alike. And that a new
  integration secret never shows the old one's listing: not from the warm
  cache, and not from a run made under the old secret that lands late.
- **`plugins/org.note-note.onenote/selftest.py`** — OneNote's writes through
  the library's transport (`msgraph.graph_raw`), and their gate for whether
  a failure may be run again. A
  `kind: "transient"` runs the **whole job** up to three times, which is right
  for a page fetch or a body replace and wrong for anything that creates — a
  502 is the gateway losing the answer to a page Graph may already have made,
  and a re-run would leave the user with two or three. The creates, the
  sign-in flow and any save carrying image uploads therefore shut the gate,
  and the test reads the flag off the calls rather than inferring it.
- **`services/microsoft/selftest.py`** — 429 and 503 park the lane; 500, 502
  and 504 come back as `kind: "transient"` and re-run that one job; and a 401
  on a token the disk still calls valid forces one refresh and retries once.
  A grant that will not refresh is deleted, so the UI offers a sign-in instead
  of repeating a raw Graph error for ever — but a *server* error during that
  forced refresh must not, or a passing blip would sign the user out.
  `graph_raw` is signed and gated as `graph` is; a `download` is one
  attempt that answers bytes or nothing and records a throttle once; and
  `account_id` asks `/me` once and writes only its own sign-in's token.

**Add a case for every provider-script bug.** Three of the four finish in
about a tenth of a second; `plugins/org.note-note.local/selftest.py` takes around four,
and is meant to — a birth time cannot be forged, so it really does wait a
second between creating its notes. They are the only tests that cover what a
script does when the far end misbehaves.

## Testing OneNote content search

```bash
python3 plugins/org.note-note.onenote/search_selftest.py
python3 plugins/org.note-note.onenote/page_inventory_selftest.py
```

OneNote search tests use temporary private caches and stubbed Graph replies.
They check restart/resume, Unicode and visible-text extraction, skipped image
resources, concurrent cache writers, deletion, stale read/save ordering,
sign-out isolation, periodic refresh, failure backoff, bounds and atomic
write failures. Reads go one at a time across workers and restarts: a
searchable page READ_SPACING after the last read, an unread one
FIRST_READ_SPEEDUP times as soon, and a read the budget defers spends no
pace. A page the app read or saved after its last change is not read again,
and a cache from before the pace is kept. A real QML controller and request
queue verify local search
during an API cooldown, parallel indexing while hidden, interactive capacity,
account changes and callback delivery. Real processes verify distinct page
claims and recovery after a worker exits. `tests/transition_selftest.py --host` also checks that background
updates re-query only their provider and discard older search responses.

## Testing the provider converters

Pure Python, no shell involved — the best place to add regression cases:

```bash
python3 - <<'EOF'
import sys; sys.path.insert(0, "plugins/org.note-note.onenote"); import onenote_md as m
md = m.html_to_markdown('<body><p>Test</p><p>--------------</p></body>')["body"]
html = m.markdown_to_onenote_html(md)
print(repr(md)); print(html)
print("stable:", m.html_to_markdown("<body>"+html+"</body>")["body"] == md)
EOF
```

**Round-trip stability is the property that matters**: backend → Markdown →
backend → Markdown must reach a fixed point. Most formatting bugs (duplicated
blank lines, growing indentation, vanishing checkboxes) are a failure of this.
The editor's own leg of that loop is covered by `qthtml/selftest.py`; a
provider's leg is not, so test it the same way — convert both directions twice
and compare.

## Testing the OneNote save planner

`onenote_patch.plan` decides what a save touches and preserves unchanged
element identities. It is pure: plan against synthetic HTML, with no network:

```bash
python3 - <<'EOF'
import sys
sys.path[:0] = ["lib", "plugins/org.note-note.onenote"]
from onenote_patch import plan
page = '<body><div><p id="p:text">Original</p><img id="img:photo" src="resource"/></div></body>'
desired = '<p>Edited</p><img src="resource"/>'
for command in plan(page, desired).commands:
    print(command["action"], command["target"], command["content"])
EOF
```

The invariants worth checking after any change: only changed elements are
replaced, an unchanged image appears in no command, list edits retain their
unchanged items, and the simulated document preserves both content and IDs.
An unsupported edit or failed validation keeps the draft and sends no write.
Changed images carry upload bytes and unique resource-correlation markers.
The retry regressions run through the real HTTP retry loop with scripted
503 responses: uncertain inserts/uploads are sent once, replacement retries
fetch and merge again, and cooldown recording never grants replay permission.
Saves run through the entry point the way the request queue runs them: a
title throttled after an accepted body reruns to one insertion and the new
title, with a fresh read, a stale read or a restart in between, and a read
that fails after an upload leaves neither a conflict nor a second upload.
Superscript and subscript, as tags or CSS, in paragraphs, lists and tables,
open read-only with a reason and are never written. Link destinations keep
unbalanced parentheses, spaces, backslashes and entity-like text through a
same-paragraph edit in the editor, labelled or not. A scaled paste is staged
and uploaded as the PNG it became (`tests/test_regressions.py` for staging).
Checkbox tests preserve native inline styling in both bulleted and numbered
lists. The shared journal tests reject a second view's attempt to replace an
unresolved draft, including after a partial write or process restart.

## Testing against real accounts

The scripts run standalone with the same environment the provider uses:

```bash
export NOTE_NOTE_MS_TOKEN=$HOME/.local/state/omarchy/note-note-ms-onenote.json
python3 plugins/org.note-note.onenote/onenote.py list --cached
python3 plugins/org.note-note.onenote/onenote.py page "<id>"
# Use the exact "view" returned by page; it identifies the editing baseline.
# A save is two steps: the text is staged on this device, then written.
echo '{"title":"t","view":"<returned-view>","body":"x"}' | python3 plugins/org.note-note.onenote/onenote.py stage "<id>" -
echo '{}' | python3 plugins/org.note-note.onenote/onenote.py update "<id>" -
```

### Where the budget goes

Every request a script is admitted for is counted in its rate key's state
file, by the hour and under the command that asked, for two days
(`lib/ratelimit.py`, `usage`). To see where OneNote's 350 an hour went:

```bash
python3 plugins/org.note-note.onenote/onenote.py usage
# {"graph-onenote": {"2026-11-29T14:00Z": {"update": 42, "page": 9, "check": 6, "list-step": 3, ...}},
#  "graph-onenote-drive": {...}, "onenote-web": {...}}
```

`update` is saves, `page` pages opened by reading them, `check` the checks of
the open page, `list` and `list-step` the listing, `search-step` the content
index and `changes` the rounds asked of OneDrive. It asks nothing of
Microsoft and needs no sign-in. For an installed Flatpak the files are under
the app's own cache, so point the script there:

```bash
XDG_CACHE_HOME=~/.var/app/io.github.andreivinca.note-note/cache \
  python3 plugins/org.note-note.onenote/onenote.py usage
```

Rules when a real account is involved:

- **Create a throwaway page/note, test on it, delete it.** Never edit the
  user's real notes to prove a fix.
- Never print, screenshot or commit note contents — they are private. This was
  violated once (a README preview leaked note titles) and required a
  force-push.
- Re-listing repeatedly gets the account **throttled** (HTTP 429) for tens of
  minutes; use `--cached`, and prefer the standalone script over restarting
  the whole shell. While throttled, everything degrades at once: page loads
  fail (and a page with images then correctly refuses to save), and a page
  *created* during the throttle can come back 201 with an id whose content
  404s **forever** — a service-side casualty, not a bug here. Wait it out and
  create a fresh page rather than debugging a poisoned one. (Creating is now
  refused outright during a recorded cooldown, which is what stops that.)
- A throttle can be **simulated without one**, which is how the queue's
  behaviour is checked against a real account without earning a real 429:

  ```bash
  python3 -c "import sys; sys.path.insert(0,'lib'); import ratelimit; \
              ratelimit.report_throttle('graph-onenote', 120)"
  python3 plugins/org.note-note.onenote/onenote.py page "<id>"   # throttled JSON, well under a second
  python3 -c "import sys; sys.path.insert(0,'lib'); import ratelimit; \
              ratelimit.clear_throttle('graph-onenote')"
  ```

### The manual checklist for pacing

With the shell running, and the OneNote tab open:

1. `onenote.py list` twice in a row — the second is paced, and
   `$RATE/graph-onenote.json` has a stamp per OneNote API request (a shared
   notebook's OneDrive lookups stamp `$RATE/graph-onenote-drive.json`).
2. Write a `cooldownUntil` as above, then `onenote.py page <id>`: structured
   throttled JSON, no network touched, under a second.
3. In the app, type through the debounce: **one** save sequence per settle,
   and `$C debugState ""` shows `saving` returning to false. Each settle
   stages the text at once (`queues` lists `onenote-drafts` beside the lane);
   with more than half the hour's budget spent, the save that follows is
   held, `saving` stays true until it is sent, and hiding the window sends
   it at once.
4. Delete the open page while a save is queued — the delete supersedes the
   save, no resurrection, and both callbacks are answered.
5. Close the overlay during a synthetic cooldown and reopen it: the write is
   still draining, the countdown resumed where it was (it is wall-clock), and
   a save that failed while hidden is reported once on reopen.
6. Disable and re-enable OneNote in Settings mid-queue: no warnings in the
   log, and the cooldown is still there afterwards.
7. Sticky Notes lists instantly while OneNote is cold-listing — separate keys,
   separate lanes.
8. `$C debugState ""` reports `queues` with each lane's depth and cooldown.
- Writes are **eventually consistent**: a GET right after a PATCH can return
  the old content. Wait ~15 s before verifying, and never poll in a tight
  loop — that is what triggers the throttle.

### The manual checklist for what a tab opens with

`debugState` reports `defaultOwed`: true while the tab on screen has not been
given its opening note yet, false once it has been or the user has picked.

1. A tab you have never been in opens empty and stays `defaultOwed` — nothing
   is picked for you. Select a note there, switch away, switch back: that note.
   A note the app put on screen by itself does not count as picking: search
   for something, let the landing select the first hit, clear the search and
   restart — the tab still opens on the note *you* chose last, and the state
   file was not written per keystroke.
2. Restart the shell. The app opens on the tab you left, and on that tab's
   note — not on the first tab's. That distinction is the bug worth watching:
   while OneNote is still listing, `activeKey()` stands in with the first
   section that exists, and answering the stand-in opens the wrong tab's note.
   The other half: with a fresh state file, or with only one tab, there is no
   intent to wait for, so the tab on screen is the tab and opens on its note
   — and clicking the tab already on screen commits it as the open tab.
3. Flip `notebookTabs` for OneNote and open its tab. A tab per notebook opens
   each notebook's own page; the one tree tab opens the page of the notebook
   last read in, and unfolds that notebook to show it. Neither shape loses the
   answer when the setting is flipped back — that is the whole reason OneNote
   implements `defaultNote` rather than living on the host's memory.
4. Delete the note a tab opens with, then open that tab: it opens empty rather
   than reporting a note it cannot load.
5. A state file from before this (`version` 3, no `lastNotes`) opens every tab
   empty until each has been used once — there is no first-open guess any more.

### The manual checklist for the list not flickering

`revision` counts `rebuildRows` calls; `rowWrites` counts the times the list
was actually handed a new model, which is the expensive one — every write of
it destroys and rebuilds every delegate. They must not track each other.

1. Open the app on a note inside an expanded tree, `$C dismiss ""`, then
   `$C open "{}"`. `revision` climbs by about six, `rowWrites` by **zero**.
   Six there is the flicker back.
2. Switch tabs, expand a tree, let a note appear or vanish on disk: one new
   model each, and the rows change with it.
3. Leave it alone for a poll or two: no new models at all.

### The manual checklist for the save state

The note counts as unsaved from the keystroke until a provider says otherwise,
and the converter runs inside that span — so the states worth watching are
`dirty` and `saving` together, and the writes that do or do not follow. On a
scratch local note, with the window open:

```bash
C="omarchy-shell shell call io.github.andreivinca.note-note"
inotifywait -m -e close_write,moved_to --format '%e %f' ~/Notes   # writes are a rename
```

1. `$C onEdited ""` marks it: `dirty=true saving=false`. After the provider's
   own pause (`noteEdited` → its `Timer` → `saveRequested`; the host's 1500 ms
   default only for a provider that implements neither),
   `dirty=false saving=true` for one unbroken span — never both false while a
   save is under way — then both false, and **one** `MOVED_TO` for the note.
2. Move `services/markdown/qthtml/__main__.py` aside and repeat. `saving` goes
   true, the converter fails, and the note is **not written at all**: `dirty`
   comes back true and the bar says it could not be read for saving. Put the
   script back and the next flush carries the note. This is the case that used
   to write an empty note over a full one, so it is the one worth rerunning.
3. With the script still aside, open a note: it is held read-only saying it
   could not be displayed, rather than opening blank and editable — an
   editable blank is what autosave would write back.
4. Time the pause to check whose it is: `$C onEdited ""`, then poll
   `debugState` until `saving` turns true. It is the interval on that
   provider's own `Timer` — 500 ms for a local note, 1500 for the three that
   pay a request per write. Comment the `Timer` and its `noteEdited` out and
   the same note takes the host's default instead, which is the only number
   left in the host.
5. Delete the open note while a save is converting: nothing is written back to
   it (`cancelPendingSave` moves the epoch the conversion checks). A save
   already handed to the provider still finishes; that one is past recall.
6. On a OneNote note, edit and sign out of the account before the save is
   sent (the lane parked on a 429 is the easy way to see it): the bar says the
   save was cancelled, and `debugState` shows nothing still `saving`. The same
   when the provider is turned off in Settings with a save queued; with edits
   still unflushed the bar says they were dropped.
7. Move `python3` off the shell's PATH and `$C onEdited ""`: `saving` goes true
   and comes back false, the bar says the note could not be read for saving,
   and `dirty` is true again — the converter never started, and that is still
   an answer.

## Testing inline audio

`python3 tests/audio_selftest.py` runs the inline recording player through
real Qt playback with silent audio. It checks Play/Stop, mouse seeking,
playback across layout changes, completion, note switching, missing recordings
and the editor's fallback without a native inspector. Add
`--recording /path/to/cached-recording.3gp` to exercise a phone recording or
`--screenshot /tmp/audio-player.png` to capture the player. The player suite
also checks typing, undo and save/reload of an editable note. A second run
gives the player a playback component that cannot load, as on a system
without the Qt Multimedia QML module: the note still opens and edits, and the
player says why it cannot play. `tests/test_regressions.py` keeps
`ui/AudioPlayback.qml` the only QML file importing Qt Multimedia, since any
other importer would stop the editor loading where the module is missing.

Audio clipboard regressions use Qt's actual copy, cut and paste path. Copies
receive distinct instance IDs through save/reload, and playback works after
pasting into another note; a recording cut and pasted back within its note
keeps its ID, so the save moves it rather than uploading a copy. A recording
that is not a local file is fetched only when Play is pressed: the suite
answers for the host, and checks that opening the note asks for nothing, that
a failed fetch is shown and retried by Play, that a cancelled fetch does not
start playing, and that a fetched recording plays again without another fetch.

OneNote conversion, fetching and upload boundaries are covered by
`python3 plugins/org.note-note.onenote/audio_selftest.py`: page reads that
name recordings by their Graph resource and fetch none, instance IDs that
follow the resource across reads, a play that fetches once into the private
cache with the bearer token and never from an untrusted source, copies of
recordings never played fetched to be uploaded, and acknowledged uploads that
become the copy's resource under its ID. Uploads read nothing but Graph
resources, so pasted markup cannot make a save upload a local file. The provider suites
check resource retention while editing text, distinct recordings with the
same filename, table-cell edits, concurrent recording additions, deletion,
multipart recreation with identical bytes, upload limits and resource aliases.
Provider regressions copy audio before, after and inline with the original,
save subsequent text edits without another upload, keep both source and
destination notes saveable after a paste, refuse a recording that is not a
OneNote resource while keeping the draft, and recover a draft from earlier
builds, which named recordings by downloaded files, without losing its text
or copying its recording.
Phone attachment fixtures also omit generated object IDs, as the live API
does. These check insertion through the containing layout, reuse of its
boundary line breaks, and subsequent deletion through a copied object's
data-id. Known pasted images retain their display width during normalization.

## Checklist for a UI change

1. `qmllint` clean, `py_compile` clean, `ruff` silent, `qthtml/selftest.py`
   green — and, if anything touched requests, `ratelimit_selftest.py` and
   `services/requests/selftest.py` too; if it touched a provider script, the
   relevant suites under "Testing the provider scripts" and "Testing OneNote content search".
2. Restart the shell; log clean.
3. Screenshot the window (`grim -o <output>` then crop with `magick`) and
   actually look at it.
4. Exercise the change through `shell call`, and check the *saved file* or the
   *backend*, not just the screen.
5. If it touches the editor: run the round-trip test again — the editor is
   the part that silently rewrites text.

## Theme and extension checks

`python3 services/settings/selftest.py` exercises bounded, locked config
transactions including competing writers. `python3 services/extensions/selftest.py`
covers catalog ownership, data/code enable defaults, paths, limits and themes.
Both are in the aggregate runner and CTest.

`python3 tests/extensions_selftest.py` checks shortcut normalization, conflicts,
scopes, aliases, live overrides/unbinding, provider preservation, and shortcut
labels. Real keypresses launch plugin commands and restore focus. It also runs
the real palette, external command,
resource reader, theme workflow, stale settings handling and note saving through
the native harness. Add `--shell` for Omarchy, or `--resources <installed-data-dir>`
for an installed native layout. `--screenshot /tmp/theme-preview.png` captures
the synthetic preview and a single-result command palette in
`/tmp/theme-preview-commands.png`, plus the full command list with shortcut hints
in `/tmp/theme-preview-workspace.png`. The workflow also checks that the result row
fits above the footer. CTest's `document-theme` checks document formats, dirty
state, undo/redo and authored ink against repeated highlighter updates.

The extension workflow also exercises the built-in workspace commands: shared
shortcut hints, sidebar toggling by command and key, Settings focus and dirty
buffer preservation, context rejection, new-note creation with a dirty prior
note, delete cancellation and confirmation, and notebook creation through the
existing name field. All note mutations use isolated temporary fixtures.
