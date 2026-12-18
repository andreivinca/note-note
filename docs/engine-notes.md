# Engine notes

Everything here cost hours to find. Check this file before debugging
something that "should obviously work".

---

## QML / Quickshell

**Reserved signal and property names.** A `signal changed()` collides with
Qt's property-change signals (`Duplicate signal name`), and
`signal stateChanged()` collides with `Item.state`. Ours are `updated()` and
`persistRequested()`. Likewise a `property var opened` in the host collided
with the shell contract's `opened` bool, and a tab delegate's `active` would
collide with names Qt owns — the sidebar's are `activeSection` and `current`.

**Qt 6.12 hands an array through a `var` signal as a sequence.** A
`signal finished(var result)` carries its argument as a `QVariant`, and from
Qt 6.12 an array in it — or in an object in it, at any depth — comes back as
a sequence, not a JavaScript array: every array method works and
`instanceof Array` holds, but `Array.isArray` answers `false`. Every script's
answer reaches its provider that way (`ProcessTask.finished`), so a check
written with `Array.isArray` threw away whole listings, and a drag's new order
(`reorderFinished`). Ask `value instanceof Array`, true of both on every Qt;
neither the app nor its tests has an `Array.isArray` left.

**Qt 6.12's QtQuick has a `Color` singleton of its own.** In a file that
imports QtQuick it wins over an application singleton of that name, in
whatever order the imports come — even for a file in the singleton's own
directory. Ours is `Colors` (design/Colors.qml) for that reason.

**The JS engine has no regex lookbehind.** `"a|b".split(/(?<!\\)\|/)` silently
returns the whole string as one element instead of throwing. Protect escaped
characters by substitution instead.

**`ListView` with section headers does not keep `originY` at 0.** A scrollbar
thumb computed from `contentY` alone sits too low; use
`contentY - originY`. The sidebar has no section headers any more — the tab
rail replaced them — so its `originY` is 0, but the subtraction stays: it is
right either way, and taking it out would quietly re-arm this the day a section
delegate comes back.

**A rotated `Text` is laid out before it is turned.** Its `width` is the run of
the text and its `height` the thickness, whatever the angle. Size it that way
round, and rotate with `rotation` (which turns about `transformOrigin`, centre
by default) rather than `transform: Rotation`, which makes you compute both
origins by hand.

**To square one side of a rounded rectangle, clip it.** Put it in an
`Item { clip: true }` and make it wider than the item by its radius, so the far
corners fall outside. The obvious alternative — a rounded rect plus a square cap
of the same colour — only works with opaque fills: two translucent rectangles
that overlap composite twice and paint a visibly darker strip down the seam.
(The tab rail was built this way and no longer needs it — its tabs are square —
but the lesson holds and the compositing half of it still bites.)

**Replacing a list model resets the scroll.** Both `ListModel.clear()` +
refill and swapping a JS array reset the view to the top. Save
`contentY - originY`, swap, then `forceLayout()` and restore. Restoring before
the new delegates are laid out lands at the bottom.

**Prefer a plain JS array as a model.** The sidebar builds one array and
assigns it; a `ListModel` fixes its roles at the first insert, so every row
must carry every role.

**Loading a component at runtime:** `Qt.createComponent(url)` +
`createObject(parent, props)`; check `comp.status === Component.Error` and log
`comp.errorString()` — otherwise a broken external provider fails silently.

**Focus inside a `Loader`ed component:** `forceActiveFocus()` in the
component's own `Component.onCompleted` runs too early. Focus it from the
loader's `onLoaded` via `Qt.callLater`, or give the field `focus: true` inside
a `FocusScope`.

**`Process` stdin** must be enabled *before* the process starts, and disabled
to deliver EOF: `stdinEnabled = true` → `running = true` → `write(payload)` →
`stdinEnabled = false`. Any other order hangs the script or loses the payload.

**`FileView` has no bounded read.** It is fine for atomic writes
(`atomicWrites: true`), but reading a file the user controls must go through
`lib/readfile.py` — no symlink following, regular files only, capped, with a
deadline (see [security.md](security.md)).

**Lint** with `qmllint -I /usr/share/omarchy/shell <file>` — the shell's
`qs.Ui` / `qs.Commons` modules live there.

---

## `TextEdit` with `textFormat: RichText`

**Display notifications are not edits.** `TextEdit.textChanged` can fire when
selecting text or refreshing display formats without changing serialized HTML.
`QTextDocument.revision()` also changes during a highlighter pass. The native
helper's `contentRevision` instead follows `contentsChange` with a nonempty
removed/added range, including format edits and undo. The editor uses that
signal boundary to avoid scheduling saves for theme previews; the highlighter
test and extension workflow also verify that subsequent real edits still save.

The editor's document is HTML, converted at both ends by
`services/markdown/qthtml/` (see [decisions.md](decisions.md) for why). What
follows is Qt's actual behaviour, measured on 6.11 — the converter is written
against these, and `qthtml/selftest.py` fails the moment one changes.

**Enter at a linked list item's end inherits its anchor.** The empty new
block carries the previous item's URL in its block character format. Clear
the anchor, link colour and underline from that empty block during the same
normalization transaction as the split. Clearing only a text fragment cannot
fix an empty block (`cpp/textlinks.cpp`, `normalizeAnchors`).

**Automatic URL styling belongs in the highlighter.** `TextLinks` applies only
the link colour and underline through `QSyntaxHighlighter`, leaving the
document's character formats, cursor advances, Markdown and undo history
unchanged. Bare URLs track the typed address; explicit Markdown links keep
their label and target. Loading completes the initial highlighting pass while
editor change notifications are guarded, so it cannot mark a note as edited.

The same detector hit-tests document coordinates for the view-bar preview and
direct clicks, including wrapped URLs and table cells. A passive `TapHandler`
uses the drag threshold so selecting text does not open a link; modified
clicks stay with the text editor. The native detector handles all links when
built, and Qt's own activation handles explicit links in the fallback.

**A monospace note font does not make prose into code.** The inline-code
dialect explicitly uses the generic `monospace` family. Match that exact family
(`dialect.is_mono`, `Dialect.hasMonoFamily`), not fixed pitch or any name
containing "mono": the key tests run the editor in iA Writer Mono S, and a
note face is a setting. Plain-text notes ignore character-format semantics altogether,
since switching Qt's rich document to plain text can retain old anchor formats.

**Qt keeps appearance, not semantics.** The writer serialises how a block
*looks*, so the reader has to infer what it *is*:

| written as | comes back as | read as |
|---|---|---|
| `<h1>` | a paragraph with `font-size:xx-large; font-weight:700` (the tag survives only below the first block) | heading level, from the size: `xx-large`, `x-large`, `large`, `medium` and `small` are the five size keywords Qt keeps (measured on 6.11: `x-small` and smaller, `smaller`, `larger` and `em` sizes come back as no size at all), so level 6 is `small` in small capitals (`font-variant:small-caps`, which Qt also keeps) — a note's `####` used to come back as `###` |
| `<blockquote>` | a paragraph with `margin-left:40px; margin-right:40px` (the writer adds a muted-colour span for the eye, and the editor draws the quote bar itself, outside the document — Qt has no block borders) | quote (both margins) |
| `<pre>` | a paragraph whose runs are `font-family:'monospace'`, on a block-level `background-color` (a near-invisible marker — the visible slab is drawn by the editor, over the document), without a quote's margins; its left margin is padding, not indent | fenced code (neighbouring ones merge; all-monospace *without* the block background is inline code, and *with* quote margins it is a quote of inline code; a code line's margins are never read back) |
| indentation | `margin-left: 36px` per level, right margin 0, where the Indent tool sets it; the writer itself writes four U+00A0 per level at the start of the text instead (`dialect.INDENT_TEXT`), and they come back as text | indent level, written as that U+00A0 run on each line |
| a checkbox | `<li class="unchecked">` / `class="checked"` | `- [ ]` / `- [x]` |
| a highlight | `background-color:` on the span — **kept**, unlike in Markdown | `==text==` |

A `<pre>` pasted from a web page is not this code block: Qt keeps it as a
`<pre>` per line, with no block background. The reader takes each as a code
line too, so pasted code keeps its indentation and its empty lines.

**White space survives only where the HTML says so.** Qt's HTML reader
collapses a run of spaces into one and turns a tab, an ideographic space
(U+3000) or a narrow no-break space (U+202F) into a plain space, unless the
block says `white-space:pre-wrap`. Its own export does not need to: its
header holds `p, li { white-space: pre-wrap; }` for the whole document. The
writer states it on every block that holds text, so a note's spaces are
the ones it opened with.

**Some characters are Qt's own.** U+FFFC stands for an embedded object, and
U+FDD0 and U+FDD1 for a table cell's edges (see "Plain-text positions"). Text
holding one is shown, but Qt's HTML writer drops the run around U+FFFC and
splits the block at the other two. The writer names them as something the
editor cannot keep, so a local note holding one opens read-only
(`dialect.RESERVED_CHARACTERS`). U+FFFC is what Word, PDF viewers and chat
apps leave in copied text where an object was.

**A checkbox's marker is Qt's, its look is ours.** Qt Quick draws a task
item's marker as a raw ☐/☒ text glyph, hardcoded in the renderer
(`qquicktextnodeengine.cpp`, with a "provide a way to have a custom checkbox"
comment deferring it to Qt 7): the glyph's right edge one space-advance ahead
of the text, the glyph its own advance wide and `fontMetrics.height()` tall
from the line's top, in the block's font and colour. A click on it is Qt's
own toggle (`qquicktextcontrol.cpp` flips the block format on release, and
the change comes back through `textChanged`). So the editor keeps the marker
— it carries the state, the serialisation and the click — and draws the box
the eye sees over the glyph's cell (NoteEditor.qml, block decorations;
`marker` in the inspector's `blocks()`, `class="checked"` in the HTML scan).

**Nested lists have no vertical margins** (measured on 6.11). Qt gives the
first and last items of an outer list 12px top and bottom margins, but every
item in a nested list (`QTextListFormat::indent() > 1`) gets zero. The editor
gives no list any: the writer states zero margins on every `<ul>` and `<ol>`,
and `normalizeListMargins()` clears the 12px a pasted list brings and the
margins Enter copies, joining the triggering edit for undo. A list level's
width is the document's `indentWidth` (Qt's default 40px), which the editor
sets from its font (`TextBlocks.listIndent`).

**A block made in place reads Qt's import, not a restatement of it**
(measured on 6.11). Qt gives a heading tag margins of its own (18/12px for
`<h1>`, 16/12 for `<h2>`, none for `<h6>`) and a block character format
from the tag, and a table's cells, column constraints and border come from
its importer too. So the native block tools take a heading's or a code
line's formats from Qt importing the writer's markup for one
(`textparagraphs.cpp`), and insert the toolbar's rule and table as the
writer's HTML through `QTextCursor::insertFragment` at the end of the block
they follow: that fragment's leading empty block merges into the block, and
the result is the document `setHtml` gives for the whole note. One leftover
of the importer is no difference: the block after a table keeps the cell's
object properties in its character format, which Qt exports as an empty
`style=""` and draws nothing for.

**Link hover must wait for document edits to finish.** Syntax highlighting
runs during table undo, before the document's frame layout is stable.
Emitting link notifications immediately can re-enter `hitTest()` through a
stationary pointer's QML binding and crash in `QTextFrame::firstPosition()`.
The highlighter coalesces notifications on a zero-delay timer, after the
current edit, without delaying the text formatting itself.

**Block backgrounds survive on the paragraph** (measured on 6.11): a
`background-color` in a `<p>`'s style comes back in the same place, is not
copied onto spans that already exist, and vertical margins round-trip.
Code blocks have a 20px margin above their first line and below their last,
leaving 12px of space outside the slab's 8px padding. Interior margins are
zero; `normalizeCodeMargins()` restores this after line splits and joins.
Tables carry 12px top and bottom margins on their frame, matching the clear
space outside a code slab. These margins survive row edits and HTML export;
they are display spacing and do not add blank paragraphs to the Markdown.
The one trap: on a paragraph holding *loose* text — no span —
Qt wraps the text in a new span carrying the same `background-color`, which
the reader would read as a highlight. So a block background may only sit on
a paragraph whose text is entirely inside spans — a code line's always is.

**Typing into an emptied block takes the block's own character format**
(measured on 6.11): with no character left to inherit from, Qt formats the
typed text with the block's character format, which the HTML import took
from the paragraph's own style — the `<p>`'s `background-color`, and no
font unless the `<p>` states one. A code line whose text was deleted and
typed again therefore came back in the body font (the mono family sat on
the span alone), and the reader read the line as a highlighted paragraph.
The writer states `font-family:'monospace'` on the code paragraph itself
(`writer.code`); Qt exports it back in the `<p>`'s style, which the reader
ignores — it reads the spans.

**`readOnly` moves the caret to the end** (measured on 6.11):
`QQuickTextEdit::setReadOnly` moves the cursor to the document's end
whichever way the flag turns, and the editor's scroll follower then brings
the view to it. The session loads every note read-only and releases it
once shown, so a note longer than its pane opened scrolled to the bottom.
The editor applies the flag itself and puts the caret and the scroll back
around it (`NoteEditor.applyReadOnly`).

**Normalize loaded documents while undo is disabled.** The note session holds
the editor read-only during loading, but its initial format setup must still
run. Qt creates implicit paragraphs around tables without the dialect's line
height. Deferring their normalization until the first keystroke records a
separate format undo: Ctrl+Z jumps back to the table and leaves the typed text
in place. `NoteEditor.normalizeNow()` permits normalization while `settingText`
is true, so those formats belong to the loaded baseline without creating undo
history or reporting a user edit. Ordinary read-only edits remain guarded.

**Read the document as a range, not as `text`.** `getFormattedText(0, length)`
is what the converter is written against: Qt brackets a range with fragment
markers, and the reader strips them. `TextEdit.text` does answer with the live
document (measured on 6.11: it follows typing, `insert()`, `remove()` and undo)
but without those markers, so the two are not interchangeable.

**A document with no characters has no range** — `getFormattedText(0, 0)` is
the empty string, and a note can hold no characters and still be *something*:
delete the text of a checkbox item and Qt keeps the item, box and all. Read
that way the note comes back blank, so a toolbar action sees a plain empty line
and re-adds the style that is already there — the button looks dead. This is
the one place `text` is the right answer (`NoteEditor.documentHtml`).

**A checkbox marker belongs to a list item.** Backspace at an item's start
can remove its list membership while retaining the block format's checked or
unchecked flag. The native inspector reports no marker for these ordinary
paragraphs, matching Qt's painter and HTML export. Reading the flag alone left
a stray checkbox behind; removing the paragraph's remaining indent then moved
that decoration onto the table cell border.

Qt also converts a removed item's list indent to a paragraph indent, requiring
a second Backspace to reach the normal text position. The editor handles
Backspace at a list item's start through the native helper, removing membership,
marker and indent in one undo step. Text selections and Backspace within an item
retain their ordinary deletion behavior.

**Use Qt's native caret.** Qt owns its painting, blinking and placement. A
custom cursor delegate could remain at its old coordinates after native list
formatting shrank a table column (measured on 6.11.2). The editor leaves
`cursorDelegate` unset and has no separate caret theme token or geometry sync.

**No Markdown is a real answer, not a failed conversion.** A note holding one
blank line — a typed space, or the U+00A0 an empty item carries — converts to
the empty string, because a trailing blank line belongs to no block and is
dropped (`reader._join`). Telling that apart from a converter that died by
looking at the text is what left the toolbar dead on exactly those notes; the
converter says which it was (`Markdown.toMarkdown`, `map.ok`).

**Qt's own output, fed back in, loses the first block's format.** The writer
brackets its output with `<!--StartFragment-->` / `<!--EndFragment-->`; on the
way in, those make Qt treat the HTML as a *pasted fragment*, which merges the
first block into the cursor's block and silently drops its format — a heading
becomes a paragraph, a list stops being a list. Strip the markers from anything
handed back to Qt (`dialect.strip_fragment_markers`).

**A rule cannot open a document** — `<hr />` alone is dropped; it needs any
block above it, even an empty one. **A table cannot open one either**: Qt
inserts an empty block above it on its own, so the writer emits that block
itself, or our idea of the document and Qt's drift apart by one.

**A block with no characters directly above a table takes no height.** Qt
hides it — it is the block Qt itself puts over a document-opening table — so
Enter at the end of a list right before a table, or a delete that bares that
block, leaves the table drawn over the caret's row until the block's content
changes. No relayout brings the row back: `markContentsDirty`, a format edit
and a page-size round trip were all tried (measured on 6.11; a split
mid-list, a bare block above a *paragraph* and an empty block *below* a
table all lay out fine). The inspector puts the dialect's U+00A0 blank into
such a block, joined to the edit that bared it
(`fillEmptyBlocksBeforeTables`), the editor keeps the caret in front of the
filler, and the reader strips a filler trailing typed text — so it never
reaches the note.

**A list item with no content is dropped, and takes the list's checkbox
markers with it** — an empty checkbox carries one U+00A0. This is one of the
two filler characters left in the pipeline.

**An empty block is one U+00A0, never `<p><br /></p>`.** `<p></p>` is dropped
outright, and a `<br />` inside the block opens a *second* line in it — so a
blank line written that way is drawn **twice as tall as a line of text** (92px
against 75px for three blocks at 15px, measured). A non-breaking space is one
line, and one character, so the caret map is the same either way
(`writer.BLANK`). It is also the tidier one to type into: typing on a
`<br />` blank leaves the break behind as a trailing hard line break *and* an
extra blank line, which is the same bug all over again.

An empty quote keeps its two margins and reads back as `> ` followed by
U+00A0. Rendering it as an ordinary blank made the Quote tool do nothing
on an empty paragraph. Both conversion directions preserve that block
format; Enter on the quote's empty last line explicitly removes it.
Markdown separator lines own no document paragraph and must not become
empty quotes when formatting a selection.

**Formatting is flattened into sibling runs.** `**bold with ==mark== inside**`
comes back as three spans that each repeat `font-weight:700`; wrapping each
span in its own markers multiplies them on every save. Read the text into a
flat list of runs and place the markers around the longest stretch that shares
one (`_Reader.pieces`).

**Bold inside a heading needs a heavier weight.** A heading is drawn at
`font-weight:700`, so an author's `**bold**` inside one is indistinguishable
from the heading itself — turning a paragraph into a heading and back used to
eat the markers. The writer writes bold *inside a heading* at `font-weight:900`
(Qt keeps the two apart), and the reader counts only 900 as bold there.

**Bold off leaves a heading's tag and size behind.** Qt removes the selected
text's weight but retains its heading format. Reading that tag or size alone
as a Markdown heading restores bold on reopening, even though the editor
showed regular text and reported a successful save. The reader checks the
effective weight of every non-whitespace text run; any regular text makes
the block prose, preserving its remaining inline formatting. Code still
counts by its font weight, and images do not decide the text's weight.

**A link's underline is Qt's, not the author's.** Qt paints links and writes
the painting back as `text-decoration: underline; color:#0000ff` inside the
anchor. Inside an `<a>`, ignore it.

**Plain-text positions.** Blocks are separated by U+2029, a line break inside
a block is U+2028, a table starts each cell with U+FDD0 and ends with U+FDD1.
Enter inside a cell adds a paragraph to it, separated by U+2029 like any
other: every paragraph in a cell is a block of its own (an empty cell is one
block), and the cells of a table nested in a cell are blocks in their turn.
The reader's caret map and the HTML scan of `ui/QuoteBars.js` both count
so; the scan once counted a cell as one block whatever it held, and every
decoration after such a table sat on the wrong block until the native
inspector was built (cpp/selftest.py now compares the two on those shapes).
U+FDD1 also starts the paragraph immediately after a table. Qt omits that
paragraph from its HTML while it is empty, but exports it once text is typed
there. Ignoring that boundary made block tools format the paragraph above
the caret. `QuoteBars.blockSpans` supplies the exported block order for the
caret map, the inverse block-to-position lookup and the decoration scan,
skipping only an empty paragraph immediately after a table. Restyling keeps
the caret's offset within its block: importing the rebuilt HTML can add a
hidden paragraph separator after a table and shift absolute positions.

Read the full plain text before counting separators up to the caret: a
`getText(0, caret)` range touching a table can include cells past the caret.
A table row's Markdown line maps to its first cell's block, and all exported
paragraphs inside its cells count toward the following row's block number.
Tables with several paragraphs, internal line breaks, lists or nested
tables use one semantic HTML block. The Qt reader and the OneNote reader
share this decision so a second paragraph survives a save and reload.
At the end of a note, a newly inserted calendar uses the paragraph Qt
already creates after the table. Adding a filler can create a second
paragraph when the last day fills the last cell.
Qt can omit an empty paragraph at the start of a cell from its HTML, though,
so block counts cannot reliably locate a table after Enter. The second Enter
finds the table by document order, appends after its final Markdown row
(after the separator for a header-only table), and restores the caret by
cell order. Table-shaped text inside fenced code does not count as a table.

**An image that opens a list item is painted ~200px too high.** The document
is right (`<li><img …/>text</li>`), the painting is not: Qt Quick's text node
draws the image over the items above it. The same item renders correctly once
anything precedes the image — a `<br/>`, or one U+00A0. So the loader writes a
non-breaking space in front of such an image (`dialect.IMAGE_LEAD`), the
converter strips it again, and the editor does the same live: on Enter with
the caret right before an image inside a list item, and after a paste that
lands there (`NoteEditor.beforeReturn`, `guardImageAt`; its `imageLead`
mirrors the dialect constant). A link around the image changes nothing —
`<li><a…><img …/></a>` is mispainted identically (measured offscreen, same
rows) — so the writer's guard looks through an anchor too.

**A line containing an image adds 8px to its natural height.** The 130% used
for prose adds 30% of the image's drawn height below it: a 577px image gains
173px of empty space. Qt's line-distance format adds exactly 8px to any block
containing an image, including images inside links, lists and table cells.
The native normalizer applies the same rule when a block is edited or pasted;
image insertion states it directly for hosts without the native inspector.

**Qt cannot paste its own lists.** The copy serialises the selection with a
`<!--StartFragment-->` comment *inside* the first `<li>`, and on that comment
Qt's HTML parser fails to rebuild the `QTextList`: every pasted list arrived
flat — bullets and checkboxes alike, the boxes not painted because the marker
survives only as a block format on a non-list block (measured offscreen,
position by position). The identical HTML with the comments stripped
round-trips whole, so the editor's paste takes the clipboard's HTML itself
(`clipboard.py html`, wl-paste's text/html), strips the markers — the same
strip the save path always did (`dialect.strip_fragment_markers`) — and
inserts it through the same parser (`NoteEditor.pasteRich`). Qt's own
qrichtext meta rides in the HTML head, so the parse mode matches Qt's paste
exactly.

**A pasted fragment brings its own formats, block formats included**
(measured on 6.11): text pasted through `insert()` or Qt's own paste keeps
the clipboard's character formats — a sans-serif span, or a span with no
family at all — and each block after the first takes the fragment's block
format, not the block it lands in. Inside a code block either one ends the
block (the reader wants all-monospace runs on the block background), so a
paste there is the plain paste, put in through `QTextCursor::insertText`
(cpp/textblocks.h, `insertPlainText`): each newline starts a block in the
caret's own block format and the text takes the caret's character format,
which is exactly what typing does (`NoteEditor.pastePlain`, decisions.md).
The same holds in prose: text put in as a fragment, even one span with no
style, is in none of the caret's formats, so in a heading it is regular
text, which the reader reads as prose — the heading saved as a bold
paragraph. So the plain paste and the label of a new link go in the way
typing puts them there (`TextEdit.cursorSelection.text`, which is
`QTextCursor::insertText`); the link tool then puts that run back inside
the anchor as its own fragment (`EditorApi.insertLink`). A plugin's literal
text goes in with `insertText` for the same reason.

**`insert()` parses HTML** in this mode, and `remove()` + `insert()` are
ordinary edits, so ctrl+z still walks back through toolbar actions. Assigning
`text` would wipe the undo stack. On their own the two edits are two undo
steps, and ctrl+z surfaced a tool's intermediate states (both copies of a
highlighted word; an empty note under a block tool) — so every multi-stroke
tool runs inside `NoteEditor.atomic()`, a `QTextCursor` edit block exposed by
the native inspector (`beginEditBlock`/`endEditBlock`, cpp/textblocks.h):
one transaction, one undo step, and the normalize passes that join the edit
join the same step. QML alone cannot open an edit block, so without the
built module undo degrades to walking the strokes again.

**Open a transaction at the caret.** `QTextCursor::beginEditBlock()` records
its cursor's position with the transaction, and undo puts the caret back
there (a `CursorMoved` record; `appendUndoItem` and `undoRedo` in
qtextdocument_p.cpp, 6.11.2). The bracket used to open on a throwaway
`QTextCursor(doc)`, which stands at 0: undoing a rich or plain paste, a
highlight, inline code, a colour or a list toggle sent the caret, and the
view, to the note's top. A Markdown-rewriting block tool starts by removing
from 0, so nothing was recorded and Qt put the caret after the restored text,
at the note's end. `TextBlocks.beginEditBlock(caret)` now opens at the
editor's caret, and `joinPreviousEditBlock()` records nothing, so the joined
transaction keeps its own caret. The native list toggle and text colour open
their own blocks on a cursor at 0, so the editor runs them inside `atomic()`
as well; nested inside it, their blocks record nothing.

**Ctrl+Y is not Redo on Linux.** Qt's `StandardKey.Redo` includes Ctrl+Y only
under its Windows key scheme. The gtk3 and KDE themes, the Flatpak's included,
map Redo to Ctrl+Shift+Z alone, so Ctrl+Y did nothing even though the shortcut
layer reserves it. The offscreen suites run the generic theme, which does map
Ctrl+Y, and that hid the gap. The editor redoes on `Stroke.redoes()` as well
(services/shortcuts/stroke.js): both reserved redo keys, on every desktop.

Qt stores the first paragraph's character format outside its ordinary undo
records: replacing the document with code and undoing can leave that paragraph
monospace, including an empty note. The native edit brackets capture that
format before and after the transaction and append a `QAbstractUndoItem` when
it changes. Undo and redo then restore both text and the initial paragraph's
format, without a separate editor history.

**Delete on an empty paragraph must remove the whole block**, including its
U+00A0 rendering filler. Qt's ordinary Delete at the end of that filler only
removes the separator; the following list item then joins a non-list block
and loses its marker. `TextBlocks.deleteParagraphBoundary()` gives the empty
block the following block's format and block character format before removing
it, so an empty heading cannot pass its size or weight to the list. Table and
frame boundaries retain Qt's own deletion behavior.

Paragraph-boundary deletion uses an edit block so the normalizers' repairs
join the deletion. `joinPreviousEditBlock()` cannot combine a format change
with Qt's ungrouped single-character Delete. Undo and Redo also emit text
changes; `NoteEditor.replayHistory()` suppresses normalization during replay,
otherwise the repairs become fresh edits that alter history and discard
Redo. Keyboard shortcuts and the editor's public undo/redo functions use
the same guard. Real-key tests compare the full HTML before Delete and after
Undo, and repeat Undo/Redo to check that both directions remain stable.

**Verify offscreen** rather than guessing — it takes seconds:

```bash
QT_QPA_PLATFORM=offscreen QT_FORCE_STDERR_LOGGING=1 qml6 /tmp/t.qml
# inside: console.error(JSON.stringify(edit.getFormattedText(0, edit.length)))
```

Note that a literal U+2029 inside a QML string ends the line and breaks the
parse; write `"\u2029"`.

---

## Markdown

The single parser is `services/markdown/parse.py` (vendored mistune 3.3.4,
BSD-3) with mistune's `task_lists`, `strikethrough`, `table` (also inside
quotes and list items, as GitHub reads them) and `mark` (`==highlight==`)
plugins, and rules of our own: a **custom underline rule** for `_x_`; bare
`<u>`, `<strong>`, `<em>`, `<s>` and `<mark>` pairs (and `<b>`, `<i>`,
`<del>`), read as the same tokens as their delimiters, because the reader
writes them where no delimiter can open and close (decisions.md, "A style
no delimiter can mark is written as its HTML tag"); a coloured `<span>`
(`textcolor`); a recording's `<audio>` (`audio`); and line breaks that take
only the spaces and tabs starting the next line, as CommonMark says —
mistune's take any white space, and with it the U+00A0 run that indents a
line after a break.

The rules that find a tag's closing tag (a bare format tag, a coloured
span) pair them in one pass over the text (`tagpairs.py`), stepping over
code spans and escapes. Searching onwards from every opening tag read a note
of many unclosed ones in quadratic time.

Providers own only the **renderers** (AST → OneNote HTML, AST → Notion
blocks) and the **writers** (backend → Markdown); the editor's own pair lives
in `services/markdown/qthtml/`. Hand-rolling a Markdown *parser* is what
produced the escape/soft-wrap/nesting bugs; do not do it again.

When writing Markdown *from* a backend, escape plain text that would
otherwise be read as Markdown: inline `* _ \` ~ [ ] < > |`, and line starts
`#`, `>`, `-`, `1.`, `---`, `|`. A line of dashes under a line of text is a
setext heading — that is why a plain `Test` above `------` once rendered huge
and bold.

**Escape only what would change meaning.** A note that says `2 * 3` must not
grow a backslash on every save — that was Qt's own habit, and copying it just
moves the complaint. `_` does not emphasise inside a word (`user_name_field`
is not emphasis), `*` and `~` matter only next to a non-space character, and
`- ` at a line start is a bullet while `**bold**` is not; `#` opens a
heading only as one to six before a space (`#tag` is text), a number opens
a list only before a space (`3.5 hours` is text), and a line indented with
U+00A0 opens nothing. `services/markdown/mdtext.py` holds the rules, and
`reader` checks its own output by re-parsing it: if the note's text would
read back different (white space aside), the note is rendered again with
strict escaping. The check compares text, not structure, so it cannot see
a block that keeps its words but changes kind — a line start the rules
miss is a silent change, not a refused save. The fallback is blunt — it
escapes every marker in the whole note — and it cannot mend a line start,
so the lenient rules must know every construct the parser enables: `==` (a
highlight), a line of nothing but dashes or nothing but equals signs (a
setext underline, which an e-mail signature's `--` is), a table's `---|---`
row, a `[name]: url` reference definition, a closing `#` run at a heading's
end, a checkbox at an item's start, and `<!--`. The first line of a list
item is a line start like any other. A construct enabled in `parse.py` gets
its rule there first.

**What Markdown cannot interrupt.** A list can break into the paragraph
above it only with an item that has text and, numbered, starts at 1. A
sublist below an item's text that is empty at its first item, or counts
from 2, is set off by a blank line, or it reads as the item's text — an
empty `  - ` under `- Shopping` is a setext underline that turns the item
into a heading. A line in a block holding only its line break is written
as a backslash break: two spaces alone make a blank line, which ends the
block. A break at the very end of a block has no Markdown form and is not
kept.

---

## Microsoft Graph

**Sticky Notes are mailbox items.** They live in the well-known `notes` mail
folder; the API is the mail API (`Mail.ReadWrite` — there is no narrower
scope). The **subject is a copy of the first body line**, so there is no
separate title. Creating one only counts as a sticky note if the MAPI message
class is set: extended property `String 0x001A` = `IPM.StickyNote`.

**OneNote quirks**

- Notebook inventory starts from `/me/onenote/notebooks`, expands sections
  and section groups, and follows their relationship links for nested content.
  Each group is kept as a record of its own, and each section and group names
  the group it was listed under (`parentGroupId`): an expanded child listed
  with `$select` carries no `parentSectionGroup` of its own. A section is
  made in a group at `/sectionGroups/{id}/sections`, and a group in a
  notebook at `/notebooks/{id}/sectionGroups` (`Notes.ReadWrite` both).
  Graph renames and deletes neither sections nor groups: a group is the
  OneDrive folder holding its sections' files, named after the group, and
  is renamed and deleted as a section's file is, once `onenote_web.group_item`
  has verified a folder of that name in the group's holder.
  Cache each resource's `self`, `pagesUrl` and `contentUrl` to preserve the
  location Microsoft supplies for shared content. The notebook and section
  collections are documented as
  [owned by the user or group](https://learn.microsoft.com/en-us/graph/api/resources/onenote?view=graph-rest-1.0#relationships).
  A live personal-account recipient test returned a newly shared `demo`
  notebook with `userRole: Reader` through the standard `/me` notebook list.
  The normal provider listing loaded its one section and one page, and a
  content read succeeded. A subsequent comparison using the previous
  `/me/onenote/sections` request also returned this notebook's section;
  replacing that endpoint alone does not explain the original missing share.
  The provider also fixes startup listing before the request lane is ready
  and prevents a late empty cache from replacing a successful network listing.
  Earlier notebook requests returned only four owned notebooks;
  `demo` appeared after the recipient opened it on a phone and some time had
  passed. This does not distinguish first access from service propagation or
  establish discovery of every unopened share. The undocumented
  `includesharednotebooks=true` option is not used. Family Room and its 17
  sections were verified with its owner's account, separately from this
  incoming-share test. Family Room still needs verification in the updated
  app under the wife's receiving account. Preserve `userRole`: Reader notebooks open read-only
  and do not offer note or section creation. OneDrive's
  [sharedWithMe API is deprecated](https://learn.microsoft.com/en-us/graph/api/drive-sharedwithme?view=graph-rest-1.0),
  and [Microsoft reports no documented equivalent for personal accounts](https://learn.microsoft.com/en-us/answers/questions/5942212/microsoft-graph-sharedwithme-endpoint-alternative).
  Synthetic tests verify handling of shared entries once returned by Graph.
  Recent notebook links provide an additional discovery path for personal
  shares: OneDrive resolves the linked notebook package, and OneNote verifies
  its ID before it enters the inventory. There is no owner configuration.
  Recent links are history and can outlive a removed notebook; OneDrive can
  report such a link as 403. Unavailable recent links are skipped. Cached
  notebooks missing from discovery are also checked through their OneNote
  IDs: a successful lookup keeps them, 404/410 removes them from the listing,
  and other failures warn and retain cached content. These checks resume
  with the rest of notebook discovery after a background budget pause.
- `lastModifiedDateTime` is **not reliably updated** when a page is edited
  (an edit from a phone left a 2021 timestamp), so the open page is re-read
  when it is due a check and compared by text, and a page kept on the device
  is vouched for by OneDrive's report of its section, not by this timestamp
  ([OneNote changes](onenote-changes.md)).
- The account-wide `/me/onenote/pages` refuses accounts with many sections
  (*"The number of maximum sections is exceeded"*); list per section, in
  parallel, with a cache.
- A **title `PATCH` on some older pages always returns 500 "Transient error
  occured while processing request. {0}"** — Microsoft's own placeholder bug.
  Send body and title as separate requests, only send the title when it
  actually changed, and treat a title failure as a warning, not a save
  failure.
- Paragraphs default to 5.5 pt of space above and below; write
  `style="margin-top:0pt;margin-bottom:0pt"` or every line looks
  double-spaced. Indentation is `margin-left`, 36 px per level.
- A bare `<br/>` between paragraphs is a **visual empty line**; a
  `<p><br/></p>` is the same thing written by the phone app. Consecutive ones
  are separate empty lines, and one may follow *any* block — a page routinely
  reads `…<img/><br/><p>text</p>`, which is a picture with an empty line under
  it. Do not collapse them, and do not decide there is already a blank line
  from the last line of the Markdown being empty: every block ends with an
  empty separator line, so that test throws the blank line away.
- OData query values must be URL-encoded: a raw space in
  `$orderby=lastModifiedDateTime desc` makes `urllib` raise `InvalidURL`.
- **No content search exists.** `/me/onenote/pages?search=…` and `?$search=…`
  both come back `400 "Your request contains unsupported OData query
  parameters"` — measured against a live personal (`@outlook.com`) account,
  the one case an older doc page implied might still work. The endpoint's own
  documented query options are `filter/orderby/select/expand/top/skip/count/
  pagelevel`; `search` is in none of them. `filter=contains(tolower(title),…)`
  works but only reaches `title`, and the account-wide `/pages` call anyway
  refuses accounts with many sections (see above) — so it cannot stand in.
  So the provider's `search()` answers from a text cache of its own
  (onenote-search.md), filled page by page in the background; the sidebar
  matches titles itself, the same as for Notion.
- **Throttling, measured.** Delegated OneNote allows **120 requests/minute**,
  **400/hour** and **5 concurrent** per app+user. Going over earns HTTP 429,
  usually **without** a `Retry-After` — and a throttled account stays
  throttled for tens of minutes, not seconds. So a missing header is read as a
  real cooldown (`ratelimit.DEFAULT_COOLDOWN`, 60 s) rather than a short
  backoff: three quick retries only spend budget to be told the same thing.
  A header that asks for longer than the widest window, an hour, is read as
  an hour (`ratelimit.MAX_COOLDOWN`), and one that is not a finite number as
  missing: a cooldown is recorded on disk, and an unbounded one would stop
  the provider for good.
  The cooldown is recorded on disk, so the next process fails fast without
  touching the network, and it **survives signing out and back in** — Microsoft
  throttles the app *and* the user, and a new token does not lift it.
- The account-wide `GET /me/onenote/pages` fails with HTTP 400, error 20266
  ("the number of maximum sections is exceeded") — observed at 39 sections. So
  pages are listed per section and there is no bulk endpoint to fall back on;
  what makes that affordable is diffing each section's own
  `lastModifiedDateTime` (returned by the notebook inventory)
  and fetching pages only where it moved. A quiet account skips page requests;
  section-order discovery additionally reads OneDrive metadata. The caveat
  is Graph's eventual consistency: a
  change made elsewhere seconds ago can be a refresh cycle late.
- Sections have no Graph `order` property (v1.0 or beta). Personal notebooks
  store their custom order in remote `.onetoc2` metadata, accessible with
  `Files.Read`. The provider reads that format and joins its entries to live
  section IDs; it never introduces manual/local positions. See
  [OneNote section order](onenote-section-order.md) for the live evidence,
  parser/cache design and unsupported or ambiguous cases.
- **A quote, a code block, inline code and a rule do not round-trip.**
  `onenote_md.py` writes each as a look (an inset grey paragraph, a
  Consolas span, a line of dashes) that its reader has no reading for, so
  they came back as plain text after a save. The provider withholds those
  four tools (`tools` in Provider.qml), and `onenote.py` refuses a save
  holding one before staging it — after staging the merge store has
  normalised the draft, which is why the old guard never fired.
- Page images need the bearer token and are only ever fetched from the
  resource endpoint — see [security.md](security.md) rule 4.

**Editing a page that has images.** All of this was measured; the
documentation disagrees with the service in three places.

- There is **no `delete` action** ("The PATCH action $Delete not supported").
  Replace a removed element with an empty div, which OneNote drops.
- **Paragraph replacement by generated ID works.** Verified with HTTP 204
  while correcting two checklist items; the earlier measurement that returned
  "The PATCH target P for action replace is not supported" is no longer a
  reason to replace the whole text section. Use the current generated ID,
  as in Microsoft's [to-do update example](https://learn.microsoft.com/en-us/graph/onenote-update-page#update-a-to-do-item).
  If the API rejects an item update, preserve the draft and report the error;
  never retry that rejection as a whole-page replacement.
- **A correct text merge is not enough for phone sync.** Replacing a whole
  text section removes unchanged item identities. A phone can later sync an
  edit to an old item and OneNote can append it as another item. The observed
  duplicate was already present in the next Graph read, before our text merge.
  `onenote_patch.py` uses the shared `notemerge.align` library to plan changes
  to individual paragraphs, headings, list items and table-cell paragraphs,
  leaving unchanged elements untouched. Checkbox state edits
  retain the original item's inline HTML and change the checkbox carrier's
  `data-tag`, including spans inside bulleted or numbered lists. A simulated
  application of the commands must match the merged document and preserve
  unchanged element IDs and attributes before writing. Bare blank lines do
  not disable granular updates. An unsupported edit or failed simulation
  preserves the draft and reports an error; there is no page rebuild fallback.
  An element is unchanged only with the same text in the same list role: an
  item and the same item one level deeper read alike, but are not the same.
- **A note tag the editor cannot say back opens the page read-only.** The
  editor shows a to-do as a checkbox and the other built-in tags as an emoji
  prefix (`onenote_md.TAG_PREFIX`); a save writes exactly those back. Any other
  `data-tag` — several tags on one element (`to-do:completed,important`), a
  priority to-do, a tag outside that list, or a tag on a heading, a cell or a
  link — would be written as another tag or dropped by the first edit of its
  text, and the simulation check cannot see it, since both sides read alike.
  So the reader marks such a page read-only (`KEPT_TAGS`).
  Content only added — above the page's elements, below them or between —
  keeps every one of them, even when it repeats a line the page holds
  (`spans`); a removal of one of several equal lines still asks for review.
  Markdown joins consecutive list items, so to-do paragraphs with a bulleted
  list among them, as OneNote clients write a day of a journal, read as one
  list: such a run is compared, and kept, as a whole (`projected_runs`), and
  an edit beside it no longer rewrites it.
- **List structure is written natively, never through Graph.** Graph cannot
  move a list item, and replacing one recreates it. OneNote's web revision
  service (`list_edits.py`) reparents the existing items with their children
  instead, keeping their text objects, when lists are indented, outdented,
  split or change family. Graph's generated list IDs can describe virtual
  containers, so they are not used as native ownership or assumed to be valid
  PATCH targets; an insertion beside a list anchors on its other neighbour.
  The planner names the page the native writer must make first
  (`Plan.native`). The save writes it on the page revision it read,
  validates the hierarchy, verifies the returned content, and plans the rest
  again for Graph against that page. A list in a table cell stays Graph's:
  the native writer moves a table as one element. While it runs, it also
  removes the save's blank lines, and it always removes a blank line beside
  a list, which `blank_lines.py` cannot name. It cannot write media: where a
  table or picture goes, it leaves a paragraph holding one no-break space,
  which Graph exports with an ID and the next plan replaces. Nor an empty
  page's first content: the writer edits the outlines a page has, and Graph's
  append to the body makes the first one. Graph's HTML
  export also omits skipped list levels and group boundaries;
  `list_indents.py` restores them from the native objects. A numbered list
  OneNote restarted, at 2 say, is exported with the number on its first item
  (`<li value="2">`), not as the list's `start`; `htmltables.list_start`
  reads both, or the list would read as starting at 1 and the native
  writer's own restart would fail its verification. A page whose
  levels OneNote does not return opens read-only, since a save planned
  against Graph's HTML could flatten them. The page check, every minute,
  reuses the levels the last read restored while Graph's HTML is unchanged;
  a load and a save read them again.
- A div can only be replaced by its **generated id**, never by its `data-id`
  (that one works for `insert`/`append`). Generated ids change on every write,
  so they must be read back with `?includeIDs=true` before each patch.
- `data-id` attributes we write **do** survive an update, which is what makes
  a text run findable again.
- Handing back an image by its own resource URL is **accepted but unsafe**:
  OneNote *copies* the resource (re-encoding it — a PNG came back JPEG), and a
  copy taken of a resource the service has not materialised yet is **empty
  forever** — its `$value` and `data-fullres-src` both serve 0 bytes, still
  empty 35 minutes later. Measured, twice. So a save must never mention an
  unchanged image at all: individual text elements are replaced where they stand, a deleted
  image is replaced with `<div></div>` (which OneNote then drops), a pasted
  one is uploaded as a part — and an image that did not change appears in no
  command (`onenote_patch.py`). Changed images are uploaded from their local
  bytes. Each upload carries a unique `data-id`, so the returned resource is
  associated with its local file independently of command or document order.
- A `replace` may carry **several sibling elements** in one content string
  (`<div>…</div><img …/><div>…</div>`), which is what lets one command rewrite
  the whole gap between two images.
- **An element cannot be both replaced and an insertion's anchor in one
  PATCH.** Measured on 2026-11-26: a PATCH that replaces an element and
  inserts before or after it fails with HTTP 500, error 19999 ("Something
  failed, the API cannot share any more information at the time of the
  request."), every time, and changes nothing; replacing first and inserting
  beside it fails with 400, error 20120, as the replaced element's ID is gone.
  Splitting a page's last paragraph plans exactly that pair, and it left
  every such save failing. `onenote_patch.graph_commands` carries the
  insertion inside the replacement instead, where the two in order would have
  put it; the simulation checks the commands as sent.
- **A table cell is not a target.** Appending to a `<td>` is refused (400,
  error 20138); replacing one answers 204 but removes the cell, leaving its
  row a column short (measured on 2026-11-26). A cell holding only a line
  break or bare text has no target of its own. Use a paragraph target
  whenever possible, leaving adjacent breaks and nested tables in place.
  A wholly inline table is its own smallest target. Keep its edited text
  inline, including in a nested calendar. For the border, translate the
  CSS width on read to Graph's HTML `border` attribute on write.
- A mixed table can hold both bare cells and independently editable blocks.
  A change to a bare cell or to a gap between paragraphs can require
  replacing the containing table, which regenerates descendant IDs. The
  planner flags this before the write. The user must confirm the specific
  source and merged draft. Save the original HTML privately beside the
  journal before writing. Copy the original table layout, use the normal
  block edits inside that copy, and leave unchanged cells intact. Refuse
  this operation on tables with attachments or merged cells.
- An uncertain `insert` or `append` must not automatically retry, even without
  image parts: the first request may have inserted the item already.
- A freshly written resource serves **200 with an empty body** until it
  materialises; never cache such a response (it used to poison the page — the
  cache then served the empty file forever).
- Uploading is multipart with a `Commands` part; Graph rejects a request over
  4 MB, and parts count against it.
- **Reads are eventually consistent.** A page fetched right after a write can
  still show the old content — 8 seconds was not always enough while testing.
  An old read cannot establish that the write failed. For a confirmed table
  replacement, record the expected body before verification. A stale
  answer asks the lane for a fresh read and keeps the original draft.
  Commit only after the returned content matches.

**No usable change notifications.** Graph webhooks (and Notion's) need a
public HTTPS endpoint; a desktop plugin cannot have one. Polling cheaply is
the answer — and *cheaply* is load-bearing: the OneNote poll used to re-list
every expanded section every minute, up to 11 requests a minute, which is 660
an hour against a budget of 400. Polling alone could exhaust the account. It
now checks the open page and the section that page is in, and leaves the rest
to the periodic listing above. And only while that section changed: OneDrive,
through official Graph APIs and on its own budget, says which section files
changed, so a quiet minute costs OneNote nothing, a change this app made
itself costs one check instead of three, and a page opened before opens
again without a request ([OneNote changes](onenote-changes.md)).

**Saves are rationed, so they are spaced.** A save is at least two OneNote
requests, a read and a write, and autosave fires a second and a half after
the typing pauses: one save every twenty seconds of steady writing spent the
whole hour's budget, and then nothing saved until it came back. A save now
has two steps. `onenote.py stage` keeps the text on the device at once, with
no request; `update` writes the staged text to the page, and answers how
long the next save should wait (`ratelimit.spacing`): nothing while less
than half the hour is spent, and past that what spreads the rest until the
hour gives requests back. The lane holds its saves for that long, a newer
save replacing the held one, and sends what is held when the window goes
away. `onenote.py usage` says where the budget went
([testing](testing.md#where-the-budget-goes)).

---

## Pacing requests — two layers, one wait

Every HTTP request happens inside a short-lived `python3` process; the QML
host is the only long-lived one. One QML job is one script run, which can be
forty requests the host cannot see. So the pacing is split, and the split is
the whole design:

| | owns | waits |
|---|---|---|
| `services/requests/` (QML) | ordering: per-key FIFO, coalescing, priority, concurrency | the **long** ones — a throttle cooldown, a transient backoff |
| `lib/ratelimit.py` | pacing individual requests across every process (`flock`'d sliding-window counters) | the **short** ones only, up to `PACE_TIMEOUT` (20 s) |

Anything longer than `PACE_TIMEOUT` is never slept out inside a script — a
process blocked for ten minutes is one the host cannot answer for and the user
cannot cancel. It comes back as `{"kind":"throttled","retryAfter":N}`, and the
QML lane parks until it is over. Neither layer waits out what the other
already waited.

Admission is by rolling **count**, not by a fixed gap between requests: while
the window counts are under budget requests go straight through. OneNote's
startup discovers the tree first, then `PageInventory.qml` fetches one response
of up to 100 page titles per queue job. Opening a section promotes that job;
opening a note uses the reserved interactive slot. Continuations are saved so
a budget pause or restart resumes page discovery without starting over.
Notebook discovery saves its remaining relationship requests as well,
including a shared notebook awaiting verification after OneDrive resolution.

Background discovery, search indexing and page checks reserve 20 requests in
each window and one HTTP slot. The check happens atomically in `ratelimit.slot`,
under the same lock as admission. A local `Deferred` result pauses that work
alone, while a real service throttle still parks the lane. Graph batches do
not reduce this cost: every subrequest counts against OneNote's rate limits.

**`flock` on an exotic filesystem** (an NFS home) can degrade to no locking at
all. That means over-admission, never a deadlock — two processes may both
think there is room — and the QML lane bounds the damage, since it is what
actually stops after a 429.

**A slot holder that dies** — killed mid-request, crashed — would hold its
concurrency slot for ever. Holders are stamped with a pid and a time and
reaped on the next acquire, by `os.kill(pid, 0)` and by an age (90 s, longer
than any request here). `lib/ratelimit_selftest.py` pins both, and runs eight
real processes at one key to check the counters actually hold.

---

## Notion

- Access is an **internal integration secret** the user creates and pastes;
  pages must additionally be shared with the integration ("Connections").
- The API **cannot create a top-level page** — a new page needs a parent page
  id.
- Rate limit ≈ 3 requests/second, paced by `lib/ratelimit.py` against the
  `notion` key. This used to be a 0.34 s sleep between requests inside one
  process, which said nothing about the other processes the host had running
  at that moment; the pacer counts them all. Children are appended in batches
  of 100 blocks.
- A **503** says Notion is unavailable, not that the request was refused: a
  create or an append may already have landed. Only a GET is sent again in
  place; an append parks the lane and the update runs again from a fresh read
  (it replaces every block, so a doubled append goes too), and a create is
  reported as the error it is. A 429 is a refusal and is sent again in place.
- `/v1/search` matches **page titles only** — the reference page is literally
  titled "Search by title". There is no full-text search in the public API,
  so the provider deliberately has no `search()`: content search would mean
  fetching every page's blocks per query.
- Highlights are `*_background` colours in the `annotations` object.
- A block has properties besides its text that Markdown has no syntax for:
  a `color` on every text block, a code block's `caption`, a heading's
  `is_toggleable`, a numbered list's `list_start_index` and `list_format`
  (on its first item only), a paragraph's `icon`. A save writes them all at
  their defaults, so a page holding another value opens read-only
  (`notion_md.UNWRITTEN`).
- A line break inside a list item is a `\n` in the item's rich text, written
  as a Markdown hard break continued under the marker. Dropped, it glued the
  item's two lines into one word.
- Setup stores the secret with a `session` of its own, the way a Microsoft
  sign-in carries its `cacheSession`: the listing cache is stamped with it,
  each run is told it (`NOTE_NOTE_NOTION_SESSION`) and stops when another
  secret has replaced it, and the provider refuses an answer that lands
  after the switch (`LaneProvider.session`). A secret stored before
  sessions existed has the session "".

---

## Omarchy shell

- `omarchy-shell shell rescanPlugins` does **not** reload the QML of a
  `keepLoaded` plugin: use `omarchy-restart-shell` after a QML change.
- `omarchy-shell shell call <plugin-id> <function> <arg>` takes **exactly
  one** argument — pass `""` when the function needs none. This is the main
  test harness (see [testing.md](testing.md)).
- Plugin ids are reverse-DNS and **permanent** in the marketplace.
- Plugins cannot register a keybind themselves; the user binds
  `omarchy-shell shell toggle <id>` in `~/.config/hypr/bindings.lua`.
- `inotify-tools` is part of Omarchy's base install, so a watcher is free to
  use.
