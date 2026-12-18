import QtQuick
import QtQuick.Controls as QQC
import "../services/platform"
import "../design"
import "../design/controls"
import "editing" as Editing
import "QuoteBars.js" as QuoteBars
import "EditContext.js" as EditContext
import "Dialect.js" as Dialect
import "MarkdownBlocks.js" as MarkdownBlocks
import "AudioObjects.js" as AudioObjects
import "PasteFit.js" as PasteFit
import "../services/shortcuts/stroke.js" as Stroke

// The note pane: the formatting tools pinned across its top the way an IDE
// pins a toolbar, then an editable title and the note on one sheet — plus
// the notices and provider views that stand in for a note when there is
// something to say instead. Where the note lives and how many words it
// holds are the view bar's to show (ViewBar.qml); this pane is the page
// and its tools alone.
Item {
  id: root

  property bool hasNote: false
  property bool loading: false
  // Plain text for backends that store text (Sticky Notes): every newline
  // counts, and nothing is Markdown.
  property bool plain: false
  // Some backends have no separate title (Sticky Notes).
  property bool hasTitle: true
  // Pages that cannot be written back safely (OneNote pages with images).
  property bool readOnly: false
  // Tool ids the current provider supports (docs/providers.md, `tools`);
  // null = all.
  property var enabledTools: null
  property color foreground: Colors.menu.text
  property color accent: Colors.accent
  // The surface the note sits on — what the checkbox cover paints in, so
  // the native marker glyph vanishes under it (block decorations, below).
  property color background: Colors.menu.background
  property string fontFamily: Style.font.menuFamily
  // The note's own type: its title and text. `fontFamily` is the chrome
  // around it, including the menus. A fixed-pitch face is fine: inline code
  // is the generic `monospace` family exactly (docs/engine-notes.md).
  property string noteFontFamily: "sans-serif"
  property int bodyFontSize: Style.font.title
  // The conversion service (services/markdown/Markdown.qml). The document is
  // HTML; every note arrives and leaves as Markdown, and this is the boundary.
  property var markdown: null
  // The clipboard service (services/clipboard/Clipboard.qml), for pasting a
  // picture. Only providers that can store one accept it.
  property var clipboard: null
  // The native text inspector's QML (cpp/textblocks.h): the platform's, or
  // a stand-in a test hands in.
  property url inspectorUrl: Platform.textInspectorUrl
  property bool canImages: false
  property bool fixedTableStructure: false
  // The note's own directory, for notes that name their images by a relative
  // path (the local provider's `.assets/`): the document resolves the links
  // against it, and the converter measures the files through it. Set by the
  // host from load()'s `base`, before the body goes in; "" for backends
  // whose images are absolute file:// URLs.
  property string documentBase: ""
  readonly property string highlightColour: root.markdown ? root.markdown.highlight : "#f9e2af"
  readonly property string highlightInk: root.markdown ? root.markdown.highlightInk : "#1e1e2e"
  readonly property string linkColour: root.markdown ? root.markdown.link : "#4282d7"
  // The chip the converter paints behind inline code (Markdown.qml); the
  // code tool applies the same one, so code made here and code that came
  // from the note look alike.
  readonly property string codeChipColour: root.markdown ? root.markdown.codeChip : "transparent"

  readonly property alias title: titleField.text
  readonly property bool bodyFocused: area.activeFocus
  onPlainChanged: Qt.callLater(root.configureLinkDisplay)
  onLinkColourChanged: Qt.callLater(root.configureLinkDisplay)
  onHighlightInkChanged: Qt.callLater(root.configureLinkDisplay)
  readonly property color displayHighlight: Colors.token("editor.highlightBackground")
  readonly property color displayCodeBackground: Colors.token("editor.inlineCodeBackground")
  readonly property color displayCodeForeground: Colors.token("editor.codeForeground")
  onDisplayHighlightChanged: Qt.callLater(root.configureLinkDisplay)
  onDisplayCodeBackgroundChanged: Qt.callLater(root.configureLinkDisplay)
  onDisplayCodeForegroundChanged: Qt.callLater(root.configureLinkDisplay)
  readonly property string quoteInk: root.markdown && root.markdown.quoteInk ? root.markdown.quoteInk : "#9399b2"
  onQuoteInkChanged: Qt.callLater(root.configureLinkDisplay)
  readonly property string hoveredLink: root.hasNote && !root.showingNotice && root.visible && linkHover.hovered
    ? root.linkAt(linkHover.point.position.x, linkHover.point.position.y) : ""
  signal linkOpenRequested(string url)

  function linkAt(x, y) {
    if (!nativeBlocks.item) {
      return area.linkAt(x, y)
    }
    // Refresh a stationary pointer's preview when typing changes its URL.
    if (!nativeBlocks.item.linkRevision) {
      return ""
    }
    return nativeBlocks.item.linkAt(x - area.leftPadding, y - area.topPadding)
  }
  // Plain characters, not a serialisation — for backends that store text.
  function plainText() { return area.getText(0, area.length) }

  // The document as HTML — a range, so that Qt marks the fragment and the
  // reader can strip it. Except when there is no range: a note can hold no
  // characters and still have a block that is a checkbox item (deleting an
  // item's text leaves the box behind), and `getFormattedText(0, 0)` answers
  // with nothing at all — which reads back as a blank note, so the toolbar
  // sees nothing to toggle. `text` is the whole document, live, and it is the
  // only way to see that block.
  function documentHtml() {
    return area.length > 0 ? area.getFormattedText(0, area.length) : area.text
  }

  // The note as it belongs on disk.  callback(markdown, ok)
  // The blank landing paragraph the editor parks after a trailing rule or
  // table (insertSnippet, leaveBlock) is its own furniture, not the note's:
  // the converter's `note` answer leaves every trailing blank line out of the
  // file (qthtml/reader.py, as_note). Reloading such a note ends it with the
  // rule again, and escapeForward is what steps past it.
  //
  // `ok` is the converter's, passed on rather than swallowed: the caller is
  // autosave, and an empty answer from a converter that died is not an empty
  // note — sending it would write nothing over everything.
  function requestMarkdown(callback) {
    if (root.plain || !root.markdown) {
      callback(plainText(), true)
      return
    }
    root.markdown.toMarkdown(documentHtml(), function(md, map) {
      if (!map.ok) {
        callback("", false)
        return
      }
      callback(map.note, true)
    }, root.documentBase)
  }

  // Notice mode: a message with optional buttons shown instead of the note
  // (setup instructions, a device-code prompt, an error).
  property string noticeTitle: ""
  property string noticeText: ""
  property string noticeCode: ""
  // [{ label, icon, action }] — action is a function.
  property var noticeActions: []
  // Which notice or view is showing: showNotice and showView hand it back,
  // and clearNotice(serial) clears only that one, if it is still the one
  // showing — a notice that clears itself once its reason has passed must
  // not take a newer notice with it.
  property int noticeSerial: 0
  // A provider-supplied view (setup screens, settings) rendered instead of
  // the note; the provider owns what is inside.
  property Component customView: null
  property var customViewProps: ({})
  // The tools strip exists only while the note can be styled: Markdown,
  // writable, and no notice standing in for it. Gated here once, so the
  // strip, its height and the sheet below all agree.
  readonly property bool toolsVisible: editing.writable && toolRegistry.toolbarTools.length > 0

  // Match Heading 1's xx-large size: twice the document's body font.
  // The note itself fills its pane
  // the way a Markdown document fills an editor — no readable-width cap:
  // the pane's width, set by the window and the splitter, is the line
  // length the user chose.
  readonly property int titleSize: Math.round(root.bodyFontSize * 2)
  // A notice or a provider view is up. Either stands over a conflict review.
  readonly property bool noticeShown: noticeText.length > 0 || customView !== null
  // Something stands in the note's place: a notice, a view or a review.
  readonly property bool showingNotice: noticeShown || conflictReview !== null
  readonly property bool showingSkeleton: root.hasNote && root.loading && !root.showingNotice
  // A provider-supplied view under `title`, in the note's place. Loading a
  // Component can finish synchronously, so its properties are supplied
  // first, and even the same view is recreated so no previous state
  // survives.
  function showView(title, component, props) {
    noticeTitle = title
    noticeText = ""
    noticeCode = ""
    noticeActions = []
    customView = null
    customViewProps = props || ({})
    customView = component
    // Focus the view once it is in the scene (a forceActiveFocus() from the
    // component's own Component.onCompleted runs too early).
    Qt.callLater(function() {
      if (customLoader.item) {
        customLoader.item.forceActiveFocus()
      }
    })
    return ++noticeSerial
  }
  // A merge conflict under review: what the session says it is and what to
  // do about it (services/notes/NoteSession.qml, showConflict). The review
  // is the session's, not a notice: notices and provider views come and go
  // over it, clearNotice leaves it standing, and only the session closes it.
  property var conflictReview: null
  Component {
    id: conflictView
    MergeConflict {}
  }
  // Even the same conflict is reviewed afresh, with none of the earlier
  // choices.
  function showConflict(props) {
    conflictReview = null
    conflictReview = props
    Qt.callLater(function() {
      if (conflictLoader.item) {
        conflictLoader.item.forceActiveFocus()
      }
    })
  }
  function clearConflict() {
    conflictReview = null
  }
  function clearView() {
    customView = null
    customViewProps = ({})
  }
  readonly property bool viewHasFocus: (customLoader.item ? customLoader.item.activeFocus : false)
    || (conflictLoader.item ? conflictLoader.item.activeFocus : false)
  function showNotice(title, text, code, actions) {
    clearView()
    noticeTitle = title
    noticeText = text
    noticeCode = code || ""
    noticeActions = actions || []
    return ++noticeSerial
  }
  function clearNotice(serial) {
    if (serial !== undefined && serial !== noticeSerial) {
      return
    }
    noticeTitle = ""
    noticeText = ""
    noticeCode = ""
    noticeActions = []
    clearView()
  }

  // (KeyEvent) -> bool. Runs before the inputs' own key handling so app
  // shortcuts win over TextEdit's built-in Ctrl+K / Ctrl+D bindings. A host
  // that sets one answers for every key, its own modal states included;
  // without one the editor runs its tools' shortcuts itself.
  property var shortcutHandler: null
  function shortcut(event) {
    var handled = shortcutHandler ? shortcutHandler(event) : area.activeFocus && toolRegistry.handleShortcut(event)
    if (handled) {
      event.accepted = true
    }
  }

  // The author changed the note: the title was typed in, or the body's
  // content changed — which the body's text-change handler alone reports,
  // whichever key, tool or paste made the change, so a tool that changed
  // nothing reports nothing.
  signal edited()
  // A short message for the host's status line.
  signal statusRequested(string text)
  // Play was pressed on a recording that is not a local file. The host has
  // the note's provider fetch it and calls answer({ url }) with a private
  // file:// URL, or answer({ error }), exactly once.
  signal recordingRequested(string source, string title, var answer)

  property bool settingText: false
  // Conversions are asynchronous, so a note that arrives while an earlier one
  // is still being converted must win: only the newest token may assign.
  property int noteToken: 0
  property int audioDocumentToken: -1
  property int documentRevision: 0
  // TextEdit also emits textChanged for display/selection refreshes. The
  // native document's contentsChange signal identifies actual content and
  // format edits, including undo, without serializing every keystroke.
  property int lastContentRevision: -1
  onEdited: {
    root.documentRevision++
    root.scheduleInTable()
  }

  function editContext() {
    return EditContext.capture(root.noteToken, root.documentRevision,
        area.selectionStart, area.selectionEnd, area.cursorPosition, root.documentBase)
  }

  function contextCurrent(context) {
    return !root.readOnly && EditContext.matches(context, root.editContext())
  }


  // Puts a note in the editor.  shown(ok, reason), optional, runs once the document
  // holds it — which for a Markdown note is after an asynchronous conversion,
  // so a caller that has state to settle when the note is really on screen
  // (the host's loading flag, its read-only hold) settles it there and not
  // before. `ok` is false when the note was read but could not be rendered:
  // the document is then left empty on purpose, since an editable blank is
  // what autosave would write back over the note, and the host holds it
  // read-only with the reason said (business-requirements.md, goal 2).
  // `reason` is set when the note holds what the editor cannot write back
  // (services/markdown/Markdown.qml, toHtml), whichever provider it came
  // from: the host holds that note read-only too, with this reason said.
  // A setNote that a newer one overtook never calls its `shown`: the editor
  // now belongs to the newer note, and so does the host's state.
  function setNote(t, body, shown) {
    root.resetAudio()
    editing.clearPending()
    var token = ++root.noteToken
    settingText = true
    titleField.text = t
    titleField.cursorPosition = 0
    settingText = false
    if (root.plain || !root.markdown || !body) {
      showBody(body || "", token)
      if (shown) {
        shown(true, "")
      }
      return
    }
    root.markdown.toHtml(body, function(html, ok, reason) {
      if (token !== root.noteToken) {
        return  // a newer note won the race
      }
      root.showBody(ok ? html : "", token)
      if (shown) {
        shown(ok, reason)
      }
    }, root.documentBase)
  }

  function snapshotDocument() {
    return { title: root.title, body: root.plain ? plainText() : documentHtml(),
             base: root.documentBase }
  }

  function restoreDocument(snapshot) {
    root.resetAudio()
    editing.clearPending()
    var token = ++root.noteToken
    root.settingText = true
    titleField.text = snapshot.title
    root.settingText = false
    root.documentBase = snapshot.base
    showBody(snapshot.body, token)
  }

  function showBody(document, token) {
    if (token !== root.noteToken) {
      return  // a newer note won the race
    }
    settingText = true
    area.text = root.plain ? document : Dialect.documentHtml(document)
    root.configureLinkDisplay()
    settingText = false
    root.audioDocumentToken = token
    root.updateDecorations()
    showTop()
  }

  // The note's top: caret on the first character, and the view pinned
  // there — ensureVisible follows the caret everywhere after this, and
  // on its own it would stop at the caret's rectangle, the body's inset
  // below the very top.
  function showTop() {
    area.cursorPosition = 0
    flick.contentY = 0
    updateContext()
  }

  // Qt moves the caret to the document's end whenever a TextEdit's
  // readOnly changes (QQuickTextEdit::setReadOnly, measured on 6.11), and
  // the view follows the caret. A note is loaded read-only and released
  // once it is on screen (services/notes/NoteSession.qml, load), so every
  // note too long for its pane opened scrolled to the bottom. The flag is
  // applied here, and the caret and the scroll go back where they were.
  // The decorations follow the flag too: a read-only note has no image
  // handles.
  onReadOnlyChanged: {
    applyReadOnly()
    scheduleDecorations()
  }
  onHasNoteChanged: applyReadOnly()
  Component.onCompleted: applyReadOnly()
  function applyReadOnly() {
    var view = viewState()
    area.readOnly = !root.hasNote || root.readOnly
    restoreViewState(view)
  }

  function focusEditor() { area.forceActiveFocus() }
  // From the title into the note: Enter or Down lands the caret on the
  // first line of the body, not wherever it last was.
  function focusBody() {
    showTop()
    focusEditor()
  }

  // ── links ───────────────────────────────────────────────────────────
  // A click opens a web or a mail link and nothing else. A note's links
  // are untrusted (docs/security.md): a file:, smb: or application link
  // opened on a click hands its target to whatever the desktop has
  // registered for it. Any link still goes into a note as it was written.
  readonly property var openedSchemes: ["http", "https", "mailto"]

  function openLink(href) {
    var scheme = (/^([a-z][a-z0-9+.-]*):/i.exec(href) || [])[1]
    if (scheme && root.openedSchemes.indexOf(scheme.toLowerCase()) >= 0) {
      root.linkOpenRequested(href)
      return
    }
    root.statusRequested("Only web and mail links open from a note, not " + (scheme ? scheme + ": links" : "this one"))
  }

  // ── pasting ─────────────────────────────────────────────────────────
  // Ctrl+V is ours only long enough to ask what the clipboard holds: a
  // picture on its own is inserted as an image, anything else is the
  // editor's own paste. A clipboard holding text beside a picture — a
  // spreadsheet's cells, a document's selection — pastes the text: the
  // picture is only how the source looked. Inside a code block every paste
  // is the plain paste, a picture included.
  function paste() {
    if (root.readOnly) {
      return
    }
    if (!root.clipboard || root.plain) {
      area.paste()
      return
    }
    if (selectionInCode()) {
      pastePlain()
      return
    }
    var context = root.editContext()
    root.clipboard.hasImage(function(isImage, hasText) {
      if (!root.contextCurrent(context)) {
        return
      }
      if (!isImage || hasText) {
        pasteRich()
        return
      }
      if (!root.canImages) {
        // Say so rather than swallowing the paste: a picture that lands
        // nowhere looks like the app is broken.
        root.statusRequested("This notebook cannot store images")
        return
      }
      root.clipboard.takeImage(function(image, error) {
        if (!root.contextCurrent(context)) {
          return
        }
        if (error) {
          root.statusRequested(error)
        } else if (image) {
          root.insertImage(image.path)
        } else {
          pasteRich()
        }
      })
    })
  }

  // The clipboard's own HTML, inserted by the editor rather than by Qt.
  // Qt's paste feeds the identical HTML to the identical parser, but leaves
  // in the <!--StartFragment--> comment its own copy puts inside a list's
  // first item — and on that comment the parser fails to rebuild the list,
  // so a pasted checkbox list arrived flat, every box gone (bullets alike;
  // measured offscreen, cpp/build stripped-fragment probes). With the
  // markers stripped the same HTML round-trips whole; the save path already
  // strips them for the same reason (dialect.strip_fragment_markers).
  // Insert at the selection's end and remove second — pastePlain's order,
  // same block-start reason. A clipboard with no HTML flavour is Qt's own
  // paste after all. Inside a code block the HTML is never wanted: the
  // clipboard's text goes in as code (pastePlain). Nor is what the
  // notebook cannot keep (fitPaste): a clipboard holding any of it is the
  // plain paste, and the status line says what it held.
  function pasteRich() {
    if (selectionInCode()) {
      pastePlain()
      return
    }
    var context = root.editContext()
    root.clipboard.takeHtml(function(html, error) {
      if (!root.contextCurrent(context)) {
        return
      }
      if (error) {
        root.statusRequested(error)
        return
      }
      if (!html) {
        area.paste()
        return
      }
      var pasted = root.fitPaste(Dialect.documentHtml(html))
      if (pasted.lacking.length > 0) {
        root.statusRequested("Pasted as plain text: this notebook cannot store " + pasted.lacking.join(", "))
        pastePlain()
        return
      }
      var from = Math.min(area.selectionStart, area.selectionEnd)
      var to = Math.max(area.selectionStart, area.selectionEnd)
      var before = area.length, added = 0
      atomic(function() {
        area.insert(to, AudioObjects.pastedHtml(pasted.html, root.audioIdentifiers(), root.audioHeld))
        added = area.length - before
        if (from !== to) {
          area.remove(from, to)
        }
      })
      area.cursorPosition = from + added
    })
  }

  // The clipboard's HTML as this notebook can store it, and what it holds
  // that the notebook cannot (PasteFit.js): judged by the provider's tools
  // and `canImages`, on Qt's own reading of the HTML. A notebook that
  // stores everything — the local one — takes the HTML untouched.
  function fitPaste(html) {
    if (root.enabledTools === null && root.canImages) {
      return { html: html, lacking: [] }
    }
    pasteReader.text = html
    var read = Dialect.documentHtml(pasteReader.getFormattedText(0, pasteReader.length))
    pasteReader.text = ""
    return PasteFit.fit(read, function(capability) {
      return editing.supports(capability)
    }, root.canImages, root.codeChipColour)
  }
  // Never shown: it reads a clipboard's HTML the way the note would, in the
  // note's own font, so its serialisation is what a copy from the note gives.
  TextEdit {
    id: pasteReader
    visible: false
    textFormat: TextEdit.RichText
    baseUrl: area.baseUrl
    font: area.font
  }

  // Ctrl+Shift+V: the clipboard's text and nothing that rode along with it —
  // no fonts, no colours, no source formatting. The text goes in the way
  // typing puts it there: in the caret's own character format, so text
  // pasted into a heading or a bold run is heading or bold text, and no
  // character in it can read as markup. Newlines become line breaks in
  // prose; a run of spaces stays as it was pasted, as typed spaces do.
  // Inside a code block each newline is a code line (typeInCode).
  function pastePlain() {
    if (root.readOnly) {
      return
    }
    if (!root.clipboard || root.plain) {
      area.paste()
      return
    }
    var context = root.editContext()
    var inCode = selectionInCode()
    root.clipboard.takeText(function(text, error) {
      if (!root.contextCurrent(context)) {
        return
      }
      if (error) {
        root.statusRequested(error)
        return
      }
      if (!text) {
        return
      }
      var from = Math.min(area.selectionStart, area.selectionEnd)
      var to = Math.max(area.selectionStart, area.selectionEnd)
      var lines = text.replace(/\r\n?/g, "\n")
      if (inCode) {
        typeInCode(from, to, lines)
        return
      }
      var typed = lines.replace(/\n/g, "\u2028")
      atomic(function() {
        area.cursorSelection.text = typed
      })
      area.cursorPosition = from + typed.length
    })
  }

  // ── a code block shows its text as it is ────────────────────────────
  // Nothing inside a code block is styled: a code line is an all-monospace
  // paragraph on the block background (qthtml/reader.is_code), the reader
  // takes a code line's text and nothing else, and Markdown inside a fence
  // is literal. So the editor keeps the block that way too. A paste broke
  // it from either side — the clipboard's HTML brings its own fonts, the
  // plain paste's span had none — and either left a line the reader no
  // longer took for code, so the next trip through the Markdown (the
  // second Enter, a block tool, the save) read the block as prose with an
  // inline-code scrap in it. Inside a code block every paste is therefore
  // the plain paste, and there it puts the text in the way typing would
  // (typeInCode). The inline tools — bold, italic, underline, strikeout,
  // text color, highlight, inline code, the link — stand down inside a
  // code block (their `available`), and no inline formatting takes a
  // selection reaching into or across one (refusesInline): a style over a
  // block's lines would give them the prose font, which ends the block.

  // The code blocks of the document, as character spans — the runs the
  // slabs are drawn from, by whichever reader is built. One run is one
  // fence: the reader merges neighbouring code lines the same way
  // (_merge_code). Empty for a note too long to scan.
  function codeRuns() {
    if (nativeBlocks.item) {
      return QuoteBars.runsFromBlocks(nativeBlocks.item.blocks()).code
    }
    if (area.length > 0 && area.length <= 200000) {
      return QuoteBars.runs(area.getFormattedText(0, area.length), area.getText(0, area.length)).code
    }
    return []
  }

  // One code block holds the whole selection, or the caret.
  function selectionInCode(includeFinalBreak) {
    var from = Math.min(area.selectionStart, area.selectionEnd)
    var to = Math.max(area.selectionStart, area.selectionEnd)
    // Block tools count touched paragraphs; a selection ending at the next
    // paragraph's start still belongs entirely to this code block.
    if (includeFinalBreak && to > from) {
      to--
    }
    return codeRuns().some(function(run) { return run.from <= from && to <= run.to })
  }

  // The caret stands on a code line, or the selection holds any character
  // of one — reaching into a block, or across it.
  function selectionTouchesCode() {
    var from = Math.min(area.selectionStart, area.selectionEnd)
    var to = Math.max(area.selectionStart, area.selectionEnd)
    return codeRuns().some(function(run) {
      return from === to ? run.from <= from && from <= run.to : from < run.to && run.from < to
    })
  }

  // The caret or selection is on a code line, which takes no inline
  // formatting. Inside one block the tools are already hidden; a selection
  // reaching across a block's edge is told to stay outside it.
  function refusesInline() {
    if (!selectionTouchesCode()) {
      return false
    }
    if (!selectionInCode()) {
      root.statusRequested("Select text outside the code block")
    }
    return true
  }

  // `text` replaces the selection from `from` to `to` the way typing would
  // put it there: through the inspector's cursor, each newline a block in
  // the caret's own block format and the text in its character format
  // (cpp/textblocks.h, insertPlainText) — a line per block, which the
  // caret map counts on after a re-render. Where the inspector is not
  // built, a span in the mono family, its newlines line breaks in the one
  // block. The caret lands after the text; its place comes back, or -1
  // for a range the document does not have.
  function typeInCode(from, to, text) {
    var end
    if (nativeBlocks.item) {
      end = nativeBlocks.item.insertPlainText(from, to, text)
      if (end < 0) {
        return end
      }
    } else {
      var esc = text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/\n/g, "<br />")
      var before = area.length, added = 0
      atomic(function() {
        area.insert(to, '<span style="white-space:pre; font-family:\'' + Dialect.MONO_FAMILY + '\';">' + esc + "</span>")
        added = area.length - before
        if (from !== to) {
          area.remove(from, to)
        }
      })
      end = from + added
    }
    area.cursorPosition = end
    return end
  }

  // A pasted picture on a line of its own, in place of the selection: a
  // picture is a block of its own in every backend, and the save can only
  // leave it untouched if the text is not wrapped around it
  // (plugins/org.note-note.onenote/onenote_md.py). The native helper splits
  // the caret's line around it (insertImageBlock); without the helper the
  // picture goes in after the caret's block, by the Markdown route, as the
  // rule and the table do.
  function insertImage(path) {
    if (root.readOnly || root.plain) {
      return
    }
    var source = "file://" + encodeURI(path).replace(/"/g, "%22")
    if (!nativeBlocks.item) {
      insertSnippet("![](" + source.replace(/\(/g, "%28").replace(/\)/g, "%29") + ")")
      root.statusRequested("Image pasted")
      return
    }
    var from = Math.min(area.selectionStart, area.selectionEnd)
    var to = Math.max(area.selectionStart, area.selectionEnd)
    var at = -1
    atomic(function() {
      at = nativeBlocks.item.insertImageBlock(from, to, source)
      if (at >= 0) {
        area.cursorPosition = at + 1
        guardImageAt(at)
      }
    })
    if (at < 0) {
      return
    }
    // fitImageAt stays outside: its width write joins the closed block
    // (setImageWidth's `join`), so one ctrl+z still takes the whole paste.
    fitImageAt(at)
    root.statusRequested("Image pasted")
  }

  // ── images in list items ────────────────────────────────────────────
  // Qt paints an image that opens a list item about 200px too high (the
  // document is right, the painting is not — docs/engine-notes.md). One
  // non-breaking space in front of it is invisible and enough. The loader
  // does the same on the way in; the converter strips it on the way out.
  readonly property string objectChar: "\ufffc"
  // The loader, the writer (dialect.IMAGE_LEAD) and these live-edit guards
  // must all plant the same character.
  readonly property string imageLead: Dialect.IMAGE_LEAD
  function inListItem(pos) { return /<li\b/.test(area.getFormattedText(pos, Math.min(pos + 1, area.length))) }
  function atBlockStart(pos) { return pos === 0 || area.getText(pos - 1, pos) === root.sep }
  function guardImageAt(pos) {
    // The image the editor just put in may have landed at the start of an
    // item; scan forward for it from the insertion point.
    var text = area.getText(pos, Math.min(pos + 4, area.length)), i = text.indexOf(root.objectChar)
    if (i < 0) {
      return
    }
    var at = pos + i
    if (atBlockStart(at) && inListItem(at)) {
      area.insert(at, root.imageLead)
      area.cursorPosition = at + 2
    }
  }
  // Enter with the caret right before an image: the image would open the
  // new item. Put the space in first, with the caret still before it, so
  // Qt's own Enter splits the block ahead of both.
  function beforeReturn() {
    var at = area.cursorPosition
    if (area.selectionStart !== area.selectionEnd) {
      return
    }
    if (area.getText(at, at + 1) !== root.objectChar || !inListItem(at)) {
      return
    }
    area.insert(at, root.imageLead)
    area.cursorPosition = at
  }
  property bool replayingHistory: false

  function undo() { replayHistory(false) }
  function redo() { replayHistory(true) }

  function replayHistory(forward) {
    if (root.readOnly || !(forward ? area.canRedo : area.canUndo)) {
      return
    }
    editing.clearPending()
    root.replayingHistory = true
    try {
      if (forward) {
        area.redo()
      } else {
        area.undo()
      }
    } finally {
      root.replayingHistory = false
    }
  }

  function deleteParagraphBoundary() {
    if (root.readOnly || root.plain || area.selectionStart !== area.selectionEnd || !nativeBlocks.item) {
      return false
    }
    var position = nativeBlocks.item.deleteParagraphBoundary(area.cursorPosition)
    if (position < 0) {
      return false
    }
    area.cursorPosition = position
    return true
  }

  function deleteListMarker() {
    if (root.readOnly || root.plain || area.selectionStart !== area.selectionEnd || !nativeBlocks.item) {
      return false
    }
    if (!nativeBlocks.item.removeListAtStart(area.cursorPosition)) {
      return false
    }
    root.updateInList()
    return true
  }

  function deleteQuoteMarker() {
    if (root.readOnly || root.plain || area.selectionStart !== area.selectionEnd || !nativeBlocks.item) {
      return false
    }
    if (!nativeBlocks.item.removeQuoteAtStart(area.cursorPosition)) {
      return false
    }
    return true
  }

  // The list Space last started from typed text (startTypedList): the caret
  // it left and the document's revision then. Backspace there, before any
  // other edit, takes the paragraph back to the text as typed.
  property var typedList: null

  // Space after "1.", "a.", "-" or "[]" on an otherwise empty paragraph
  // makes it a list item of a style the provider keeps.
  function typeStartsList() {
    if (root.readOnly || root.plain || area.selectionStart !== area.selectionEnd || !nativeBlocks.item) {
      return false
    }
    var typed = nativeBlocks.item.typedListAt(area.cursorPosition)
    var lettered = typed.style === "lower-alpha" || typed.style === "upper-alpha"
    if (!typed.tool || !editing.supports(typed.tool) || (lettered && !editing.supports("listStyles"))) {
      return false
    }
    var caret = -1
    editing.keepingPending(function() {
      caret = nativeBlocks.item.startTypedList(area.cursorPosition)
      if (caret >= 0) {
        area.cursorPosition = caret
      }
    })
    if (caret < 0) {
      return false
    }
    root.typedList = { caret: caret, revision: nativeBlocks.item.contentRevision }
    root.updateInList()
    return true
  }

  function undoTypedList() {
    var typed = root.typedList
    root.typedList = null
    if (!typed || !nativeBlocks.item || area.selectionStart !== area.selectionEnd
        || area.cursorPosition !== typed.caret || nativeBlocks.item.contentRevision !== typed.revision) {
      return false
    }
    root.undo()
    root.updateInList()
    return true
  }

  function deletePreviousTable() {
    if (root.readOnly || root.plain || area.selectionStart !== area.selectionEnd || !nativeBlocks.item) {
      return false
    }
    var position = nativeBlocks.item.deletePreviousTable(area.cursorPosition)
    if (position < 0) {
      return false
    }
    area.cursorPosition = position
    root.updateInTable()
    return true
  }

  // Text colour and list styles are set through the native helper only.
  readonly property bool canColorText: !!nativeBlocks.item
  readonly property bool canStyleLists: !!nativeBlocks.item

  function insertFormattedText(from, to, text, styles) {
    if (!nativeBlocks.item) {
      return -1
    }
    return nativeBlocks.item.insertFormattedText(from, to, text, styles)
  }

  function setTextColor(from, to, color) {
    if (!nativeBlocks.item) {
      return false
    }
    return nativeBlocks.item.setTextColor(from, to, color)
  }

  // One tool, one undo step. A tool edits in strokes — highlight inserts
  // the restyled copy and then removes the original, a block tool removes
  // the whole document and inserts the rewrite — and Qt's undo stack
  // records every stroke on its own, so ctrl+z would surface the
  // in-between states: both copies of the word, or an empty note. The
  // brackets are QTextCursor's edit block (cpp/textblocks.h), Qt's own
  // transaction — everything inside lands in one undo step, and the
  // normalize passes that join the edit join the same step. Without the
  // native helper there is nothing to bracket with and undo walks the
  // strokes — the one degradation of the fallback. The transaction opens
  // at the caret: undo puts the caret back where the edit began, not at
  // the top of the note.
  function atomic(edit, joinPrevious) {
    var nb = nativeBlocks.item
    if (!nb) {
      edit()
      return
    }
    if (joinPrevious) {
      nb.joinPreviousEditBlock()
    } else {
      nb.beginEditBlock(area.cursorPosition)
    }
    try {
      edit()
    } finally {
      nb.endEditBlock()
    }
  }

  // A paragraph style the native helper sets in place on the selected
  // paragraphs, one undo step that keeps the selection: `edit` calls the
  // helper with the selection's ends. Whether the helper took the request;
  // without it, or for a selection it leaves, the Markdown route does it.
  // The edit is one undo step on its own; the bracket gives that step the
  // caret to come back to.
  function restyleSelection(edit) {
    if (!nativeBlocks.item) {
      return false
    }
    var backwards = area.cursorPosition === area.selectionStart
    var selection = {}
    atomic(function() {
      selection = edit(nativeBlocks.item, area.selectionStart, area.selectionEnd)
    })
    if (selection.from === undefined) {
      return false
    }
    area.select(backwards ? selection.to : selection.from, backwards ? selection.from : selection.to)
    updateContext()
    return true
  }

  // Whether the native helper took the request. A host without it has the
  // Markdown way (EditorApi.toggleListStyle), which asks here first. Where
  // the helper is built it owns lists: a selection it leaves — code lines
  // and rules alone — is one the Markdown way leaves too.
  function toggleListStyle(style, toggle) {
    if (!nativeBlocks.item) {
      return false
    }
    restyleSelection(function(blocks, from, to) { return blocks.toggleList(from, to, style, toggle !== false) })
    return true
  }

  function toggleQuote() {
    return restyleSelection(function(blocks, from, to) { return blocks.toggleQuote(from, to) })
  }

  function setHeading(level) {
    return restyleSelection(function(blocks, from, to) { return blocks.setHeading(from, to, level) })
  }

  // In the code background the writer is given, so a code block made in
  // place is the one the note reopens with.
  function makeCodeBlock() {
    return restyleSelection(function(blocks, from, to) {
      return blocks.makeCodeBlock(from, to, root.markdown ? root.markdown.codeBackground : "transparent")
    })
  }

  function unmakeCodeBlock() {
    return restyleSelection(function(blocks, from, to) { return blocks.unmakeCodeBlock(from, to) })
  }

  function indentBlocks(direction) {
    if (!nativeBlocks.item) {
      return false
    }
    var handled = false
    atomic(function() {
      handled = nativeBlocks.item.indentBlocks(area.selectionStart, area.selectionEnd, direction, editing.supports("listStyles"))
    })
    if (handled) {
      updateContext()
    }
    return handled
  }

  readonly property string sep: "\u2029"
  // ── document conversion shared by tools and keyboard editing ────────
  // QML cannot set block styles directly. Where the native helper is built,
  // the block tools set them in place through it (above). A host without
  // it, and a selection the helper leaves to the Markdown route, read the
  // document as Markdown, rewrite the lines they own, and put it back. The
  // conversion answers with a map from Markdown line to document block,
  // which is how the caret finds its line.
  //
  // Putting it back is remove()+insert(), never `text = …`: both are ordinary
  // edits, so ctrl+z still walks back through toolbar actions — and the pair
  // is fenced by atomic(), so it walks them one whole action at a time.
  //
  // `asText` (optional) is a document block: the code block holding it
  // arrives already read as the paragraphs its lines would be (Markdown.qml)
  // — the code block tool toggling off.
  function withMarkdown(edit, asText, paragraphs) {
    if (root.readOnly || root.plain || !root.markdown) {
      return
    }
    var context = root.editContext()
    // Paragraph tools work on a projection, so partial styled lists retain
    // their unselected items. The real document changes only after conversion
    // succeeds and its captured editing context is still current.
    var html = paragraphs && nativeBlocks.item
      ? nativeBlocks.item.paragraphsForBlocks(area.selectionStart, area.selectionEnd) : documentHtml()
    root.markdown.toMarkdown(html, function(md, map) {
      if (!root.contextCurrent(context) || !map.ok) {
        return  // a failed conversion changes nothing
      }
      edit(md.replace(/\n+$/, "").split("\n"), map)
    }, root.documentBase, asText)
  }

  // The exported document block a position sits in, using the same order
  // as the Markdown reader and the fallback decoration scan.
  function blockAt(pos) {
    // A ranged getText touching a table includes cells beyond the caret.
    var starts = QuoteBars.blockSpans(area.getText(0, area.length)).starts
    for (var i = 1; i < starts.length; i++) {
      if (starts[i] > pos) {
        return i - 1
      }
    }
    return Math.max(0, starts.length - 1)
  }

  // Which Markdown line owns the block. A table row owns several blocks,
  // but its map entry names only the first; separators own none.
  function lineOfBlock(map, block) {
    var blocks = map.blocks || [], line = 0, nearest = -1
    for (var i = 0; i < blocks.length; i++) {
      if (blocks[i] >= 0 && blocks[i] <= block && blocks[i] > nearest) {
        line = i
        nearest = blocks[i]
      }
    }
    return line
  }
  function lineAt(map, pos) { return lineOfBlock(map, blockAt(pos)) }
  function caretLine(map) { return lineAt(map, area.cursorPosition) }

  // The last document block written on or before Markdown line `line`.
  // Fence lines and blanks own no block (NO_BLOCK), so it is the greatest
  // index up to there — which is where a block landing after that line
  // will be counted from.
  function lastBlockThrough(map, line) {
    var block = -1
    for (var i = 0; i <= line && i < (map.blocks || []).length; i++) {
      if (map.blocks[i] > block) {
        block = map.blocks[i]
      }
    }
    return block
  }

  // caret < 0 means "the end of the note". The optional callback can restore
  // a position within a block when Qt's table wrappers shift absolute
  // offsets on import. Positioning and landing edits belong to the same
  // undo step as the replacement.
  function replaceDoc(md, caret, then) {
    var context = root.editContext()
    var pos = caret === undefined ? area.cursorPosition : (caret < 0 ? Number.MAX_VALUE : caret)
    root.markdown.toHtml(md, function(html, ok) {
      if (!root.contextCurrent(context) || !ok) {
        return  // a failed conversion changes nothing
      }
      atomic(function() {
        area.remove(0, area.length)
        area.insert(0, Dialect.documentHtml(html))
        area.cursorPosition = Math.max(0, Math.min(pos, area.length))
        if (then) {
          then()
        }
      })
      focusEditor()
    }, root.documentBase)
  }

  // ── tables: add/remove rows and columns around the caret's cell ──────
  // Qt's plain text separates table cells with U+FDD0 and ends a table with
  // U+FDD1; paragraphs elsewhere end with U+2029. The caret is in a cell when
  // the nearest separator before it is a cell separator and the nearest one
  // after it is a cell or table-end separator. The scan reads the whole
  // text, as a ranged getText answers with a whole table, and a note past
  // 200,000 characters is not scanned.
  property bool inTable: false
  readonly property string cellSep: "\uFDD0"
  readonly property string tableEnd: "\uFDD1"
  Timer { id: inTableTimer; interval: 120; onTriggered: root.updateContext() }
  function scheduleInTable() { inTableTimer.restart() }

  // The caret's context — table, list, code — that decides which tools
  // are offered. It follows the caret on the timer above; a tool about to
  // run reads it at once, so a shortcut pressed straight after a caret
  // move is checked against where the caret is now.
  function updateContext() {
    updateInTable()
    updateInList()
  }
  function updateInTable() {
    var cell = root.tableContext()
    if (cell !== null) {
      root.inTable = cell.rows !== undefined
      return
    }
    // getText() ranges are table-granular (a range touching a table returns
    // the whole table), so scan the full text; positions match the caret's.
    if (area.length > 200000) {
      root.inTable = false
      return
    }
    var t = area.getText(0, area.length), pos = area.cursorPosition
    var seps = [root.sep, root.cellSep, root.tableEnd, "\n"]
    var before = -1, beforeChar = "", after = t.length, afterChar = ""
    for (var i = 0; i < seps.length; i++) {
      var k = t.lastIndexOf(seps[i], pos - 1)
      if (k > before) {
        before = k
        beforeChar = seps[i]
      }
      var j = t.indexOf(seps[i], pos)
      if (j >= 0 && j < after) {
        after = j
        afterChar = seps[i]
      }
    }
    root.inTable = beforeChar === root.cellSep && (afterChar === root.cellSep || afterChar === root.tableEnd)
  }

  function tableContext() {
    if (!nativeBlocks.item) {
      return null
    }
    return nativeBlocks.item.tableInfo(area.cursorPosition)
  }

  function changeTable(operation, index, count) {
    if (root.fixedTableStructure || !editing.writable || !editing.supports("table") || !nativeBlocks.item) {
      return false
    }
    var position = nativeBlocks.item.editTable(area.cursorPosition, operation, index, count)
    if (position < 0) {
      return false
    }
    area.cursorPosition = position
    root.updateInTable()
    return true
  }

  // ── the caret's list, on the same timer ─────────────────────────────
  // The style menu stands down inside a list: restyling a list item strips
  // its marker and splits the list, so a heading mid-list is
  // not a thing the note can say — the tool hides instead, the way the
  // table alteration tools exist only inside a table. The probe reads the
  // character before the caret, which is the one that shares its block: at
  // a block edge the character *at* the caret already belongs to the next
  // block, so probing it calls the last line of a paragraph a list when a
  // list follows, and disowns the last line of a list when one doesn't.
  property bool inList: false
  property bool inCode: false
  function updateInList() {
    var pos = area.cursorPosition
    root.inList = inListItem(pos > 0 ? pos - 1 : pos)
    root.inCode = root.selectionInCode()
  }

  // ── block decorations: quote bars and code slabs ────────────────────
  // Qt rich text has no block borders, padding or rounded corners, so the
  // classic bar beside a quote and the slab behind a code block cannot live
  // in the document: the editor draws them — rectangles over each run of
  // quote or code blocks (QuoteBars.js), placed with positionToRectangle.
  // Decoration only: they never enter the document, the caret map or the
  // note. The document's own code background is a near-invisible marker
  // (the dialect's code signature), not the slab the eye sees.
  //
  // The blocks come from the native inspector (cpp/) when it is built, and
  // from scanning the document's HTML when it is not: the Loader errors on
  // the missing library and the fallback carries on.
  property var quoteBars: []
  property var codeSlabs: []
  // The checkboxes wear the same trick: Qt Quick paints a task item's
  // marker as a raw ☐/☒ glyph, hardcoded in its renderer, so the editor
  // covers the glyph's cell with the surface colour and draws the box the
  // eye sees. The marker itself stays in the document — it carries the
  // state, and a click on it is Qt's own toggle.
  property var checkBoxes: []
  readonly property color quoteBarColour: Colors.token("editor.quoteBorder")
  readonly property color codeSlabColour: Colors.token("editor.codeBackground")
  Timer { id: decorTimer; interval: 120; onTriggered: root.updateDecorations() }
  // With the native inspector the pass is cheap — real block formats, no
  // serialisation — so it runs synchronously and the bars and slabs move in
  // the same frame as the edit. The HTML-scan fallback serialises the whole
  // document, so it keeps the debounce (and huge notes take it too).
  function scheduleDecorations() {
    if (nativeBlocks.item && area.length <= 200000) {
      updateDecorations()
    } else {
      decorTimer.restart()
    }
  }
  // One handshake at load: a module built from older sources is refused
  // whole, with a line that says what to do, not half-used behind a
  // feature test at every call. The document is wired here once, too:
  // a TextEdit keeps one document for its life, whatever text it is given.
  Loader {
    id: nativeBlocks
    objectName: "nativeTextBlocks"
    source: root.inspectorUrl
    onLoaded: {
      if (item.version !== Dialect.NATIVE_VERSION) {
        console.log("note-note: native text inspector built from older sources (sh cpp/build.sh); scanning HTML instead")
        nativeBlocks.active = false
        return
      }
      item.document = area.textDocument
    }
    onStatusChanged: {
      if (status === Loader.Error) {
        console.log("note-note: native text inspector not built (sh cpp/build.sh); scanning HTML instead")
      }
    }
  }

  // A list level is as wide as its marker needs, not Qt's 40px.
  Binding {
    target: nativeBlocks.item
    property: "listIndent"
    value: Math.round(area.font.pixelSize * 1.5)
    when: nativeBlocks.item !== null
  }

  function configureLinkDisplay() {
    if (!nativeBlocks.item) {
      return
    }
    var wasNormalizing = root.normalizing
    root.normalizing = true
    try {
      nativeBlocks.item.configureLinks(root.linkColour, root.plain,
                                       root.quoteInk, root.highlightInk, root.displayHighlight,
                                       root.displayCodeBackground, root.displayCodeForeground)
    } finally {
      root.normalizing = wasNormalizing
    }
  }

  // The native marker's cell, measured the way Qt Quick lays it out: the
  // glyph's right edge sits one space ahead of the text, the glyph its own
  // advance before that, fontMetrics.height() tall from the line's top
  // (qquicktextnodeengine.cpp, measured on 6.11). The drawn box covers
  // exactly that cell, so Qt's glyph never shows through.
  FontMetrics { id: markerMetrics; font: area.font }

  // An edit can leave the document off the form a re-render would give;
  // the inspector restores it synchronously from the text change, before
  // the frame paints — on the debounced decorations tick the wrong form
  // was visible for a blink first. The restorations: items typed into a
  // list inherit the split item's margins (normalizeListMargins), a block
  // born outside the dialect's writer misses its line height
  // (normalizeLineHeights), code lines inherit outer margins when split
  // (normalizeCodeMargins), and Enter or a delete can bare the block
  // above a table, which Qt then hides — the table rides up over the
  // caret's row until the block gets its blank filler back
  // (fillEmptyBlocksBeforeTables). The caret goes back in front of a
  // filler put in under it, so typing lands ahead of the invisible
  // character. The flag stops the inspector's writes from re-entering as
  // edits of their own.
  property bool normalizing: false
  function normalizeNow() {
    // Loading replaces the document with undo disabled, even while the note
    // session holds it read-only. Set up its formats then: deferring a table's
    // implicit paragraphs until typing creates a separate format undo step.
    if (root.normalizing || root.replayingHistory || root.plain
        || (root.readOnly && !root.settingText) || !nativeBlocks.item) {
      return
    }
    root.normalizing = true
    nativeBlocks.item.normalizeListMargins()
    nativeBlocks.item.normalizeLineHeights()
    nativeBlocks.item.normalizeCodeMargins()
    // Clear anchors inherited by empty paragraphs.
    nativeBlocks.item.normalizeLinks()
    var filled = nativeBlocks.item.fillEmptyBlocksBeforeTables()
    root.normalizing = false
    if (filled >= 0 && area.cursorPosition === filled + 1) {
      area.cursorPosition = filled
    }
  }

  function updateDecorations() {
    if (root.plain) {
      root.quoteBars = []
      root.codeSlabs = []
      root.imageBoxes = []
      root.checkBoxes = []
      audioModel.clear()
      return
    }
    var runs, boxes
    // The native path runs even on an empty document: a note can hold no
    // characters and still be one checkbox block (docs/engine-notes.md),
    // and that box deserves its drawn face too.
    if (nativeBlocks.item) {
      var bs = nativeBlocks.item.blocks()
      runs = QuoteBars.runsFromBlocks(bs)
      boxes = QuoteBars.boxesFromBlocks(bs)
      root.imageBoxes = root.readOnly ? [] : root.imageGeometry()
      root.updateAudioObjects(nativeBlocks.item.images())
    } else if (area.length > 0 && area.length <= 200000) {
      var html = area.getFormattedText(0, area.length), text = area.getText(0, area.length)
      runs = QuoteBars.runs(html, text)
      boxes = QuoteBars.boxes(html, text)
      root.updateAudioObjects(AudioObjects.imagesFromHtml(html, text))
    } else {
      root.quoteBars = []
      root.codeSlabs = []
      root.checkBoxes = []
      audioModel.clear()
      return
    }
    var bars = [], slabs = [], marks = [], i
    for (i = 0; i < runs.quote.length; i++) {
      bars.push(root.barGeometry(runs.quote[i].from, runs.quote[i].to))
    }
    for (i = 0; i < runs.code.length; i++) {
      slabs.push(root.slabGeometry(runs.code[i].from, runs.code[i].to))
    }
    for (i = 0; i < boxes.length; i++) {
      var r = area.positionToRectangle(boxes[i].position)
      marks.push({ position: boxes[i].position, checked: boxes[i].checked, x: r.x, y: r.y })
    }
    root.quoteBars = bars
    root.codeSlabs = slabs
    root.checkBoxes = marks
  }

  function barGeometry(from, to) {
    var a = area.positionToRectangle(from), b = area.positionToRectangle(to)
    // The quote's text starts one quote margin in; the bar stands in that
    // margin, a small gap ahead of the text.
    return { x: a.x - 16, y: a.y, height: b.y + b.height - a.y }
  }

  function slabGeometry(from, to) {
    var a = area.positionToRectangle(from), b = area.positionToRectangle(to)
    // The code text is inset by the writer's padding margin (CODE_PAD_PX);
    // the slab reaches back over it, and past the lines vertically, so the
    // text sits padded inside it. Indented code carries its indent in `a.x`.
    var x = a.x - Dialect.CODE_PAD_PX
    return { x: x, y: a.y - 8, width: Math.max(0, area.width - x - Style.spacing.xs),
             height: b.y + b.height - a.y + 16 }
  }

  // ── image resize: a marker on every image's bottom-right corner ─────
  // Dragging it sets the image's display width (aspect kept), written into
  // the document by the native inspector as one format-only edit — one undo
  // step — and into the note as `![alt](src){width=N}` by the converter.
  // Without the built inspector images simply have no handle: QML can
  // neither read an image's drawn size nor set one without rewriting HTML.
  //
  // [{ position, x, y, width, height }] in the editor's own coordinates.
  property var imageBoxes: []
  property var activeAudioPlayer: null
  // The recording IDs this note has held since it was shown, as a set. A
  // paste of one of them that the note no longer holds is a move, not a
  // copy (AudioObjects.pastedHtml).
  property var audioHeld: ({})
  // The host's answers for recordings this note fetched to play, by source:
  // { url } with a private file, or { error }. Reassigned, never mutated, so
  // the players' bindings see each answer.
  property var audioFetches: ({})
  ListModel { id: audioModel }

  function resetAudio() {
    audioModel.clear()
    root.activeAudioPlayer = null
    root.audioHeld = ({})
    root.audioFetches = ({})
  }

  // A recording that is not a local file is fetched when it is played, never
  // when the note opens. An answer for a note no longer shown is dropped.
  function fetchRecording(source, title) {
    var token = root.noteToken
    root.setAudioFetch(source, null)
    root.recordingRequested(source, title, function(answer) {
      if (token !== root.noteToken) {
        return
      }
      root.setAudioFetch(source, AudioObjects.fetchAnswer(answer))
    })
  }

  function setAudioFetch(source, answer) {
    var fetches = Object.assign({}, root.audioFetches)
    if (answer) {
      fetches[source] = answer
    } else {
      delete fetches[source]
    }
    root.audioFetches = fetches
  }

  // The recording IDs in the document right now; decorations can lag.
  function audioIdentifiers() {
    if (nativeBlocks.item) {
      return AudioObjects.identifiers(nativeBlocks.item.images())
    }
    return AudioObjects.identifiers(AudioObjects.imagesFromHtml(area.getFormattedText(0, area.length),
                                                                area.getText(0, area.length)))
  }

  function updateAudioObjects(images) {
    if (root.audioDocumentToken !== root.noteToken) {
      audioModel.clear()
      return
    }
    var entries = [], occurrences = ({})
    for (var index = 0; index < images.length; index++) {
      var image = images[index]
      var recording = AudioObjects.recording(image.source)
      if (!recording) {
        continue
      }
      if (recording.id) {
        root.audioHeld[recording.id] = true
      }
      var identity = JSON.stringify([recording.source, recording.title])
      var occurrence = occurrences[identity] || 0
      occurrences[identity] = occurrence + 1
      var rectangle = area.positionToRectangle(image.position)
      entries.push({ key: recording.id || identity + ":" + occurrence,
        audioSource: recording.source, recordingTitle: recording.title,
        objectLeft: rectangle.x, objectTop: rectangle.y + Math.max(0, image.ascent - image.height),
        objectWidth: image.width, objectHeight: image.height })
    }
    AudioObjects.reconcile(audioModel, entries)
  }

  function audioStarted(player) {
    if (root.activeAudioPlayer && root.activeAudioPlayer !== player) {
      root.activeAudioPlayer.stop()
    }
    root.activeAudioPlayer = player
  }
  // Mirrors dialect.MAX_IMAGE_DISPLAY in services/markdown/qthtml — the
  // display cap the converter puts on a large image that names no width.
  readonly property int maxImageDisplay: Dialect.MAX_IMAGE_DISPLAY
  readonly property int minImageWidth: 48

  function imageGeometry() {
    var images = nativeBlocks.item.images(), out = []
    for (var i = 0; i < images.length; i++) {
      var img = images[i]
      if (AudioObjects.recording(img.source)) {
        continue
      }
      if (!(img.width > 0) || !(img.height > 0)) {
        continue  // not loaded yet
      }
      // The caret rectangle before the image is its left edge and its
      // line's top; the image's bottom sits on its own baseline (ascent).
      var r = area.positionToRectangle(img.position)
      out.push({ position: img.position, x: r.x, y: r.y + Math.max(0, img.ascent - img.height),
                 width: img.width, height: img.height })
    }
    return out
  }

  function resizeImage(position, width) {
    if (root.readOnly || root.plain || !nativeBlocks.item) {
      return
    }
    if (!nativeBlocks.item.setImageWidth(position, width)) {
      return
    }
    root.updateDecorations()
  }

  // A screenshot pastes far wider than the pane; give it the display cap the
  // loader would apply (maxImageDisplay). The cap never reaches the note —
  // the converter recognises it — so an untouched paste keeps the note
  // clean, and the handle is how a width becomes the author's own.
  function fitImageAt(pos) {
    if (!nativeBlocks.item) {
      return  // pasted large, capped on reload
    }
    var text = area.getText(pos, Math.min(pos + 4, area.length)), i = text.indexOf(root.objectChar)
    if (i < 0) {
      return
    }
    var images = nativeBlocks.item.images()
    for (var k = 0; k < images.length; k++) {
      if (images[k].position === pos + i && images[k].naturalWidth > root.maxImageDisplay) {
        // Joined to the paste's own edit, so one Ctrl+Z takes both.
        nativeBlocks.item.setImageWidth(pos + i, root.maxImageDisplay, true)
        return
      }
    }
  }

  // Where the block holding Markdown line `i` ends (a table, a fenced code
  // block or a single line): snippets go after it, never inside.
  function blockEndLine(map, i) {
    var run = MarkdownBlocks.runs(map, "table")[i] || MarkdownBlocks.fences(map)[i]
    return run ? run.end : i
  }

  // A snippet lands after the caret's block — or on the caret's own line
  // when that line is an empty paragraph: an empty line is the author
  // pointing at the spot. (Never inside a fence, where an empty line is
  // code.) A table ends with Qt's own empty paragraph. Other snippets
  // need an explicit paragraph when nothing follows them.
  function insertSnippet(md, isTable) {
    root.updateInTable()
    if (isTable && root.inTable) {
      var context = root.editContext()
      var position = area.cursorPosition
      root.markdown.toHtml(md, function(html, ok) {
        if (!ok || !root.contextCurrent(context) || !editing.writable || !editing.supports("table")) {
          return
        }
        var before = area.length
        root.atomic(function() {
          area.insert(position, Dialect.documentHtml(html))
          area.cursorPosition = position + area.length - before
        })
        root.focusEditor()
      }, root.documentBase)
      return
    }
    withMarkdown(function(lines, map) {
      var i = Math.min(caretLine(map), lines.length - 1)
      var onEmpty = !MarkdownBlocks.fences(map)[i] && lines[i] === ""
      var at = onEmpty ? i : blockEndLine(map, i)
      var rest = lines.slice(at + 1)
      var atEnd = rest.join("").trim() === ""
      var head = onEmpty ? lines.slice(0, i).concat(md.split("\n"))
                         : lines.slice(0, at + 1).concat([""], md.split("\n"))
      if (atEnd && isTable) {
        replaceDoc(head.join("\n"), -1)
        return
      }
      if (atEnd) {
        replaceDoc(head.concat(["", Dialect.BLANK_PARAGRAPH]).join("\n"), -1,
                   function() { finishLanding(area.length - 1) })
        return
      }
      replaceDoc(head.concat([""], rest).join("\n"), area.cursorPosition)
    })
  }

  // Inverse of blockAt, including a populated paragraph at a table's end.
  function blockStart(block) {
    var starts = QuoteBars.blockSpans(area.getText(0, area.length)).starts
    return starts[Math.max(0, Math.min(block, starts.length - 1))] || 0
  }

  // ── leaving a block: the second Enter ───────────────────────────────
  // Qt's own Enter continues a code block, quote or list with a fresh empty
  // line; Enter again on that empty line leaves the block instead, through
  // the native helper. A host without it takes the Markdown trip:
  // the empty line comes off the block, a blank paragraph lands after it,
  // and its rendering filler is removed so typing starts clean.

  // The caret's block as the dialect sees it: its kind (code line, quote
  // line, list item), whether it is empty, and whether it ends its run —
  // from the native inspector when built, from the document's HTML when not.
  // The block at `pos` is a heading to the reader: Qt's heading tag, or
  // text in a font size (cpp/textedits.h, isHeading).
  function headingAt(pos) {
    if (nativeBlocks.item) {
      return nativeBlocks.item.blocks().some(function(block) {
        return block.position <= pos && pos <= block.end && block.heading
      })
    }
    return /<h[1-6]\b/.test(area.getFormattedText(pos, Math.min(pos + 1, area.length)))
  }

  function blockInfoAt(pos) {
    // The full text once, indexed — never ranged getText, which answers
    // with the whole table for any range touching one (see updateInTable).
    var t = area.getText(0, area.length)
    var kind = "", next = "", start = -1, end = -1
    if (nativeBlocks.item) {
      var bs = nativeBlocks.item.blocks()
      for (var i = 0; i < bs.length; i++) {
        if (pos < bs[i].position || pos > bs[i].end) {
          continue
        }
        start = bs[i].position; end = bs[i].end
        kind = bs[i].list ? "list" : QuoteBars.kindOfBlock(bs[i])
        if (i + 1 < bs.length) {
          next = bs[i + 1].list ? "list" : QuoteBars.kindOfBlock(bs[i + 1])
        }
        break
      }
    } else if (area.length <= 200000) {
      var n = root.blockAt(pos)
      var spans = QuoteBars.blockSpans(t)
      start = spans.starts[n]
      end = spans.ends[n]
      // An empty paragraph immediately after a table has no exported block.
      if (pos > end) {
        return { kind: "", empty: true, last: true }
      }
      var ks = QuoteBars.kinds(area.getFormattedText(0, area.length))
      kind = inListItem(pos) ? "list" : (ks[n] || "")
      if (end < t.length) {
        next = inListItem(end + 1) ? "list" : (ks[n + 1] || "")
      }
    }
    if (start < 0) {
      return null
    }
    var text = t.substring(start, end)
    return { kind: kind, empty: text === "" || text === Dialect.BLANK_PARAGRAPH, last: next !== kind }
  }

  // Code and quotes leave only from their run's last line (an empty line
  // higher up is content); an empty list item leaves from anywhere,
  // splitting the list the way every editor does. A rule leaves from
  // anywhere too: Qt's own Enter would split the empty block and clone the
  // rule format onto the new line — two rules where the user asked for a
  // paragraph.
  function returnLeavesBlock() {
    if (root.readOnly || root.plain || area.selectionStart !== area.selectionEnd) {
      return false
    }
    if (nativeBlocks.item && nativeBlocks.item.leaveEmptyList(area.cursorPosition)) {
      updateInList()
      return true
    }
    if (nativeBlocks.item && nativeBlocks.item.leaveEmptyQuote(area.cursorPosition)) {
      return true
    }
    if (root.tableReturn()) {
      return true
    }
    var b = blockInfoAt(area.cursorPosition)
    if (!b || !b.empty || !b.kind) {
      return false
    }
    if (b.kind !== "list" && b.kind !== "rule" && !b.last) {
      return false
    }
    if (b.kind === "rule") {
      root.stepPastBlock()
    } else {
      root.leaveBlock(b.kind)
    }
    return true
  }

  // Enter in a table's last cell makes an extra line inside the cell (Qt's
  // own behaviour); Enter again on that empty line takes it out and starts
  // a new row, caret in its first cell. That empty line is the one block
  // bounded by a paragraph separator and the table's end character.
  function tableReturn() {
    if (root.fixedTableStructure) {
      return false
    }
    if (nativeBlocks.item) {
      var target = nativeBlocks.item.appendTableRow(area.cursorPosition)
      if (target < 0) {
        return false
      }
      area.cursorPosition = target
      return true
    }
    // The caret's block, bounded by a paragraph separator and the table's
    // end, holding nothing or only a filler space (an empty cell's, pushed
    // down by typing before it). Read the full text and index it: a ranged
    // getText touching a table answers with the whole table (updateInTable).
    var pos = area.cursorPosition
    if (pos <= 0 || pos >= area.length) {
      return false
    }
    var t = area.getText(0, area.length)
    var sep = function(c) { return c === 0x2029 || c === 0xFDD0 || c === 0xFDD1 }
    var start = pos, end = pos
    while (start > 0 && !sep(t.charCodeAt(start - 1))) {
      start--
    }
    while (end < t.length && !sep(t.charCodeAt(end))) {
      end++
    }
    if (start === 0 || end === t.length) {
      return false
    }
    if (t.charCodeAt(start - 1) !== 0x2029 || t.charCodeAt(end) !== 0xFDD1) {
      return false
    }
    var body = t.substring(start, end)
    if (body !== "" && body !== Dialect.BLANK_PARAGRAPH) {
      return false
    }
    root.leaveTableRow()
    return true
  }

  function leaveTableRow() {
    withMarkdown(function(lines, map) {
      if (MarkdownBlocks.hasHtmlTable(map)) {
        root.statusRequested("Build the native text helper to edit nested table rows and columns")
        return
      }
      // Qt can omit an empty paragraph at a cell's start when exporting
      // HTML. Locate the table by document order, independent of block counts.
      var text = area.getText(0, area.length)
      var before = text.substring(0, area.cursorPosition)
      var index = before.split(root.tableEnd).length - 1
      var table = MarkdownBlocks.tables(map)[index]
      if (!table) {
        return
      }
      var cols = splitRow(lines[table.start]).length
      var cells = []
      for (var k = 0; k < cols; k++) {
        cells.push("")
      }
      var out = lines.slice(0, table.end + 1).concat([joinRow(cells)], lines.slice(table.end + 1))
      // Markdown folds a cell's paragraphs into one. Cell order survives
      // that conversion even when the document's block numbers change.
      var target = before.split(root.cellSep).length - 1
      replaceDoc(out.join("\n"), area.cursorPosition,
                 function() { area.cursorPosition = root.cellStart(target) })
    })
  }

  function leaveBlock(kind) {
    if (kind === "code" && landNatively(function(blocks, position) { return blocks.leaveEmptyCode(position) })) {
      return
    }
    withMarkdown(function(lines, map) {
      var i = caretLine(map)
      var out = lines.slice()
      var target = map.blocks[i]
      if (kind === "code") {
        // the caret's line is the fence's empty last line
        var code = MarkdownBlocks.fences(map)[i]
        if (lines[i] !== "" || !code || code.end !== i + 1) {
          return
        }
        if (code.start === i - 1) {
          // the block's only line: a fence with nothing in it renders as
          // this same empty line, so the line stays, the block with it,
          // and the blank lands after the whole block — Right's landing
          // (stepPastBlock). Taken out, the line's block number went to
          // the blank while the block still rendered under it, and the
          // caret landed back inside the code.
          out.splice(code.end + 1, 0, "", Dialect.BLANK_PARAGRAPH, "")
          target++
        } else {
          // the line comes out, and the blank goes in after the closing
          // fence, taking the block number the line had
          out.splice(i, 1)
          out.splice(code.end, 0, "", Dialect.BLANK_PARAGRAPH, "")
        }
      } else if (kind === "list" || kind === "quote") {
        out.splice(i, 1, "", Dialect.BLANK_PARAGRAPH, "")
      }
      landOn(out, target)
    })
  }

  // ── stepping past a block ───────────────────────────────────────────
  // A rule holds no characters, and a code block's last line has nothing
  // behind it: the caret can stand on either but never after them. This
  // lands a blank paragraph after the caret's whole block — a rule, or a
  // fence from its opening to its closing line (blockEndLine) — and the
  // caret takes it, the way the second Enter leaves a block. The block
  // itself stays exactly as it was.
  function stepPastBlock(seed) {
    if (landNatively(function(blocks, position) { return blocks.stepPastBlock(position, seed || "") })) {
      return
    }
    withMarkdown(function(lines, map) {
      var end = blockEndLine(map, caretLine(map))
      var out = lines.slice()
      out.splice(end + 1, 0, "", Dialect.BLANK_PARAGRAPH, "")
      landOn(out, lastBlockThrough(map, end) + 1, seed)
    })
  }

  // A landing the native helper makes in place, one undo step: `edit` calls
  // it with the caret and answers the caret's new place, or -1 to leave the
  // landing to the Markdown route, as a host without the helper does.
  function landNatively(edit) {
    if (!nativeBlocks.item) {
      return false
    }
    var caret = -1
    atomic(function() {
      caret = edit(nativeBlocks.item, area.cursorPosition)
    })
    if (caret < 0) {
      return false
    }
    area.cursorPosition = caret
    return true
  }

  function insertRule() {
    return landNatively(function(blocks, position) { return blocks.insertRule(position) })
  }

  function insertEmptyTable() {
    return landNatively(function(blocks, position) { return blocks.insertTable(position) })
  }

  function landOn(out, target, seed) {
    replaceDoc(out.join("\n"), area.cursorPosition, function() {
      finishLanding(blockStart(target), seed)
    })
  }

  // The filler keeps the landing paragraph alive through the HTML import.
  // Once it exists, remove the filler: leaving it selected lets another
  // Right press walk past it and adds a space to whatever the user types.
  // A seed — typing on a rule — replaces it with literal text instead.
  // Called inside the document replacement's undo transaction.
  function finishLanding(from, seed) {
    var filler = area.getText(0, area.length).charAt(from) === Dialect.BLANK_PARAGRAPH
    var to = from + (filler ? 1 : 0)
    if (seed) {
      // Insert first to keep the landing paragraph's format.
      area.insert(to, seed.replace(/&/g, "&amp;").replace(/</g, "&lt;"))
    }
    if (filler) {
      area.remove(from, to)
    }
    area.cursorPosition = Math.min(from + (seed ? seed.length : 0), area.length)
  }

  // ── tables ──────────────────────────────────────────────────────────
  function splitRow(line) {
    var t = line.trim()
    if (t.charAt(0) === "|") {
      t = t.substring(1)
    }
    if (t.charAt(t.length - 1) === "|") {
      t = t.substring(0, t.length - 1)
    }
    // no regex lookbehind in the QML engine: protect escaped pipes by hand
    return t.split("\\|").join("\u0001").split("|").map(function(c) { return c.split("\u0001").join("\\|") })
  }
  function joinRow(cells) { return "| " + cells.map(function(c) { return c.trim() }).join(" | ") + " |" }

  // The start of a cell, numbered across all tables in document order.
  function cellStart(cell) {
    var text = area.getText(0, area.length), start = -1
    for (var i = 0; i <= cell; i++) {
      start = text.indexOf(root.cellSep, start + 1)
      if (start < 0) {
        return area.length
      }
    }
    return start + 1
  }

  // The caret's cell, counted from the table's leading cell separator.
  function caretCell() {
    var t = area.getText(0, area.length), caret = area.cursorPosition
    var prev = Math.max(t.lastIndexOf(root.sep, caret - 1), t.lastIndexOf(root.tableEnd, caret - 1))
    var start = t.indexOf(root.cellSep, prev + 1)
    if (start < 0 || start > caret) {
      return -1
    }
    var n = -1                                   // the leading separator is not a cell
    for (var i = start; i < caret; i++) {
      if (t.charAt(i) === root.cellSep) {
        n++
      }
    }
    return Math.max(0, n)
  }

  // ── stepping past a trap: Right at the note's very end ──────────────
  // Some shapes trap the caret at the end of a note, each for its own Qt
  // reason, and one gesture frees it from all of them: a rule and a code
  // block, which the caret can stand on but never after (stepPastBlock),
  // and inline code, whose typing format clings past its last character
  // (escapeInlineCode). Anywhere else Right already escapes — onto the next
  // character, or onto the next block. This dispatcher is the one thing the
  // key handler asks; a new trap adds its escape here, not another branch
  // in the handler.
  function escapeForward() {
    if (root.readOnly || root.plain) {
      return false
    }
    if (area.selectionStart !== area.selectionEnd) {
      return false
    }
    var pos = area.cursorPosition
    if (pos < area.length) {
      return false  // something follows; Qt's own Right serves
    }
    var b = blockInfoAt(pos)
    if (b && (b.kind === "rule" || b.kind === "code")) {
      stepPastBlock()
      return true
    }
    return escapeInlineCode(pos)
  }

  // Typing with the caret on a rule would draw the text over the ruler
  // itself — Qt's block takes characters, the eye says it must not. The
  // keystroke becomes the first character of a fresh paragraph after the
  // rule instead, through the same trip Enter and Right take. The two
  // one-character reads keep the common case cheap: only a caret sitting
  // in an *empty* block goes on to the full block lookup.
  function typeLeavesRule(text) {
    if (root.readOnly || root.plain) {
      return false
    }
    if (area.selectionStart !== area.selectionEnd) {
      return false
    }
    if (!text) {
      return false
    }
    var c = text.charCodeAt(0)
    if (c < 0x20 || c === 0x7f) {
      return false  // backspace, delete and friends ride event.text too
    }
    var pos = area.cursorPosition
    if (!atBlockStart(pos)) {
      return false
    }
    if (pos < area.length && area.getText(pos, pos + 1) !== root.sep) {
      return false
    }
    var b = blockInfoAt(pos)
    if (!b || b.kind !== "rule") {
      return false
    }
    stepPastBlock(text)
    return true
  }

  // Qt takes the typing format from the character before the caret, so
  // inline code that ends the note traps it: there is no character to
  // arrow past, and everything typed next would come out mono on the chip.
  // So at the note's very end Right steps out instead: one plain-format
  // space goes in after the code and the caret lands beyond it, typing in
  // the body style. The space is the one the next word would want anyway;
  // left unused at the line's end, the round trips drop it (Qt swallows a
  // paragraph's trailing space — which is also why the insert needs
  // white-space:pre to survive at all; measured on 6.11). A second Right
  // is refused by the mono test: the character before the caret is now
  // the plain space itself. A code block's lines are mono too, and must
  // stay all-mono or the block stops being one (reader) — escapeForward
  // has stepped past one before it gets here, so the mono here is inline.
  function escapeInlineCode(pos) {
    if (pos === 0 || !Dialect.hasMonoFamily(area.getFormattedText(pos - 1, pos))) {
      return false
    }
    area.insert(pos, '<span style="white-space:pre;"> </span>')
    area.cursorPosition = area.length
    return true
  }

  function cursorPosition() { return area.cursorPosition }
  // Where the reader is: the caret, and how far the note is scrolled. A
  // reload in place puts both back (services/notes/NoteSession.qml, load)
  // — the caret alone would scroll the view to itself, and it sits where
  // the last typing left it, often the bottom, while the reader may be at
  // the top.
  function viewState() { return { cursor: area.cursorPosition, scroll: flick.contentY } }
  function restoreViewState(state) {
    area.cursorPosition = Math.max(0, Math.min(state.cursor, area.length))
    // Within the note's extent: a reload can have made it shorter.
    flick.contentY = Math.max(0, Math.min(state.scroll, flick.contentHeight - flick.height))
  }
  function setCursorPosition(pos) { area.cursorPosition = Math.max(0, Math.min(pos, area.length)) }
  function focusTitle() { titleField.forceActiveFocus() }

  // Counted here, where the text lives; the host's view bar shows it.
  readonly property int wordCount: {
    var t = area.getText(0, area.length).replace(/[\u2029\uFDD0\uFDD1]/g, " ").trim()
    return t ? t.split(/\s+/).length : 0
  }

  // The registry the tools' keys and labels come from (services/shortcuts).
  required property var keybindings

  readonly property alias tools: toolRegistry
  property alias toolDirectory: toolRegistry.directory
  property alias toolContributions: toolRegistry.contributions
  property alias toolbarLayout: toolRegistry.layout
  readonly property real toolbarHeight: toolStrip.height
  readonly property real toolbarRowHeight: toolStrip.rowHeight
  property string modifiedText: ""

  Editing.EditorApi {
    id: editing
    host: root
    textArea: area
  }

  Editing.ToolRegistry {
    id: toolRegistry
    editor: editing
    keybindings: root.keybindings
  }

  function tool(id) {
    return toolRegistry.execute(id)
  }

  Editing.ToolBar {
    id: toolStrip
    width: parent.width
    registry: toolRegistry
    background: root.background
    // Keep this row aligned with the sidebar header when tools are unavailable.
    toolsVisible: root.toolsVisible
  }

  Rectangle {
    anchors.fill: parent
    color: root.background
    z: -1
  }

  // ---- the note's sheet: the margins its page keeps, and where a notice,
  // a provider's own view or a conflict review shows. No frame around it
  // and no rule beside it — a box drawn around a page is one line too many.
  Column {
    id: sheet
    visible: (root.hasNote || root.showingNotice) && !root.showingSkeleton
    anchors.top: toolStrip.bottom
    anchors.bottom: parent.bottom
    anchors.left: parent.left
    anchors.right: parent.right
    anchors.topMargin: Style.space(12)
    anchors.bottomMargin: Style.spacing.panelPadding
    anchors.leftMargin: Math.max(Style.spacing.panelPadding, Math.min(Style.space(72), root.width * 0.064))
    anchors.rightMargin: anchors.leftMargin
    // Shared spacing between a notice's title and what it says.
    spacing: Style.spacing.xxxl

    // A notice's title. A note's own title is on its page, below, and
    // scrolls with it.
    Text {
      textFormat: Text.PlainText
      visible: root.showingNotice
      width: parent.width
      text: root.noticeTitle
      color: root.foreground
      font.family: root.fontFamily
      font.pixelSize: root.titleSize
      elide: Text.ElideRight
    }

      Loader {
        id: customLoader
        visible: root.customView !== null
        width: parent.width
        height: visible ? parent.height - y : 0
        sourceComponent: root.customView
        onLoaded: {
          for (var k in root.customViewProps) {
            if (item.hasOwnProperty(k)) {
              item[k] = root.customViewProps[k]
            }
          }
        }
      }

      // Kept while a notice covers it, so the choices made so far survive.
      Loader {
        id: conflictLoader
        active: root.conflictReview !== null
        visible: active && !root.noticeShown
        width: parent.width
        height: visible ? parent.height - y : 0
        sourceComponent: conflictView
        onLoaded: {
          for (var k in root.conflictReview) {
            if (item.hasOwnProperty(k)) {
              item[k] = root.conflictReview[k]
            }
          }
        }
      }

      Column {
        visible: root.noticeShown && root.customView === null
        width: parent.width
        spacing: Style.spacing.lg
        leftPadding: Style.spacing.md
        topPadding: Style.spacing.md

        Text {
          textFormat: Text.PlainText
          width: parent.width - Style.spacing.md * 2
          text: root.noticeText
          color: root.foreground
          font.family: root.fontFamily
          font.pixelSize: Style.font.body
          wrapMode: Text.Wrap
          lineHeight: 1.25
        }

        Text {
          textFormat: Text.PlainText
          visible: root.noticeCode.length > 0
          text: root.noticeCode
          // Accent as ink — anchored to the foreground so it reads on the
          // theme's background either way round (see NoteList.accentInk).
          color: Qt.tint(root.foreground, Util.alpha(root.accent, 0.6))
          font.family: root.fontFamily
          font.pixelSize: Style.font.displayLarge
          font.letterSpacing: 4
        }

        Row {
          spacing: Style.spacing.sm
          Repeater {
            model: root.noticeActions
            Button {
              required property var modelData
              text: modelData.label
              iconText: modelData.icon || ""
              bordered: true
              foreground: root.foreground
              accent: root.accent
              fontFamily: root.fontFamily
              onClicked: if (typeof modelData.action === "function") {
                modelData.action()
              }
            }
          }
        }
      }
  }

  // The note's page — date, title and body — scrolls in the whole panel
  // under the toolbar, keeping the sheet's margins as its own padding: the
  // wheel turns it anywhere in the panel, and the text runs up to the
  // toolbar's edge.
  Flickable {
    id: flick
    visible: root.hasNote && !root.showingNotice && !root.showingSkeleton
    anchors.top: toolStrip.bottom
    anchors.bottom: parent.bottom
    anchors.left: parent.left
    anchors.right: parent.right
    clip: true
    contentWidth: width
    contentHeight: page.height
    boundsBehavior: Flickable.StopAtBounds

    // The wheel keeps the one scroll feel every list has; the bar adds a
    // thumb to drag through a long note.
    ListWheel { flick: flick }
    QQC.ScrollBar.vertical: QQC.ScrollBar {
      objectName: "noteScrollBar"
      // Set just beside the sheet, the height of the panel the page
      // scrolls in, so the thumb never lies over the note's text or code
      // slabs.
      parent: root
      x: sheet.x + sheet.width + Style.spacing.xs
      y: flick.y
      height: flick.height
      // Shown exactly while the note is longer than its frame.
      policy: QQC.ScrollBar.AlwaysOn
      visible: flick.visible && size < 1

      // Outside the Flickable the wheel no longer reaches its handler.
      ListWheel { flick: flick }
    }

    // Keeps `r` — the caret, or the title — in view. On the body's first
    // line the page's top is shown instead, with the date and the title
    // above the line: pinned to the frame's top edge, the line would hide
    // them, and no key brings them back.
    function ensureVisible(r) {
      var firstLine = r.y < body.y + r.height
      if (firstLine && r.y + r.height <= height) {
        contentY = 0
      } else if (contentY >= r.y) {
        contentY = r.y
      } else if (contentY + height <= r.y + r.height) {
        contentY = r.y + r.height - height
      }
    }

    // The page: the date, the title and the body scroll as one. Each sits
    // under the one before it by its own y, not in a Column: a positioner
    // lays its children out in a later pass, and the page's height — the
    // Flickable's content height, which shows and hides the scrollbar —
    // would lag a frame behind the text.
    Item {
      id: page
      x: sheet.anchors.leftMargin
      width: sheet.width
      height: body.y + body.height + page.bottomPadding
      readonly property real topPadding: sheet.anchors.topMargin
      readonly property real bottomPadding: sheet.anchors.bottomMargin
      // Shared spacing between the date, title and document.
      readonly property real spacing: Style.spacing.xxxl
      // Where the part after `part` starts: under it, or in its place when
      // it is not shown.
      function under(part) {
        return part.visible ? part.y + part.height + page.spacing : part.y
      }

      Text {
        id: modifiedLine
        visible: root.hasNote && root.modifiedText.length > 0
        y: page.topPadding
        width: parent.width
        horizontalAlignment: Text.AlignRight
        text: root.modifiedText
        textFormat: Text.PlainText
        color: Style.secondaryText(root.foreground, 0.45)
        font.family: root.fontFamily
        font.pixelSize: Style.font.bodySmall
      }

      TextField {
        id: titleField
        objectName: "noteTitle"
        y: page.under(modifiedLine)
        width: parent.width
        // Sticky Notes have no separate title (subject = first line).
        visible: root.hasTitle
        enabled: root.hasNote && !root.readOnly
        placeholderText: "Untitled"
        foreground: root.foreground
        accent: root.accent
        font.family: root.noteFontFamily
        font.pixelSize: root.titleSize
        font.bold: true
        horizontalPadding: Style.spacing.xs
        verticalPadding: 0
        // A title is a title: no box around it. The padding still comes off
        // the spec the field would have drawn, so nothing shifts.
        background: null
        onTextEdited: root.edited()
        // Focused from below (focusTitle), the title scrolls into view as
        // the caret does.
        onActiveFocusChanged: {
          if (activeFocus) {
            flick.ensureVisible(mapToItem(flick.contentItem, 0, 0, width, height))
          }
        }
        Keys.priority: Keys.BeforeItem
        Keys.onPressed: function(event) { root.shortcut(event) }
        Keys.onReturnPressed: root.focusBody()
        Keys.onEnterPressed: root.focusBody()
        Keys.onDownPressed: root.focusBody()
      }

      // The body: the code slabs behind the editor, and the editor, which
      // carries everything else it draws. Both start at the body's top,
      // so a slab's place is the editor's own coordinates.
      Item {
        id: body
        y: page.under(titleField)
        width: parent.width
        height: area.height

        // The code slabs, painted behind the editor so the text sits on
        // them; the bars above it live at the bottom of the TextEdit.
        Repeater {
          model: root.codeSlabs
          Rectangle {
            required property var modelData
            x: modelData.x
            y: modelData.y
            width: modelData.width
            height: modelData.height
            radius: 6
            color: root.codeSlabColour
          }
        }

        TextEdit {
          id: area
          objectName: "noteBody"
          width: body.width
          // Fill the frame below the title, so a click anywhere in the
          // empty area focuses the editor and a short note does not scroll.
          height: Math.max(implicitHeight, flick.height - body.y - page.bottomPadding)
          leftPadding: Style.spacing.xs
          rightPadding: Style.spacing.xs
          // Room for the code slab's vertical overhang (slabGeometry): a
          // block at either end of the note would otherwise push the slab's
          // rounded corners past the content edge, where the Flickable's
          // clip squares them off.
          topPadding: 8
          bottomPadding: 8
          // Applied by hand, never bound: see applyReadOnly.
          readOnly: true
          color: root.foreground
          selectionColor: Style.selectionFill
          selectedTextColor: Colors.token("editor.selectionForeground")
          // Rich text in, rich text out. Markdown cannot hold a highlight,
          // an empty paragraph or an indent, so the document keeps HTML and
          // services/markdown converts at both ends.
          textFormat: root.plain ? TextEdit.PlainText : TextEdit.RichText
          // Relative image links (a local note's `.assets/…`) resolve
          // against the note's own folder; without one, the default.
          baseUrl: root.documentBase
                   ? "file://" + encodeURI(root.documentBase).replace(/#/g, "%23").replace(/\?/g, "%3F") + "/"
                   : Qt.resolvedUrl(".")
          font.family: root.noteFontFamily
          font.pixelSize: root.bodyFontSize
          wrapMode: TextEdit.Wrap
          selectByMouse: true
          // Tool panels take focus while acting on this selection.
          persistentSelection: true
          // Native detection handles raw URLs and explicit links together.
          // Qt's activation remains available when the module is absent.
          onLinkActivated: function(link) {
            if (!nativeBlocks.item) {
              root.openLink(link)
            }
          }
          HoverHandler {
            id: linkHover
            cursorShape: root.hoveredLink ? Qt.PointingHandCursor : Qt.IBeamCursor
          }
          TapHandler {
            enabled: !!nativeBlocks.item && root.hasNote && !root.showingNotice
            acceptedButtons: Qt.LeftButton
            acceptedModifiers: Qt.NoModifier
            // Observe taps without taking text-selection drags from TextEdit.
            gesturePolicy: TapHandler.DragThreshold
            onTapped: function(eventPoint) {
              var href = root.linkAt(eventPoint.position.x, eventPoint.position.y)
              if (href) {
                root.openLink(href)
              }
            }
          }
          Keys.priority: Keys.BeforeItem
          Keys.onPressed: function(event) {
            root.shortcut(event)
            if (event.accepted) {
              return
            }
            if (event.matches(StandardKey.Undo)) {
              root.undo()
              event.accepted = true
              return
            }
            if (event.matches(StandardKey.Redo) || Stroke.redoes(event)) {
              root.redo()
              event.accepted = true
              return
            }
            if (root.plain) {
              return
            }
            if ((event.key === Qt.Key_Tab || event.key === Qt.Key_Backtab)
                && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier))) {
              var tabBlock = root.blockInfoAt(area.cursorPosition)
              if (tabBlock && tabBlock.kind === "list") {
                var backwards = event.key === Qt.Key_Backtab || (event.modifiers & Qt.ShiftModifier)
                root.tools.execute(backwards ? "outdent" : "indent")
                event.accepted = true
                return
              }
            }
            if (event.key === Qt.Key_Backspace && event.modifiers === Qt.NoModifier
                && (root.undoTypedList() || root.deleteListMarker() || root.deleteQuoteMarker()
                    || root.deletePreviousTable())) {
              event.accepted = true
              return
            }
            if (event.key === Qt.Key_Delete && event.modifiers === Qt.NoModifier
                && root.deleteParagraphBoundary()) {
              event.accepted = true
              return
            }
            if (event.key === Qt.Key_Right
                && !(event.modifiers & (Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier))
                && root.escapeForward()) {
              event.accepted = true
              return
            }
            if (event.text.length > 0
                && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier))
                && root.typeLeavesRule(event.text)) {
              event.accepted = true
              return
            }
            if (event.key === Qt.Key_Space && event.modifiers === Qt.NoModifier && root.typeStartsList()) {
              event.accepted = true
              return
            }
            if (event.text.length > 0 && event.text.charCodeAt(0) >= 32
                && !(event.modifiers & (Qt.ControlModifier | Qt.AltModifier))
                && editing.typePending(event.text)) {
              event.accepted = true
              return
            }
            if (event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter) {
              return
            }
            // A heading is one line in Markdown, so it holds no line break:
            // Shift+Enter in one starts the next line, as Enter does.
            if (event.modifiers === Qt.ShiftModifier && root.headingAt(area.cursorPosition)) {
              atomic(function() {
                area.cursorSelection.text = "\n"
              })
              event.accepted = true
              return
            }
            if (!(event.modifiers & (Qt.ControlModifier | Qt.ShiftModifier | Qt.AltModifier))
                && root.returnLeavesBlock()) {
              event.accepted = true
              return
            }
            root.beforeReturn()
          }
          onCursorRectangleChanged: flick.ensureVisible(mapToItem(flick.contentItem, cursorRectangle))
          onWidthChanged: root.scheduleDecorations()
          onImplicitHeightChanged: root.scheduleDecorations()
          onTextChanged: {
            if (root.normalizing) {
              return
            }
            if (nativeBlocks.item && root.lastContentRevision === nativeBlocks.item.contentRevision) {
              return
            }
            root.normalizeNow()
            if (nativeBlocks.item) {
              root.lastContentRevision = nativeBlocks.item.contentRevision
            }
            root.scheduleDecorations()
            // Qt can refresh rich text after an embedded resource loads.
            // A read-only page cannot have an authored edit in that refresh.
            if (root.settingText || root.readOnly) {
              return
            }
            editing.applyPendingToInsertion()
            root.edited()
          }
          // A caret move that isn't the result of typing ends the pending
          // style. While typing, cursorPositionChanged fires before
          // textChanged, so a move that matches the grown length is typing.
          onCursorPositionChanged: {
            root.scheduleInTable()
            if (!editing.pending || editing.applying) {
              return
            }
            var byTyping = cursorPosition === editing.pendingCursor + (length - editing.pendingLen)
            if (cursorPosition !== editing.pendingCursor && !byTyping) {
              editing.clearPending()
            }
          }

          // The quote bars, drawn in the quotes' left margin — children of
          // the editor, so they scroll with it and share its coordinates.
          Repeater {
            model: root.quoteBars
            Rectangle {
              required property var modelData
              x: modelData.x
              y: modelData.y
              width: 4
              height: modelData.height
              color: root.quoteBarColour
            }
          }

          // The checkboxes, drawn over Qt's own ☐/☒ marker glyphs
          // (markerMetrics has the cell). Decoration only, and deliberately
          // without handlers: the click falls through to Qt's marker
          // underneath, which toggles the real state and comes back through
          // textChanged to repaint this.
          Repeater {
            model: root.checkBoxes
            Item {
              id: checkItem
              required property var modelData
              readonly property real glyphWidth: markerMetrics.advanceWidth(modelData.checked ? "☒" : "☐")
              // A little under an em: taller than the capitals, short of the
              // line's full height, which is the proportion a task box keeps
              // beside its text in GitHub or Notion. The cover below stays
              // the whole cell, so Qt's glyph never shows around it.
              readonly property int side: Math.round(area.font.pixelSize * 0.9)
              x: modelData.x - markerMetrics.advanceWidth(" ") - glyphWidth - 1
              y: modelData.y
              width: glyphWidth + 2
              height: Math.ceil(markerMetrics.height)

              Rectangle { anchors.fill: parent; color: root.background }

              Rectangle {
                id: face
                // Right edge on the glyph's own, not centred in the cell: a
                // face wider than the glyph would otherwise lean into the
                // one-space gap Qt lays before the text, and that gap is
                // the air that keeps the box off its words.
                x: parent.width - width - 1
                anchors.verticalCenter: parent.verticalCenter
                width: checkItem.side
                height: checkItem.side
                radius: Math.max(3, Math.round(checkItem.side * 0.3))
                color: checkItem.modelData.checked ? root.accent : "transparent"
                border.color: checkItem.modelData.checked ? root.accent
                            : Util.alpha(root.foreground, overBox.hovered ? 0.75 : 0.4)
                border.width: checkItem.modelData.checked ? 0 : Math.max(1.2, checkItem.side / 9)
                antialiasing: true

                // The tick: two round-capped arms meeting at the elbow, in
                // the surface colour so it reads as cut out of the accent.
                readonly property real arm: Math.max(1.5, checkItem.side * 0.16)
                Rectangle {
                  visible: checkItem.modelData.checked
                  x: face.width * 0.32 - width / 2
                  y: face.height * 0.625 - height / 2
                  width: face.width * 0.276 + face.arm
                  height: face.arm
                  radius: face.arm / 2
                  rotation: 45
                  antialiasing: true
                  color: root.background
                }
                Rectangle {
                  visible: checkItem.modelData.checked
                  x: face.width * 0.60 - width / 2
                  y: face.height * 0.52 - height / 2
                  width: face.width * 0.538 + face.arm
                  height: face.arm
                  radius: face.arm / 2
                  rotation: -48
                  antialiasing: true
                  color: root.background
                }
              }

              // The pointing hand over the box, where the TextEdit below
              // would show its I-beam; the handler grabs nothing, so the
              // click still falls through to Qt's marker.
              HoverHandler { id: overBox; cursorShape: Qt.PointingHandCursor }
            }
          }

          Repeater {
            id: audioPlayers
            objectName: "audioObjects"
            model: audioModel
            delegate: AudioPlayer {
              id: audioPlayer
              required property real objectLeft
              required property real objectTop
              required property real objectWidth
              required property real objectHeight
              required audioSource
              required recordingTitle
              objectName: "audioPlayer"
              x: objectLeft
              y: objectTop
              width: Math.max(0, Math.min(objectWidth, area.width - x - area.rightPadding))
              height: objectHeight
              foreground: root.foreground
              backgroundColor: root.background
              accent: root.accent
              playbackAllowed: root.hasNote && !root.loading && !root.showingNotice && root.visible
              fetched: root.audioFetches[audioSource] || null
              onStarted: root.audioStarted(audioPlayer)
              onFetchRequested: root.fetchRecording(String(audioSource), recordingTitle)
              Component.onDestruction: {
                if (root.activeAudioPlayer === audioPlayer) {
                  root.activeAudioPlayer = null
                }
              }
            }
          }

          // The image resize handles: hovering an image reveals a marker on
          // its bottom-right corner; dragging it shows the target size as an
          // outline and applies the width on release (resizeImage). Children
          // of the editor for the same reason the bars are: they scroll with
          // it. Hover passes clicks through, so the caret still lands.
          Repeater {
            model: root.imageBoxes
            Item {
              id: imageBox
              required property var modelData
              x: modelData.x
              y: modelData.y
              width: modelData.width
              height: modelData.height
              property real targetWidth: modelData.width
              readonly property real targetHeight: imageBox.height * imageBox.targetWidth / Math.max(1, imageBox.width)

              HoverHandler { id: overImage }

              Rectangle {                        // the target size, while dragging
                visible: grip.pressed
                width: imageBox.targetWidth
                height: imageBox.targetHeight
                color: "transparent"
                border.color: root.accent
                border.width: 1
                radius: 2
              }

              Rectangle {                        // the marker itself
                x: (grip.pressed ? imageBox.targetWidth : imageBox.width) - width / 2
                y: (grip.pressed ? imageBox.targetHeight : imageBox.height) - height / 2
                width: 10
                height: 10
                radius: 2
                visible: overImage.hovered || grip.containsMouse || grip.pressed
                color: root.accent
                border.color: Util.alpha(root.foreground, 0.6)
                border.width: 1
              }

              MouseArea {
                id: grip
                // The grab area stays on the original corner for the whole
                // drag — a mouse grab follows the cursor anywhere — so the
                // mapping below never chases a moving target.
                x: imageBox.width - 10
                y: imageBox.height - 10
                width: 20
                height: 20
                hoverEnabled: true
                cursorShape: Qt.SizeFDiagCursor
                preventStealing: true
                onPositionChanged: function(mouse) {
                  if (!grip.pressed) {
                    return
                  }
                  var to = grip.mapToItem(imageBox, mouse.x, mouse.y).x
                  imageBox.targetWidth = Math.max(root.minImageWidth,
                    Math.min(to, area.width - imageBox.x - area.rightPadding))
                }
                onReleased: {
                  var w = Math.round(imageBox.targetWidth)
                  if (w !== Math.round(imageBox.width)) {
                    root.resizeImage(imageBox.modelData.position, w)
                  } else {
                    imageBox.targetWidth = imageBox.width
                  }
                }
              }
            }
          }
        }
      }
    }
  }

  NoteSkeleton {
    anchors.fill: sheet
    visible: root.showingSkeleton
    foreground: root.foreground
    titleSize: root.titleSize
    bodyFontSize: root.bodyFontSize
  }

}
