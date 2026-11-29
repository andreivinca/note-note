# Decisions

Why things are the way they are — including options that were tried and
rejected, so they are not tried again by accident.

### Nested tables keep their cell structure

Pipe-table Markdown cannot represent a table inside a cell. A table containing
another table is stored as semantic HTML, with paragraphs and child tables
preserved recursively. The shared Markdown parser reads this into structured
table tokens; neither the editor nor providers receive unchecked HTML.
Ordinary tables keep their existing pipe-table syntax.

Row and column actions use the native document's innermost table at the caret.
They stay within that table and form one undo transaction, including when the
parent cell contains text before or after it. OneNote saves compare direct rows
and edit cell contents recursively, retaining unaffected element IDs. Its
existing restrictions on changing saved table dimensions still apply.

---

### One notebook at a time, on a binder rail

*Considered:* keeping the collapsible headings and only colouring them.
*Rejected:* folding is a thing you undo, and with three sources and a folder of
notebooks the list was still a single column of everything — the headings told
you where you were only if you could see one. Colouring them changed nothing
about that.

*Considered:* while searching, listing the hits from every section at once.
*Rejected:* it would be worse than what it replaced. The old headings said which
notebook a hit came from; with them gone a mixed list is unattributable. Hits
stay inside their tab, every tab carries its own hit count, and a search that
the open tab cannot answer moves you to the first tab that can.

*Chosen:* one tab open at a time, kept between runs, `Ctrl+Tab` to walk them.
Which tab opens on a fresh state is not a provider's to claim — it is the first
local notebook, because the user's own files come first, and a rule the host
owns cannot be fought over by two providers. `collapsedByDefault` is left in the
contract, ignored, so nobody's provider breaks.

### A tab's colour is the provider's to name and the rail's to render

A provider hands over its brand raw — `#7719AA` for OneNote — and the rail
pastelises it (hue kept, lightness and saturation taken from the palette) and
washes it over the background. So a provider states its identity without knowing
anything about the theme, and a brand purple cannot arrive as a block of purple.
A provider that names no colour, which is what the local one does because it has
a tab per notebook folder, gets a pastel hashed from the section's name: hashed
rather than indexed, so a notebook keeps its colour when another is added above
it. The host walks a duplicate along the palette afterwards, since it is the only
thing that sees every tab at once.

The panel is painted from the same number as the tab, not a fainter version of
it — a divider and the page it divides are one sheet, and one number is the only
way the two are provably identical.

*Considered:* making that number strong enough to turn the sidebar into a
coloured surface, the way the paper dividers this imitates are. *Rejected:* it
works, and it was built, but it drags the whole sidebar with it — a light page
needs its rows inked dark instead of lit, which means a second palette living
alongside the theme's, and the panel stops being able to follow a theme it no
longer takes its text colour from. The wash is a shade instead: low enough that
the theme's own foreground sits on it untouched, so nothing in the sidebar has
to know whether the theme is dark or light.

---

### Providers as folders inside this repo, not separate Omarchy plugins

*Considered:* shipping Sticky Notes and OneNote as their own marketplace
plugins. *Rejected:* Omarchy has no plugin-to-plugin API — plugins cannot
import each other's QML, there is no service registry, and a provider-only
plugin would have to fake one of the official `kinds` to pass validation. It
would ride on an undocumented convention and list "plugins" that do nothing
alone.

*Chosen:* one plugin, providers as self-contained folders, plus a loader for
**external** providers from `~/.config/omarchy/note-note/providers/<id>/`,
which is Note Note's own directory and depends on nothing Omarchy might
change. If inter-plugin support ever lands, only discovery changes — the
contract already exists.

### Each provider signs in separately, sharing only code

Sticky Notes and OneNote run the same `msgraph.py`, and nothing else about
their sign-ins is shared: each has **its own app registration, its own
token file and its own scopes** (`note-note-ms-<provider>.json`). Signing
out of one leaves the other signed in. The cost is signing in twice; the
benefit is that "everything separate" actually means separate. A token
names the registration that issued it, and one from another registration
— a token from before the split, which named none — is no sign-in at all:
the provider asks again.

### An app registration per provider, owned by the author

Microsoft Graph has no anonymous access — someone must own an app
registration. Making every user create one (the first implementation) was
rejected as unusable; the registrations are the author's, exactly as rclone
and Thunderbird do it. A client id is public by design for a public client;
users only sign in.

There is one registration **per provider**, declared in its `Provider.qml`
(`microsoftClientId`) beside the scopes it asks for. *Considered:* one
registration for the plugin, which is how it started. *Rejected:* the two
providers then share everything Microsoft attaches to a registration — its
consent record, its permission list, and its throttling, which OneNote
counts per app and user — so "nothing shared between providers" stopped
being true at the one place a user cannot see. *Chosen:* a registration
each, listing exactly what its provider does. A token is bound to the
registration that issued it, so a provider whose registration changes
simply asks for a sign-in again. A user who prefers a registration of their
own gives it to one provider at a time in `~/.config/omarchy/note-note.json`,
under `microsoft.<provider id>`.

Notion is the opposite by necessity: its API has no public-client flow, so
each user creates an internal integration and pastes the secret into the
provider's own setup screen.

### Every Microsoft request goes through one library

`services/microsoft/` is the one place that talks to Microsoft: sign-in
and tokens, the Graph transport (`msgraph.py`), and the workarounds that
reach past Graph (`onenote_web.py`). Its README lists every host and
endpoint the app calls, which are official and which are workarounds, and
what official API would replace each.

*Considered:* each provider keeping its own Microsoft code, which is how
OneNote's grew. *Rejected:* it opened connections to Microsoft from four
places, three of them with an opener of their own and their own idea of
pacing and of a revoked grant, and a workaround spread through a provider
can only be replaced by first finding all of it. *Chosen:* one library
that providers call, holding none of their logic — OneNote's revision
objects, its page order and its notebook discovery stay in its plugin.
The OneNote web client is in the library although only OneNote uses it:
it is a Microsoft service, and when Microsoft offers an official API for
what it does, that is where it is replaced. Signing in stays separate
per provider (above); only the code is shared.

### Setup belongs to the provider, not the host

*Considered:* a declarative `setupFields` schema the host renders.
*Rejected:* every backend's setup is different (device code, pasted secret,
server URL + app password), and a schema would grow into a form framework.

*Chosen:* the provider hands the host a QML `Component`
(`viewRequested(title, component, props)`), which is rendered in the note
pane. The provider validates, stores its own values and secrets, then emits
`viewCleared()`. The host never sees a credential.

### The editor's document is rich text, not Markdown

*Was:* a `TextEdit` in `MarkdownText`, with the note's Markdown as the
document format — the editor parsed it on the way in and re-serialised it on
the way out. *Rejected*, after years of working around it: Qt's Markdown
writer folds paragraphs at 80 columns, escapes anything that looks like
Markdown, drops empty paragraphs and empty checkboxes, and corrupts a table
that follows a quote. Every one of those is the same fault — Markdown was the
wire format between the document and us, and Markdown cannot express what the
editor must keep: a highlight, an empty line, an indent, a checkbox with no
text. No amount of patching reaches that.

*Chosen:* the document holds HTML (`textFormat: RichText`) and
`services/markdown/qthtml/` converts at both ends — Markdown in when a note
opens, Markdown out when it saves. Notes on disk and the provider contract are
unchanged. Qt's HTML keeps a background colour, an empty paragraph, a
checkbox's state and an indent, so the workarounds are gone with their cause;
what it does not keep is *semantics* (a heading comes back as a font size, a
quote as margins), which is exactly what a converter we own can put back.

The property that matters is that the loop closes: markdown → html →
document → html → markdown must reach a fixpoint. That is a test, not a hope:
`python3 services/markdown/qthtml/selftest.py`, which runs every case through
a real Qt document offscreen.

### Markdown parsing uses a vendored mistune

Hand-written line parsers produced the escape, soft-wrap and nesting bugs.
mistune 3.3.4 (BSD-3, ~58 files) is vendored under `services/markdown/`, so
the promise of "standard library only, nothing installed" holds. Only the
*parser* was replaced: the renderers (AST → OneNote HTML / Notion blocks) and
the backend → Markdown writers stay ours, because they encode backend quirks
no library knows about.

### Highlight is a colour in the document and `==text==` on disk

Markdown has no highlight, so the note keeps the markers the providers already
translate into each backend's own. The *document* keeps a real
`background-color`, which rich text does hold through a save — that is half of
why the editor moved to it. QML cannot set a character background, so the
toolbar wraps the selection's own HTML in a span (`highlightSelection`), which
keeps whatever formatting was already inside it. The highlight carries its own
dark ink: the editor's foreground follows the theme, and on a dark theme that
would be light text on a light marker.

### A style no delimiter can mark is written as its HTML tag

A delimiter only works where Markdown lets it open and close. Underlining
the `b` of `abc` gave `a_b_c`, which is text; bolding `.com` in
`example.com` gave `example**.com**`, whose `**` cannot open between a
letter and punctuation. Both saves were refused, because the asterisks and
underscores would have become text. Underlining `a_b` gave `_a_b_`, which
the dialect's underline rule does not match, so it reopened as italic — the
same text, so nothing noticed.

*Considered:* escaping the underscores inside an underline (`_a\_b_`,
which does read back as underline). *Rejected:* it mends one case. Inside a
word an underline has no delimiter at all, nor has bold beside punctuation,
and outside this app `_x_` is italic anyway.
*Chosen:* the reader writes the delimiter wherever it reads back as the
style around exactly that text — CommonMark's flanking rules for `*` and
`**`, the dialect's underline pattern for `_`, mistune's own rules for `==`
and `~~`, judged by the characters on either side (`reader._delimits`) —
and elsewhere the HTML tag that says the same: `<u>`, `<strong>`, `<em>`,
`<s>`, `<mark>`. The note's text color already uses a `<span>` this way.
The shared parser reads those bare tags as the very tokens the delimiters
make (parse.py; the tag names a structured table cell accepts), so no
provider renderer sees HTML, and other Markdown tools draw the tags as the
formatting they are. Notes that already had delimiters keep them. Text is
escaped only once the characters beside it are known (`escape_inline`'s
`before` and `after`): an `*` or `_` at the edge of a styled stretch used to
be judged as if a space stood beside it, and could join the stretch's own
delimiter.

### Block styles still travel through the Markdown

QML exposes no block formatting on `TextEdit`, in either format, so a heading
or a list is still applied by rewriting a line of Markdown rather than by
setting something on the document. What changed with rich text is the trip:
the document is converted to Markdown (with a map saying which line each
document block is on, so the caret finds its line), the lines the tool owns
are rewritten, and the result is converted back and put in with
`remove()` + `insert()` — ordinary edits, so `Ctrl+Z` still walks back through
toolbar actions. The private end-of-paragraph marker is gone: the map replaced
it.

### Images: pasted, and kept where they are

A OneNote page with images used to open read-only, because a save rewrote the
whole page body and could only have dropped them. Now ctrl+v pastes a picture
from the clipboard and a page with images is editable.

A picture is the paste only when the clipboard holds no text beside it. A
spreadsheet's cells, or a document's selection, come with a picture of how
they looked; pasting that picture loses the text, so the text wins
(`NoteEditor.paste`). A pasted picture goes in on a line of its own, in
place of the selection: the caret's line is split around it, its text
keeping its own block format (`insertImageBlock`, cpp/textblocks.h).

What makes it safe is that a save never mentions an unchanged image. Handing
an image back by its own resource URL was tried and *rejected*: OneNote copies
the resource each time (re-encoding it), and a copy of a resource it has not
materialised yet is empty forever — an image lost to an ordinary-looking save.
Instead the note is written as text runs in `div`s of our own with the images
as their siblings, and a save is a set of targeted commands: text runs
replaced where they stand, a pasted image uploaded as a part and inserted, a
deleted one replaced with an empty div. Anything the surgical path cannot
express (an image reordered, a page shaped by the OneNote apps) is refused:
the draft is kept and the failure reported (engine-notes.md). There is no
rebuild fallback, deliberately — a rebuild would re-upload every image from
our own cache, and one the cache has not materialised would be lost.

The costs, accepted deliberately: one extra read per save of a page with
images (a replace can only target a generated id, and OneNote renews those on
every write); the cache keeps images exactly as Graph served them (no
local rescaling — the editor caps its *display* width instead); and a page
whose images cannot all be fetched or carried refuses to save, read-only with
the reason, because a half-held page can only be saved by destroying what is
not held. Pages without images save exactly as before, in one request.

Only the data-id an upload is sent with ties it to the resource OneNote makes
of it. A save records its uploads under the page before the request that
carries them, and the read every later save and load of the page begins with
resolves each one it shows. A separate read right after the upload used to
do that, and when it failed (a throttle, a 5xx) the record was gone: the next
save set the paste against its own uploaded copy as a conflict.

An image the editor leaves *inside* a list item, quote, heading or table cell
is lifted out to a paragraph of its own before the page is rendered
(`hoist_images`): OneNote keeps images as siblings of the paragraphs, and the
surgical save can only leave alone what is a top-level run. The list is split
around the image; the halves stay lists.

*Not done:* images in Notion, which needs its own upload endpoint. The editor
asks the provider (`canImages`) and says so when the answer is no, rather
than swallowing the paste.

### Resizing an image is a corner handle, and the width is the note's

Hovering an image shows one marker on its bottom-right corner; dragging it
resizes the image (aspect kept, an outline while dragging, one undo step),
and the width lands in the note as `![alt](src){width=320}` — pandoc's
attribute form, which other Markdown tools at worst show as a stray brace.
mistune leaves the marker as literal text after the image token and
`services/markdown/parse.py` folds it into the token's attrs, so every
renderer sees a width and no reader ever meets the marker as note text.

A width in the document already had a meaning: the editor caps the *display*
of a large image at 640px (`dialect.MAX_IMAGE_DISPLAY`) without touching the
note. Both ride the same `width` attribute — Qt has only the one — so the
two are told apart by the number: the writer caps only an image that names
no width, and the reader drops a width equal to the cap on an image the cap
would have applied to. The one ambiguity, dragging a large image to exactly
640, reads as the cap: the note stays clean and displays identically either
way. A fresh paste wider than the cap is fitted to it on the spot, joined to
the paste's own undo step — which also ended screenshots arriving at natural
size and clipping at the pane until the next load.

The handle needs the native inspector (cpp/): QML can neither read an
image's drawn geometry nor set a `QTextImageFormat` width without rewriting
HTML around the caret. `images()` reports position, drawn size, natural size
and baseline; `setImageWidth()` is a format-only write. Without the built
library images simply have no handle — the same graceful absence as the
decorations. OneNote already kept a per-image width in its cache index so an
outside width survived our saves; the width now travels through the Markdown
too, shown and editable, and the note's width wins over the index's.

### Local notebooks keep images in `.assets`, notes keep relative links

*Considered:* leaving pasted images as `file://` links into the clipboard's
staging directory. *Rejected:* the staging directory prunes itself — notes
would quietly lose their pictures. *Chosen:* on save, any image link into
the staging directory is copied to `.assets/` beside the note and the link
becomes `![](.assets/name.png)` (`plugins/org.note-note.local/images.py`: body over
stdin, staged files read symlink-free and bounded, written with `O_EXCL` —
the same bytes reuse a name, different bytes take the next — so the
autosave that runs every few hundred milliseconds is idempotent). A `file://`
link pointing anywhere else is the author's own and is left exactly as
written. A picture that cannot be copied fails the save: the note on disk
stays as it was, and the editor keeps the draft. The editor resolves the
relative links through `TextEdit.baseUrl`, set from the `base` that `load()`
returns, so nothing rewrites the body on the way in — and it keeps showing
the staged file until the note is next opened, the same bargain the OneNote
provider makes with its uploads. Every save until then hands the staged link
over again, so the provider remembers which copy each save made (`placed`)
and names it on the next: the staged file is read once, and its pruning
cannot stop a note that already holds the copy from saving.

### A local save merges with what changed the file on disk

*Considered:* writing the editor's note over the file, as long as the
watcher reloads a note another program changed. *Rejected:* the reload
waits for a note with no unsaved edits, so an edit made elsewhere while the
note is being typed into was written over by the next autosave. *Considered:*
refusing a save whose file changed. *Rejected:* the draft would then fail on
every save, with no way to see or keep the other edit. *Chosen:* the local
provider gives each opened note an editing `view` and keeps, under it, the
note as that editor last read or wrote it. A save whose file is still as
that baseline has it writes the editor's note; one whose file changed is
merged three ways by `lib/notemerge` (`operations.py`, `saved_note`) — edits
apart from each other's are both kept and the host reloads the note, edits
to the same lines come back as the conflict view, with nothing written. The
baseline lives as long as the provider, like the host's own drafts, and is
in memory only.

### Indent on plain text is non-breaking spaces

Markdown has no paragraph indent. Lists nest properly; plain paragraphs get
four U+00A0 per level, which Qt keeps and the OneNote provider maps to a real
`margin-left: 36px` per level. Notion and local notes keep the spaces
verbatim.

### 20-second poll, inotify for local files

*Considered:* backend webhooks. *Rejected:* Graph and Notion both require a
public HTTPS endpoint. *Chosen:* an `inotifywait` process for local files
(event-driven, free) and a 20 s tick that asks each online provider for its
cheapest check, with the expensive listings behind a cache age. Nothing runs
while the window is hidden.

### Pacing lives in two layers, because a request and a job are not the same thing

*Considered:* one pacer, in the scripts. *Rejected:* a script is a process
that does not outlive its own run, so it can order requests but not jobs, and
the wait it would have to sleep out during a real throttle — tens of minutes —
is a process the host cannot answer for and the user cannot cancel.
*Considered:* one queue, in the host. *Rejected:* the host cannot see
individual requests at all; one job is one script run, which can be forty of
them. *Chosen:* both. `lib/ratelimit.py` paces requests across every process
(flock'd sliding-window counters) and sleeps short waits only; anything longer
becomes `{"kind":"throttled","retryAfter":N}` and `services/requests/` parks
that provider's lane. Neither layer waits out what the other already waited.

### A rate key per provider, not one budget for the host

*Considered:* one shared `graph.microsoft.com` budget, since OneNote and
Sticky Notes talk to the same host.
*Rejected:* it couples them — a OneNote throttle would stop sticky notes
saving, and the limits are nothing alike (OneNote 120/min and 400/hr; a
mailbox far more). *Chosen:* a key each, with its own window, its own cooldown
and its own lane. Each provider also signs in through a registration of its
own, and Microsoft counts per app and user, so the keys match the budgets
Microsoft actually keeps; the benefit is that one throttled backend never
becomes three broken ones.

### A rate key per service a provider calls, not one per provider

*Considered:* one budget for everything OneNote sends — its Graph API,
OneDrive and the web revision service — so list editing and page order could
never spend requests notes need. *Rejected:* Microsoft's 400/hr limit is the
OneNote API's alone (notebooks, sections, pages and their resources); OneDrive's
drive items have limits of their own, and the revision service is not Graph.
Counted together, OneNote paused itself long before Microsoft would have: a
list indent spent 15 of the 350 and 3 of Microsoft's 400. *Chosen:*
`graph-onenote` for the OneNote API, `graph-onenote-drive` for its OneDrive
requests and `onenote-web` for the revision service, which publishes no limit
and is held to OneNote's windows. Page order still waits for notes, in every
budget it spends from.

### Admission by rolling count, not by a gap between requests

*Considered:* the obvious pacer — sleep so that requests are never closer
together than budget allows (which is what Notion's `MIN_GAP` was).
*Rejected:* it taxes the common case to protect the rare one. A cold OneNote
listing is ~40 requests that fit inside one minute's budget with room to
spare, and a fixed gap would make it four times slower every single time.
*Chosen:* count the last 60 s and the last 3600 s and admit freely while both
are under budget. Speed is unchanged in normal use and the budget only bites
during a genuinely heavy hour.

### A save already accepted finishes, even after the window closes

The app is otherwise silent while hidden, and that rule is worth keeping: no
timers, no watchers, no reads. But a save is not a read. The user typed the
text and the app took it; discarding it because the overlay was dismissed a
moment later loses work the app had already promised to keep. *Chosen:*
queued **writes** keep draining while hidden, reads and polls stop as they
always did, and a write that fails terminally meanwhile is reported once on
the next open(). Still not an offline queue: it is in memory, this session
only, and quitting the shell ends it.

### A tab opens on the note you left in it, and the host is what remembers

Switching tabs still puts the note away (`selectPath("")`); it used to also
refuse to pick another — a `pickedInitial` flag whose whole job was that no
note is opened unasked. That was right while the app had nothing to open *but* a
guess: the rule it enforced sat next to a first-open heuristic that landed on
whichever note happened to be last in the list, and being given a note nobody
asked for is worse than being given none.

*Considered:* every provider keeping its own record of the note last open in
each of its sections.
*Rejected:* which note this app last showed is a fact about where the user was,
not about a backend — OneNote's API has no opinion about it — so each provider
would have kept the same map, the same persistence and the same pruning
question, four times over, and an external provider would have had to write it
again to have the feature at all.

*Chosen:* the host remembers, keyed by tab, in its own state file; a provider
that has a better answer implements `defaultNote(sectionKey)` and is believed
instead. OneNote does, and it is the case that shows why the hook is not
speculative: `notebookTabs` turns one tab holding every notebook into a tab
each and back, so a memory keyed by tab is discarded by a setting that changed
nothing about which notebook was being read. It keeps its own per notebook,
and answers into whichever shape the tabs are wearing — for the single tree
tab, the last notebook read in and the page last open in *that*, which is what
"where I left off" means when one tab holds them all.

*Chosen:* a tab with nothing remembered opens empty. The old first-open
heuristic goes with it: the most recent note of a tab is not a note the user
asked for, and now that the app can open the right one it should not guess at
a substitute. What a tab is owed is a flag rather than a one-shot at startup,
because OneNote lists a second or two after the window is up — it stands
until it can be answered, and the moment the user picks anything themselves
it is dropped, so a note you closed is never reopened behind your back.

*Chosen:* only a choice is remembered. The host has two doors: `choosePath`
for the user's own selections (a click, the keyboard, a note just created,
the tab being given the note it was owed) and `selectPath` for everything
the app puts on screen by itself — a search landing on its first hit, the
neighbour picked after a delete, a switch putting the note away. Only the
first records the note and ends what the tab is owed; letting the second do
it would have brought the guess back through the search field, and written
the state file once per keystroke.

*Chosen:* an empty or unlisted intent means the tab on screen is the tab.
`activeSection` is persisted verbatim and may name a tab no provider has
listed yet (or ever will, signed out since); while it does, the first tab
stands in and is not given a note, since that would spend the real tab's on
a tab about to disappear. But no intent at all — a fresh state file, a user
who has never switched tabs — is not a slow provider, and the tab on screen
is owed its note like any other; and clicking the stand-in commits it.

### The list is handed a new model only when it is a different list

`rows` is a plain JS array handed to the view as a value, so assigning it is
not an update to a list — it is a different list, and every delegate is
destroyed and built again, with or without the `DelegateModel` in front of
it (which is there so a drag can reorder without a model write).
`rebuildRows` runs far more often than the rows actually change: a
single open runs it six times, as each provider's `refresh()`, OneNote's
cached read and then its listing, and the account's own refresh each land.
All six normally produce exactly the rows already on screen, so the list was
being thrown away and remade six times for nothing. That is what the flicker
on reopening was, and it was worst on a list scrolled down to a note inside an
open tree, because the remembered scroll offset was then put back over each of
the six rebuilds in turn.

*Chosen:* compare and only then assign — the rule the tabs above it already
followed, for the same reason. The scroll offset is restored only when the
model really was replaced, since a list that never moved has kept its place.
`rowWrites` counts the assignments beside `revision`'s calls: the two used to
be the same number, and the distance between them is the fix.

*Chosen:* a row carries only what the list shows or drags on. A note's
`version` moves on every save, and a row that carried it made two lists that
looked the same compare different — so every autosave rebuilt the list the
comparison was meant to spare. The version is read from the providers' own
sections where it is needed (`versionOf`).

### The host says a note changed; the provider says when it is written

*Considered:* the host keying the autosave delay off the provider's id — the
one line it was, `id === "local" ? 500 : 1500`.
*Rejected:* it reads as a small thing and is not one. It puts a provider's
name in the host, which is the arrangement the whole contract exists to avoid,
and it silently decides the cadence for every provider that will ever be
written: one cloned into the providers directory could be a local database or
a file on a mount and would still be given the number meant for a network
round trip, with nowhere to say otherwise.

*Considered:* a `saveDebounce` number on the provider, read by the host's
timer.
*Rejected:* it answers "how long" and nothing else, and the host still owns
the schedule — so a provider whose answer is not a constant has no way to say
so. Backing off while its own lane is cooling, writing a note the moment a
sign-in lands, holding everything until a batch window opens: all of those are
a provider knowing something about its backend that a single number cannot
carry, and none of them are the host's business.

*Chosen:* `noteEdited(path)` in, `saveRequested(path)` out. The host owns the
note and the text — it is the editor's document, and only the host can turn it
into Markdown — and the provider owns the timing entirely, with a `Timer` of
its own if a pause is all it wants. There is no interval in the host to read
and no provider named anywhere in it.

The host keeps the moments that are not a schedule: a note switch and the
window closing flush the note, because those are the app about to lose the
ability to save it at all, and a delete drops the note's edits with it. Either
way `flushSave` then finds nothing dirty, so a provider's schedule firing
after one of them costs nothing — which is why the contract has no cancel, and
a provider never has to be told its request came too late. The host's own
default schedule has the same shape (a pause, then a request naming the note,
honoured only while that note is open), so it needs no cancelling either.

*Chosen:* a provider that implements neither is written on the host's own
default pause. A minimal provider is still a provider, and it should not have
to know this question exists to keep its notes.

### A note is unsaved until a provider says otherwise

The note's text is rich text and the file is Markdown, so a save begins with a
converter running in its own process. That conversion is part of the save, and
for a while it was not counted as one: `dirty` was cleared where the snapshot
was taken, and the in-flight count only began when the converter answered.
Between the two the app believed the note was saved, which showed up as the
unsaved dot blinking off mid-save and, less visibly, as a window in which a
change arriving from elsewhere was free to reload the editor out from under
the text about to be sent.

*Chosen:* one mark, taken where the attempt begins and released on whichever
way out it takes — so the note is unsaved for the whole of it, conversion
included. `dirty` keeps its own job, which is not the same one: it says the
editor holds text nobody has captured, and clearing it at the snapshot is what
stops a second flush from sending that same text twice.

*Chosen:* a failed save puts the note back to unsaved, but only while the
editor still holds the text it was carrying — the same note, no reload over
it, no newer attempt that now owns its state. Failing any of those there is
nothing left here to carry, and marking it would spend a request re-sending
text that is gone or already on its way. Nothing reruns on its own: this is
one note marked as what it is, and the app is still not a sync engine.

*Chosen:* a save the provider could not send is a failed save. The request
lanes answer a job they dropped — a sign-out emptying the lane, the provider
being turned off — with no result, and the providers used to pass that on as
`{}`, the same answer as a save that landed; the host cleared the dot and
nobody was told. Superseded still answers `{}`, since the newer save carries
the intent, but cancelled answers `{ error }` (`unsentSave`), which is what
"an accepted save finishes or fails out loud" means. Turning a provider off
while its note holds unflushed edits flushes them first, and the provider
goes only once every accepted write has settled (`ProviderLifecycle`), so no
conversion's answer finds the provider gone.

### The converter's answer is framed, so a failure cannot read as an empty note

Both directions of the conversion answer with JSON. That is not about what
they carry — `to-html` carries one string — but about what a failure looks
like: a run that dies writes nothing, and raw text has no failed answer that
could not also be a real one, because an empty note converts to an empty
string too.

Unframed, the two were indistinguishable, and the caller that could least
afford to confuse them was autosave: a converter that crashed handed back an
empty body, which went to the provider and replaced the note with nothing. The
same mistake on the way in blanked the editor for a note that had text, and
the next keystroke saved the blank. *Chosen:* an answer that does not parse is
the failure, always. On the way out nothing is sent and the note stays
unsaved; on the way in the note is held read-only with the reason said, which
is what goal 2 asks for — a note that cannot be written back safely opens
read-only and says why.

*Chosen:* the frame is parsed once, where the process ends (`run` in
Markdown.qml), and every way a process can end resolves its caller: a finished
stream, an exit without one, and a start that failed — which Qt reports with
neither an exit nor a stream end, and which would otherwise have left a note
marked saving for ever and its edits dropped at the next close.

*Chosen:* a note is loading until its document is on screen. The conversion
into the editor is asynchronous too, and the load used to end — read-only
lifted, edits accepted — the moment the provider answered, while the document
was still empty: a keystroke in that gap was a real edit of a blank, and a
flush inside it wrote the blank over the note. Now `setNote` reports when the
document holds the note (or could not), and the host's two load endings —
`noteReady`, `noteUnavailable` — are the only places that spell what a loaded
or an unavailable note is, for a first load, a reload and a render that failed
alike.

### Sticky Notes: plain text, no title, no reordering

The backend stores the subject as a copy of the first body line and offers no
ordering — exposing a title field or drag handles would be inventing
behaviour the backend cannot keep.

### The quote bar is an overlay; block formats are read natively when built

Qt rich text has no block borders, so the classic bar beside a quote cannot
live in the document: the editor draws it over the `TextEdit`, anchored with
`positionToRectangle` (NoteEditor, quote bars). Decoration only — it never
touches the document, the caret map or the note.

Finding the quote blocks is the part with options. QML alone can see the
document only as serialised HTML, so the first implementation scanned that
with a regex — workable, but a third private copy of "what counts as a
block, in what order" (the reader and the caret map are the other two), and
its first disagreement was found the day a second opinion existed. So block
formats are now read natively: a C++ class (`cpp/textblocks.h`, its bodies
in `textblocks.cpp`) that takes the TextEdit's `textDocument` and answers
with each block's position and margins. It began read-only and has since
taken on the edits QML cannot make — list margins, tables, image widths,
undo brackets — each described where it is declared.

*Considered:* requiring the native module. *Rejected:* every user would need
a compile step `omarchy plugin add` cannot run, and native code loads into
the one shared shell process, where a crash takes everything down — a hard
sell for a decoration. *Considered:* a different rich text editor. *Rejected:*
inside Quickshell there is none — QML offers this engine or a
QtWebEngine-sized dependency, and either way the tested dialect would be
abandoned for it.

*Chosen:* the module is optional. It is built locally against the system Qt
(`sh cpp/build.sh` — on Arch the headers ship with `qt6-declarative`) and
loaded through a directory import behind a `Loader`
(hosts/omarchy/TextInspector.qml; the executable links the same sources);
when the library is absent the Loader errors and the editor keeps using the
HTML scan (ui/QuoteBars.js). A module built from older sources is refused
the same way, whole: it carries an interface version (`TextBlocks::Version`,
`Dialect.NATIVE_VERSION`) that the editor checks once at load, so the editor
never half-uses a module, feeling for each method. `cpp/selftest.py` runs every round-trip case
through a real document and asserts the two find the same bars, so the
fallback cannot drift from the native truth unnoticed.

### Leaving a block is the second Enter

Enter inside a code block, quote or list continues it — that is Qt's own
behaviour and the right one. The way *out* is Enter again on the empty line
that continuation just made: the empty line comes off the block and a blank
paragraph lands after it, with its rendering filler removed so typing starts clean. Code and
quotes leave only from their run's last line (an empty line higher up is
content); an empty list item leaves from anywhere, splitting the list the
way every editor does. In a table, the second Enter in the last cell turns
the extra in-cell line into a new row, caret in its first cell. A code
block's only line is the one exception to "the line comes off": a fence
with nothing in it renders as that same empty line, so the line stays, the
block with it, and the blank lands after the whole block — Right's landing
(`stepPastBlock`). Taken off, the line's block number went to the blank
while the block still rendered under it, and the caret landed back inside
the code.

The edit is not a hand-rolled document surgery: the editor detects the
situation synchronously (the native inspector's block formats, or the HTML
scan as fallback; the table case is two characters next to the caret) and
then takes the same markdown trip as every block tool. One rule made this
expressible: an empty block still carrying the code marker reads back as an
empty line *inside* the fence (`reader.paragraph`), not as a blank between
blocks — which also stopped a typed blank line from splitting a code block
on save.

### Right steps past a block that ends the note, and the code block tool toggles

A rule holds no characters and a code block's last line has nothing behind
it, so either at the end of a note left the caret with nowhere to go — and an
empty code block at the top of a note could not be removed at all: Backspace
has no block before it to join, and the block keeps its marker.

Right at the note's very end now steps past a rule or a code block the way
the second Enter leaves one: a blank landing paragraph goes in after the
whole block (`NoteEditor.stepPastBlock`) and the caret takes it. Its filler
is needed only during HTML import and is removed in the same undo step:
another Right press must not move past a hidden space before typing.
It is the trip Enter and typing on a rule already took; the
rule-only branch became the general one, and `escapeForward` asks the
caret's block once and dispatches.

The code block tool is a toggle: it turns the current paragraph or selected
paragraphs into code in place; inside a code block it takes the block off.
It shares paragraph targeting, caret restoration and undoable replacement
with Quote and the other block styles through `EditorApi.editBlocks`.
Converting to code uses the visible text, preserving line breaks without
introducing Markdown style markers. Tables, rules and images cannot be
converted to plain code, so the tool explains the restriction and leaves
the document intact.
*Considered:* unfencing the Markdown lines in the editor. *Rejected:* a code
line put back as a paragraph must be escaped exactly as the reader escapes
every paragraph it writes, and that escaper lives in Python — a second one
in JS would drift from it. *Chosen:* the converter takes one instruction,
`to-markdown --as-text BLOCK`: the code block holding that document block is
read as the paragraphs its lines would be (`reader.convert`), and
re-rendering the answer is the whole edit. Each line keeps its block with the
same characters in it, so the caret's position survives the trip.

### Read-only rather than lossy writes

A OneNote page with more than the block/section caps, a Notion page a save
could not put back as it is, a local file over 2 MiB, a Sticky note cut at
its size limit: all open **read-only with a visible reason** — the load
answer's `reason`, said once on the status line. Saving would silently
destroy content we cannot represent, which breaks the first rule of the
project.

What decides it is the round trip, not a list of block types. A Notion save
replaces every block of the page with the Markdown written back, so the
page opens for editing only when writing its Markdown back reproduces its
blocks character for character (`notion_md.unwritable`): a toggle, a colour
the writer cannot put back, text nested under a paragraph, a mention, each
is named in the reason. Deciding by type alone let a page with a toggle or
a red word open editable and be rewritten without either on its first save.
The trip compares every property of a block, not only its text: each one in
Notion's block reference is either written from the Markdown (a to-do's
state, a code block's language) or one the writer leaves at Notion's default
(`notion_md.UNWRITTEN`: a block's colour, a code caption, a toggle heading,
a list's start or numbering style), and a property Notion adds later counts
whenever it holds anything. Comparing a chosen few let a captioned code
block or a red paragraph open editable and lose its caption or colour to an
unrelated edit.

The check runs again on the blocks a save is about to delete (`cmd_update`),
before the title or any block is written: the page as it is now, not as it
was when it opened, so a toggle added in Notion meanwhile refuses the save
and keeps the draft rather than going with the old blocks. The other way
round, the writer refuses Markdown it has no block for (`notion_md.Unkept`:
a table, a picture, coloured text, HTML, a fourth-level heading) before any
request, where it used to flatten it — and a body of nothing but HTML
converted to no blocks at all, which deleted the whole page and answered ok.
OneNote is the mirror case: its reader refuses nothing it can read, and its
writer refuses a save holding the four constructs it cannot write
(engine-notes, "A quote, a code block, inline code and a rule do not
round-trip").

A local note is any Markdown another tool wrote, and the editor holds only
the dialect: raw HTML (a `<div>`, an `<img>` tag, a comment, a lone
`<br>`), and a quote holding anything but paragraphs — a heading, a list,
code, a table, a rule, another quote — have no form in it, nor does a
callout that goes on past its `> [!NOTE]` line, or a list item opening
with a heading, a quote, a rule or a table. The writer used to drop the HTML and
draw the rest unquoted or out of its list, and the next autosave wrote that
over the file. Now it names each such construct as it renders
(`qthtml.writer.unkept`, the renderer's own account, so the display and the
report cannot drift), shows it — raw HTML as its source, in a code block —
and the note opens read-only with the names in its reason: the converter's
`to-html` answers that reason beside the HTML, and the note session opens
the note read-only with it. *Considered:* refusing to display such a note
through the converter-failure path. *Rejected:* that hides the content the
rule exists to protect; read-only shows it and changes nothing.

The check belongs to the editor's render, not to a provider: every provider
saves what the editor shows, so what the editor cannot show as it is would
be written back changed whoever stores the note — a character the dialect
reserves (U+FFFC) is lost in a OneNote page as surely as in a file. One
render answers both the HTML and what it could not keep, so the display and
the report cannot drift. A provider whose own writer cannot keep something
still refuses it in its save (OneNote's `unkept_formatting`). A table in a quote or
a list item is read as GitHub reads it (mistune's `table_in_quote` and
`table_in_list`), or a quoted table would collapse into one line of pipes
without ever being reported.

What the writer knowingly does not report yet, because it is an attribute
rather than a construct: a fenced code block's language, a table's column
alignment, a link or image title, and a reference-style link's definition
line (the link itself is written inline). Each is lost on the first save.
Nor does it report a quote of several paragraphs: it is written back as one
quote per paragraph, which the editor draws as one quote all the same.

### The four block-style buttons fold into one text-style menu

*Considered:* subscript and superscript as two more rows in the menu.
*Rejected:* the dialect's Markdown has no syntax for them. The parser enables
`task_lists`, `strikethrough`, `table`, `mark` and the underline plugin
(services/markdown/parse.py) — mistune's `~sub~`/`^sup^` extensions are not
CommonMark, OneNote and Notion could not round-trip them, and a style the
save would silently drop breaks the first rule of the project the quiet way.

*Chosen:* one dropdown (`md-format_size`, with a chevron so it reads as a
menu among buttons that act) in place of the h1/h2/h3/p buttons; each row
previews its own size, on the same scale the dialect writes headings at
(`HEADING_FONT_SIZE`). The tool ids stay `h1 h2 h3 p`: providers gate them
one by one and the menu shows only the rows the provider can store — so
`tools` lists in PROVIDERS.md, `$C editorTool h1`, and every provider are
untouched. The menu stands down entirely when no row survives the gate.

It also stands down while the caret is inside a list — restyling a list item
strips its marker and splits the list, a heading mid-list is not a thing the
note can say — the same way the table alteration tools exist only inside a
table. The probe reads the character *before* the caret: the one at the caret
already belongs to the next block at a block edge, which called the last line
of a paragraph a list whenever a list followed it (verified against Qt
offscreen, position by position).

### A tool's edit is one transaction

*Considered:* reordering each tool's strokes so undo at least stops in
sensible-looking states.
*Rejected:* the strokes exist for document reasons (insert-before-remove keeps
a list item's block format; the block tools rebuild the whole note), and no
ordering makes two undo entries feel like one action.

*Chosen:* Qt's own transaction. The native inspector exposes the document's
edit block (`beginEditBlock`/`endEditBlock`, the same mechanism its joined
format writes already used), and `NoteEditor.atomic()` fences every
multi-stroke tool with it — highlight, inline code, link, plain paste, image
paste, and the whole-document rebuild behind every block tool. One ctrl+z
undoes one tool, one ctrl+shift+z replays it, verified offscreen stroke by
stroke. The brackets write nothing; a depth guard ignores a stray end, and
the QML side pairs them in try/finally. QML cannot open an edit block itself,
so when the optional module is not built, undo falls back to walking the
strokes — the fallback's one degradation.

### The paste reads the clipboard itself, because Qt cannot paste its own lists

Qt's copy writes `<!--StartFragment-->` inside a list's first item, and Qt's
paste — the same parser fed the same HTML — fails on exactly that comment to
rebuild the list: a pasted checkbox list arrived flat, every box gone,
bullets alike (engine-notes.md). Stripped of the markers the identical HTML
round-trips whole, so the editor's paste asks the host's clipboard for the
HTML flavour, strips the markers the way the save path always
has, and inserts through the same parser inside one `atomic()` step. A
clipboard with no HTML on offer falls back to Qt's own paste, and the plain
paste (ctrl+shift+v) is untouched.

### A rich paste brings only what the notebook can keep

The provider's `tools` gated the toolbar and nothing else, so a paste put in
whatever the clipboard held: a table, a picture or a red word showed in a
Notion note, and the save then flattened the table into `Name | Qty`
paragraphs, the picture into its URL and the colour into plain text — and
reported the save done. The user saw it go only on the next fresh load. The
writers now refuse what they cannot keep (`notion_md.Unkept`, OneNote's
`unkept_formatting`), and the editor does not show it in the first place.

`NoteEditor.fitPaste` has Qt read the clipboard's HTML in a hidden text
edit, so what is judged is Qt's own serialisation — the dialect the
converter and `QuoteBars.js` read — however the source wrote it, and
`ui/PasteFit.js` judges it by the same `tools` and `canImages`:

- **Colours the notebook has no tool for come off**, and the rest of the
  formatting stays. A browser copies every run's computed colour and
  background, which are the page's look rather than formatting anyone
  chose; taking them off loses no text.
- **Anything else it has no tool for**, and a picture or a recording where
  `canImages` is false, **makes the whole paste the plain paste**, and the
  status line names what the clipboard held ("Pasted as plain text: this
  notebook cannot store tables").

A notebook that lists no `tools` and stores pictures — the local one —
takes the clipboard's HTML untouched, as before. *Considered:* keeping the
supported formatting and degrading a table to its text. *Rejected:* that is
a second writer for every construct in the editor, and the plain paste
already gives a table's text, as the source put it on the clipboard. Each
pattern errs towards finding: a false find costs a paste its formatting, a
miss costs the save, which the provider refuses with the draft kept.

### A code block holds no formatted text, so a paste there is the plain paste

A code line is the dialect's all-monospace paragraph on the block
background (`reader.is_code`), and a paste broke that from either side: the
clipboard's HTML brings its own fonts, and the plain paste's span had none
(engine-notes.md). Either left a line the reader no longer took for code,
and the next trip through the Markdown — the second Enter, a block tool,
the save — read the block as prose with an inline-code scrap in it; the
second Enter then seemed to "remove the code block and put an empty one
under it", the empty line the first Enter had made being all that still
read as code.

The rule is the one the block already lives by — nothing inside it is
styled, everything shows as it is — so inside a code block ctrl+v is the
plain paste (`NoteEditor.pastePlain`), and there the plain paste puts the
text in the way typing would: through the native inspector's cursor
(`insertPlainText`), each newline a block in the caret's own block format
and the text in its character format, the block's mono. *Considered:* the
plain paste's own span, in the mono family, its newlines line breaks.
*Rejected:* that leaves the pasted lines in one block until the next
re-render, and the caret map counts a block per line — the second Enter
after such a paste landed the caret one block short, back inside the code.
It stays as the fallback where the inspector is not built. The reader grows
the fence past any backtick run the text brought, as it does for every code
block. And the writer states the family on the code paragraph itself, not
only on its span, so a line whose characters were all deleted and typed
again stays code (engine-notes.md, typing into an emptied block).

The inline tools follow the same rule by standing down there: inside a code
block bold, italic, underline, strikeout, text color, highlight, inline code
and the link are hidden, and `EditorApi` refuses inline formatting and HTML
on a code line, so a plugin's tool cannot break the block either.
*Considered:* typing the dialect's marker pair around the selection — `**`,
`==`, a backtick, and `[text](url)` for the link — which is what the fence
holds on disk. *Rejected:* in use it read as a broken button: highlight on
code wrote `==` around it rather than highlighting it. A fence's text is
literal, so there is nothing for a style to mean, and markers are typed like
any other characters. A selection reaching into or across a block is
refused, and the status line says to select outside it: a style over a
block's lines would give them the prose font, which ends the block.

### A tool is offered only where it can act

A tool that could do nothing at the caret, or something other than what its
button says, is hidden there rather than shown and then refused. Each tool's
`available` names the contexts it stands down in, from three flags the
editor keeps for the caret: `inTable`, `inList` and `inCode`. Inside a code
block that is every tool that styles text or restyles lines: the heading
menu, the inline styles, text color, link, lists, indent, outdent and quote.
The code block toggle stays to take the block off, and the insertions stay,
landing after the block. In a table cell it is the block styles the Markdown
cannot put on a table's lines — heading, indent, outdent, quote and code
block — which used to answer a click with nothing or with a status message.
In a list only the heading menu stands down, as before.

The flags follow the caret on a 120 ms timer, which suits the toolbar but
not a shortcut pressed straight after an arrow key. The registry reads the
context again before it checks `available`, so every entry point — button,
shortcut, `editorTool` — is judged on where the caret is now.

### A separator line is never an item

The block tools rewrite selected Markdown lines, and selected paragraphs
arrive with blank separator lines between them; restyled, each separator
became an empty item — the extra checkbox after every row. Under a list
style a separator is now never restyled: it is dropped when both of its
neighbours come out as items (the selection reads back as one list), and
kept blank otherwise — before a table or a fence, or beside a line toggling
off. The toggle's other direction gets the mirror rule: two adjacent items
freed of their markers are two paragraphs, and a separator is put between
them where the tight list had none, or Markdown would lazily read them as
one line. Separators own no document block, so the caret never counted them
and neither edit moves it.

### Paragraphs are written tight; a blank line is the air

A block typed into a fresh note carries no vertical margins, but the writer's
bare `<p>` took Qt's default 12px — so the first block tool's rebuild (or a
reload) re-spaced the whole note, Enter-made lines a third further apart than
the author left them. The writer now states `margin-top:0; margin-bottom:0`
on every paragraph, indent and blank line it writes, the same rule the
line-height already followed: state the form, or Qt's default drifts the
typed and the re-rendered note apart. One line is one Enter; the air between
thoughts is the author's own blank line, which the dialect keeps. Lists keep
Qt's canonical 12px outer margins and headings their default air — both exist
only writer-made, so they have no typed form to drift from. Vertical margins
never reach the note (the reader recognises quotes and indents by the
horizontal ones), so this changes rendering, not storage; measured offscreen,
a rebuilt note now sits on the same 130%-line rhythm as a typed one.

---

### A tab per notebook is a setting, not the local provider's privilege

The rail's shape used to be two hardcoded facts: local folders spread into a
tab each, every other source kept one tab. Now it is one per-provider
setting, `providers.<id>.notebookTabs` — local true by default, OneNote
false, either flippable in Settings. Sticky Notes and Notion do not offer
it: a flat list has no notebooks to spread, and a setting that changes
nothing would be a lie in a self-documenting config file.

*Considered:* fanning out in the host — providers keep their one `sections`
shape and the host splits the trees into tabs. *Rejected:* the host cannot
know which tree rows are notebooks; only the provider knows its own
hierarchy (OneNote's trees are notebooks *and* sections, one level inside
the other). So the provider builds its `sections` for the shape asked of
it, and the host stays a thing that renders sections.

The setting travels as a property the host assigns at creation, by a
general rule: every setting a provider declares (`settings`) that its
config entry holds is handed over, and the defaults the config file shows
are the providers' own, recorded off a fresh instance — which is also how
`notesDir` arrives now, so nothing about "local" is left in the host.
The rail's old `local` flag became "ships no logo", which is the rule
PROVIDERS.md had promised all along.

Details that follow from the shapes: the local single tab keeps its note
rows fixed, because a drag across fold-out trees would be a move between
notebooks — a different feature, not a reorder. Local remembers what the
user *folded* where OneNote remembers what they *expanded*, so flipping
local's setting opens with every folder showing while an account of
hundreds of pages opens closed. The sign-out row rides on every OneNote
notebook tab, since any of them is equally the account's. And older config
files need no migration: mergeConfigDefaults fills the new key in on read,
which is that function's whole reason to exist.


## Document operations and provider retirement (2026-09-05)

`services/notes/NoteSession.qml` owns load generations, dirty state, retained
save snapshots and completion. An asynchronous editor action carries the note
identity, revision and selection it read; a changed context cancels that action.
Sidebar construction is a pure read of provider models; selection and reload
reconciliation follows model publication in a separate event-loop turn.

All local mutations use one queue, including image staging, ordinary writes,
creation, ordering and deletion. Python commits files atomically and returns
explicit success or failure before the model is changed — and the remote
providers follow the same rule: Sticky Notes and Notion change their model
when the backend has answered, since the host keeps a draft of every save in
flight, and a cancelled delete answers with an error like an unsent save. Editable reads use
`read_document`'s JSON frame: byte limits and errors cannot become blank or
truncated editable notes. Inotify events are coalesced and reconciled using
nanosecond file versions, with periodic refresh as recovery.

Provider presentation settings update the existing instance. Resource changes
and disabling go through `ProviderLifecycle`: retain the current document,
drain accepted mutations, verify saves, commit the configuration, then retire
the old instance. A failed note or configuration write keeps the old setup.
The process runner owns startup, stdin delivery, both output and exit, the
deadline and exactly-once completion for providers and conversion services.

The editor's read-only flag is derived, never put back: the session weighs
the load, a failed load, the lock a delete, a settings drain or a row's
action holds, an open conflict review and what the provider said of the
document (`NoteSession.writable`), and the workspace binds the flag to that,
as it binds `hasNote` and `loading`. Nothing pushes it, so no transition can
be the one that forgot to. A flag saved before a delete or a drain and
restored after it was stale whenever a load or a save conflict finished in
between, and left an editable note read-only, or a note under review
writable. The conflict review is the session's own and stands in the editor
apart from notices and provider views. The workspace clears those whenever it
opens; clearing the review with them left its note read-only with no way to
answer it.

Notion text is split into bounded rich-text entries, then recombined by style
when read back. Outgoing requests are validated before the first mutation;
unrepresentable documents produce an error instead of losing their tail.
Markdown escaping and adaptive code delimiters are shared by the serializers,
and the strict serialization fallback is checked before a save can proceed.

## 2026-09-27: themes and application packages

Theme JSON, commands and providers share a validated package catalog. System
inputs remain separate from the effective application palette. Configuration
saves use revision-checked, locked transactions; appearance-only changes bypass
note/provider draining. Native highlighter formats repaint semantic backgrounds
without rewriting document formats. QTextDocument.contentsChange distinguishes
content edits from TextEdit display notifications. Custom themes and commands
require the native helper in Omarchy; the script editor remains System-only.
See [themes](themes.md), [commands](commands.md), and [plugins](plugins.md).

## 2026-09-29: editing tools in packages

Tools are the catalog's fifth kind. A tool keeps its unqualified action ID:
toolbar layouts, `tool/<id>` overrides and `editorTool` already name tools that
way, so the calendar tools moved into `org.note-note.calendar` without a
settings migration. The editor's tool registry, not discovery, settles which
tool owns an ID, because only it sees the application's own tools and every
tool's options. As with providers, what the application ships keeps its IDs
against a user package, and among equals nobody wins. The registry loads once
the catalog has answered, and only after its folder model has listed the
directory it names, since that model keeps the previous listing, still Ready,
for a moment after its folder changes. External tools import `Tool` from
`NoteNote.Extensions`; the calendar, like the built-in providers, uses relative
imports, so it keeps working in Omarchy without the native helper that module
needs there. See [editing tools](editing-tools.md#tools-in-a-package).

## 2026-10-12: a close is final

The standalone window used to stay up, saying "Saving before closing…", until
every accepted write had answered, and a failed one brought a question over
it: close anyway, or keep the window. A OneNote page order takes seconds to
confirm, so a close looked stuck, and a second close was ignored.

*Considered:* handing the writes still out to a separate background process.
The writes are the providers': their lanes, their callbacks and the state an
answer updates. That process would have to run the providers, which is the
application itself without its window, and every queued write would need a
way across to it.

*Chosen:* the application's own process is the background process. A close
puts the window away at once, as the Omarchy host's windows follow `opened`,
stops watchers and new reads, and the process exits once every accepted write
has answered, whatever it answered: a write that fails meanwhile is let go
without a word, and the window does not come back for it. Another launch
meanwhile is someone wanting the window, so the running process shows it
again and the close ends. Once the process has decided to exit, a launch is
not shown there: the activation socket answers only when it showed the
window, so a launch it did not answer waits for the process to go and starts
on its own.

## 2026-11-05: every drag moves the rows; no line marker

Every reorderable list drags one way: the rows make room for the dragged
row as the pointer crosses them.

*Tried and removed:* a line marker (2026-11-02, removed 2026-11-05). A group
could ask for it on its rows' descriptor (`marker: "line"`): the rows stood
still and a line between them marked where the dragged row would land, as
OneNote on the web shows a section drag. It was built for OneNote's section
and group drags, and its pages used it meanwhile. Sections cannot be
reordered: OneNote saves their order only through a folder credential the
app cannot obtain (onenote-section-order.md). Without sections the line had
no purpose, so it was removed, and OneNote's pages drag as local notes do.
Do not bring it back for pages alone.

## 2026-11-05: a section is marked with OneNote's tab, not a fold arrow

A section's row and its notes' rows read alike in the sidebar: the same
weight and colour, and a note's title starts right under its section's.
A section's row now shows OneNote's section tab, gray as OneNote on the
web draws a section it has not loaded, in place of its fold arrow, and a
notebook's, section's or group's row is taller than a control's. The
tab is the host's (`tab: true` on a tree row, docs/providers.md);
OneNote's sections and the local provider's ask for it, while groups,
folders that are notebooks and notebook rows keep their arrow, as in
OneNote.

*Considered:* a guide line beside an open section's notes, regular
weight for note titles in a tree, and a deeper indent for notes. The
tab is what OneNote's users know a section by.

*Not done:* each section's own colour. OneNote keeps it in the section's
file (`NotebookColor`), not in Graph's listing or the notebook's table
of contents, which is why the web shows it only once a section is
loaded; reading it would mean reading every section's file.

## 2026-11-06: the section order is its ranks, kept once

The order file holds each section's and group's rank among its holder's
children, and nothing else about the order. Every listing answers those
ranks, and the provider places each holder's children by them, the ones
the pass has not ranked after them, A–Z. Python does not order the
sections at all.

*Tried and removed:* the order file also held each section's position in
one flattened walk of the notebook, and `onenote.py` answered the sections
in that order while `Provider.qml` placed each holder's children by rank.
Two forms of one walk, and a policy split across two languages that agreed
only because the Python sort ran before the QML one: a change to either
had to touch both.

## 2026-11-29: a OneNote save is staged, then written, and the writes are spaced

A OneNote save is at least two requests against 350 an hour, and autosave
fired one a second and a half after every pause: twenty seconds of steady
writing per save spent the hour, and then the lane parked with the newest
text only in memory.

*Chosen:* two steps. `stage` keeps the text on the device with no request,
on a queue of its own beside the lane (`onenote-drafts`); `update` writes
what is staged, and answers how long the next save should wait
(`ratelimit.spacing`). The lane holds its saves until then (`held`,
`holdUntil`), a newer one replacing the held one. The hold ends whenever
nothing newer can come: the window hidden, an operation holding the note
still while it waits for the accepted writes (`settling`), or a section's
request waiting for the saves accepted before it (the provider's own
`afterWrites`, which the host does not see). A save's cost is
what it asked of each budget, less the pictures it happened to fetch. Only `stage` writes a draft, so an `update` can only write the
newest text handed over; one that finds nothing staged was overtaken by an
earlier save and answers what that save wrote.

*Considered:* a longer pause in the provider's own save schedule
(`noteEdited`), which the contract already allows and which needs nothing
new. *Rejected:* the text then stays in the editor for the whole wait, and
a crash loses it. The wait is only acceptable once the text is on disk, and
the provider has no text until the host hands it over.

*Considered:* `update` carrying the text and staging it again, as it did.
*Rejected:* a save of older text that starts just after newer text was
staged would stage the older text back over it.

*Considered:* a fixed gap between saves. *Rejected:* it slows the light use
that never comes near the budget. Nothing is spaced while less than half of
the hour is spent.

## 2026-11-29: OneDrive's word on a section is kept, and it decides what is read

The provider asked OneDrive which sections changed and kept nothing of the
answer but the cursor: the provider's QML held the last minutes in memory to
decide whether to check the open page, and every page was read from OneNote
again after a restart.

*Chosen:* a ledger in Python (`section_changes.Ledger`), persisted, the one
owner of what OneDrive said and of the time rules about it (Graph's lag, the
echo of this app's own writes). It answers the provider's two questions:
whether the open page is due a check (`changes` answers `{check}`), and
whether a page kept on the device is still the page OneNote holds. The
provider's QML keeps no clock for either.

*Chosen:* this app's own writes are told to the ledger, and the report that
follows one starts no checks and unsettles no kept page; one check is owed
once Graph can show whatever came with it. A check counts when a read makes
it, not when it is asked for: the owed one stays owed, and a changed
section's open page stays due, until the page has been read late enough,
however often the budget put the read off. Only a report that covers at
most two minutes is taken for a write's own: one that reaches further back,
as the first round after the window was hidden does, may hold anyone's
change. Within those two minutes a report cannot be told apart from another
device's change. *Accepted:* such a change to another page of the section
is found late, at that page's next save or the section's next change. Before, a page read earlier in the
session was trusted on a timestamp Graph often does not move at all.

*Chosen:* a page opens from the device first, outside the lane, and is
confirmed through the lane unless it is known current. *Considered:* asking
first and showing after. *Rejected:* the page is then unreadable while the
lane is parked, and every open waits for a round it usually does not need.

*Chosen:* a shared notebook's section is watched by its file's change
marker, one request for the open section. *Considered:* a delta cursor per
shared notebook. *Rejected for now:* the poll and the open only ever ask
about one section, and a cursor per folder in another account's drive is
more state for the same answer.

## 2026-11-29: where the budget goes is counted, not shown

Every admitted request is counted in its rate key's state file by the hour
and the command (`ratelimit.usage`), and `onenote.py usage` prints it.

*Considered:* the counts in `debugState`. *Rejected:* `debugState` answers
at once from what the QML holds, and the counts live in a file the scripts
own. Showing them there needs either a second copy kept current by a
process run for nothing else, or the QML reading the pacer's state format.
