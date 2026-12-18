import QtQuick
import QtTest
import "../services/platform"
import "../design"
import "../ui" as Ui
import "../ui/editing/ToolbarSettings.js" as ToolbarSettings
import "../ui/tools/Diacritics.js" as Diacritics
import "../plugins/org.note-note.calendar/Calendar.js" as Calendar
import "../services/extensions" as Extensions
import "../services/markdown" as Markdown
import "../services/notes" as Notes
import "../services/shortcuts" as Shortcuts

// Real keys and the real converter, in the transition runner's isolated
// offscreen window. Only the editor suites (`suites`, below) open it; the
// core suite and the desktop host check keep it shut.
Window {
  id: test
  // The suite this run covers (tests/transition_selftest.py, --suite).
  property string suite: ""
  readonly property bool runKeys: test.suites.hasOwnProperty(test.suite)
  property var openedLinks: []
  property var statusMessages: []
  property int editSignals: 0
  signal checked(string name, bool ok, string detail)
  signal finished()
  visible: runKeys
  width: 800
  height: 700

  Markdown.Markdown { id: converter }
  FontLoader { id: noteFont; source: "fonts/ia-writer-mono-s/iAWriterMonoS-Regular.ttf" }
  // The clipboard as the editor asks it (services/clipboard/Clipboard.qml):
  // a text and an HTML flavour each case sets, and a picture on offer beside
  // them when a case says so, never taken.
  QtObject {
    id: clip
    property string html: ""
    property string text: ""
    property bool image: false
    function hasImage(done) { done(clip.image, clip.text !== "") }
    function takeImage(done) { done(null) }
    function takeHtml(done) { done(clip.html) }
    function takeText(done) { done(clip.text) }
  }
  Shortcuts.KeybindingRegistry {
    id: editorBindings
    tools: editor.tools.actions
  }
  // The built-in packages, found as the workspace finds them: the calendar
  // tools are the calendar package's.
  Extensions.PluginCatalog { id: plugins }
  Ui.NoteEditor {
    id: editor
    keybindings: editorBindings
    width: parent.width
    height: parent.height - viewBar.height
    hasNote: true
    markdown: converter
    clipboard: clip
    noteFontFamily: noteFont.name
    toolDirectory: Platform.env("NOTE_NOTE_TEST_TOOLS") || Qt.resolvedUrl("../ui/tools")
    toolContributions: plugins.ready ? plugins.tools : null
    onLinkOpenRequested: function(url) { test.openedLinks.push(url) }
    onStatusRequested: function(text) { test.statusMessages.push(text) }
    onEdited: test.editSignals++
  }
  // The editor as a shell installation without the native helper has it: the
  // stand-in inspector is refused at load, as a module of older sources is.
  property var helperlessStatus: []
  Shortcuts.KeybindingRegistry {
    id: helperlessBindings
    tools: helperlessEditor.tools.actions
  }
  Ui.NoteEditor {
    id: helperlessEditor
    keybindings: helperlessBindings
    visible: false
    width: parent.width
    height: parent.height - viewBar.height
    hasNote: true
    markdown: converter
    noteFontFamily: noteFont.name
    inspectorUrl: Qt.resolvedUrl("StaleInspector.qml")
    toolDirectory: Platform.env("NOTE_NOTE_TEST_TOOLS") || Qt.resolvedUrl("../ui/tools")
    onStatusRequested: function(text) { test.helperlessStatus.push(text) }
  }
  Ui.ViewBar {
    id: viewBar
    anchors.bottom: parent.bottom
    width: parent.width
    sourceName: "Local"
    crumb: "Test notebook"
    storage: "links.md"
    statusText: "Saved"
    wordCount: editor.wordCount
    countVisible: true
    hoveredLink: editor.hoveredLink
  }
  TestCase { id: keys; name: "editor keys"; when: false }

  Ui.NoteList {
    id: notebookPreview
    anchors.fill: parent
    visible: false
    activeKey: "custom/test"
    sections: [{ key: "custom/test", name: "Test", count: 2 }]
    footerActions: [
      { provider: "custom", section: "test", path: "create", title: "New Note", icon: "+" },
      { provider: "custom", section: "test", path: "notebook", title: "New notebook", icon: "󱘒", prompt: "Notebook name" },
      { provider: "custom", section: "test", path: "logout", title: "Sign out", icon: "󰍃" }
    ]
    property int created: 0
    property var requested: []
    onNewRequested: created++
    onFooterActionRequested: function(action, value) {
      if (action.path === "create") {
        created++
      }
      requested = requested.concat([action.path + ":" + value])
    }
  }

  function notebookChrome() {
    editor.visible = false
    viewBar.visible = false
    notebookPreview.visible = true
    notebookPreview.model = [
      { kind: "note", path: "a", title: "Older note" },
      { kind: "note", path: "b", title: "Recent note", modified: Date.now() }
    ]
    keys.waitForRendering(notebookPreview)
    keys.wait(50)
    var newNote = keys.findChild(notebookPreview, "footerAction-custom-create")
    var newNotebook = keys.findChild(notebookPreview, "footerAction-custom-notebook")
    var signOut = keys.findChild(notebookPreview, "footerAction-custom-logout")
    var count = keys.findChild(notebookPreview, "notebookHeaderCount")
    var place = function(item) {
      var at = item.mapToItem(notebookPreview, 0, 0)
      return { left: at.x, right: at.x + item.width, top: at.y, bottom: at.y + item.height }
    }
    var a = place(newNote), b = place(newNotebook), c = place(signOut)
    require(a.top === b.top && b.top === c.top && a.bottom === c.bottom && c.bottom <= notebookPreview.headerHeight,
            "header actions do not share the header's row: " + JSON.stringify([a, b, c]))
    require(a.right <= b.left && b.right <= c.left && c.right <= notebookPreview.width - notebookPreview.pagePadding
            && place(count).right <= a.left,
            "header actions are not in order at the right of the note count: " + JSON.stringify([place(count), a, b, c]))
    require(newNote.iconText === "+" && newNote.text === "" && newNote.tooltipText === "New Note"
            && signOut.tooltipText === "Sign out", "header actions are not icons named by their tooltips")
    keys.mouseClick(newNote)
    require(notebookPreview.created === 1, "header did not request a new note")
    keys.mouseClick(newNotebook)
    require(notebookPreview.requested.join(",") === "create:,notebook:",
            "a header action did not reach its provider: " + JSON.stringify(notebookPreview.requested))
    notebookPreview.filtering = true
    require(newNote.visible && newNotebook.visible && signOut.visible, "search hid provider header actions")
    notebookPreview.filtering = false

    // Repeated shorter snapshots retire delegates while row bindings run.
    for (var i = 0; i < 5; i++) {
      notebookPreview.model = [
        { kind: "note", path: "first", title: "First" },
        { kind: "note", path: "last", title: "Last" }
      ]
      keys.wait(10)
      notebookPreview.model = notebookPreview.model.slice(0, 1)
      keys.wait(10)
      notebookPreview.model = []
      keys.wait(10)
    }
    require(notebookPreview.noteCount === 2, "header lost the provider's complete count")
  }

  QtObject {
    id: mergeProvider
    property string name: "OneNote"
    property var saves: []
    function load(path, callback) {
      callback({ title: "Groceries", body: "original\n" })
    }
    function save(path, title, body, callback, options) {
      saves.push({ body: body, callback: callback, options: options })
    }
    function noteEdited(path) {}
  }
  Notes.NoteSession {
    id: mergeSession
    editor: editor
    providerFor: function(path) { return mergeProvider }
    versionFor: function(path) { return "1" }
    report: function(message) {}
  }

  // The editor's read-only flag bound as the host binds it (Workspace.qml),
  // for a scenario that opens its note through `session`: whether the note
  // may change is the session's to say. The next scenario starts with the
  // flag its own again (resetEditor).
  function bindToSession(session) {
    editor.readOnly = Qt.binding(function() {
      return !session.writable
    })
  }

  function mergeSave() {
    keys.tryVerify(function() { return mergeProvider.saves.length > 0 }, 3000)
    require(mergeProvider.saves.length > 0, "conflict action did not request a save")
    return mergeProvider.saves.shift()
  }

  function conflictControl(name) {
    var control = keys.findChild(editor, name)
    require(control !== null, "missing conflict control: " + name)
    return control
  }

  function conflictPanel() {
    var conflict = { id: "first", parts: [
      { id: "body:0", field: "body", base: "original", local: "ours", remote: "theirs" }
    ] }
    bindToSession(mergeSession)
    mergeSession.selectPath("test:merge")
    keys.tryVerify(function() { return !mergeSession.loadingNote }, 3000)
    editor.restoreDocument({ title: "Groceries", body: "<p>ours</p>", base: "" })
    mergeSession.onEdited()
    mergeSession.flushSave()
    mergeSave().callback({ error: "conflict", conflict: conflict })
    keys.wait(50)
    var panel = conflictControl("mergeConflict")
    require(panel.conflict.id === "first", "editor opened the conflict without its data")
    ;["base", "local", "remote"].forEach(function(side) {
      var passage = conflictControl("conflict-body:0-" + side)
      require(passage.text === conflict.parts[0][side] && passage.width > 0 && passage.height > 0,
              side + " passage is not displayed")
    })
    require(!conflictControl("resolveConflict").enabled, "save enabled before making a choice")
    keys.mouseClick(conflictControl("continueEditing"))
    require(!editor.showingNotice && !editor.readOnly && mergeSession.dirty && editor.plainText() === "ours",
            "Continue editing did not return to the retained draft")

    mergeSession.flushSave()
    mergeSave().callback({ error: "conflict", conflict: conflict })
    keys.wait(50)
    keys.mouseClick(conflictControl("retryMerge"))
    var retry = mergeSave()
    require(!retry.options.resolution && retry.body.trim() === "ours", "retry used a resolution or lost the draft")
    retry.callback({ error: "conflict", conflict: conflict })
    keys.wait(50)
    keys.mouseClick(conflictControl("choose-body:0-both"))
    require(conflictControl("resolveConflict").enabled, "choosing a version did not enable save")

    var latest = { id: "latest", parts: [
      { id: "body:0", field: "body", base: "original", local: "ours", remote: "latest remote" }
    ] }
    mergeSession.showConflict("test:merge", latest)
    keys.wait(50)
    require(conflictControl("mergeConflict").conflict.id === "latest" &&
            conflictControl("conflict-body:0-remote").text === "latest remote" &&
            !conflictControl("resolveConflict").enabled,
            "reopening the same view retained stale content or choices")
    keys.mouseClick(conflictControl("choose-body:0-both"))
    keys.mouseClick(conflictControl("resolveConflict"))
    var resolved = mergeSave()
    require(resolved.options.resolution.id === "latest" &&
            resolved.options.resolution.choices["body:0"] === "both", "save did not submit the displayed resolution")
    resolved.callback({})
    require(!editor.showingNotice && !editor.readOnly && !mergeSession.dirty && !mergeSession.busy,
            "resolved save did not release the conflict")
  }

  // The review is the session's own (review finding #13). The workspace
  // clears notices whenever it opens, also after refusing to close over a
  // conflicted draft, and accounts and providers clear theirs: none of that
  // may take the review away and leave its note read-only with no way out.
  function conflictReviewStays() {
    var conflict = { id: "kept", parts: [
      { id: "body:0", field: "body", base: "original", local: "ours", remote: "theirs" }
    ] }
    bindToSession(mergeSession)
    mergeSession.selectPath("test:kept")
    keys.tryVerify(function() { return !mergeSession.loadingNote }, 3000)
    editor.restoreDocument({ title: "Groceries", body: "<p>ours</p>", base: "" })
    mergeSession.onEdited()
    mergeSession.flushSave()
    mergeSave().callback({ error: "conflict", conflict: conflict })
    keys.wait(50)
    keys.mouseClick(conflictControl("choose-body:0-both"))
    editor.clearNotice()
    keys.wait(50)
    require(conflictControl("mergeConflict").visible && editor.readOnly,
            "clearing the notices took the review away from its read-only note")
    var notice = editor.showNotice("Signed in", "Fetching your notes…", "", [])
    keys.wait(50)
    require(!conflictControl("mergeConflict").visible && editor.noticeTitle === "Signed in" && editor.readOnly,
            "a notice did not stand over the review")
    editor.clearNotice(notice)
    keys.wait(50)
    require(conflictControl("mergeConflict").visible && conflictControl("resolveConflict").enabled,
            "the review did not come back, choices and all, once the notice over it cleared")

    mergeSession.selectPath("test:elsewhere")
    keys.tryVerify(function() { return !mergeSession.loadingNote }, 3000)
    require(!editor.showingNotice && !editor.readOnly, "another note opened under the review, or read-only")
    mergeSession.selectPath("test:kept")
    keys.wait(50)
    require(conflictControl("mergeConflict").visible && editor.readOnly && editor.plainText() === "ours",
            "returning to the conflicted note did not reopen its review")
    keys.mouseClick(conflictControl("continueEditing"))
    require(!editor.showingNotice && !editor.readOnly && mergeSession.dirty,
            "Continue editing did not give the draft back")
    mergeSession.flushSave()
    mergeSave().callback({})
    require(!mergeSession.dirty && !mergeSession.busy, "the draft was not saved after the review")
  }

  QtObject {
    id: quietProvider
    property var saves: []
    function load(path, callback) {
      callback({ title: "Groceries", body: "Milk and **bread**\n\n- [ ] eggs\n" })
    }
    function save(path, title, body, callback, options) {
      saves.push(callback)
    }
    function noteEdited(path) {}
  }
  Notes.NoteSession {
    id: quietSession
    editor: editor
    providerFor: function(path) { return quietProvider }
    versionFor: function(path) { return "1" }
    report: function(message) {}
  }

  // Asks the session to save what the keys left, as the host does after an
  // edit, and lands the save if one starts; answers whether one did.
  function quietSave() {
    quietSession.onEdited()
    quietSession.flushSave()
    if (!quietSession.busy) {
      return false
    }
    keys.tryVerify(function() { return quietProvider.saves.length > 0 }, 3000)
    require(quietProvider.saves.length > 0, "a save started and never reached the provider")
    quietProvider.saves.shift()({})
    return true
  }

  // Typing and taking it back sends nothing (NoteSession.stored): the
  // editor's document is exactly the one its provider holds — as loaded, or
  // as the last save left it. OneNote's requests are rationed.
  function unchangedNoteUnsent() {
    quietProvider.saves = []
    bindToSession(quietSession)
    quietSession.selectPath("test:quiet")
    keys.tryVerify(function() { return !quietSession.loadingNote }, 3000)
    editor.focusEditor()
    ;[4, 11].forEach(function(caret) {
      editor.setCursorPosition(caret)
      keys.keyClick(Qt.Key_Space)
      keys.keyClick(Qt.Key_Backspace)
    })
    editor.focusTitle()
    keys.keyClick(Qt.Key_S)
    keys.keyClick(Qt.Key_Backspace)
    require(!quietSave() && !quietSession.dirty && !quietSession.busy,
            "a note typed into and taken back to its loaded text was saved")
    editor.focusEditor()
    keys.keyClick(Qt.Key_Space)
    require(quietSave(), "a real edit was not saved")
    keys.keyClick(Qt.Key_X)
    keys.keyClick(Qt.Key_Backspace)
    require(!quietSave() && !quietSession.dirty, "a note taken back to its last save was saved again")
    keys.keyClick(Qt.Key_Backspace)
    require(quietSave(), "taking back a saved edit was not saved")
    quietSession.selectPath("")
  }

  function require(ok, message) {
    if (!ok) {
      throw new Error(message)
    }
  }

  function load(data) {
    var ready = false, rendered = false
    if (data.html) {
      editor.restoreDocument({ title: "", body: data.html, base: "" })
      ready = true
      rendered = true
    } else {
      converter.toHtml(data.source, function(html, ok) {
        editor.restoreDocument({ title: "", body: html, base: "" })
        rendered = ok
        ready = true
      })
    }
    keys.tryVerify(function() { return ready }, 3000)
    require(rendered, "fixture did not render")
    editor.focusEditor()
  }

  function read() {
    var result = null
    converter.toMarkdown(editor.documentHtml(), function(markdown, map) {
      result = { markdown: markdown, map: map }
    })
    keys.tryVerify(function() { return result !== null }, 3000)
    require(result.map.ok, "document did not convert")
    return result.markdown
  }

  function tableEnd(text, index) {
    var end = -1
    for (var i = 0; i <= index; i++) {
      end = text.indexOf("\uFDD1", end + 1)
    }
    return end
  }

  function tableTypingHistory() {
    var body = keys.findChild(editor, "noteBody")
    var table = "| A | B |\n|---|---|\n| one | two |\n"
    var sources = [
      table,
      "Before\n\n" + table,
      "| A | B |\n|---|---|\n|  |  |\n",
      table + "\n" + table,
      "<table><tr><td><table><tr><td>inner</td></tr></table></td><td>cell</td></tr></table>\n"
    ]
    for (var source of sources) {
      for (var api of [false, true]) {
        for (var key of [Qt.Key_X, Qt.Key_Backspace, Qt.Key_Delete]) {
          // Notes are held read-only until loading finishes. Any setup
          // left until the first keystroke becomes part of user history.
          editor.readOnly = true
          var editsBefore = test.editSignals
          load({ source: source + "\nFirst line\n\nSecond line\n\nLast line\n" })
          editor.readOnly = false
          require(test.editSignals === editsBefore, "loading a table reported a user edit")
          require(!body.canUndo && !body.canRedo, "loading a table created an undo step")
          var original = editor.documentHtml()
          var position = editor.plainText().indexOf("Second line") + 6
          // Undoing forward Delete leaves Qt's caret after the restored
          // character; typing and Backspace return to the original position.
          var undoCaret = position + (key === Qt.Key_Delete ? 1 : 0)
          editor.setCursorPosition(position)
          keys.keyClick(key)
          var edited = editor.documentHtml(), caret = editor.cursorPosition()
          require(edited !== original, "keystroke did not edit text below the table")
          for (var i = 0; i < 2; i++) {
            if (api) {
              editor.undo()
            } else {
              keys.keyClick(Qt.Key_Z, Qt.ControlModifier)
            }
            require(editor.cursorPosition() === undoCaret,
                    "undo moved the caret from " + undoCaret + " to " + editor.cursorPosition())
            require(editor.documentHtml() === original, "one undo did not restore the text below the table")
            require(!body.canUndo, "table setup left an extra undo step")
            if (api) {
              editor.redo()
            } else {
              keys.keyClick(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
            }
            require(editor.cursorPosition() === caret, "redo moved the caret away from the edit")
            require(editor.documentHtml() === edited, "redo did not restore the text below the table")
            require(!body.canRedo, "redo did not consume the complete edit")
          }
        }
      }
    }
  }

  function cells() { return editor.plainText().split("\uFDD0").length - 1 }

  function addRow(data) {
    load(data)
    var originalCells = cells()
    var index = data.tableIndex || 0
    var end = tableEnd(editor.plainText(), index)
    editor.setCursorPosition(end - (data.beforeFiller ? 1 : 0))
    var key = data.key || Qt.Key_Return
    keys.keyClick(key)
    var first = editor.plainText()
    require(cells() === originalCells, "first Enter added a row")
    require(first.substring(editor.cursorPosition() - 1, editor.cursorPosition()) === "\u2029",
            "first Enter did not start a paragraph in the cell")
    read()
    keys.keyClick(key)
    keys.tryVerify(function() { return cells() === originalCells + data.columns }, 3000)
    var after = editor.plainText()
    var tail = after.substring(editor.cursorPosition(), tableEnd(after, index))
    // A native row starts with genuinely empty cells; imported Markdown
    // cells may carry the dialect's filler. Both must put the caret first.
    require(tail.replace(/\u00a0/g, "") === Array(data.columns).fill("").join("\uFDD0"),
            "caret did not land in the new row's first cell")
    var changed = read()
    require(changed === data.expected, "new row changed other table or note content " + JSON.stringify(changed))
    editor.undo()
    require(editor.plainText() === first, "one undo did not restore the extra line")
    editor.redo()
    require(editor.plainText() === after, "redo did not restore the new row")
  }

  function ordinaryEnter(data) {
    load(data)
    var before = cells()
    editor.setCursorPosition(editor.plainText().indexOf(data.cellText) + data.cellText.length)
    keys.keyClick(Qt.Key_Return, data.modifiers || Qt.NoModifier)
    keys.keyClick(Qt.Key_Return, data.modifiers || Qt.NoModifier)
    keys.wait(150)
    require(cells() === before, "Enter added a row outside the final empty paragraph")
  }

  function escapeBlock(data) {
    load(data)
    var original = editor.plainText()
    editor.setCursorPosition(original.length)
    // Enter first continues the block with the empty line the second Enter
    // leaves from — unless the block is that one empty line already (direct)
    if (data.key === Qt.Key_Return && !data.direct) {
      keys.keyClick(Qt.Key_Return)
    }
    var before = editor.plainText()
    var beforeKind = editor.blockInfoAt(editor.cursorPosition()).kind
    keys.keyClick(data.key || Qt.Key_Right)
    keys.tryVerify(function() { return editor.blockInfoAt(editor.cursorPosition()).kind === "" }, 3000)
    var after = editor.plainText()
    require(after === original + "\u2029", "leaving the block added a space: " + JSON.stringify(after))
    var context = editor.editContext()
    require(context.start === context.end && context.cursor === after.length, "caret did not land in an empty paragraph")
    keys.keyClick(Qt.Key_Right)
    keys.keyClick(Qt.Key_Right)
    require(editor.plainText() === after, "repeated Right changed the empty paragraph")
    keys.keyClick(Qt.Key_X)
    require(editor.plainText() === after + "x", "typing after Right added whitespace")
    require(read() === data.source + "\nx\n", "typing after Right inherited the block's formatting")
    editor.undo()
    require(editor.plainText() === after, "undo typing did not restore the empty paragraph")
    editor.undo()
    require(editor.plainText() === before, "one undo did not restore the block")
    require(editor.blockInfoAt(editor.cursorPosition()).kind === beforeKind, "undo did not restore the block's format")
    editor.redo()
    require(editor.plainText() === after, "redo restored a placeholder space")
    editor.redo()
    require(editor.plainText() === after + "x", "redo typing changed the paragraph")
  }

  function insertedBlockLanding() {
    var ids = ["table", "currentMonth", "nextMonth", "rule", "codeblock"]
    for (var i = 0; i < ids.length; i++) {
      var id = ids[i]
      load({ source: "Before\n" })
      var original = editor.documentHtml()
      require(editor.tool(id), id + " could not be inserted")
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      var inserted = savedMarkdown()
      var text = editor.plainText()
      var separator = id === "rule" || id === "codeblock" ? "\u2029" : "\uFDD1"
      var boundary = id === "codeblock" ? text.length : text.lastIndexOf(separator)
      require(boundary >= 0, id + " has no block boundary")
      editor.setCursorPosition(boundary)
      keys.keyClick(Qt.Key_Right)
      keys.tryVerify(function() { return editor.cursorPosition() > boundary }, 3000)
      var after = editor.plainText()
      require(after.charAt(after.length - 1) === separator, id + " left a space on the new line")
      var context = editor.editContext()
      require(context.start === context.end && context.cursor === after.length,
              id + " did not leave the caret in the empty paragraph")
      keys.keyClick(Qt.Key_Right)
      keys.keyClick(Qt.Key_Right)
      require(editor.plainText() === after, id + " changed the new line on repeated Right")
      keys.keyClick(Qt.Key_X)
      require(editor.plainText() === after + "x", id + " added whitespace before typing")
      require(savedMarkdown() === inserted.replace(/\n+$/, "") + "\n\nx\n",
              id + " changed the saved block or the new paragraph's formatting")
      editor.undo()
      require(editor.plainText() === after, id + " undo restored a space")
      editor.undo()
      if (id === "codeblock") {
        require(editor.plainText() === text, "undo did not restore the code block before Right")
        editor.undo()
      }
      require(savedMarkdown() === "Before\n", id + " insertion did not undo in one step")
      editor.redo()
      if (id === "codeblock") {
        editor.redo()
      }
      require(editor.plainText() === after, id + " redo restored a space")
    }
  }

  // A paste inside a code block is the plain paste, whichever flavour the
  // clipboard offers: the text as it is, a line per block in the block's
  // monospace, the caret after it, one undo taking it back; `leave` then
  // presses the second Enter and types, to see the block still leaves
  // whole and the caret lands on the new paragraph.
  function pasteIntoCode(data) {
    load({ source: data.source })
    var text = editor.plainText()
    editor.setCursorPosition(data.cursor === undefined ? text.length : data.cursor)
    for (var i = 0; i < (data.selectBack || 0); i++) {
      keys.keyClick(Qt.Key_Left, Qt.ShiftModifier)
    }
    clip.html = data.html || ""
    clip.text = data.text
    if (data.plain) {
      editor.pastePlain()
    } else {
      editor.paste()
    }
    keys.tryVerify(function() { return editor.plainText() !== text }, 3000)
    var pasted = editor.plainText()
    require(read() === data.expected, "the paste did not land as code lines: " + JSON.stringify(read()))
    require(editor.cursorPosition() === data.caret, "the caret did not follow the pasted text: " + editor.cursorPosition())
    editor.undo()
    require(editor.plainText() === text, "one undo did not take the paste back")
    editor.redo()
    require(editor.plainText() === pasted, "redo did not restore the paste")
    if (!data.leave) {
      return
    }
    editor.setCursorPosition(data.caret)
    keys.keyClick(Qt.Key_Return)
    keys.keyClick(Qt.Key_Return)
    keys.tryVerify(function() { return editor.blockInfoAt(editor.cursorPosition()).kind === "" }, 3000)
    keys.keyClick(Qt.Key_X)
    require(read() === data.expected + "\nx\n", "the second Enter did not leave the pasted block whole: " + JSON.stringify(read()))
  }

  // Type, paste, then undo both with the keyboard: each undo puts the
  // caret back where its edit began — the paste's transaction used to
  // record position 0, so the caret and the view jumped to the note's top —
  // and redo replays both. Rich, several-paragraph and plain pastes alike.
  function pasteHistory() {
    var body = keys.findChild(editor, "noteBody")
    var clips = [
      { html: "<b>bold</b>", text: "bold" },
      { html: "<p>one</p><p>two</p>", text: "one\ntwo" },
      { plain: true, text: "plain" }
    ]
    for (var data of clips) {
      editor.readOnly = true
      load({ source: "First line\n\nSecond line\n\nThird line\n" })
      editor.readOnly = false
      var original = editor.documentHtml()
      var start = editor.plainText().indexOf("Second line") + 11
      editor.setCursorPosition(start)
      keys.keyClick(Qt.Key_X)
      keys.keyClick(Qt.Key_Y)
      var typed = editor.documentHtml(), typedCaret = editor.cursorPosition()
      clip.html = data.html || ""
      clip.text = data.text
      if (data.plain) {
        editor.pastePlain()
      } else {
        editor.paste()
      }
      keys.tryVerify(function() { return editor.documentHtml() !== typed }, 3000)
      var pasted = editor.documentHtml()
      keys.keyClick(Qt.Key_Z, Qt.ControlModifier)
      require(editor.documentHtml() === typed, "one undo did not take the paste back")
      require(editor.cursorPosition() === typedCaret,
              "undoing the paste moved the caret from " + typedCaret + " to " + editor.cursorPosition())
      keys.keyClick(Qt.Key_Z, Qt.ControlModifier)
      require(editor.documentHtml() === original, "the second undo did not take the typing back")
      require(editor.cursorPosition() === start, "undoing the typing moved the caret to " + editor.cursorPosition())
      keys.keyClick(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
      require(editor.documentHtml() === typed && editor.cursorPosition() === typedCaret, "redo did not replay the typing")
      keys.keyClick(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
      require(editor.documentHtml() === pasted, "redo did not replay the paste")
      require(!body.canRedo, "redo left part of the paste behind")
    }
  }

  // A rich paste brings only what the notebook can keep (PasteFit.js): the
  // provider's tools and `canImages` decide. Notion has no table tool and
  // stores no pictures, yet a pasted table and a pasted picture showed in
  // its notes and were flattened by the save; colours it has no tool for
  // come off and leave the rest of the formatting. The local notebook,
  // which stores everything, keeps the paste whole.
  function pasteFits(data) {
    editor.enabledTools = data.tools
    editor.canImages = data.canImages === true
    test.statusMessages = []
    try {
      load({ source: "para\n" })
      var text = editor.plainText()
      editor.setCursorPosition(text.length)
      clip.html = data.html
      clip.text = data.text
      clip.image = data.image === true
      editor.paste()
      keys.tryVerify(function() { return editor.plainText() !== text }, 3000)
      var markdown = read()
      require(markdown === data.expected, "the paste saved as " + JSON.stringify(markdown))
      var said = test.statusMessages.join("\n")
      require(data.said ? said.indexOf(data.said) >= 0 : said === "", "the status line said " + JSON.stringify(said))
    } finally {
      editor.enabledTools = null
      editor.canImages = false
      clip.image = false
    }
  }

  // Deleting a code line's characters and typing again keeps it code: the
  // paragraph's own character format is monospace (qthtml/writer.code).
  function retypeCodeLine() {
    load({ source: "```\ncode\n```\n" })
    editor.setCursorPosition(editor.plainText().length)
    for (var i = 0; i < 4; i++) {
      keys.keyClick(Qt.Key_Backspace)
    }
    keys.keyClick(Qt.Key_X)
    require(read() === "```\nx\n```\n", "retyped text left the code block: " + JSON.stringify(read()))
  }

  function toolButtonShown(id) {
    var button = keys.findChild(editor, "editingTool-" + id)
    return !!button && button.visible
  }

  function insertMenuIds() {
    return editor.tools.menuTools("insert").map(function(tool) {
      return tool.toolId
    })
  }

  // Inside a code block the tools that would style its text or restyle its
  // lines stand down: hidden on the toolbar, and refused by command and
  // shortcut even straight after the caret moves in, before the toolbar
  // has caught up. Code block (which takes the block off) and the
  // insertions, which land after the block, stay. A selection reaching
  // across the block from the prose around it is refused with the reason.
  function toolsInCode() {
    load({ source: "before\n\n```\ncode\n```\n\nafter\n" })
    var original = editor.documentHtml()
    var code = editor.plainText().indexOf("code")
    var hidden = ["bold", "italic", "underline", "strikeout", "textColor", "highlight", "code", "link",
                  "h1", "h2", "h3", "p", "ul", "ol", "todo", "outdent", "indent", "quote"]
    test.statusMessages = []
    for (var id of hidden) {
      editor.setCursorPosition(code + 2)
      require(!editor.tool(id), id + " ran inside a code block")
    }
    require(editor.documentHtml() === original, "a hidden tool changed the code block")
    require(test.statusMessages.length === 0, "a hidden tool reported: " + test.statusMessages.join(" | "))
    for (var button of ["heading", "bold", "italic", "underline", "strikeout", "textColor", "highlight", "code",
                        "ul", "ol", "todo", "outdent", "indent", "quote"]) {
      keys.tryVerify(function() { return !toolButtonShown(button) }, 1000)
      require(!toolButtonShown(button), button + " was offered in a code block")
    }
    require(toolButtonShown("codeblock"), "the code block toggle was hidden inside a code block")
    var inserts = insertMenuIds()
    require(inserts.indexOf("link") < 0 && inserts.indexOf("rule") >= 0 && inserts.indexOf("table") >= 0,
            "the Insert menu inside a code block offered " + inserts.join(","))

    selectText("code")
    keys.keyClick(Qt.Key_H, Qt.ControlModifier | Qt.ShiftModifier)
    require(editor.documentHtml() === original, "the highlight shortcut marked the code")

    keys.findChild(editor, "noteBody").select(0, editor.plainText().length)
    for (var inline of ["bold", "highlight", "code", "link"]) {
      editor.tool(inline)
    }
    require(!editor.tools.find("link").panelOpen, "the link bar opened on a selection across the block")
    require(editor.documentHtml() === original, "a tool changed a selection across the block")
    require(test.statusMessages.length === 4 && test.statusMessages.every(function(message) {
      return message === "Select text outside the code block"
    }), "a selection across the block was refused without the reason: " + test.statusMessages.join(" | "))

    editor.setCursorPosition(editor.plainText().indexOf("after"))
    keys.tryVerify(function() { return toolButtonShown("highlight") }, 1000)
    require(toolButtonShown("highlight") && toolButtonShown("quote") && insertMenuIds().indexOf("link") >= 0,
            "leaving the code block did not bring the tools back")
  }

  // In a table cell the block styles that cannot reach a table's lines —
  // heading, indent, outdent, quote and code block — stand down; inline
  // formatting, lists, the table's own actions and insertions stay.
  function toolsInTable() {
    load({ source: "| Header |\n|---|\n| Cell |\n\nAfter\n" })
    var original = editor.documentHtml()
    var cell = editor.plainText().indexOf("Cell") + 2
    for (var id of ["h1", "h2", "h3", "p", "indent", "outdent", "quote", "codeblock"]) {
      editor.setCursorPosition(cell)
      require(!editor.tool(id), id + " ran inside a table")
    }
    require(editor.documentHtml() === original, "a hidden tool changed the table")
    for (var hidden of ["heading", "indent", "outdent", "quote", "codeblock"]) {
      keys.tryVerify(function() { return !toolButtonShown(hidden) }, 1000)
      require(!toolButtonShown(hidden), hidden + " was offered in a table")
    }
    for (var shown of ["bold", "highlight", "ul", "addRow"]) {
      require(toolButtonShown(shown), shown + " was hidden in a table")
    }
    var inserts = insertMenuIds()
    require(inserts.indexOf("link") >= 0 && inserts.indexOf("rule") >= 0 && inserts.indexOf("table") >= 0,
            "the Insert menu inside a table offered " + inserts.join(","))
  }

  function noteScrolling() {
    var paragraphs = []
    for (var i = 0; i < 80; i++) {
      paragraphs.push("Paragraph " + i)
    }
    load({ source: paragraphs.join("\n\n") + "\n" })
    var body = keys.findChild(editor, "noteBody")
    var bar = keys.findChild(editor, "noteScrollBar")
    keys.waitForRendering(body)
    require(bar && bar.visible && bar.interactive && bar.size < 1, "long note has no usable scrollbar")
    var gap = bar.mapToItem(null, 0, 0).x - body.mapToItem(null, body.width, 0).x
    require(gap >= 0, "the scrollbar lies over the note's body")
    require(gap < bar.width, "the scrollbar is not beside the note's body")
    var original = editor.documentHtml()
    var caret = editor.cursorPosition()
    var title = keys.findChild(editor, "noteTitle")
    var titleTop = title.mapToItem(bar, 0, 0).y
    keys.mouseWheel(body, body.width / 2, 30, 0, -120)
    keys.tryVerify(function() { return editor.viewState().scroll > 0 }, 3000)
    require(editor.viewState().scroll > 0, "wheel did not scroll the note")
    require(title.mapToItem(bar, 0, 0).y === titleTop - editor.viewState().scroll,
            "the title did not scroll with the note's body")
    var thumb = bar.contentItem
    var start = thumb.mapToItem(bar, thumb.width / 2, thumb.height / 2)
    var beforeDrag = editor.viewState().scroll
    keys.mouseDrag(bar, start.x, start.y, 0, bar.height / 2, Qt.LeftButton, Qt.NoModifier, 20)
    require(editor.viewState().scroll > beforeDrag, "dragging the scrollbar did not scroll the note")
    require(editor.cursorPosition() === caret && editor.documentHtml() === original && editor.bodyFocused,
            "scrolling changed the note, moved the caret or took editor focus")
    var beforeWheel = editor.viewState().scroll
    keys.mouseWheel(bar, bar.width / 2, bar.height / 2, 0, 120)
    keys.tryVerify(function() { return editor.viewState().scroll < beforeWheel }, 3000)
    require(editor.viewState().scroll < beforeWheel, "wheel over the scrollbar did not scroll up")
    load({ source: "Short note\n" })
    require(!bar.visible, "short note shows a scrollbar")
    keys.waitForRendering(body)
    keys.mouseWheel(body, body.width / 2, 30, 0, -120)
    require(bar.size >= 1 && editor.viewState().scroll === 0, "short note scrolled beyond its contents")
  }

  // From the title, Down lands the caret on the body's first line, and a
  // reload in place puts the caret and the scroll back where they were.
  function titleDownAndViewState() {
    var lines = []
    for (var i = 0; i < 80; i++) {
      lines.push("line " + i)
    }
    load({ source: lines.join("\n\n") + "\n" })
    editor.setCursorPosition(editor.plainText().length)
    var state = editor.viewState()
    require(state.cursor === editor.plainText().length && state.scroll > 0, "the caret at the end did not scroll the view")
    editor.focusTitle()
    var title = keys.findChild(editor, "noteTitle")
    var bar = keys.findChild(editor, "noteScrollBar")
    var titleTop = title.mapToItem(bar, 0, 0).y
    require(titleTop >= 0 && titleTop + title.height <= bar.height,
            "focusing the title from the note's end did not bring it into view: " + titleTop)
    keys.keyClick(Qt.Key_Down)
    require(editor.bodyFocused, "Down in the title did not focus the body")
    require(editor.cursorPosition() === 0, "Down in the title did not land on the first line: " + editor.cursorPosition())
    require(editor.viewState().scroll === 0, "the first line is not in view")
    editor.restoreViewState(state)
    var back = editor.viewState()
    require(back.cursor === state.cursor && back.scroll === state.scroll,
            "the view state did not come back: " + JSON.stringify(back) + " vs " + JSON.stringify(state))
  }

  // The caret on the body's first line shows the page's top — the date and
  // the title above it — not the line pinned to the frame's edge.
  function firstLineShowsTheTop() {
    var lines = []
    for (var i = 0; i < 80; i++) {
      lines.push("line " + i)
    }
    load({ source: lines.join("\n\n") + "\n" })
    editor.setCursorPosition(editor.plainText().length)
    require(editor.viewState().scroll > 0, "the caret at the end did not scroll the view")
    keys.keyClick(Qt.Key_Home, Qt.ControlModifier)
    require(editor.cursorPosition() === 0, "Ctrl+Home did not land on the first line: " + editor.cursorPosition())
    require(editor.viewState().scroll === 0, "the first line left the title out of view: " + editor.viewState().scroll)
  }

  // The session's own sequence — read-only while a note loads, released
  // once it is shown — leaves a long note at its top: Qt's readOnly
  // toggle would put the caret at the end and scroll the view after it.
  function releasedAtTop() {
    var lines = []
    for (var i = 0; i < 80; i++) {
      lines.push("line " + i)
    }
    editor.readOnly = true
    editor.setNote("", "")
    var shown = false
    editor.setNote("Long", lines.join("\n\n") + "\n", function(ok) {
      editor.readOnly = false
      shown = ok
    })
    keys.tryVerify(function() { return shown }, 3000)
    keys.wait(100)
    var view = editor.viewState()
    require(view.cursor === 0 && view.scroll === 0, "the released note is not at its top: " + JSON.stringify(view))
    // The caret stays through a toggle; the scroll may settle by the
    // toolbar's height, which leaves the pane while the note is read-only.
    editor.setCursorPosition(editor.plainText().length)
    editor.readOnly = true
    editor.readOnly = false
    require(editor.cursorPosition() === editor.plainText().length, "a read-only toggle moved the caret")
  }

  function typeAfterRule() {
    load({ source: "---\n" })
    var original = editor.plainText()
    editor.setCursorPosition(original.length)
    keys.keyClick(Qt.Key_X)
    keys.tryVerify(function() { return editor.plainText() === original + "\u2029x" }, 3000)
    require(read() === "---\n\nx\n", "typing on a rule did not create plain text below it")
    editor.undo()
    require(editor.plainText() === original, "typing on a rule required more than one undo")
    editor.redo()
    require(editor.plainText() === original + "\u2029x", "redo typing on a rule changed the landing")
  }

  function deleteParagraph(data) {
    load(data)
    editor.setCursorPosition(data.cursor || 0)
    var original = editor.documentHtml()
    keys.keyClick(Qt.Key_Delete)
    var deleted = editor.documentHtml()
    if (data.expected) {
      require(read() === data.expected, "Delete changed the following paragraph: " + JSON.stringify(read()))
      require(editor.cursorPosition() === 0, "Delete did not keep the caret at the following paragraph's start")
    }
    for (var i = 0; i < 2; i++) {
      if (data.api) {
        editor.undo()
      } else {
        keys.keyClick(Qt.Key_Z, Qt.ControlModifier)
      }
      require(editor.documentHtml() === original, "undo did not restore the complete paragraph and list formats")
      if (data.api) {
        editor.redo()
      } else {
        keys.keyClick(Qt.Key_Z, Qt.ControlModifier | Qt.ShiftModifier)
      }
      require(editor.documentHtml() === deleted, "redo did not restore the complete deletion")
    }
  }

  function listRowPositions() {
    var body = keys.findChild(editor, "noteBody")
    var text = editor.plainText()
    var rows = [body.positionToRectangle(0).y]
    for (var i = 0; i < text.length; i++) {
      if (text.charAt(i) === "\u2029") {
        rows.push(body.positionToRectangle(i + 1).y)
      }
    }
    return JSON.stringify(rows)
  }

  function editNestedList(data) {
    // Match NoteSession's read-only loading sequence before editing.
    editor.readOnly = true
    load(data)
    editor.readOnly = false
    var original = editor.documentHtml()
    var positions = listRowPositions()
    editor.setCursorPosition(editor.plainText().indexOf(data.word) + 2)
    keys.keyClick(data.split ? Qt.Key_Return : Qt.Key_X)
    var edited = editor.documentHtml()
    require(edited !== original, "keystroke did not edit the note")
    var editedPositions = listRowPositions()
    if (!data.split) {
      require(editedPositions === positions, "typing changed list spacing: " + positions + " -> " + editedPositions)
    }
    for (var i = 0; i < 2; i++) {
      editor.undo()
      require(editor.documentHtml() === original, "undo did not restore the list and its margins")
      editor.redo()
      require(editor.documentHtml() === edited, "redo changed the edited list or its margins")
    }
    var saved = read()
    editor.readOnly = true
    load({ source: saved })
    editor.readOnly = false
    require(listRowPositions() === editedPositions, "saving and reloading changed list spacing")
    require(read() === saved, "list content changed after reloading")
  }

  function links() {
    var destination = "https://example.com/path?q=notes&lang=en#section"
    load({ source: "Before [Example link](" + destination + ") after\n" })
    test.openedLinks = []
    var body = keys.findChild(editor, "noteBody")
    var message = keys.findChild(viewBar, "statusMessage")
    var count = keys.findChild(viewBar, "wordCount")
    var saved = keys.findChild(viewBar, "saveStatus")
    var start = body.positionToRectangle(9)
    var x = start.x + 2, y = start.y + start.height / 2
    var original = editor.documentHtml()
    keys.mouseMove(body, x, y)
    keys.wait(50)
    require(editor.hoveredLink === destination, "hover did not find the link: " + editor.hoveredLink)
    require(message.text === destination, "the view bar did not show the hovered URL")
    require(count.visible && saved.visible && saved.text === "Saved",
            "hovering a link changed the right side of the view bar")
    require(test.openedLinks.length === 0, "hovering opened the link")
    keys.mouseClick(body, x, y)
    require(test.openedLinks.length === 1 && test.openedLinks[0] === destination, "a click did not request the exact URL once")
    require(editor.documentHtml() === original, "opening the link changed the note")

    keys.mouseMove(viewBar, 5, 5)
    keys.wait(50)
    require(editor.hoveredLink === "", "leaving the link kept the hovered URL")
    require(message.text === viewBar.statusText, "the view bar did not restore its message after leaving the link")
    body.deselect()
    var end = body.positionToRectangle(17)
    keys.mouseDrag(body, x, y, end.x - x, 0, Qt.LeftButton)
    require(body.selectedText.length > 0 && test.openedLinks.length === 1, "dragging text opened the link or failed to select")
    require(editor.documentHtml() === original, "selecting the link changed the note")

    editor.readOnly = true
    keys.wait(50)
    keys.mouseClick(body, x, y)
    require(test.openedLinks.length === 2, "a read-only link could not be opened")
    editor.readOnly = false

    // Only a web or a mail link opens: any other scheme stays in the note,
    // and the status line names it.
    ;[["file:///etc/hostname", "file:"], ["smb://203.0.113.9/share/x", "smb:"], ["mailto:a@example.com", ""],
      ["notes/other.md", "this one"]].forEach(function(link) {
      load({ source: "Before [the report](" + link[0] + ") after\n" })
      test.openedLinks = []
      test.statusMessages = []
      var at = body.positionToRectangle(9)
      keys.mouseClick(body, at.x + 2, at.y + at.height / 2)
      if (link[1]) {
        require(test.openedLinks.length === 0, "a click opened " + link[0])
        require(test.statusMessages.join("|").indexOf(link[1]) >= 0, "the status line did not say why " + link[0]
                + " stayed shut: " + test.statusMessages.join("|"))
      } else {
        require(test.openedLinks.length === 1 && test.openedLinks[0] === link[0], "a click did not open " + link[0])
      }
    })
    load({ source: "No links here\n" })
    keys.wait(50)
    require(editor.hoveredLink === "", "changing notes kept the hovered URL: " + editor.hoveredLink)
    require(message.text === viewBar.statusText, "changing notes left a stale URL in the view bar")
  }

  function typeText(text) {
    for (var i = 0; i < text.length; i++) {
      keys.keyClick(text.charAt(i))
    }
  }

  function linkInheritance() {
    load({ source: "- [First item](https://example.com/first)\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    typeText("Next item")
    require(read() === "- [First item](https://example.com/first)\n- Next item\n",
            "the new list item inherited the previous link: " + read())
  }

  function typedLinks() {
    load({ source: "- [First item](https://example.com/first)\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    var url = "https://example.org/second?q=one&n=2"
    typeText(url)
    var expected = "- [First item](https://example.com/first)\n- " + url + "\n"
    require(read() === expected, "a typed URL did not acquire its own target: " + read())
    var body = keys.findChild(editor, "noteBody")
    var position = body.positionToRectangle(body.length - 4)
    test.openedLinks = []
    keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
    keys.wait(50)
    require(editor.hoveredLink === url, "the typed link's preview used an old target")
    var start = body.positionToRectangle(body.length - url.length + 2)
    keys.mouseDrag(body, start.x + 2, start.y + start.height / 2, position.x - start.x, 0, Qt.LeftButton)
    require(body.selectedText.length > 0 && test.openedLinks.length === 0,
            "selecting an automatic URL opened it or failed to select text")
    body.deselect()
    keys.mouseClick(body, position.x + 2, position.y + position.height / 2)
    require(test.openedLinks.length === 1 && test.openedLinks[0] === url, "the typed URL opened an old target")
    require(editor.bodyFocused, "clicking the URL took keyboard focus away from the editor")
    editor.setCursorPosition(body.length)
    typeText(" extra")
    require(read() === expected.replace(/\n$/, "") + " extra\n", "text after the URL stayed linked: " + read())
    keys.keyClick(Qt.Key_Return)
    typeText("www.example.net")
    position = body.positionToRectangle(body.length - 3)
    keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
    keys.wait(50)
    require(editor.hoveredLink === "https://www.example.net", "a www address was not linked")

    load({ source: "https://example.com/path\n" })
    require(!body.canUndo, "loading URL formatting created an undo step")
    editor.setCursorPosition(body.length)
    typeText("x")
    require(read() === "https://example.com/pathx\n", "extending a loaded URL changed its text: " + read())
    position = body.positionToRectangle(body.length - 3)
    keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
    keys.wait(50)
    require(editor.hoveredLink === "https://example.com/pathx", "extending a loaded URL kept its old target")
    editor.undo()
    require(read() === "https://example.com/path\n" && editor.hoveredLink === "https://example.com/path",
            "undo did not restore URL text and target together: " + read())
    editor.redo()
    require(read() === "https://example.com/pathx\n" && editor.hoveredLink === "https://example.com/pathx",
            "redo did not restore URL text and target together")
    keys.keyClick(Qt.Key_Home)
    keys.keyClick(Qt.Key_Delete)
    require(read() === "ttps://example.com/pathx\n", "an invalidated URL remained linked: " + read())
    require(editor.hoveredLink === "", "an invalidated URL kept its destination")
  }

  function linkBoundaries() {
    load({ source: "" })
    typeText("See (https://example.com/a(b)). Next")
    var body = keys.findChild(editor, "noteBody")
    var position = body.positionToRectangle(15)
    keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
    keys.wait(50)
    require(editor.hoveredLink === "https://example.com/a(b)", "URL punctuation was included in the destination")
    require(read() === "See (https://example.com/a(b)). Next\n", "URL detection rewrote punctuation: " + read())
    load({ source: "```\n\n```\n" })
    editor.setCursorPosition(editor.plainText().length)
    typeText("https://example.com")
    require(read() === "```\nhttps://example.com\n```\n", "code block URLs became links")
    position = body.positionToRectangle(body.length - 3)
    keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
    keys.wait(50)
    require(editor.hoveredLink === "", "a code block URL was made clickable")
    load({ source: "`https://example.com`\n" })
    require(read() === "`https://example.com`\n", "inline code URLs became links")
    position = body.positionToRectangle(5)
    keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
    keys.wait(50)
    require(editor.hoveredLink === "", "an inline code URL was made clickable")
    load({ source: "[Different label](https://example.com)\n" })
    editor.setCursorPosition(5)
    typeText("x")
    require(read() === "[Diffexrent label](https://example.com)\n", "editing a named link changed its destination")
  }

  function plainLinks() {
    editor.plain = true
    try {
      editor.setNote("", "https://example.com")
      editor.focusEditor()
      editor.setCursorPosition(editor.plainText().length)
      typeText("/new")
      var body = keys.findChild(editor, "noteBody")
      var position = body.positionToRectangle(10)
      keys.mouseMove(body, position.x + 2, position.y + position.height / 2)
      keys.wait(50)
      require(editor.hoveredLink === "https://example.com/new",
              "a plain-text URL was not detected: " + editor.hoveredLink)
      require(editor.plainText() === "https://example.com/new", "URL detection added markup to a plain note")
    } finally {
      editor.plain = false
    }
  }

  function linkCaretEditing() {
    load({ source: "google.com\n" })
    var body = keys.findChild(editor, "noteBody")
    var before = body.positionToRectangle(body.length - 1)
    var after = body.positionToRectangle(body.length)
    var lastCharacterWidth = after.x - before.x

    var url = "http://google.com"
    load({ source: url + "\n" })
    keys.wait(50)
    before = body.positionToRectangle(body.length - 1)
    after = body.positionToRectangle(body.length)
    require(Math.abs(after.x - before.x - lastCharacterWidth) < 0.1,
            "URL highlighting enlarged the last character's cursor step")
    keys.mouseClick(body, after.x, after.y + after.height / 2)
    require(editor.cursorPosition() === url.length, "the caret could not be placed directly after the URL")
    keys.keyClick(Qt.Key_Delete)
    require(editor.plainText() === url, "Delete after the URL removed its last character")
    keys.keyClick(Qt.Key_Backspace)
    require(editor.plainText() === "http://google.co", "Backspace after the URL did not remove just the last character")
    editor.undo()
    require(editor.plainText() === url, "undo did not restore the last URL character")
    typeText("/path")
    require(editor.plainText() === url + "/path", "typing at the URL's end did not extend it normally")
    typeText(" more")
    require(read() === url + "/path more\n", "typing a space after the URL did not start ordinary text")
  }

  function linkPresentation() {
    var url = "https://example.com/path"
    var source = "See " + url + ", then carry on.\n"
    test.editSignals = 0
    load({ source: source })
    var body = keys.findChild(editor, "noteBody")
    keys.wait(50)
    require(test.editSignals === 0, "displaying a URL marked the note as edited")
    require(read() === source, "URL highlighting changed Markdown")
    body.select(4, 4 + url.length)
    require(body.selectedText === url, "URL highlighting changed selected text")
    keys.keyClick(Qt.Key_Delete)
    keys.wait(50)
    require(read() === "See , then carry on.\n", "deleting a URL removed surrounding text")
    editor.undo()
    require(read() === source, "undo did not restore the URL as plain Markdown text")

    var longUrl = "https://example.com/" + "path/".repeat(40)
    load({ source: longUrl + "\n" })
    keys.mouseMove(viewBar, 5, 5)
    editor.setCursorPosition(body.length)
    var point = body.positionToRectangle(body.length - 3)
    test.openedLinks = []
    keys.mouseClick(body, point.x + 2, point.y + point.height / 2)
    require(test.openedLinks.length === 1 && test.openedLinks[0] === longUrl,
            "clicking a wrapped URL did not open its complete destination")
    require(read() === longUrl + "\n", "highlighting a wrapped URL changed its text")

    var linked = "[https://example.com](https://example.com)\n"
    load({ source: linked })
    require(read() === linked, "an existing Markdown link was rewritten")

    var table = "| first | second |\n|---|---|\n| cell | " + url + " |\n"
    load({ source: table })
    point = body.positionToRectangle(body.getText(0, body.length).indexOf(url) + 10)
    test.openedLinks = []
    keys.mouseClick(body, point.x + 2, point.y + point.height / 2)
    require(test.openedLinks.length === 1 && test.openedLinks[0] === url,
            "clicking a URL in a table did not open its destination")
    require(read() === table, "highlighting a table URL changed the Markdown")
  }

  function selectText(text) {
    var start = editor.plainText().indexOf(text)
    require(start >= 0, "selection text not found: " + text)
    editor.setCursorPosition(start + text.length)
    for (var i = 0; i < text.length; i++) {
      keys.keyClick(Qt.Key_Left, Qt.ShiftModifier)
    }
  }

  function toolRoundTrip(data) {
    load({ source: data.source || "word\n" })
    if (data.select) {
      selectText(data.select)
    }
    if (data.cursorText) {
      editor.setCursorPosition(editor.plainText().indexOf(data.cursorText))
    }
    editor.updateInTable()
    editor.updateInList()
    var before = editor.documentHtml()
    var markdown = savedMarkdown()
    require(editor.tool(data.id), "tool was not executable")
    keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
    if (data.plainText) {
      require(editor.plainText().indexOf(data.plainText) >= 0, "inserted cell contents contain extra characters")
    }
    require(savedMarkdown() === data.expected, "unexpected Markdown: " + JSON.stringify(savedMarkdown()))
    editor.undo()
    require(savedMarkdown() === markdown, "one undo did not restore the original note: " + JSON.stringify(savedMarkdown()))
    editor.redo()
    require(savedMarkdown() === data.expected, "redo changed the tool result")
    if (data.plainText) {
      load({ source: data.expected })
      require(editor.plainText().indexOf(data.plainText) >= 0, "reloading added characters to empty cells")
    }
  }

  function toolEdits() {
    load({ source: "word\n" })
    selectText("word")
    var edits = test.editSignals
    require(editor.tool("bold"), "Bold was not executable")
    require(test.editSignals > edits, "Bold did not report its edit")
    load({ source: "word\n" })
    editor.setCursorPosition(2)
    var html = editor.documentHtml()
    edits = test.editSignals
    editor.tool("outdent")
    keys.wait(50)
    require(editor.documentHtml() === html, "outdenting a paragraph with no indent changed it")
    require(test.editSignals === edits, "outdenting a paragraph with no indent reported an edit")
  }

  function highlightAcrossParagraphs() {
    load({ source: "first para\n\nsecond para\n" })
    selectText("para\u2029second")
    var markdown = savedMarkdown()
    require(editor.tool("highlight"), "Highlight was not executable")
    require(savedMarkdown() === "first ==para==\n\n==second== para\n",
            "the highlight did not reach both paragraphs: " + JSON.stringify(savedMarkdown()))
    editor.undo()
    require(savedMarkdown() === markdown, "one undo did not take the highlight off both paragraphs")
  }

  // Text put into a heading by a plain paste or the link tool is the
  // heading's own text: the note saves the heading whole.
  function headingInsertions() {
    load({ source: "Intro\n\n## My Title\n" })
    editor.setCursorPosition(editor.plainText().indexOf("Title"))
    clip.html = ""
    clip.text = "new "
    var text = editor.plainText()
    editor.pastePlain()
    keys.tryVerify(function() { return editor.plainText() !== text }, 3000)
    require(savedMarkdown() === "Intro\n\n## My new Title\n",
            "a plain paste in a heading saved as " + JSON.stringify(savedMarkdown()))
    load({ source: "Intro\n\n## My Title\n" })
    selectText("Title")
    var link = editor.tools.find("link")
    editor.tool("link")
    link.linkUrl = "https://example.org"
    link.submit()
    require(savedMarkdown() === "Intro\n\n## My [Title](https://example.org)\n",
            "a link in a heading saved as " + JSON.stringify(savedMarkdown()))
    editor.undo()
    require(savedMarkdown() === "Intro\n\n## My Title\n", "one undo did not take the link back")
  }

  function headingShiftEnter() {
    var saved = []
    ;[Qt.NoModifier, Qt.ShiftModifier].forEach(function(modifier) {
      load({ source: "Intro\n\n## My Title\n" })
      editor.setCursorPosition(editor.plainText().indexOf("Title"))
      keys.keyClick(Qt.Key_Return, modifier)
      typeText("x")
      saved.push(savedMarkdown())
    })
    require(saved[0] === "Intro\n\n## My\n\n## xTitle\n", "Enter in a heading saved as " + JSON.stringify(saved[0]))
    require(saved[1] === saved[0], "Shift+Enter in a heading saved as " + JSON.stringify(saved[1]))
    editor.undo()
    editor.undo()
    require(savedMarkdown() === "Intro\n\n## My Title\n", "undo did not take Shift+Enter back: " + JSON.stringify(savedMarkdown()))
  }

  function unkeptReason() {
    var answers = []
    editor.setNote("Placeholder", "first\n\na\ufffcb\n", function(ok, reason) { answers.push([ok, reason]) })
    editor.setNote("Plain", "just text\n", function(ok, reason) { answers.push([ok, reason]) })
    keys.tryVerify(function() { return answers.length === 1 }, 3000)
    require(answers[0][0] && answers[0][1] === "", "an ordinary note was given a read-only reason: " + JSON.stringify(answers))
    editor.setNote("Placeholder", "first\n\na\ufffcb\n", function(ok, reason) { answers.push([ok, reason]) })
    keys.tryVerify(function() { return answers.length === 2 }, 3000)
    require(answers[1][0] && answers[1][1].indexOf("reserved character") >= 0,
            "a note holding U+FFFC was not given its read-only reason: " + JSON.stringify(answers[1]))
  }

  // A picture is a block of its own: pasted mid-line it splits the line,
  // and it replaces what was selected.
  function pictureLine() {
    var picture = Platform.localPath(Qt.resolvedUrl("../preview.png"))
    var source = "file://" + encodeURI(picture)
    editor.canImages = true
    try {
      load({ source: "Some **bold** para\n" })
      editor.setCursorPosition(editor.plainText().indexOf("bold") + 2)
      editor.insertImage(picture)
      require(savedMarkdown().indexOf("Some **bo**\n\n![](" + source + ")") === 0
              && /\)[^\n]*\n\n\*\*ld\*\* para\n$/.test(savedMarkdown()),
              "a picture pasted mid-line saved as " + JSON.stringify(savedMarkdown()))
      load({ source: "first second para\n" })
      selectText("second")
      editor.insertImage(picture)
      var saved = savedMarkdown()
      require(saved.indexOf("second") < 0 && saved.indexOf("first \n") === 0 || saved.indexOf("first\n") === 0,
              "a picture did not replace the selection: " + JSON.stringify(saved))
      editor.undo()
      require(savedMarkdown() === "first second para\n", "one undo did not take the picture back")
    } finally {
      editor.canImages = false
    }
  }

  // Undo puts the caret back where the tool ran. A tool's transaction used
  // to open at position 0, so its undo sent the caret, and the view, to the
  // note's top. The word sits below the top, selected forward so the caret
  // stands at its end, where Qt's own format undo leaves it too.
  function toolUndoCaret() {
    var ids = ["bold", "italic", "underline", "strikeout", "highlight", "code", "textColor",
               "h1", "h2", "h3", "ul", "ol", "todo", "indent", "quote", "codeblock", "rule", "table"]
    var jumps = []
    for (var id of ids) {
      load({ source: "Above\n\nword\n\nBelow\n" })
      editor.setCursorPosition(editor.plainText().indexOf("word"))
      for (var i = 0; i < 4; i++) {
        keys.keyClick(Qt.Key_Right, Qt.ShiftModifier)
      }
      editor.updateInTable()
      editor.updateInList()
      var before = editor.documentHtml(), caret = editor.cursorPosition()
      if (id === "textColor") {
        require(editor.tools.find(id).editor.setTextColor("#3dadff"), "the colour did not apply")
      } else {
        require(editor.tool(id), id + " was not executable")
      }
      keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
      editor.undo()
      require(editor.documentHtml() === before, id + ": one undo did not restore the note")
      if (editor.cursorPosition() !== caret) {
        jumps.push(id + ":" + caret + "->" + editor.cursorPosition())
      }
    }
    require(jumps.length === 0, jumps.join(" "))
  }

  function savedMarkdown() {
    var result = null
    editor.requestMarkdown(function(markdown, ok) {
      result = { markdown: markdown, ok: ok }
    })
    keys.tryVerify(function() { return result !== null }, 3000)
    require(result && result.ok, "note could not be serialized for saving")
    return result.markdown
  }

  function unboldReload() {
    var cases = [
      { source: "**notes**\n", select: "notes", expected: "notes\n" },
      { source: "### notes\n\n### - move tabs to left\n", select: "notes\u2029- move tabs to left",
        expected: "notes\n\n\\- move tabs to left\n" },
      { source: "### notes and *details*\n", select: "notes", expected: "notes **and *details***\n" }
    ]
    for (var level = 1; level <= 6; level++) {
      cases.push({ source: "#".repeat(level) + " notes\n", select: "notes", expected: "notes\n" })
    }
    for (var data of cases) {
      toolRoundTrip({ id: "bold", source: data.source, select: data.select, expected: data.expected })
      var saved = savedMarkdown()
      load({ source: saved })
      selectText("notes")
      require(!editor.tools.find("bold").checked, "reloading restored bold: " + JSON.stringify(data))
      require(savedMarkdown() === saved, "reloading changed the saved text: " + JSON.stringify(data))
    }
  }

  function textColorTool() {
    load({ source: "- [x] **Mushrooms**\n- [ ] Milk\n" })
    selectText("Mushrooms")
    var tool = editor.tools.find("textColor")
    var original = savedMarkdown()
    var button = keys.findChild(editor, "editingTool-textColor")
    require(button && button.visible, "Text color button missing")
    keys.waitForRendering(button)
    keys.mouseClick(button)
    keys.tryVerify(function() { return tool.panelOpen }, 1000)
    var holder = keys.findChild(editor, "editingPopupHolder-textColor")
    var popup = Array.from(holder.data).find(function(object) {
      return object.objectName === "editingPopup-textColor"
    })
    keys.tryVerify(function() { return popup && popup.opened }, 1000)
    var swatch = keys.findChild(popup.contentItem, "textColor-7")
    keys.tryVerify(function() { return swatch && swatch.visible }, 1000)
    require(swatch && swatch.visible, "palette did not open: " + swatch)
    keys.mouseClick(swatch)
    var colored = '- [x] <span style="color:#3dadff;">**Mushrooms**</span>\n- [ ] Milk\n'
    require(savedMarkdown() === colored, "color did not preserve the checklist and bold: " + savedMarkdown())
    editor.undo()
    require(savedMarkdown() === original, "color was not one undo step")
    editor.redo()
    require(savedMarkdown() === colored, "color redo failed")
    load({ source: colored })
    selectText("Mushrooms")
    editor.tool("textColor")
    keys.tryVerify(function() { return popup.opened }, 1000)
    var reset = keys.findChild(popup.contentItem, "textColor-reset")
    keys.waitForRendering(reset)
    keys.mouseClick(reset, reset.width / 2, reset.height / 2)
    require(savedMarkdown() === original, "reset removed other formatting: " + savedMarkdown())
    editor.undo()
    require(savedMarkdown() === colored, "reset was not one undo step")
    editor.redo()
    require(savedMarkdown() === original, "reset redo failed")

    load({ source: "start \n" })
    editor.setCursorPosition(editor.plainText().length)
    var beforeTyping = editor.plainText()
    editor.tool("textColor")
    tool.choose("#ff0000")
    keys.keyClick(Qt.Key_R)
    require(savedMarkdown().indexOf('<span style="color:#ff0000;">r</span>') >= 0,
            "color did not apply to newly typed text: " + savedMarkdown())
    editor.undo()
    require(editor.plainText() === beforeTyping, "typing color needs more than one undo: " + editor.plainText())
    require(savedMarkdown().indexOf("<span") < 0, "undo left colored typing behind")
    editor.redo()
    editor.tool("textColor")
    tool.choose("")
    keys.keyClick(Qt.Key_X)
    require(savedMarkdown().indexOf('</span>x') >= 0, "reset did not clear pending color: " + savedMarkdown())

    load({ source: "word\n" })
    selectText("word")
    editor.tool("textColor")
    editor.setCursorPosition(0)
    require(!tool.choose("#ff0000"), "a stale selection accepted color")
    require(savedMarkdown() === "word\n", "stale palette changed the document")
    editor.enabledTools = ["bold"]
    require(!editor.tool("textColor"), "unsupported provider accepted color")
    editor.enabledTools = null
    load({ source: "```\ncode\n```\n" })
    require(!editor.tool("textColor"), "color was offered in a code block")
  }

  function toolPermissions() {
    load({ source: "word\n" })
    selectText("word")
    editor.enabledTools = ["italic", "h2"]
    var before = editor.documentHtml()
    require(!editor.tool("bold"), "disabled tool ran through command dispatch")
    keys.keyClick(Qt.Key_B, Qt.ControlModifier)
    require(editor.documentHtml() === before, "disabled shortcut reached native formatting")
    require(editor.tools.menuTools("heading").map(function(tool) {
      return tool.toolId
    }).join(",") === "h2", "provider heading restrictions were lost")
    require(!editor.tool("h1") && !editor.tool("h3") && !editor.tool("p"),
            "disabled heading options ran through command dispatch")
    var button = keys.findChild(editor, "editingTool-bold")
    require(!button || !button.visible, "disabled toolbar button remained visible")
    keys.keyClick(Qt.Key_I, Qt.ControlModifier)
    require(read() === "*word*\n", "enabled shortcut did not execute its tool")
    editor.readOnly = true
    before = editor.documentHtml()
    require(!editor.tool("italic"), "read-only command ran")
    keys.keyClick(Qt.Key_I, Qt.ControlModifier)
    require(editor.documentHtml() === before, "read-only shortcut changed the note")
    editor.readOnly = false
    editor.plain = true
    require(!editor.tool("italic"), "formatting ran on plain text")
    editor.plain = false
    editor.hasNote = false
    require(!editor.tool("italic"), "formatting ran without a note")
    editor.hasNote = true
    editor.showNotice("Notice", "No document here")
    require(!editor.tool("italic"), "formatting ran behind a notice")
    editor.clearNotice()
    require(!editor.tool("missing-tool"), "unknown tool was reported as successful")
  }

  function toolDiscovery() {
    load({ source: "word\n" })
    require(editor.tools.find("greeting") !== null, "new file was not discovered")
    selectText("word")
    var button = keys.findChild(editor, "editingTool-greeting")
    require(button && button.visible, "new file did not get a toolbar button")
    keys.mouseClick(button, button.width / 2, button.height / 2)
    require(read() === "Hello\n", "discovered button did not run its action")
    editor.undo()
    require(read() === "word\n", "extension edit was not one undo step")
    editor.focusEditor()
    selectText("word")
    keys.keyClick(Qt.Key_G, Qt.ControlModifier | Qt.ShiftModifier)
    require(read() === "Hello\n", "new file did not get its shortcut")
    require(/ctrl\+shift\+g +Insert greeting/.test(editor.keybindings.helpText),
            "new shortcut was missing from help")
  }

  function toolRebinding() {
    load({ source: "word\n" })
    selectText("word")
    editor.keybindings.overrides = [{ command: "tool/bold", keys: ["Ctrl+Alt+B"] }]
    try {
      require(editor.tools.find("bold").shortcutLabel === "ctrl+alt+b", "tooltip did not follow override")
      keys.keyClick(Qt.Key_B, Qt.ControlModifier)
      require(read() === "word\n", "old binding still formatted text")
      keys.keyClick(Qt.Key_B, Qt.ControlModifier | Qt.AltModifier)
      require(read() === "**word**\n", "new tool binding did not execute")
      editor.undo()
      editor.keybindings.overrides = [{ command: "tool/bold", keys: [] }]
      selectText("word")
      keys.keyClick(Qt.Key_B, Qt.ControlModifier)
      require(read() === "word\n", "unbound key still formatted text")
      require(editor.tools.find("bold").shortcutLabel === "", "unbound tooltip still displayed a shortcut")
      require(editor.tool("bold"), "unbinding must leave the toolbar action available")
      require(read() === "**word**\n", "unbound action did not execute from toolbar")
    } finally {
      editor.keybindings.overrides = []
    }
  }

  function toolPopup(id) {
    var holder = keys.findChild(editor, "editingPopupHolder-" + id)
    require(holder !== null, "missing popup holder for " + id)
    return Array.from(holder.data).find(function(object) {
      return object.objectName === "editingPopup-" + id
    })
  }

  function toolLinkPanel() {
    load({ source: "word\n" })
    selectText("word")
    var link = editor.tools.find("link")
    editor.tool("link")
    keys.wait(20)
    require(link.panelOpen && keys.findChild(toolPopup("link").contentItem, "linkUrl"), "tool-owned panel was not loaded")
    link.linkUrl = "https://example.com/?a=1&b=2"
    link.linkText = "A&B <word>"
    require(link.editor.current(link.panelContext), "link context changed while opening panel: " + JSON.stringify(link.panelContext) + " -> " + JSON.stringify(editor.editContext()))
    var insert = keys.findChild(toolPopup("link").contentItem, "insertLink")
    keys.mouseMove(insert, insert.width / 2, insert.height / 2)
    keys.waitForRendering(insert)
    keys.mouseClick(insert, insert.width / 2, insert.height / 2)
    require(read() === "[A&B \\<word>](https://example.com/?a=1&b=2)\n", "link text or URL was not escaped correctly: " + JSON.stringify(read()))
    editor.undo()
    require(read() === "word\n", "link insertion was not one undo step")
    selectText("word")
    editor.tool("link")
    load({ source: "different note\n" })
    require(!link.panelOpen, "link panel survived a note change")
    link.submit()
    require(read() === "different note\n", "old link panel changed the new note")
    editor.tool("link")
    editor.setCursorPosition(3)
    link.submit()
    require(read() === "different note\n", "link panel used a different selection")
    editor.tool("link")
    editor.enabledTools = []
    require(!link.panelOpen, "link panel survived losing provider support")
  }

  function toolRegistryValidation() {
    var original = editor.toolDirectory
    var contributed = editor.toolContributions
    var packaged = Platform.env("NOTE_NOTE_TEST_PLUGIN_TOOLS")
    function contribution(id, file, builtin) {
      return { id: id, url: packaged + "/" + file + ".qml", builtin: builtin }
    }
    try {
      editor.toolDirectory = Platform.env("NOTE_NOTE_TEST_INVALID_TOOLS")
      editor.toolContributions = [
        contribution("external", "External", false),
        contribution("okay", "Claim", false),
        contribution("other", "Renamed", false),
        contribution("packaged", "Packaged", true),
        contribution("packaged", "PackagedAgain", false)
      ]
      keys.tryVerify(function() { return editor.tools.find("okay") !== null }, 3000)
      require(editor.tools.ready && editor.tools.tools.length === 5,
              "invalid definitions prevented a valid tool from loading")
      require(editor.tools.errors.length === 7, "invalid tool diagnostics were incomplete: " + editor.tools.errors)
      require(editor.tools.find("duplicate") === null, "a duplicate id won by discovery order")
      require(editor.tools.find("external") !== null, "a package's tool did not load")
      require(editor.tools.find("okay").label === "Okay", "a package took the application's tool id")
      require(editor.tools.find("packaged").label === "Packaged", "a package took a built-in package's tool id")
      require(editor.tools.find("other") === null && editor.tools.find("renamed") === null,
              "a tool loaded under an id its manifest does not give it")
      require(editor.tools.find("reserved").shortcutLabel === "", "a tool took an app shortcut")
      require(editor.tools.find("undo").shortcutLabel === "", "a tool took the editor's undo shortcut")
      require(editor.keybindings.diagnostics.length === 2, "shortcut conflicts were not reported")
      require(editor.tools.find("menuShortcut") === null, "a dropdown took an executable shortcut")
    } finally {
      editor.toolDirectory = original
      editor.toolContributions = contributed
      keys.tryVerify(function() {
        return editor.tools.find("greeting") !== null && editor.tools.find("currentMonth") !== null
      }, 3000)
    }
    require(editor.tools.errors.length === 0, "reloading a valid directory retained old diagnostics")
  }

  function toolMenuAndTyping() {
    load({ source: "word\n" })
    require(editor.tools.menuTools("heading").map(function(tool) {
      return tool.toolId
    }).join(",") === "h1,h2,h3,p", "Heading must contain all four styles in order")
    var button = keys.findChild(editor, "editingTool-heading")
    require(button && button.visible && button.enabled, "Heading dropdown is missing")
    keys.waitForRendering(button)
    var popup = Array.from(button.data).find(function(object) {
      return object.objectName === "editingPopup-heading"
    })
    var choices = [
      { id: "h1", expected: "# word\n", scale: 2.0 },
      { id: "h2", expected: "## word\n", scale: 1.5 },
      { id: "h3", expected: "### word\n", scale: 1.17 },
      { id: "p", expected: "word\n", scale: 1.0 }
    ]
    for (var i = 0; i < choices.length; i++) {
      var choice = choices[i]
      require(!keys.findChild(editor, "editingTool-" + choice.id), "heading choice has a separate toolbar button")
      load({ source: choice.id === "p" ? "## word\n" : "word\n" })
      selectText("word")
      keys.mouseClick(button, button.width / 2, button.height / 2)
      keys.tryVerify(function() { return popup && popup.opened }, 3000)
      var option = keys.findChild(popup.contentItem, "editingMenu-" + choice.id)
      require(option && option.visible && option.width > 50, "heading option has no usable menu row")
      keys.waitForRendering(option)
      require(option.font.pixelSize === Math.round(Style.font.body * choice.scale)
              && option.font.bold === (choice.id !== "p"), "heading preview does not match its style")
      var original = editor.documentHtml()
      keys.mouseClick(option, option.width / 2, option.height / 2)
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      require(read() === choice.expected && !popup.opened, choice.id + " did not apply and dismiss")
      editor.undo()
      require(read() === (choice.id === "p" ? "## word\n" : "word\n"), "heading choice was not one undo step")
    }
    load({ source: "word\n" })
    editor.enabledTools = ["h2", "bold"]
    keys.mouseClick(button, button.width / 2, button.height / 2)
    keys.tryVerify(function() { return popup.opened }, 3000)
    var row = keys.findChild(popup.contentItem, "editingMenu-h2")
    require(row && row.visible && row.width > 50, "discovered menu action has no usable row: "
            + (row ? JSON.stringify({ visible: row.visible, width: row.width }) : "missing"))
    var before = editor.documentHtml()
    keys.mouseClick(row, row.width / 2, row.height / 2)
    keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
    require(read() === "## word\n", "menu action did not dispatch its heading tool")
    keys.mouseClick(button, button.width / 2, button.height / 2)
    keys.tryVerify(function() { return popup.opened }, 3000)
    editor.enabledTools = ["bold"]
    require(!button.visible && !popup.opened, "dropdown remained visible after losing all supported members")
    editor.enabledTools = null
    load({ source: "- item\n" })
    editor.setCursorPosition(editor.plainText().indexOf("item") + 2)
    keys.tryVerify(function() { return editor.inList }, 3000)
    require(!button.visible && !editor.tool("h1"), "heading dropdown was available inside a list")
    editor.enabledTools = ["bold"]
    load({ source: "word\n" })
    editor.setCursorPosition(4)
    keys.keyClick(Qt.Key_B, Qt.ControlModifier)
    keys.keyClick(Qt.Key_X)
    require(read() === "word**x**\n", "pending formatting did not follow typing")
    keys.keyClick(Qt.Key_Left)
    keys.keyClick(Qt.Key_Left)
    keys.keyClick(Qt.Key_Y)
    require(read() === "woryd**x**\n", "moving the caret did not end pending formatting")
  }

  function toolbarOverflow() {
    load({ source: "word\n" })
    var originalWidth = test.width
    var viewport = keys.findChild(editor, "editingToolViewport")
    require(viewport, "toolbar has no scrolling viewport")
    try {
      for (var width of [320, 460, 1100]) {
        test.width = width
        keys.waitForRendering(editor)
        keys.wait(20)
        var insert = keys.findChild(editor, "editingTool-insert")
        var insertPosition = insert.mapToItem(editor, 0, 0)
        require(insertPosition.x + insert.width <= editor.width
                && editor.width - insertPosition.x - insert.width < Style.spacing.lg,
                "Insert is not pinned to the right at width " + width)
        require(editor.toolbarHeight === editor.toolbarRowHeight + Style.spacing.hairline,
                "toolbar grew beyond one row at width " + width)
        for (var tool of editor.tools.toolbarTools) {
          var button = keys.findChild(editor, "editingTool-" + tool.toolId)
          require(button && Math.abs(button.mapToItem(editor, 0, 0).y - insertPosition.y) < 0.5,
                  tool.toolId + " wrapped at width " + width)
        }
        if (width < 1100) {
          require(viewport.contentWidth > viewport.width, "narrow toolbar does not overflow")
          var before = viewport.contentX
          keys.mouseWheel(viewport, viewport.width / 2, viewport.height / 2, 0, -120)
          keys.tryVerify(function() {
            return viewport.contentX > before
          }, 1000)
          require(insert.mapToItem(editor, 0, 0).x === insertPosition.x,
                  "scrolling moved Insert")
          var popup = openInsertMenu()
          var popupPosition = popup.contentItem.mapToItem(editor, -popup.leftPadding, 0)
          require(popupPosition.x >= 0 && popupPosition.x + popup.width <= editor.width,
                  "Insert menu escaped the narrow editor")
          popup.dismiss()
        } else {
          require(viewport.contentX === 0 && viewport.contentWidth <= viewport.width,
                  "widening the editor left the tools scrolled")
        }
      }
      test.width = 320
      keys.waitForRendering(editor)
      keys.mouseWheel(viewport, viewport.width / 2, viewport.height / 2, 0, -12000)
      keys.tryVerify(function() {
        return Math.abs(viewport.contentX - (viewport.contentWidth - viewport.width)) < 0.5
      }, 1000)
      selectText("word")
      clickEditingTool("quote")
      keys.tryVerify(function() {
        return read() === "> word\n"
      }, 3000)
      editor.undo()
      editor.enabledTools = []
      keys.tryVerify(function() {
        return viewport.contentX === 0
      }, 1000)
      require(keys.findChild(editor, "editingTool-insert").visible,
              "losing formatting tools hid Insert")
    } finally {
      test.width = originalWidth
      editor.enabledTools = null
      viewport.contentX = 0
    }
  }

  function diacriticsRegions() {
    var cases = [
      { region: "RO", expected: "ăâîșțĂÂÎȘȚ" },
      { region: "ro", expected: "ăâîșțĂÂÎȘȚ" },
      { region: "MD", expected: "ăâîșțĂÂÎȘȚ" },
      { region: "PL", expected: "ąćęłńóśźżĄĆĘŁŃÓŚŹŻ" },
      { region: "MX", expected: "áéíñóúüÁÉÍÑÓÚÜ" },
      { region: "DE", expected: "äöüßÄÖÜẞ" },
      { region: "CH", expected: "äöüÄÖÜ" },
      { region: "TR", expected: "çğıöşüÇĞİÖŞÜ" },
      { region: "US", expected: "" },
      { region: "", expected: "" },
      { region: "constructor", expected: "" }
    ]
    for (var data of cases) {
      var alphabet = Diacritics.alphabet(Diacritics.regionLanguage(data.region))
      var characters = alphabet ? alphabet.lower + alphabet.upper : ""
      require(characters === data.expected, "unexpected diacritics for " + data.region + ": " + characters)
    }
    var languages = Diacritics.languages()
    require(languages.length === Object.keys(Diacritics.alphabets).length && languages.every(function(option) {
      return option.label === Diacritics.alphabet(option.value).name
    }), "the language choices do not name every alphabet")
    require(Diacritics.alphabet("constructor") === null, "an object property was taken for a language")
    var tool = editor.tools.find("diacritics")
    require(!tool.systemRegion.started, "the region was detected before the picker was first opened")
    load({ source: "Text\n" })
    editor.tool("diacritics")
    var popup = diacriticsPopup()
    require(tool.systemRegion.timeZone === "Europe/Bucharest" && tool.countryCode === "RO",
            "the system timezone did not identify Romania: " + tool.systemRegion.timeZone + "/" + tool.countryCode
              + " ready=" + tool.systemRegion.ready + " error=" + tool.systemRegion.error)
    require(tool.language === "ro" && tool.characters.join("") === "ăâîșțĂÂÎȘȚ",
            "an English interface did not preselect the system timezone's Romanian letters")
    require(keys.findChild(popup.contentItem, "diacritics-ă").activeFocus,
            "the first opening did not focus the timezone language's first letter")
    tool.cancelPanel()
  }

  function diacriticsPopup() {
    // The first opening waits for the region, and the popup is built then.
    keys.tryVerify(function() { return editor.tools.find("diacritics").panelOpen }, 3000)
    var holder = keys.findChild(editor, "editingPopupHolder-diacritics")
    require(holder, "diacritics popup holder missing")
    var popup = Array.from(holder.data).find(function(object) {
      return object.objectName === "editingPopup-diacritics"
    })
    keys.tryVerify(function() { return popup && popup.opened }, 1000)
    require(popup && popup.opened, "diacritics picker did not open")
    keys.waitForRendering(popup.contentItem)
    return popup
  }

  function diacriticsInsertion() {
    var tool = editor.tools.find("diacritics")
    var originalRegion = tool.countryCode
    try {
      tool.countryCode = "RO"
      load({ source: "BeforeAfter\n" })
      editor.setCursorPosition(6)
      // Providers restrict document constructs, but all support literal text.
      editor.enabledTools = []
      var menu = openInsertMenu()
      var row = keys.findChild(menu.contentItem, "editingMenu-diacritics")
      require(row && row.visible, "Diacritics missing from Insert for a provider with no formatting tools")
      keys.mouseClick(row, row.width / 2, row.height / 2)
      var popup = diacriticsPopup()
      require(!menu.opened, "opening Diacritics left Insert open")
      var letter = keys.findChild(popup.contentItem, "diacritics-ș")
      require(letter && letter.visible && letter.Accessible.name === "Insert ș", "Romanian comma-below letter missing")
      keys.mouseClick(letter, letter.width / 2, letter.height / 2)
      require(savedMarkdown() === "BeforeșAfter\n", "diacritic missed the caret: " + savedMarkdown())
      require(editor.cursorPosition() === 7 && !tool.panelOpen, "inserting did not advance the caret and close the picker")
      require(keys.findChild(editor, "noteBody").activeFocus, "inserting did not restore editor focus")
      editor.undo()
      require(savedMarkdown() === "BeforeAfter\n", "diacritic insertion was not one undo step")
      editor.redo()
      require(savedMarkdown() === "BeforeșAfter\n", "diacritic redo failed")
      load({ source: savedMarkdown() })
      require(savedMarkdown() === "BeforeșAfter\n", "diacritic changed after save/reload")

      selectText("After")
      editor.tool("diacritics")
      popup = diacriticsPopup()
      var first = keys.findChild(popup.contentItem, "diacritics-ă")
      require(first.activeFocus, "picker did not focus the first letter")
      keys.keyClick(Qt.Key_Down)
      keys.keyClick(Qt.Key_Right)
      keys.keyClick(Qt.Key_Return)
      require(savedMarkdown() === "BeforeșÂ\n", "keyboard selection did not insert an uppercase letter")
      editor.undo()
      require(savedMarkdown() === "BeforeșAfter\n", "selection replacement was not one undo step")

      var cases = [
        { source: "**ab**\n", expected: "**ațb**\n" },
        { source: "- ab\n", expected: "- ațb\n" },
        { source: "| ab |\n|---|\n", expected: "| ațb |\n|---|\n" },
        { source: "```\nab\n```\n", expected: "```\națb\n```\n" }
      ]
      for (var data of cases) {
        load({ source: data.source })
        editor.setCursorPosition(editor.plainText().indexOf("ab") + 1)
        require(editor.tool("diacritics") && tool.choose("ț"), "diacritics unavailable in an editable block")
        require(savedMarkdown() === data.expected, "diacritic changed its surrounding format: " + savedMarkdown())
        editor.undo()
        require(savedMarkdown() === data.source, "undo did not restore the original block")
      }
      editor.enabledTools = null
      load({ source: "start\n" })
      editor.setCursorPosition(5)
      editor.tool("bold")
      editor.tool("diacritics")
      require(tool.choose("ă"), "pending bold rejected a diacritic")
      keys.keyClick(Qt.Key_X)
      require(savedMarkdown() === "start**ăx**\n", "diacritics lost pending formatting")
      editor.undo()
      editor.undo()
      require(savedMarkdown() === "start\n", "formatted diacritic could not be undone")
    } finally {
      tool.cancelPanel()
      tool.countryCode = originalRegion
    }
  }

  function diacriticsLanguageChoice() {
    var tool = editor.tools.find("diacritics")
    var originalRegion = tool.countryCode
    try {
      tool.countryCode = "RO"
      load({ source: "word\n" })
      editor.setCursorPosition(4)
      editor.tool("diacritics")
      var popup = diacriticsPopup()
      var language = keys.findChild(popup.contentItem, "diacriticsLanguage")
      var first = keys.findChild(popup.contentItem, "diacritics-ă")
      require(language && language.visible && first.mapToItem(language, 0, 0).y >= language.height,
              "the language choice is not above the letters")
      require(language.displayText === "Română", "the timezone did not preselect Romanian: " + language.displayText)
      require(first.activeFocus, "picker did not focus the first letter")
      keys.keyClick(Qt.Key_Up)
      require(language.activeFocus, "Up from the first row did not reach the language")

      language.open()
      keys.tryVerify(function() { return language.popupOpen }, 3000)
      var steps = language.indexOfValue("pl") - language.currentIndex
      for (var i = 0; i < Math.abs(steps); i++) {
        keys.keyClick(steps > 0 ? Qt.Key_Down : Qt.Key_Up)
      }
      keys.keyClick(Qt.Key_Return)
      require(tool.panelOpen && tool.language === "pl" && language.displayText === "Polski",
              "choosing Polish did not switch the picker: " + language.displayText)
      require(!tool.choose("ș") && tool.panelOpen, "picker accepted a letter of the language it left")
      var letter = keys.findChild(popup.contentItem, "diacritics-ł")
      require(letter && letter.visible, "choosing Polish did not show its letters")
      keys.mouseClick(letter, letter.width / 2, letter.height / 2)
      require(savedMarkdown() === "wordł\n", "the chosen language's letter was not inserted: " + savedMarkdown())

      tool.countryCode = "DE"
      editor.tool("diacritics")
      popup = diacriticsPopup()
      require(language.displayText === "Polski" && keys.findChild(popup.contentItem, "diacritics-ą").activeFocus,
              "the chosen language did not outlast the picker and the timezone")
      tool.cancelPanel()

      tool.chosenLanguage = ""
      tool.countryCode = "US"
      require(editor.tools.menuTools("insert").some(function(entry) {
        return entry.toolId === "diacritics"
      }), "a region without an alphabet hid Diacritics from Insert")
      editor.tool("diacritics")
      popup = diacriticsPopup()
      keys.tryVerify(function() { return language.activeFocus }, 1000)
      require(language.displayText === "Choose a language" && tool.characters.length === 0,
              "a region without an alphabet preselected a language: " + language.displayText)
      require(!tool.choose("ă") && tool.panelOpen, "picker accepted a letter before a language was chosen")
    } finally {
      tool.cancelPanel()
      tool.chosenLanguage = ""
      tool.countryCode = originalRegion
    }
  }

  function diacriticsGuards() {
    var tool = editor.tools.find("diacritics")
    var originalRegion = tool.countryCode
    try {
      tool.countryCode = "RO"
      load({ source: "word\n" })
      editor.setCursorPosition(2)
      editor.tool("diacritics")
      diacriticsPopup()
      keys.keyClick(Qt.Key_Escape)
      require(!tool.panelOpen && savedMarkdown() === "word\n", "Escape inserted a diacritic")

      editor.tool("diacritics")
      diacriticsPopup()
      keys.mouseClick(viewBar, viewBar.width - 5, viewBar.height / 2)
      require(!tool.panelOpen && savedMarkdown() === "word\n", "outside click inserted a diacritic")

      editor.tool("diacritics")
      editor.setCursorPosition(0)
      require(!tool.choose("ă") && savedMarkdown() === "word\n", "stale caret accepted a diacritic")
      editor.tool("diacritics")
      load({ source: "other\n" })
      require(!tool.choose("ă") && savedMarkdown() === "other\n", "changed note accepted a diacritic")

      editor.tool("diacritics")
      require(!tool.choose("a") && tool.panelOpen, "picker accepted a character outside its alphabet")
      tool.countryCode = "PL"
      require(!tool.choose("ă") && tool.panelOpen, "picker accepted a letter of the region it left")

      tool.countryCode = "RO"
      editor.readOnly = true
      require(!tool.panelOpen && !editor.tool("diacritics") && !tool.choose("ă"), "read-only note accepted a diacritic")
      require(savedMarkdown() === "other\n", "cancelled picker changed the note")
    } finally {
      editor.readOnly = false
      tool.cancelPanel()
      tool.countryCode = originalRegion
    }
  }

  function diacriticsWithoutHelper() {
    keys.tryVerify(function() { return helperlessEditor.tools.ready }, 3000)
    var tool = helperlessEditor.tools.find("diacritics")
    var originalRegion = tool.countryCode
    try {
      tool.countryCode = "RO"
      var cases = [
        { source: "ab\n", expected: "așb\n" },
        { source: "**ab**\n", expected: "**așb**\n" },
        { source: "- ab\n", expected: "- așb\n" },
        { source: "```\nab\n```\n", expected: "```\nașb\n```\n" }
      ]
      for (var data of cases) {
        helperlessLoad(data.source, "b")
        var caret = helperlessEditor.cursorPosition()
        require(helperlessEditor.tool("diacritics"), "diacritics unavailable without the native helper")
        keys.tryVerify(function() { return tool.panelOpen }, 3000)
        require(tool.choose("ș"), "diacritic rejected without the native helper")
        require(helperlessMarkdown() === data.expected, "helperless insertion changed the block: " + helperlessMarkdown())
        require(helperlessEditor.cursorPosition() === caret + 1, "helperless insertion did not advance the caret")
      }
    } finally {
      tool.cancelPanel()
      tool.countryCode = originalRegion
    }
  }

  function toolLayout() {
    load({ source: "word\n" })
    var expectedInsert = ["insertMonth", "rule", "link", "table", "diacritics"]
    require(editor.tools.menuTools("insert").map(function(tool) {
      return tool.toolId
    }).join(",") === expectedInsert.join(","), "default Insert menu is missing its insertion tools")
    require(editor.tools.menuTools("insertMonth").map(function(tool) {
      return tool.toolId
    }).join(",") === "currentMonth,nextMonth,customMonth", "Insert month does not contain the calendar tools in order")
    require(editor.tools.topLevelTools.length === editor.tools.tools.length - 8,
            "default layout should keep insertion tools inside Insert")
    editor.toolbarLayout = [[{ dropdown: "insert", items: [] }]]
    var insert = keys.findChild(editor, "editingTool-insert")
    require(insert && insert.visible && !insert.enabled, "empty Insert should be visible and disabled")
    var originalBold = editor.tools.find("bold")
    var before = editor.documentHtml()
    editor.toolbarLayout = [["italic", "bold"], [{ dropdown: "insert", items: ["greeting", "table", "link"] }], ["h1", "h2", "h3", "p"]]
    require(editor.tools.find("bold") === originalBold, "layout change recreated action instances")
    require(editor.documentHtml() === before, "layout change altered the document")
    require(editor.tools.topLevelTools.slice(0, 4).map(function(tool) {
      return tool.toolId
    }).join(",") === "italic,bold,insert,heading", "configured order did not reach the toolbar")
    require(editor.tools.topLevelTools.filter(function(tool) {
      return tool.toolId === "heading"
    }).length === 1, "legacy heading entries produced duplicate dropdowns")
    require(editor.tools.groupFor("italic") === editor.tools.groupFor("bold")
            && editor.tools.groupFor("bold") !== editor.tools.groupFor("insert"), "configured grouping was lost")
    require(editor.tools.menuTools("insert").map(function(tool) {
      return tool.toolId
    }).join(",") === "greeting,table,link", "dropdown order was lost")
    require(!keys.findChild(editor, "editingTool-greeting"), "dropdown member also appears directly")
    var italic = keys.findChild(editor, "editingTool-italic")
    var bold = keys.findChild(editor, "editingTool-bold")
    keys.waitForRendering(bold)
    require(italic.mapToItem(editor, 0, 0).x < bold.mapToItem(editor, 0, 0).x,
            "visible buttons did not follow the configured order")
    selectText("word")
    keys.mouseClick(bold, bold.width / 2, bold.height / 2)
    require(read() === "**word**\n", "reordered button did not execute")
    editor.undo()
    selectText("word")
    keys.keyClick(Qt.Key_G, Qt.ControlModifier | Qt.ShiftModifier)
    require(read() === "Hello\n", "moving an extension into a dropdown broke its shortcut")
    editor.undo()
    selectText("word")
    editor.tool("link")
    require(editor.tools.find("link").panelOpen, "dropdown link tool did not open its panel")
    editor.toolbarLayout = []
    require(!editor.tools.find("link").panelOpen, "layout change left a stale panel open")
    editor.tools.find("link").submit()
    require(read() === "word\n", "stale panel changed the note after rearranging")
    var ids = editor.tools.topLevelTools.map(function(tool) { return tool.toolId })
    require(ids.length === editor.tools.tools.length
            && ids.join(",") === ids.slice().sort(function(a, b) { return a.localeCompare(b) }).join(","),
            "omitted tools did not all appear at the end in ID order")
    editor.toolbarLayout = [[{ dropdown: "insert", items: ["h2", "h1", "h3", "p"] }], ["heading"]]
    require(editor.tools.menuTools("insert").map(function(tool) {
      return tool.toolId
    }).join(",") === "heading", "legacy heading choices did not stay together inside Insert")
    require(!keys.findChild(editor, "editingTool-heading"), "nested Heading also appeared on the toolbar")
    var popup = openInsertMenu()
    var heading = keys.findChild(popup.contentItem, "editingMenu-heading")
    require(heading && heading.subMenu, "Heading did not render as a submenu")
    keys.mouseClick(heading, heading.width / 2, heading.height / 2)
    keys.tryVerify(function() { return heading.subMenu.opened }, 3000)
    var normal = keys.findChild(heading.subMenu.contentItem, "editingMenu-p")
    require(normal && normal.visible, "nested Heading lost its fixed choices")
    popup.dismiss()
  }

  function openInsertMenu() {
    var button = keys.findChild(editor, "editingTool-insert")
    require(button && button.enabled, "Insert is unavailable")
    keys.waitForRendering(button)
    keys.mouseClick(button, button.width / 2, button.height / 2)
    var popup = Array.from(button.data).find(function(object) {
      return object.objectName === "editingPopup-insert"
    })
    keys.tryVerify(function() { return popup && popup.opened }, 3000)
    require(popup && popup.opened, "Insert did not open")
    return popup
  }

  // Without capabilities, Insert keeps only tools that insert plain text,
  // such as Diacritics in a supported region, and no emptied submenu.
  function insertKeepsOnlyPlainText() {
    return editor.tools.menuTools("insert").every(function(tool) {
      return !tool.isMenu && tool.capability === ""
    })
  }

  function openMonthMenu() {
    var popup = openInsertMenu()
    var row = keys.findChild(popup.contentItem, "editingMenu-insertMonth")
    require(row && row.visible && row.arrow.visible, "Insert month has no submenu arrow")
    keys.mouseClick(row, row.width / 2, row.height / 2)
    keys.tryVerify(function() { return row.subMenu.opened }, 3000)
    require(popup.opened && row.subMenu.opened, "month submenu did not open beside Insert")
    return row.subMenu
  }

  function toolSubmenus() {
    load({ source: "word\n" })
    var before = editor.documentHtml()
    var popup = openInsertMenu()
    var group = keys.findChild(popup.contentItem, "editingMenu-insertMonth")
    keys.mouseMove(group, group.width / 2, group.height / 2)
    keys.tryVerify(function() { return group.subMenu.opened }, 3000)
    require(popup.opened && group.subMenu.opened, "hover did not open the child menu")
    var child = group.subMenu
    var first = child.itemAt(0)
    keys.mouseMove(first, first.width / 2, first.height / 2)
    keys.wait(250)
    require(popup.opened && child.opened, "moving into the child closed the parent")
    keys.keyClick(Qt.Key_Left)
    require(popup.opened && !child.opened, "Left did not return to the parent menu")
    keys.keyClick(Qt.Key_Right)
    keys.tryVerify(function() { return child.opened }, 3000)
    require(child.opened, "Right did not reopen the submenu")
    keys.mouseClick(editor, editor.width / 2, editor.height - 30)
    require(!popup.opened && !child.opened, "outside click did not dismiss the menu tree")
    child = openMonthMenu()
    keys.keyClick(Qt.Key_Escape)
    require(!child.opened, "Escape did not close the submenu")
    keys.keyClick(Qt.Key_Escape)
    child = openMonthMenu()
    editor.enabledTools = []
    require(!child.opened && insertKeepsOnlyPlainText(),
            "unsupported descendants left an empty submenu")
    editor.enabledTools = null
    child = openMonthMenu()
    editor.readOnly = true
    require(!child.opened, "submenu stayed open after the note became read-only")
    editor.readOnly = false
    child = openMonthMenu()
    editor.toolbarLayout = [[{ dropdown: "insert", items: ["currentMonth", "customMonth"] }]]
    require(editor.tools.menuTools("insert").map(function(tool) {
      return tool.toolId
    }).join(",") === "currentMonth,customMonth", "existing flat layouts stopped working")
    popup = openInsertMenu()
    require(popup.count === 2 && !popup.itemAt(0).subMenu, "layout change left the old submenu in place")
    popup.close()
    require(editor.documentHtml() === before, "navigating menus changed the document")
  }

  function calendarDates() {
    var cases = [
      { date: [2021, 1, 15], locale: "en_GB", first: 1, offset: 0, days: 28, weeks: 4 },
      { date: [2021, 1, 15], locale: "en_US", first: 0, offset: 1, days: 28, weeks: 5 },
      { date: [2024, 1, 29], locale: "ro_RO", first: 1, offset: 3, days: 29, weeks: 5 },
      { date: [2024, 1, 29], locale: "ar_EG", first: 6, offset: 5, days: 29, weeks: 5 },
      { date: [2026, 2, 8], locale: "en_GB", first: 1, offset: 6, days: 31, weeks: 6 },
      { date: [2026, 10, 1], locale: "en_US", first: 0, offset: 0, days: 30, weeks: 5 },
      { date: [2000, 1, 1], locale: "en_GB", first: 1, offset: 1, days: 29, weeks: 5 },
      { date: [2100, 1, 1], locale: "en_GB", first: 1, offset: 0, days: 28, weeks: 4 },
      { date: [2026, 11, 31], locale: "en_GB", first: 1, offset: 1, days: 31, weeks: 5 },
      { date: [2027, 0, 1], locale: "en_GB", first: 1, offset: 4, days: 31, weeks: 5 },
      { date: [1, 1, 1], locale: "en_GB", first: 1, offset: 3, days: 28, weeks: 5 },
      { date: [4, 1, 1], locale: "en_GB", first: 1, offset: 6, days: 29, weeks: 5 },
      { date: [99, 1, 1], locale: "en_GB", first: 1, offset: 6, days: 28, weeks: 5 },
      { date: [9999, 1, 1], locale: "en_GB", first: 1, offset: 0, days: 28, weeks: 4 }
    ]
    for (var i = 0; i < cases.length; i++) {
      var data = cases[i]
      var locale = Qt.locale(data.locale)
      require(locale.firstDayOfWeek === data.first, "unexpected first weekday for " + data.locale)
      var lines = Calendar.markdown(data.date[0], data.date[1], locale).split("\n")
      require(lines[0] === locale.standaloneMonthName(data.date[1], Locale.LongFormat) + " " + data.date[0],
              "calendar label lost its localized month or year")
      var headers = lines[2].split("|").slice(1, -1).map(function(cell) { return cell.trim() })
      for (var h = 0; h < 7; h++) {
        require(headers[h] === locale.standaloneDayName((data.first + h) % 7, Locale.ShortFormat),
                "weekday labels do not follow " + data.locale)
      }
      var rows = lines.slice(4)
      require(rows.length === data.weeks, "wrong week count for " + data.date)
      var cells = []
      for (var r = 0; r < rows.length; r++) {
        var row = rows[r].split("|").slice(1, -1).map(function(cell) { return cell.trim() })
        require(row.length === 7, "calendar week does not have seven days")
        cells = cells.concat(row)
      }
      require(cells.indexOf("1") === data.offset, "month starts under the wrong weekday for " + data.date)
      var dates = cells.filter(function(cell) { return cell !== "" })
      require(dates.length === data.days, "wrong day count for " + data.date)
      for (var d = 0; d < data.days; d++) {
        require(cells[data.offset + d] === String(d + 1), "missing or duplicate day for " + data.date)
      }
    }
  }

  function calendarInsertion(id) {
    load({ source: "Before\n\nAfter\n" })
    editor.enabledTools = ["table"]
    editor.setCursorPosition(0)
    var tool = editor.tools.find(id)
    var popup = openMonthMenu()
    var row = keys.findChild(popup.contentItem, "editingMenu-" + id)
    require(row && row.visible, id + " is missing from Insert month")
    var before = editor.documentHtml()
    var today = new Date()
    var month = today.getMonth() + (id === "nextMonth" ? 1 : 0)
    var year = today.getFullYear()
    if (month === 12) {
      month = 0
      year++
    }
    var expected = "Before\n\n" + Calendar.markdown(year, month, Qt.locale()) + "\n\nAfter\n"
    keys.mouseClick(row, row.width / 2, row.height / 2)
    keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
    require(!popup.opened, "executing a month action left its submenu open")
    require(!tool.panel && !editor.tools.find("customMonth").panelOpen,
            id + " opened a picker instead of inserting immediately")
    require(savedMarkdown() === expected, "calendar did not save with the expected month and weekday order: " + savedMarkdown())
    editor.undo()
    require(savedMarkdown() === "Before\n\nAfter\n", "calendar insertion was not one undo step")
    editor.redo()
    require(savedMarkdown() === expected, "calendar redo changed the dates")
    load({ source: expected })
    require(savedMarkdown() === expected, "calendar changed after reloading saved Markdown")
    editor.setCursorPosition(editor.plainText().indexOf("15"))
    editor.updateInTable()
    require(editor.inTable && editor.tools.canExecute(tool), "calendar is unavailable inside another table")
    load({ source: "word\n" })
    editor.enabledTools = []
    require(!editor.tool(id) && insertKeepsOnlyPlainText(),
            "calendar bypassed table capability restrictions")
    editor.enabledTools = ["table"]
    editor.readOnly = true
    require(!editor.tool(id), "calendar changed a read-only document")
  }

  function nestedTableInsertion(id) {
    var source = "| Parent | Neighbour |\n|---|---|\n| beforeafter | untouched |\n"
    load({ source: source })
    editor.enabledTools = ["table"]
    editor.setCursorPosition(editor.plainText().indexOf("beforeafter") + "before".length)
    editor.updateInTable()
    require(editor.inTable, "nested insertion fixture did not enter its cell")
    var before = editor.documentHtml()
    require(editor.tool(id), "table insertion is disabled inside a cell")
    keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
    var saved = savedMarkdown()
    require((saved.match(/<table>/g) || []).length === 2, "inserted table did not stay nested: " + saved)
    require(saved.indexOf("before") >= 0 && saved.indexOf("after") >= 0 && saved.indexOf("untouched") >= 0,
            "nested insertion changed neighbouring text")
    editor.undo()
    require(savedMarkdown() === source, "nested insertion was not one undo step")
    editor.redo()
    require(savedMarkdown() === saved, "nested insertion redo changed its structure")
    load({ source: saved })
    require(savedMarkdown() === saved, "nested table did not survive saving and reloading")
    if (id === "table") {
      require(editor.plainText().indexOf("\uFDD0\uFDD0\uFDD0\uFDD0\uFDD1") >= 0,
              "nested table's empty cells contain extra characters after reloading: " + JSON.stringify(editor.plainText()))
    }
    var marker = id === "currentMonth" ? "15" : "\uFDD0\uFDD0\uFDD0\uFDD0\uFDD1"
    // An empty table's first cell starts immediately after its opening marker.
    var markerOffset = id === "currentMonth" ? 0 : 1
    editor.setCursorPosition(editor.plainText().indexOf(marker) + markerOffset)
    editor.updateInTable()
    var inner = editor.tableContext()
    require(inner && inner.columns === (id === "currentMonth" ? 7 : 2), "caret is not in the inserted table")
    require(editor.tool("addRow"), "inner row tool is unavailable")
    require(editor.tableContext().rows === inner.rows + 1, "row was not added to the innermost table")
    editor.undo()
    require(savedMarkdown() === saved, "inner row undo changed the outer table")
    editor.setCursorPosition(editor.plainText().indexOf(marker) + markerOffset)
    editor.updateInTable()
    require(editor.tool("addCol"), "inner column tool is unavailable")
    require(editor.tableContext().columns === inner.columns + 1, "column was not added to the innermost table")
    editor.setCursorPosition(editor.plainText().indexOf("untouched"))
    editor.updateInTable()
    require(editor.tableContext().columns === 2 && editor.tableContext().rows === 2,
            "editing an inner table resized the outer table")
    editor.undo()
    require(savedMarkdown() === saved, "inner column undo changed the outer table")
    editor.setCursorPosition(editor.plainText().indexOf(marker) + markerOffset)
    editor.updateInTable()
    require(editor.tool("delCol"), "inner column deletion is unavailable")
    require(editor.tableContext().columns === inner.columns - 1, "column was deleted from the wrong table")
    editor.undo()
    require(savedMarkdown() === saved, "inner column deletion did not undo cleanly")
    if (id === "currentMonth") {
      editor.setCursorPosition(editor.plainText().indexOf("15"))
      editor.updateInTable()
      editor.tool("delRow")
      require(editor.tableContext().rows === inner.rows - 1, "row was deleted from the wrong table")
      editor.undo()
      require(savedMarkdown() === saved, "inner row deletion did not undo cleanly")
    }
    editor.setCursorPosition(editor.plainText().indexOf("untouched"))
    editor.updateInTable()
    editor.tool("addCol")
    require(editor.tableContext().columns === 3, "outer table cannot be edited around a nested table")
    require((savedMarkdown().match(/<table>/g) || []).length === 2, "editing the outer table lost its child")
    load({ source: saved })
    editor.setCursorPosition(editor.plainText().indexOf(marker) + markerOffset)
    editor.updateInTable()
    before = editor.documentHtml()
    editor.tool("table")
    keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
    var deep = savedMarkdown()
    require((deep.match(/<table>/g) || []).length === 3, "a third level of tables was flattened")
    load({ source: deep })
    require(savedMarkdown() === deep, "three table levels did not survive a reload")
  }

  function customMonthInsertion() {
    var source = "Before\n\nAfter\n"
    load({ source: source })
    editor.enabledTools = ["table"]
    editor.setCursorPosition(0)
    var tool = editor.tools.find("customMonth")
    var popup = openMonthMenu()
    var row = keys.findChild(popup.contentItem, "editingMenu-customMonth")
    require(row && row.visible, "custom month is missing from Insert")
    keys.mouseClick(row, row.width / 2, row.height / 2)
    var year = keys.findChild(toolPopup("customMonth").contentItem, "customMonthYear")
    var month = keys.findChild(toolPopup("customMonth").contentItem, "customMonthMonth")
    keys.tryVerify(function() { return tool.panelOpen && year.activeFocus }, 3000)
    var today = new Date()
    require(tool.yearText === String(today.getFullYear()) && tool.selectedMonth === today.getMonth(),
            "custom month did not default to the current local date")
    require(savedMarkdown() === source, "opening the picker changed the note")
    month.open()
    keys.tryVerify(function() { return month.popupOpen }, 3000)
    var direction = today.getMonth() > 1 ? Qt.Key_Up : Qt.Key_Down
    for (var i = 0; i < Math.abs(today.getMonth() - 1); i++) {
      keys.keyClick(direction)
    }
    keys.keyClick(Qt.Key_Return)
    require(tool.selectedMonth === 1 && !month.popupOpen, "month selection did not choose February")
    year.forceActiveFocus()
    keys.keyClick(Qt.Key_A, Qt.ControlModifier)
    typeText("2024")
    require(tool.yearText === "2024", "typed year did not reach the tool")
    var insert = keys.findChild(toolPopup("customMonth").contentItem, "insertCustomMonth")
    keys.mouseClick(insert, insert.width / 2, insert.height / 2)
    keys.tryVerify(function() { return !tool.panelOpen }, 3000)
    var expected = "Before\n\n" + Calendar.markdown(2024, 1, Qt.locale()) + "\n\nAfter\n"
    keys.tryVerify(function() { return editor.plainText().indexOf("29") >= 0 }, 3000)
    require(savedMarkdown() === expected, "selected month or year was not inserted at the captured position")
    // A stationary pointer must not hit-test a table layout midway through
    // Undo while the syntax highlighter reports changed links.
    var body = keys.findChild(editor, "noteBody")
    var cell = body.positionToRectangle(editor.plainText().indexOf("29"))
    keys.mouseMove(body, cell.x + 2, cell.y + cell.height / 2)
    keys.wait(50)
    editor.undo()
    require(savedMarkdown() === source, "custom month was not one undo step")
    editor.redo()
    require(savedMarkdown() === expected, "custom month redo changed the calendar")
    load({ source: expected })
    require(savedMarkdown() === expected, "custom month changed after reloading")

    source = "| Parent | Neighbour |\n|---|---|\n| beforeafter | untouched |\n"
    load({ source: source })
    editor.setCursorPosition(editor.plainText().indexOf("beforeafter") + 6)
    editor.tool("customMonth")
    keys.tryVerify(function() { return tool.panelOpen && year.activeFocus }, 3000)
    year.selectAll()
    typeText("2024")
    tool.selectedMonth = 1
    keys.keyClick(Qt.Key_Return)
    keys.tryVerify(function() { return editor.plainText().indexOf("29") >= 0 }, 3000)
    var nested = savedMarkdown()
    require((nested.match(/<table>/g) || []).length === 2 && nested.indexOf("untouched") >= 0,
            "custom month did not insert inside its original cell")
    editor.undo()
    require(savedMarkdown() === source, "nested custom month did not undo cleanly")
    load({ source: nested })
    require(savedMarkdown() === nested, "nested custom month changed after reloading")
  }

  function customMonthPanelGuards() {
    var source = "Unchanged\n"
    load({ source: source })
    var tool = editor.tools.find("customMonth")
    editor.tool("customMonth")
    var year = keys.findChild(toolPopup("customMonth").contentItem, "customMonthYear")
    var month = keys.findChild(toolPopup("customMonth").contentItem, "customMonthMonth")
    var insert = keys.findChild(toolPopup("customMonth").contentItem, "insertCustomMonth")
    var notice = keys.findChild(toolPopup("customMonth").contentItem, "toolFormNotice")
    var hint = notice.text
    keys.tryVerify(function() { return year.activeFocus }, 3000)
    keys.keyClick(Qt.Key_Backspace)
    require(!tool.valid && !insert.enabled && !tool.submit() && tool.panelOpen,
            "an empty year was inserted or closed the picker")
    require(notice.text === "Enter a year from 1 to 9999.", "the footer did not say why the year is refused")
    typeText("0")
    require(!tool.valid && !insert.enabled, "year zero was accepted")
    year.selectAll()
    typeText("2024")
    require(notice.text === hint, "the footer kept the error for a valid year")
    keys.keyClick(Qt.Key_Escape)
    require(!tool.panelOpen && savedMarkdown() === source, "Escape did not cancel without editing")
    editor.tool("customMonth")
    keys.tryVerify(function() { return year.activeFocus }, 3000)
    keys.mouseClick(editor, editor.width / 2, editor.height - 30)
    require(!tool.panelOpen && savedMarkdown() === source, "an outside click did not cancel without editing")
    editor.tool("customMonth")
    keys.tryVerify(function() { return year.activeFocus }, 3000)
    editor.setCursorPosition(3)
    require(!tool.submit() && savedMarkdown() === source, "picker submitted at a changed cursor")
    editor.tool("customMonth")
    month.open()
    keys.tryVerify(function() { return month.popupOpen }, 3000)
    load({ source: "Another note\n" })
    require(!tool.panelOpen && !month.popupOpen && !tool.submit(), "old picker survived a note change")
    require(savedMarkdown() === "Another note\n", "old picker edited the next note")
    editor.tool("customMonth")
    editor.tool("link")
    require(!tool.panelOpen && !tool.panelContext && editor.tools.find("link").panelOpen,
            "opening another tool kept a pending month picker")
    editor.tool("customMonth")
    editor.readOnly = true
    require(!tool.panelOpen && !tool.submit() && !editor.tool("customMonth"), "picker bypassed read-only mode")
    editor.readOnly = false
    editor.tool("customMonth")
    editor.enabledTools = []
    require(!tool.panelOpen && !tool.submit() && !editor.tool("customMonth"), "picker bypassed table capability")
  }

  function fixedTableStructure() {
    editor.fixedTableStructure = true
    try {
      load({ source: "| A | B |\n|---|---|\n| one | two |\n\nAfter\n" })
      editor.setCursorPosition(editor.plainText().indexOf("two") + 3)
      var before = editor.documentHtml()
      for (var id of ["addRow", "delRow", "addCol", "delCol"]) {
        require(!editor.tool(id), id + " ran in a fixed table")
      }
      require(!editor.changeTable("insertRows", 1, 1), "direct edit changed a fixed table")
      require(editor.documentHtml() === before, "a refused tool changed the document")
      require(editor.fitPaste("<table><tr><td>nested</td></tr></table>").lacking.length === 0,
              "fixed rows blocked a nested paste")
      keys.keyClick(Qt.Key_X)
      require(editor.plainText().indexOf("twox") >= 0, "fixed table refused text")
      keys.keyClick(Qt.Key_Return)
      keys.keyClick(Qt.Key_Return)
      require(editor.tableContext().rows === 2, "double Enter resized a fixed table")
      editor.setCursorPosition(editor.plainText().indexOf("After"))
      editor.updateInTable()
      require(editor.tools.canExecute(editor.tools.find("currentMonth")), "calendar unavailable outside a table")
      require(editor.tool("table"), "top-level table unavailable")
      nestedTableEmptyCell()
    } finally {
      editor.fixedTableStructure = false
    }
  }

  function nestedTableEnter() {
    var source = "<table><tr><td><p>Parent</p></td><td><p>Neighbour</p></td></tr><tr><td><p>before</p>"
      + "<table><tr><td><p>Inner</p></td><td><p>Header</p></td></tr><tr><td><p>first</p></td><td><p>last</p></td></tr></table>"
      + "<p>after</p></td><td><p>untouched</p></td></tr></table>\n"
    load({ source: source })
    editor.setCursorPosition(editor.plainText().indexOf("last") + 4)
    keys.keyClick(Qt.Key_Return)
    keys.keyClick(Qt.Key_Return)
    var cell = editor.tableContext()
    require(cell && cell.rows === 3 && cell.row === 2 && cell.column === 0,
            "double Enter did not enter a new row of the inner table")
    require((savedMarkdown().match(/<table>/g) || []).length === 2, "double Enter flattened the table")
    editor.undo()
    editor.undo()
    require(savedMarkdown() === source, "undoing double Enter changed nested table contents")
    editor.setCursorPosition(editor.plainText().indexOf("after"))
    editor.updateInTable()
    require(editor.inTable && editor.tableContext().columns === 2 && editor.tableContext().row === 1,
            "the paragraph after a nested table lost its parent cell context")
  }

  function nestedTableEmptyCell() {
    var source = "| Parent | Neighbour |\n|---|---|\n|  | untouched |\n"
    var ids = ["table", "currentMonth"]
    for (var i = 0; i < ids.length; i++) {
      load({ source: source })
      editor.setCursorPosition(editor.plainText().indexOf("Neighbour") + "Neighbour".length + 1)
      editor.updateInTable()
      require(editor.inTable && editor.tableContext().row === 1, "empty cell fixture selected the wrong cell")
      var before = editor.documentHtml()
      editor.tool(ids[i])
      keys.tryVerify(function() { return editor.documentHtml() !== before }, 3000)
      var saved = savedMarkdown()
      require((saved.match(/<table>/g) || []).length === 2 && saved.indexOf("untouched") >= 0,
              "inserting into an empty cell lost a table or neighbour")
      editor.undo()
      require(savedMarkdown() === source, "empty-cell insertion did not undo cleanly")
      load({ source: saved })
      require(savedMarkdown() === saved, "empty-cell insertion gained or lost content when reloaded")
    }
  }

  function tableBackspace() {
    var table = "| A | B |\n|---|---|\n| one | two |\n"
    var nested = "<table><tr><td><p>Parent</p></td><td><p>Neighbour</p></td></tr><tr><td><p>before</p>"
      + "<table><tr><td><p>Inner</p></td></tr><tr><td><p>value</p></td></tr></table><p>after</p>"
      + "</td><td><p>untouched</p></td></tr></table>\n"
    var cases = [
      { name: "only table", source: table, expected: "" },
      { name: "surrounding paragraphs", source: "Before\n\n" + table + "\nAfter\n", expected: "Before\n\nAfter\n" },
      { name: "first of two tables", source: table + "\nBetween\n\n" + table, expected: "\u00a0\n\nBetween\n\n" + table },
      { name: "second of two tables", source: table + "\nBetween\n\n" + table, index: 1, expected: table + "\nBetween\n" },
      { name: "inner table", source: nested,
        expected: "<table><tr><td><p>Parent</p></td><td><p>Neighbour</p></td></tr>"
                + "<tr><td><p>before</p><p>after</p></td><td><p>untouched</p></td></tr></table>\n" },
      { name: "parent with inner table", source: nested, index: 1, expected: "" }
    ]
    for (var i = 0; i < cases.length; i++) {
      var data = cases[i]
      load(data)
      var original = editor.plainText()
      editor.setCursorPosition(tableEnd(original, data.index || 0) + 1)
      keys.keyClick(Qt.Key_Backspace)
      var saved = savedMarkdown()
      require(saved === data.expected, data.name + ": Backspace did not remove exactly its table: " + saved)
      var deleted = editor.plainText()
      editor.undo()
      require(editor.plainText() === original && savedMarkdown() === data.source,
              data.name + ": one undo did not restore the complete table")
      editor.redo()
      require(editor.plainText() === deleted && savedMarkdown() === saved,
              data.name + ": redo did not restore the deletion")
      load({ source: saved })
      require(savedMarkdown() === saved, data.name + ": deletion changed after save/reload")
    }
  }

  function tableBackspaceBoundaries() {
    var source = "| A | B |\n|---|---|\n| one | two |\n\nAfter\n"
    load({ source: source })
    editor.setCursorPosition(editor.plainText().indexOf("one"))
    keys.keyClick(Qt.Key_Backspace)
    require(savedMarkdown() === source, "Backspace at the start of a cell removed its table")
    editor.setCursorPosition(editor.plainText().indexOf("After") + 1)
    keys.keyClick(Qt.Key_Backspace)
    require(savedMarkdown() === source.replace("After", "fter"), "ordinary Backspace after a table stopped deleting text")
    load({ source: source })
    selectText("After")
    keys.keyClick(Qt.Key_Backspace)
    require(editor.plainText().indexOf("After") < 0 && cells() === 4,
            "Backspace with a text selection removed the table")
    load({ source: source })
    editor.setCursorPosition(tableEnd(editor.plainText(), 0) + 1)
    editor.readOnly = true
    keys.keyClick(Qt.Key_Backspace)
    require(savedMarkdown() === source, "Backspace deleted a read-only table")
  }

  function checkboxBackspace() {
    var body = keys.findChild(editor, "noteBody")
    for (var checked of [false, true]) {
      for (var mode of ["empty", "text", "cleared", "nested"]) {
        var content = mode === "empty" || mode === "nested" ? "\u00a0" : "word"
        var item = '<ul><li class="' + (checked ? "checked" : "unchecked") + '">' + content + '</li></ul>'
        if (mode === "nested") {
          item = '<table border="1"><tr><td>' + item + '</td></tr></table>'
        }
        load({ html: '<table border="1"><tr><td>' + item
          + '</td><td><ul><li class="unchecked">Keep</li></ul></td></tr></table>' })
        require(editor.checkBoxes.length === 2, "fixture did not show both checkboxes")
        var target = editor.checkBoxes[0].position
        editor.setCursorPosition(target)
        if (mode === "cleared") {
          body.select(target, target + content.length)
          keys.keyClick(Qt.Key_Delete)
          require(editor.checkBoxes.length === 2, "deleting the text removed its checkbox")
        }
        var original = editor.documentHtml()
        var originalText = editor.plainText()
        var originalCells = cells()
        keys.keyClick(Qt.Key_Backspace)
        require(editor.blockInfoAt(target).kind !== "list", "Backspace did not remove list membership")
        require(editor.checkBoxes.length === 1 && editor.checkBoxes[0].position === editor.plainText().indexOf("Keep"),
                "Backspace left a stray checkbox on the paragraph: " + mode)
        require(editor.plainText() === originalText && cells() === originalCells,
                "removing the checkbox changed cell contents or structure")
        var removed = editor.documentHtml()
        editor.undo()
        require(editor.documentHtml() === original && editor.checkBoxes.length === 2
                && editor.checkBoxes[0].checked === checked, "undo did not restore the checkbox and its state")
        editor.redo()
        require(editor.documentHtml() === removed && editor.checkBoxes.length === 1, "redo left a stray checkbox")
        editor.setCursorPosition(target)
        keys.keyClick(Qt.Key_Backspace)
        require(editor.checkBoxes.length === 1, "removing the remaining indent moved a checkbox onto the cell border")
        var saved = savedMarkdown()
        load({ source: saved })
        require(editor.checkBoxes.length === 1 && savedMarkdown() === saved,
                "removed checkbox reappeared after saving")
      }
    }
  }

  function listPrefix(id) {
    return { todo: "- [ ] ", ul: "- ", ol: "1. " }[id]
  }

  function listFormatAt(text) {
    var position = editor.plainText().indexOf(text)
    var inspector = keys.findChild(editor, "nativeTextBlocks").item
    return inspector.blocks().find(function(block) {
      return block.position <= position && block.end >= position
    })
  }

  // Space after a typed list prefix on an empty paragraph makes the item.
  function typedListPrefixes() {
    var cases = [
      { typed: "1.", expected: "1. Item\n" },
      { typed: "1)", expected: "1. Item\n" },
      { typed: "3.", expected: "3. Item\n" },
      { typed: "-", expected: "- Item\n" },
      { typed: "*", expected: "- Item\n" },
      { typed: "[]", expected: "- [ ] Item\n" },
      { typed: "[ ]", expected: "- [ ] Item\n" }
    ]
    for (var data of cases) {
      load({ source: "" })
      typeText(data.typed + " Item")
      require(savedMarkdown() === data.expected, data.typed + " did not start its list: " + savedMarkdown())
    }
    for (var letter of [{ typed: "b.", style: "lower-alpha" }, { typed: "C)", style: "upper-alpha" }]) {
      load({ source: "" })
      typeText(letter.typed + " Item")
      var saved = savedMarkdown()
      require(saved.indexOf(letter.style) >= 0 && saved.indexOf("<li>Item</li>") >= 0,
              letter.typed + " did not start a lettered list: " + saved)
      load({ source: saved })
      require(savedMarkdown() === saved, letter.typed + " changed on reload: " + savedMarkdown())
    }
    load({ source: "1. One\n2. Two\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    keys.keyClick(Qt.Key_Return)
    typeText("3. Three")
    require(savedMarkdown() === "1. One\n2. Two\n3. Three\n", "the next number did not continue the list: " + savedMarkdown())
  }

  // Only an otherwise empty paragraph outside code turns into a list.
  function typedListPrefixesStayText() {
    load({ source: "Text\n" })
    editor.setCursorPosition(0)
    typeText("1. ")
    require(editor.plainText() === "1. Text" && editor.blockInfoAt(0).kind !== "list",
            "a prefix typed before text started a list: " + editor.plainText())
    load({ source: "```\ncode\n```\n" })
    editor.setCursorPosition(editor.plainText().indexOf("code") + 4)
    keys.keyClick(Qt.Key_Return)
    typeText("1. ")
    require(editor.blockInfoAt(editor.cursorPosition()).kind === "code", "a prefix typed in code started a list")
    // A heading line and a quote line hold no list item: the prefix is the
    // heading's or the quote's text.
    load({ source: "Intro\n\n## Title\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    editor.setHeading(2)
    typeText("2. Goals")
    require(savedMarkdown() === "Intro\n\n## Title\n\n## 2. Goals\n",
            "a prefix typed on a heading started a list: " + JSON.stringify(savedMarkdown()))
    load({ source: "> quoted\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    typeText("- item")
    require(savedMarkdown() === "> quoted\n\n> \\- item\n",
            "a prefix typed in a quote started a list: " + JSON.stringify(savedMarkdown()))
    // A real caret move on plain text: a note opened next takes the caret's
    // character and block formats otherwise (docs/known-bugs.md).
    load({ source: "Text\n" })
    editor.setCursorPosition(2)
  }

  // Backspace or undo right after the conversion leaves the prefix as typed;
  // later, Backspace at the item's start takes only the marker.
  function typedListBackspace() {
    load({ source: "" })
    typeText("1. ")
    require(editor.blockInfoAt(0).kind === "list", "1. did not start a list")
    keys.keyClick(Qt.Key_Backspace)
    require(editor.plainText() === "1. " && editor.blockInfoAt(0).kind !== "list" && editor.cursorPosition() === 3,
            "Backspace did not give back the typed prefix: " + JSON.stringify(editor.plainText()))
    keys.keyClick(Qt.Key_Backspace)
    require(editor.plainText() === "1.", "a second Backspace did not delete the typed space: " + JSON.stringify(editor.plainText()))

    load({ source: "" })
    typeText("- ")
    keys.keyClick(Qt.Key_Z, Qt.ControlModifier)
    require(editor.plainText() === "- " && editor.blockInfoAt(0).kind !== "list",
            "undo did not give back the typed prefix: " + JSON.stringify(editor.plainText()))

    load({ source: "" })
    typeText("1. Item")
    editor.setCursorPosition(editor.plainText().indexOf("Item"))
    keys.keyClick(Qt.Key_Backspace)
    require(savedMarkdown() === "Item\n" && editor.blockInfoAt(0).kind !== "list",
            "a later Backspace did more than take the marker off: " + savedMarkdown())
  }

  // A typed prefix works in an empty table cell, and keeps a style switched
  // on before it for the item's text.
  function typedListEdges() {
    load({ source: "| Header | Other |\n|---|---|\n|  | untouched |\n" })
    var target = editor.cellStart(2)
    editor.setCursorPosition(target)
    var originalCells = cells()
    typeText("1. Item")
    require(editor.blockInfoAt(target).kind === "list", "1. did not start a list in the cell")
    require(cells() === originalCells, "typing a list changed the table's cells")
    var saved = savedMarkdown()
    require(saved.indexOf("<li>Item</li>") >= 0 && saved.indexOf("untouched") >= 0,
            "the cell's list was not saved: " + saved)
    load({ source: saved })
    require(savedMarkdown() === saved, "the cell's list changed on reload: " + savedMarkdown())

    load({ source: "Above\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    keys.keyClick(Qt.Key_B, Qt.ControlModifier)
    typeText("1. Item")
    require(savedMarkdown() === "Above\n\n1. **Item**\n", "Bold switched on before the prefix was lost: " + savedMarkdown())
  }

  // A list sits flush with the paragraphs around it, its marker close to the margin.
  function listSpacing() {
    var body = keys.findChild(editor, "noteBody")
    load({ source: "Above\n\nBelow\n" })
    var paragraphGap = body.positionToRectangle(editor.plainText().indexOf("Below")).y
      - body.positionToRectangle(0).y
    load({ source: "Above\n\n- Item\n\nBelow\n" })
    var text = editor.plainText()
    var item = body.positionToRectangle(text.indexOf("Item"))
    var above = body.positionToRectangle(0)
    var below = body.positionToRectangle(text.indexOf("Below"))
    require(item.y - above.y === paragraphGap && below.y - item.y === paragraphGap,
            "a list keeps space above or below: " + JSON.stringify([paragraphGap, item.y - above.y, below.y - item.y]))
    require(item.x - above.x === Math.round(body.font.pixelSize * 1.5),
            "a list level is not sized to the font: " + (item.x - above.x))
  }

  function listIndentCycle(id, styles) {
    load({ source: listPrefix(id) + "Parent\n" + listPrefix(id) + "Target\n" })
    editor.setCursorPosition(editor.plainText().indexOf("Target") + 2)
    var body = keys.findChild(editor, "noteBody")
    var position = editor.cursorPosition()
    var original = editor.documentHtml()
    var previousX = body.positionToRectangle(position).x
    for (var depth = 2; depth <= 9; depth++) {
      keys.keyClick(Qt.Key_Tab)
      var format = listFormatAt("Target")
      require(format.listIndent === depth && format.listStyle === styles[(depth - 1) % styles.length],
              "wrong marker/depth at " + depth + ": " + JSON.stringify(format))
      require(editor.cursorPosition() === position, "Tab moved the caret within the item")
      var x = body.positionToRectangle(position).x
      require(x > previousX, "Tab did not indent the item visually")
      previousX = x
    }
    var nested = editor.documentHtml()
    editor.undo()
    require(listFormatAt("Target").listIndent === 8, "indent did not undo once")
    editor.redo()
    require(editor.documentHtml() === nested, "indent did not redo")
    var saved = savedMarkdown()
    load({ source: saved })
    require(listFormatAt("Target").listIndent === 9, "save/reload lost deep indentation")
    require(savedMarkdown() === saved, "deep list changed on reload")
    editor.setCursorPosition(position)
    for (var level = 8; level >= 1; level--) {
      keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier)
      require(listFormatAt("Target").listIndent === level, "Shift+Tab did not outdent to " + level)
    }
    require(editor.documentHtml() === original, "outdent did not restore the original list")
    keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier)
    require(!listFormatAt("Target").list, "outdent at the first level did not leave the list")
  }

  // Tab under a sublist an earlier item opened joins it, whatever marker that level took.
  function listIndentJoinsSublist() {
    load({ source: "1. One\n   1. Nested\n2. Two\n" })
    editor.setCursorPosition(editor.plainText().indexOf("Two") + 1)
    keys.keyClick(Qt.Key_Tab)
    var nested = listFormatAt("Nested"), two = listFormatAt("Two")
    require(two.listIndent === 2 && two.listStyle === nested.listStyle && two.listNumber === 2,
            "Tab did not join the sublist above: " + JSON.stringify([nested, two]))
    require(savedMarkdown() === "1. One\n   1. Nested\n   2. Two\n", "joined sublist saved as " + savedMarkdown())
  }

  // A paragraph indented with a list item takes the indent Markdown keeps, and gives it back.
  function listIndentWithParagraph() {
    load({ source: "- One\n- Two\n\nPara\n" })
    var start = editor.plainText().indexOf("Two"), end = editor.plainText().indexOf("Para") + 4
    editor.setCursorPosition(end)
    for (var i = 0; i < end - start; i++) {
      keys.keyClick(Qt.Key_Left, Qt.ShiftModifier)
    }
    keys.keyClick(Qt.Key_Tab)
    require(listFormatAt("Two").listIndent === 2 && savedMarkdown().endsWith("\n\n    Para\n"),
            "indented paragraph saved as " + JSON.stringify(savedMarkdown()))
    keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier)
    require(savedMarkdown() === "- One\n- Two\n\nPara\n", "outdent left " + JSON.stringify(savedMarkdown()))
  }

  function listStyleChoices() {
    var choices = [
      { id: "bulletDisc", menu: "ul", style: -1 },
      { id: "bulletCircle", menu: "ul", style: -2 },
      { id: "bulletSquare", menu: "ul", style: -3 },
      { id: "numberDecimal", menu: "ol", style: -4 },
      { id: "numberLowerAlpha", menu: "ol", style: -5 },
      { id: "numberUpperAlpha", menu: "ol", style: -6 },
      { id: "numberUpperRoman", menu: "ol", style: -8 },
      { id: "numberLowerRoman", menu: "ol", style: -7 }
    ]
    for (var choice of choices) {
      load({ source: "Target\n\nKeep\n" })
      editor.setCursorPosition(2)
      var arrow = keys.findChild(editor, "editingDropdown-" + choice.menu)
      require(arrow && arrow.visible && arrow.width < arrow.height, "missing compact split arrow")
      keys.mouseClick(arrow)
      var button = keys.findChild(editor, "editingTool-" + choice.menu)
      var popup = Array.from(button.data).find(function(object) {
        return object.objectName === "editingPopup-" + choice.menu
      })
      keys.tryVerify(function() { return popup && popup.opened }, 1000)
      require(!listFormatAt("Target").list, "opening the menu changed the note")
      var row = keys.findChild(popup.contentItem, "editingMenu-" + choice.id)
      require(row && row.visible, "missing style choice " + choice.id)
      keys.waitForRendering(row)
      keys.mouseClick(row, row.width / 2, row.height / 2)
      keys.tryVerify(function() { return listFormatAt("Target").listStyle === choice.style }, 1000)
      require(listFormatAt("Target").listStyle === choice.style,
              "style choice did not apply " + choice.id + ": " + JSON.stringify(listFormatAt("Target")))
      require(!listFormatAt("Keep").list, "style choice changed another paragraph")
      var styled = editor.documentHtml()
      editor.undo()
      require(!listFormatAt("Target").list, "style choice did not undo")
      editor.redo()
      require(editor.documentHtml() === styled, "style choice did not redo")
      var saved = savedMarkdown()
      load({ source: saved })
      require(listFormatAt("Target").listStyle === choice.style && savedMarkdown() === saved,
              "style did not survive save/reload: " + choice.id)
    }
  }

  function listStyleSelectionAndTables() {
    load({ source: "1. First\n2. Second\n3. Third\n" })
    editor.setCursorPosition(editor.plainText().indexOf("Second"))
    require(editor.tools.execute("numberUpperRoman"), "Roman style was unavailable")
    var middle = savedMarkdown()
    load({ source: middle })
    require(listFormatAt("First").listIndent === 1 && listFormatAt("Second").listIndent === 1
            && listFormatAt("Third").listIndent === 1, "styling a middle item nested its neighbours")
    require(listFormatAt("First").listStyle === -4 && listFormatAt("Second").listStyle === -8
            && listFormatAt("Third").listStyle === -4, "styling a middle item changed its neighbours")
    require(savedMarkdown() === middle, "mixed marker styles changed on reload")

    load({ source: "1. First\n2. Second\n3. Third\n" })
    var body = keys.findChild(editor, "noteBody")
    body.select(0, editor.plainText().indexOf("Third"))
    require(editor.tools.execute("numberUpperRoman"), "Roman style was unavailable")
    require(listFormatAt("First").listStyle === -8 && listFormatAt("Second").listNumber === 2,
            "selection did not form one Roman list")
    require(listFormatAt("Third").listStyle === -4, "exclusive selection end changed the third item")
    editor.setCursorPosition(editor.plainText().indexOf("Second"))
    keys.keyClick(Qt.Key_Tab)
    require(listFormatAt("Second").listStyle === -5, "Roman list did not nest into lowercase letters")
    keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier)
    require(listFormatAt("Second").listStyle === -8 && listFormatAt("Second").listNumber === 2,
            "outdent did not resume the parent's Roman numbering")

    load({ source: '<table><tr><td><ul><li>Parent</li><li>Target</li></ul></td><td><p>Keep</p></td></tr></table>\n' })
    editor.setCursorPosition(editor.plainText().indexOf("Target") + 1)
    keys.keyClick(Qt.Key_Tab)
    require(listFormatAt("Target").listIndent === 2 && listFormatAt("Target").listStyle === -2,
            "Tab did not nest the list inside its table cell")
    require(!listFormatAt("Keep").list && cells() === 2, "Tab changed a neighbouring table cell")
    var saved = savedMarkdown()
    load({ source: saved })
    require(savedMarkdown() === saved && listFormatAt("Target").listStyle === -2,
            "table-cell marker did not survive save/reload")
    editor.setCursorPosition(editor.plainText().indexOf("Target"))
    editor.readOnly = true
    var original = editor.documentHtml()
    keys.keyClick(Qt.Key_Tab)
    require(editor.documentHtml() === original, "Tab changed a read-only list")
    editor.readOnly = false
  }

  function styledListTyping() {
    for (var choice of [{ id: "bulletSquare", style: -3 }, { id: "numberUpperRoman", style: -8 }]) {
      load({ source: "First\n" })
      editor.setCursorPosition(5)
      require(editor.tools.execute(choice.id), "list style was unavailable")
      keys.keyClick(Qt.Key_Return)
      typeText("Second")
      require(listFormatAt("Second").listStyle === choice.style, "Enter lost the chosen list style")
      if (choice.style === -8) {
        require(listFormatAt("Second").listNumber === 2, "Enter did not continue Roman numbering")
      }
      keys.keyClick(Qt.Key_Tab)
      require(listFormatAt("Second").listIndent === 2, "Tab at the end of the document missed its list")
      keys.keyClick(Qt.Key_Backtab, Qt.ShiftModifier)
      require(listFormatAt("Second").listStyle === choice.style, "outdent lost the parent's chosen style")
      keys.keyClick(Qt.Key_Return)
      keys.keyClick(Qt.Key_Tab)
      var empty = editor.blockInfoAt(editor.cursorPosition())
      require(empty && empty.kind === "list" && empty.empty, "Tab lost the empty list item")
      typeText("Third")
      require(listFormatAt("Third").listIndent === 2, "Tab did not indent an empty item")
      var saved = savedMarkdown()
      load({ source: saved })
      require(savedMarkdown() === saved, "typed list did not survive save/reload")
    }
    load({ source: "- First\n\nAfter\n" })
    editor.setCursorPosition(5)
    keys.keyClick(Qt.Key_Tab)
    require(listFormatAt("First").listIndent === 2 && listFormatAt("First").listStyle === -2,
            "Tab at a paragraph boundary missed the first list item")
    require(!listFormatAt("After").list, "Tab affected the following paragraph")
    var indented = savedMarkdown()
    load({ source: indented })
    require(listFormatAt("First").listIndent === 2 && savedMarkdown() === indented,
            "an indented first item lost its depth on reload")
  }

  function styledListBlockTools() {
    var body = keys.findChild(editor, "noteBody")
    for (var id of ["quote", "codeblock"]) {
      load({ source: '<ol style="list-style-type:upper-roman"><li>Keep</li><li>Target</li><li>Last</li></ol>\n' })
      body.select(editor.plainText().indexOf("Target") + 1, editor.plainText().indexOf("Last"))
      var original = editor.documentHtml()
      clickEditingTool(id)
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      var target = editor.plainText().indexOf("Target")
      require(editor.blockInfoAt(target).kind === (id === "quote" ? "quote" : "code"),
              id + " did not transform the selected styled-list item")
      require(listFormatAt("Keep").listStyle === -8 && listFormatAt("Last").listStyle === -8,
              id + " changed an unselected list item")
      var saved = savedMarkdown()
      editor.undo()
      require(editor.documentHtml() === original, id + " did not undo in one step")
      editor.redo()
      require(savedMarkdown() === saved, id + " did not redo")
      load({ source: saved })
      require(savedMarkdown() === saved, id + " changed the list on reload")
    }
  }

  function listToolShortcut(id) {
    var key = { todo: Qt.Key_1, ul: Qt.Key_Period, ol: Qt.Key_Slash }[id]
    load({ source: "Target\n" })
    editor.setCursorPosition(0)
    keys.keyClick(key, Qt.ControlModifier)
    require(savedMarkdown() === listPrefix(id) + "Target\n", "the shortcut did not make the list: " + savedMarkdown())
    if (id === "todo") {
      keys.keyClick(key, Qt.ControlModifier)
      require(savedMarkdown() === "- [x] Target\n", "the shortcut did not check the checkbox: " + savedMarkdown())
    }
    keys.keyClick(key, Qt.ControlModifier)
    require(savedMarkdown() === "Target\n", "the shortcut did not take the list off again: " + savedMarkdown())
  }

  function helperlessMarkdown() {
    var result = null
    helperlessEditor.requestMarkdown(function(markdown, ok) {
      result = { markdown: markdown, ok: ok }
    })
    keys.tryVerify(function() { return result !== null }, 3000)
    require(result && result.ok, "note could not be serialized without the helper")
    return result.markdown
  }

  function helperlessLoad(source, find) {
    var rendered = null
    converter.toHtml(source, function(html, ok) {
      rendered = { html: html, ok: ok }
    })
    keys.tryVerify(function() { return rendered !== null }, 3000)
    require(rendered.ok, "fixture did not render")
    helperlessEditor.restoreDocument({ title: "", body: rendered.html, base: "" })
    helperlessEditor.setCursorPosition(helperlessEditor.plainText().indexOf(find))
  }

  // Without the native helper a list is a rewrite of the note's Markdown.
  function listToolWithoutHelper(id) {
    require(!helperlessEditor.canColorText, "the stand-in inspector was accepted")
    var source = "Above\n\nTarget\n\nBelow\n"
    var listed = source.replace("Target", listPrefix(id) + "Target")
    helperlessLoad(source, "Target")
    helperlessEditor.tools.execute(id)
    keys.tryVerify(function() { return helperlessMarkdown() === listed }, 3000)
    require(helperlessMarkdown() === listed, "the Markdown way did not make the list: " + helperlessMarkdown())
    if (id === "todo") {
      var checked = source.replace("Target", "- [x] Target")
      helperlessEditor.setCursorPosition(helperlessEditor.plainText().indexOf("Target"))
      helperlessEditor.tools.execute(id)
      keys.tryVerify(function() { return helperlessMarkdown() === checked }, 3000)
      require(helperlessMarkdown() === checked, "the Markdown way did not check the checkbox: " + helperlessMarkdown())
    }
    helperlessEditor.setCursorPosition(helperlessEditor.plainText().indexOf("Target"))
    helperlessEditor.tools.execute(id)
    keys.tryVerify(function() { return helperlessMarkdown() === source }, 3000)
    require(helperlessMarkdown() === source, "the Markdown way did not take the list off: " + helperlessMarkdown())

    var table = "| Header |\n|---|\n| Cell |\n"
    helperlessLoad(table, "Cell")
    test.helperlessStatus = []
    helperlessEditor.tools.execute(id)
    require(test.helperlessStatus.length === 1 && test.helperlessStatus[0].indexOf("native text helper") >= 0,
            "a list in a table cell was not refused with a reason: " + JSON.stringify(test.helperlessStatus))
    require(helperlessMarkdown() === table, "the refused list changed the table: " + helperlessMarkdown())
  }

  function clickEditingTool(id) {
    var button = keys.findChild(editor, "editingTool-" + id)
    // The toolbar follows the caret's context on a timer.
    keys.tryVerify(function() { return button && button.visible && button.enabled }, 1000)
    require(button && button.visible && button.enabled, id + " button is unavailable")
    // Leaving a list restores the heading menu and can move the list group.
    keys.waitForRendering(button)
    var viewport = keys.findChild(editor, "editingToolViewport")
    var position = button.mapToItem(viewport, 0, 0)
    if (position.x < 0) {
      viewport.contentX = Math.max(0, viewport.contentX + position.x)
    } else if (position.x + button.width > viewport.width) {
      viewport.contentX = Math.min(viewport.contentWidth - viewport.width,
        viewport.contentX + position.x + button.width - viewport.width)
    }
    keys.waitForRendering(button)
    keys.mouseClick(button)
  }

  function listToolTargeting(id) {
    var prefix = listPrefix(id)
    var sources = ["", "Above\n", "| Header |\n|---|\n| Cell |\n\nAfter\n"]
    for (var source of sources) {
      load({ source: source })
      editor.setCursorPosition(editor.plainText().length)
      if (source) {
        keys.keyClick(Qt.Key_Return)
      }
      var position = editor.cursorPosition()
      var original = editor.documentHtml()
      clickEditingTool(id)
      keys.tryVerify(function() { return editor.blockInfoAt(position).kind === "list" }, 3000)
      require(editor.blockInfoAt(position).kind === "list", "list missed the empty paragraph after " + source)
      require(editor.cursorPosition() === position, "list moved the caret")
      var styled = editor.documentHtml()
      editor.undo()
      require(editor.documentHtml() === original, "one undo did not restore the empty paragraph")
      editor.redo()
      require(editor.documentHtml() === styled, "redo did not restore the list")
      typeText("Target")
      require(savedMarkdown() === source + (source ? "\n" : "") + prefix + "Target\n",
              "list changed a preceding block: " + savedMarkdown())
    }
  }

  function listToolSelections(id) {
    var prefix = listPrefix(id)
    for (var backwards of [false, true]) {
      load({ source: "First\n\nSecond\n\nThird\n" })
      var body = keys.findChild(editor, "noteBody")
      var end = editor.plainText().indexOf("Third")
      body.select(backwards ? end : 0, backwards ? 0 : end)
      clickEditingTool(id)
      var expected = prefix + "First\n" + (id === "ol" ? "2. " : prefix) + "Second\n\nThird\n"
      require(savedMarkdown() === expected, "selection included the next paragraph or lost numbering: " + savedMarkdown())
      require(body.selectionStart === 0 && body.selectionEnd === end && body.cursorPosition === (backwards ? 0 : end),
              "list changed the selection")
      if (id === "todo") {
        clickEditingTool(id)
        require(savedMarkdown() === "- [x] First\n- [x] Second\n\nThird\n", "second click did not check the selected boxes: " + savedMarkdown())
      }
      clickEditingTool(id)
      require(savedMarkdown() === "First\n\nSecond\n\nThird\n", "second click did not remove selected markers")
    }
    load({ source: "- [x] Checked\n- Bullet\n\nPlain\n" })
    selectText(editor.plainText())
    clickEditingTool(id)
    var saved = savedMarkdown()
    var expectedMixed = id === "ol" ? "1. Checked\n2. Bullet\n3. Plain\n"
      : (id === "todo" ? "- [x] Checked\n- [ ] Bullet\n- [ ] Plain\n" : "- Checked\n- Bullet\n- Plain\n")
    require(saved === expectedMixed, "mixed selection did not become one consistent list: " + saved)
    if (id === "todo") {
      clickEditingTool(id)
      require(savedMarkdown() === "- [x] Checked\n- [x] Bullet\n- [x] Plain\n",
              "partly checked boxes were not all checked: " + savedMarkdown())
      clickEditingTool(id)
      require(savedMarkdown() === "Checked\n\nBullet\n\nPlain\n", "checked boxes were not removed: " + savedMarkdown())
    }
  }

  function listToolTables(id) {
    var sources = [
      "| Header | Neighbour |\n|---|---|\n| Target | untouched |\n",
      "| Header | Neighbour |\n|---|---|\n|  | untouched |\n",
      "<table><tr><td><p>Outer</p><table><tr><td><p>Target</p></td><td><p>inner neighbour</p></td></tr></table>"
        + "<p>After</p></td><td><p>untouched</p></td></tr></table>\n"
    ]
    for (var source of sources) {
      load({ source: source })
      var text = editor.plainText()
      var target = text.indexOf("Target")
      if (target < 0) {
        target = editor.cellStart(2)
      }
      editor.setCursorPosition(target)
      var original = editor.documentHtml()
      var originalCells = cells()
      clickEditingTool(id)
      keys.tryVerify(function() { return editor.blockInfoAt(target).kind === "list" }, 3000)
      require(editor.blockInfoAt(target).kind === "list", "list did not format the table cell")
      require(editor.blockInfoAt(editor.plainText().indexOf("untouched")).kind !== "list", "list changed a neighbouring cell")
      require(editor.plainText().replace(/\u00a0/g, "") === text.replace(/\u00a0/g, "") && cells() === originalCells,
              "list changed table content or structure: " + JSON.stringify([text, editor.plainText()]))
      var saved = savedMarkdown()
      require(saved.indexOf("<li") >= 0, "saving flattened the table list: " + saved)
      var styled = editor.documentHtml()
      editor.undo()
      require(editor.documentHtml() === original, "table list did not undo in one step")
      editor.redo()
      require(editor.documentHtml() === styled, "table list did not redo")
      load({ source: saved })
      require(savedMarkdown() === saved, "table list changed on reload")
      target = editor.plainText().indexOf("Target")
      if (target < 0) {
        target = editor.cellStart(2)
      }
      editor.setCursorPosition(target)
      require(editor.blockInfoAt(target).kind === "list", "reload lost the table list")
      if (id === "todo") {
        clickEditingTool(id)
        require(editor.blockInfoAt(target).kind === "list" && editor.checkBoxes.length === 1 && editor.checkBoxes[0].checked,
                "second click did not check the table checkbox")
      }
      clickEditingTool(id)
      require(editor.blockInfoAt(target).kind !== "list", "the last click did not remove the table list")
    }
  }

  function listToolTyping(id) {
    var sources = ["First\n", "| Header |\n|---|\n| First |\n"]
    for (var source of sources) {
      load({ source: source })
      var first = editor.plainText().indexOf("First")
      editor.setCursorPosition(first + 5)
      clickEditingTool(id)
      keys.keyClick(Qt.Key_Return)
      typeText("Second")
      require(editor.blockInfoAt(editor.cursorPosition()).kind === "list", "Enter did not continue the list")
      var second = editor.plainText().indexOf("Second")
      require(second > first, "typing landed above the first item")
      keys.keyClick(Qt.Key_Return)
      var position = editor.cursorPosition()
      var before = editor.documentHtml()
      keys.keyClick(Qt.Key_Return)
      require(editor.blockInfoAt(editor.cursorPosition()).kind !== "list", "second Enter did not leave the list")
      require(editor.cursorPosition() === position, "leaving the list moved to another cell or paragraph")
      editor.undo()
      require(editor.documentHtml() === before, "leaving the list did not undo in one step")
      editor.redo()
      typeText("After")
      var saved = savedMarkdown()
      load({ source: saved })
      require(savedMarkdown() === saved, "continued list changed on save/reload")
      require(editor.blockInfoAt(editor.plainText().indexOf("First")).kind === "list"
              && editor.blockInfoAt(editor.plainText().indexOf("Second")).kind === "list"
              && editor.blockInfoAt(editor.plainText().indexOf("After")).kind !== "list",
              "Enter lost the list or continued past its end")
      require(cells() === (source.indexOf("|") === 0 ? 2 : 0), "leaving the list appended a table row")
    }
  }

  function listToolBoundaries(id) {
    var prefix = listPrefix(id)
    var sources = ["Above\n\nTarget\n\nBelow\n", "| Header |\n|---|\n| Cell |\n\nTarget\n\nBelow\n"]
    for (var source of sources) {
      for (var offset of [0, 3, 6]) {
        load({ source: source })
        editor.setCursorPosition(editor.plainText().indexOf("Target") + offset)
        clickEditingTool(id)
        require(savedMarkdown() === source.replace("Target", prefix + "Target"),
                "list missed a paragraph boundary: " + savedMarkdown())
      }
    }

    load({ source: "First\n\n```\ncode\n```\n\nLast\n" })
    selectText(editor.plainText())
    clickEditingTool(id)
    require(savedMarkdown() === prefix + "First\n\n```\ncode\n```\n\n" + prefix + "Last\n",
            "list changed a code block: " + savedMarkdown())

    load({ source: "| A | B |\n|---|---|\n| One | Two |\n" })
    var body = keys.findChild(editor, "noteBody")
    body.select(editor.plainText().indexOf("One"), editor.plainText().indexOf("Two") + 3)
    clickEditingTool(id)
    require(editor.blockInfoAt(editor.plainText().indexOf("One")).kind === "list"
            && editor.blockInfoAt(editor.plainText().indexOf("Two")).kind === "list"
            && editor.blockInfoAt(editor.plainText().indexOf("A")).kind !== "list",
            "selection did not format exactly the selected cells")
    var saved = savedMarkdown()
    load({ source: saved })
    require(savedMarkdown() === saved && cells() === 4, "lists in adjacent cells changed on reload")
    if (id === "ol") {
      require((saved.match(/<ol>/g) || []).length === 2, "numbering continued into a neighbouring cell")
    }

    load({ source: "| A | B |\n|---|---|\n| One | Two |\n" })
    body.select(editor.plainText().indexOf("A"), editor.plainText().indexOf("One") + 3)
    clickEditingTool(id)
    require(editor.blockInfoAt(editor.plainText().indexOf("A")).kind === "list"
            && editor.blockInfoAt(editor.plainText().indexOf("One")).kind === "list"
            && editor.blockInfoAt(editor.plainText().indexOf("B")).kind !== "list"
            && editor.blockInfoAt(editor.plainText().indexOf("Two")).kind !== "list",
            "column selection changed cells outside the selected rectangle")
  }

  function listToolBackspace(id) {
    var body = keys.findChild(editor, "noteBody")
    var sources = [
      { source: "Target\n" },
      { source: "| Header | Neighbour |\n|---|---|\n| Target | untouched |\n" },
      { source: "| Header | Neighbour |\n|---|---|\n|  | untouched |\n", cell: 2 },
      { source: "| Header |\n|---|\n| Cell |\n\nTarget\n" },
      { source: "<table><tr><td><p>Outer</p><table><tr><td><p>Target</p></td></tr></table></td>"
          + "<td><p>untouched</p></td></tr></table>\n" },
      { source: '<table border="1"><tr><td></td><td></td></tr><tr><td></td><td></td></tr></table>\n', cell: 3 }
    ]
    for (var fixture of sources) {
      load(fixture)
      var target = fixture.cell === undefined ? editor.plainText().indexOf("Target") : editor.cellStart(fixture.cell)
      editor.setCursorPosition(target)
      var paragraphX = body.positionToRectangle(target).x
      clickEditingTool(id)
      var cell = editor.tableContext()
      var original = editor.documentHtml()
      var text = editor.plainText()
      var listX = body.positionToRectangle(target).x
      require(listX > paragraphX, "list did not indent the paragraph")
      keys.keyClick(Qt.Key_Backspace)
      require(editor.blockInfoAt(target).kind !== "list", "Backspace did not remove the list marker")
      require(Math.abs(body.positionToRectangle(target).x - paragraphX) < 0.1,
              "Backspace left the list's padding: " + body.positionToRectangle(target).x + " instead of " + paragraphX)
      require(editor.plainText() === text && editor.cursorPosition() === target,
              "removing the marker changed the cell or moved the caret")
      require(JSON.stringify(editor.tableContext()) === JSON.stringify(cell), "Backspace moved the caret to another cell")
      var removed = editor.documentHtml()
      keys.keyClick(Qt.Key_X)
      require(editor.plainText() === text.slice(0, target) + "x" + text.slice(target),
              "typing after removing the marker left its paragraph")
      editor.undo()
      require(editor.documentHtml() === removed, "undo typing changed the paragraph indentation")
      editor.undo()
      require(editor.documentHtml() === original && Math.abs(body.positionToRectangle(target).x - listX) < 0.1,
              "one undo did not restore the marker and indentation")
      editor.redo()
      require(editor.documentHtml() === removed && Math.abs(body.positionToRectangle(target).x - paragraphX) < 0.1,
              "redo did not remove the marker and indentation together")
    }
    load({ source: "Target\n" })
    editor.setCursorPosition(0)
    clickEditingTool(id)
    var listed = editor.documentHtml()
    editor.readOnly = true
    keys.keyClick(Qt.Key_Backspace)
    require(editor.documentHtml() === listed, "Backspace removed a read-only list marker")
    editor.readOnly = false
    editor.setCursorPosition(3)
    keys.keyClick(Qt.Key_Backspace)
    require(editor.plainText() === "Taget" && editor.blockInfoAt(0).kind === "list",
            "Backspace within an item removed its marker")
    body.select(0, body.length)
    keys.keyClick(Qt.Key_Backspace)
    require(editor.blockInfoAt(0).kind === "list", "Backspace on selected text removed its marker")
  }

  function quoteToolEmptyParagraphs() {
    var sources = ["", "Above\n", "| Header |\n|---|\n| Cell |\n\nAfter\n"]
    for (var source of sources) {
      load({ source: source })
      editor.setCursorPosition(editor.plainText().length)
      if (source) {
        keys.keyClick(Qt.Key_Return)
      }
      var position = editor.cursorPosition()
      var original = editor.documentHtml()
      var prefix = source + (source ? "\n" : "")
      clickEditingTool("quote")
      keys.tryVerify(function() { return editor.blockInfoAt(position).kind === "quote" }, 3000)
      require(editor.blockInfoAt(position).kind === "quote", "Quote missed the empty paragraph")
      require(editor.cursorPosition() === position, "Quote moved the caret")
      editor.updateDecorations()
      require(editor.quoteBars.length === 1, "the empty quote has no bar")
      var saved = savedMarkdown()
      require(saved === prefix + "> \u00a0\n", "saving lost the empty quote: " + saved)
      editor.undo()
      require(editor.documentHtml() === original, "one undo did not restore the empty paragraph")
      editor.redo()
      require(savedMarkdown() === saved, "redo did not restore the empty quote")

      load({ source: saved })
      editor.setCursorPosition(position)
      require(editor.blockInfoAt(position).kind === "quote", "reload lost the empty quote")
      clickEditingTool("quote")
      keys.tryVerify(function() { return editor.blockInfoAt(position).kind !== "quote" }, 3000)
      require(savedMarkdown() === source, "toggling off the empty quote changed surrounding content")
      editor.undo()
      require(editor.blockInfoAt(position).kind === "quote", "undo did not restore the toggled quote")
      editor.setCursorPosition(position)
      typeText("Target")
      require(savedMarkdown() === prefix + "> Target\n", "typing did not stay in the quote: " + savedMarkdown())
    }
  }

  function quoteToolParagraphs() {
    load({ source: "First\n\nSecond\n" })
    selectText(editor.plainText())
    clickEditingTool("quote")
    keys.tryVerify(function() { return editor.blockInfoAt(0).kind === "quote" }, 3000)
    require(savedMarkdown() === "> First\n\n> Second\n", "quoting added an empty paragraph")
    selectText(editor.plainText())
    clickEditingTool("quote")
    keys.tryVerify(function() { return editor.blockInfoAt(0).kind !== "quote" }, 3000)
    require(savedMarkdown() === "First\n\nSecond\n", "removing quotes left an empty quote between paragraphs")
  }

  // The native helper quotes in place: the click shows the quote at once,
  // as one undo step, takes list items out of their list, and quotes a
  // mixed selection whole. A heading still takes the Markdown route.
  function quoteToolNative() {
    load({ source: "First\n\n> Second\n\n- Item\n- Kept\n" })
    var original = editor.documentHtml()
    var body = keys.findChild(editor, "noteBody")
    body.select(0, editor.plainText().indexOf("Item") + 2)
    clickEditingTool("quote")
    require(editor.blockInfoAt(0).kind === "quote", "Quote did not apply as the click landed")
    require(savedMarkdown() === "> First\n\n> Second\n\n> Item\n\n- Kept\n",
            "a mixed selection was not quoted whole: " + savedMarkdown())
    editor.undo()
    require(editor.documentHtml() === original, "Quote did not undo in one step")

    load({ source: "> First\n\n> Second\n" })
    selectText(editor.plainText())
    clickEditingTool("quote")
    require(editor.blockInfoAt(0).kind !== "quote" && savedMarkdown() === "First\n\nSecond\n",
            "Quote did not come off as the click landed: " + savedMarkdown())

    load({ source: "# Title\n" })
    editor.setCursorPosition(2)
    clickEditingTool("quote")
    keys.tryVerify(function() { return editor.blockInfoAt(0).kind === "quote" }, 3000)
    require(savedMarkdown() === "> Title\n", "a heading was not quoted: " + savedMarkdown())
  }

  // A native edit and the same note reopened are one document — the block
  // and character formats a re-render gives, not only the same Markdown.
  // Reopens the note: what follows starts from the re-render. One leftover
  // of Qt's import is no difference: the block after a table keeps the
  // cell's object properties in its character format, which Qt exports as
  // an empty style attribute and draws nothing for (measured on 6.11).
  function requireAsReopened(label) {
    var bare = function(html) { return html.replace(/ style=""/g, "") }
    var edited = editor.documentHtml()
    load({ source: savedMarkdown() })
    require(bare(editor.documentHtml()) === bare(edited),
            label + " differs from the note reopened:\n" + edited + "\n--- reopened ---\n" + editor.documentHtml())
  }

  // Enter on a quote's empty last line leaves the quote in place, at once.
  function quoteLeaveNative() {
    load({ source: "> First\n\nBelow\n" })
    editor.setCursorPosition(editor.plainText().indexOf("First") + 5)
    keys.keyClick(Qt.Key_Return)
    var position = editor.cursorPosition()
    require(editor.blockInfoAt(position).kind === "quote", "Enter did not continue the quote")
    var continued = editor.documentHtml()
    keys.keyClick(Qt.Key_Return)
    require(editor.blockInfoAt(position).kind !== "quote" && editor.cursorPosition() === position,
            "the second Enter did not leave the quote as the key landed")
    typeText("Middle")
    require(savedMarkdown() === "> First\n\nMiddle\n\nBelow\n", "leaving the quote changed the note: " + savedMarkdown())
    editor.undo()
    editor.undo()
    require(editor.documentHtml() === continued, "undo did not restore the empty quote line")
    editor.redo()
    editor.redo()
    requireAsReopened("leaving a quote")

    load({ source: "> First\n\n> \u00a0\n\n> Last\n" })
    var empty = editor.plainText().indexOf("Last") - 1
    editor.setCursorPosition(empty)
    require(editor.blockInfoAt(empty).kind === "quote", "fixture has no empty quote line")
    keys.keyClick(Qt.Key_Return)
    require(editor.blockInfoAt(editor.cursorPosition()).kind === "quote", "Enter left the quote from a line above its last")
  }

  // Indent and Outdent move a plain paragraph in place, at once, as the
  // reopened note has it; a quote line keeps its quote.
  function indentNative() {
    for (var source of ["word\n", "> word\n"]) {
      load({ source: source })
      editor.setCursorPosition(1)
      var original = editor.documentHtml()
      clickEditingTool("indent")
      require(savedMarkdown() === source.replace("word", "\u00a0\u00a0\u00a0\u00a0word"),
              "Indent did not apply as the click landed: " + JSON.stringify(savedMarkdown()))
      editor.undo()
      require(editor.documentHtml() === original, "Indent did not undo in one step")
      editor.redo()
      requireAsReopened("Indent on " + JSON.stringify(source))
      editor.setCursorPosition(editor.plainText().indexOf("word"))
      clickEditingTool("outdent")
      require(savedMarkdown() === source, "Outdent did not apply as the click landed: " + JSON.stringify(savedMarkdown()))
      requireAsReopened("Outdent on " + JSON.stringify(source))
    }
    load({ source: "| Cell |\n|---|\n| one |\n\nAfter\n" })
    var body = keys.findChild(editor, "noteBody")
    body.select(editor.plainText().indexOf("one"), editor.plainText().indexOf("After") + 2)
    clickEditingTool("indent")
    var indented = savedMarkdown()
    require(indented === "| Cell |\n|---|\n| one |\n\n\u00a0\u00a0\u00a0\u00a0After\n",
            "Indent across a table changed its cells: " + JSON.stringify(indented))
  }

  // A selection crossing into a table takes the whole table, from its
  // opening mark at the end of the paragraph before it, and passes over the
  // empty block Qt keeps after it: a list styles neither of those blocks.
  function listAcrossTable() {
    load({ source: "| Cell |\n|---|\n| one |\n\nAfter\n" })
    var body = keys.findChild(editor, "noteBody")
    body.select(editor.plainText().indexOf("one"), editor.plainText().indexOf("After") + 2)
    clickEditingTool("ul")
    require(savedMarkdown() === "<table><tr><td><ul><li>Cell</li></ul></td></tr><tr><td><ul><li>one</li></ul></td></tr></table>\n\n- After\n",
            "a list across a table styled the blocks around it: " + JSON.stringify(savedMarkdown()))
  }

  // The Heading menu restyles in place, at once and in one undo step, as
  // the reopened note has it: sizes, margins and the author's bold moved
  // between a paragraph's weight and a heading's.
  function headingNative() {
    var cases = [
      { source: "word\n", id: "h1", expected: "# word\n" },
      { source: "plain **bold** *italic*\n", id: "h2", expected: "## plain **bold** *italic*\n" },
      { source: "# Title **bold**\n", id: "h3", expected: "### Title **bold**\n" },
      { source: "## head **bold**\n", id: "p", expected: "head **bold**\n" },
      { source: "- kept\n- item\n\nafter\n", id: "h1", select: ["item", "after"], expected: "- kept\n\n# item\n\n# after\n" },
      { source: "> quoted\n", id: "h2", expected: "## quoted\n" },
      { source: "> quoted\n", id: "p", expected: "quoted\n" }
    ]
    for (var data of cases) {
      load({ source: data.source })
      var body = keys.findChild(editor, "noteBody")
      var caret = data.select ? editor.plainText().indexOf(data.select[1]) + 2 : 1
      body.select(data.select ? editor.plainText().indexOf(data.select[0]) : caret, caret)
      editor.updateInTable()
      editor.updateInList()
      var original = editor.documentHtml()
      require(editor.tool(data.id), data.id + " was not executable on " + JSON.stringify(data.source))
      require(editor.documentHtml() !== original, data.id + " did not apply as the click landed on " + JSON.stringify(data.source))
      require(savedMarkdown() === data.expected, data.id + " on " + JSON.stringify(data.source) + " gave " + JSON.stringify(savedMarkdown()))
      require(editor.cursorPosition() === caret, data.id + " moved the caret")
      editor.undo()
      require(editor.documentHtml() === original, data.id + " did not undo in one step")
      editor.redo()
      requireAsReopened(data.id + " on " + JSON.stringify(data.source))
    }
    // The menu offers three levels; the helper sets all six, the last in
    // small capitals, each read from the writer's own heading markup.
    for (var level = 4; level <= 6; level++) {
      load({ source: "word **bold**\n" })
      editor.setCursorPosition(1)
      require(editor.setHeading(level), "level " + level + " did not apply in place")
      require(savedMarkdown() === "#".repeat(level) + " word **bold**\n",
              "level " + level + " gave " + JSON.stringify(savedMarkdown()))
      requireAsReopened("heading level " + level)
    }
    load({ source: "Above\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    editor.updateInTable()
    editor.updateInList()
    require(editor.tool("h1"), "h1 was not executable")
    typeText("Typed")
    // The empty line's filler stays behind the typed text until the note is
    // saved, which drops it, as an empty list item's does.
    require(savedMarkdown() === "Above\n\n# Typed\n", "typing into an empty line made a heading gave " + JSON.stringify(savedMarkdown()))
  }

  // Leaving a code block and stepping past one or a rule land in place, at
  // once, and type into a paragraph as the reopened note has it.
  function landingNative() {
    var code = "```\ncode\n```\n"
    var rule = "Above\n\n---\n\nBelow\n"
    var cases = [
      { source: code, keys: [Qt.Key_Right], expected: code + "\nAfter\n" },
      { source: "---\n", keys: [Qt.Key_Right], expected: "---\n\nAfter\n" },
      { source: code, keys: [Qt.Key_Return, Qt.Key_Return], expected: code + "\nAfter\n" },
      { source: "```\n\n```\n", keys: [Qt.Key_Return], expected: "```\n\n```\n\nAfter\n" },
      { source: rule, on: "rule", keys: [Qt.Key_Return], expected: "Above\n\n---\n\nAfter\n\nBelow\n" },
      { source: rule, on: "rule", keys: [], expected: "Above\n\n---\n\nAfter\n\nBelow\n" }
    ]
    for (var data of cases) {
      load({ source: data.source })
      // The rule is the empty block between its neighbours' text.
      editor.setCursorPosition(data.on ? editor.plainText().indexOf("Below") - 1 : editor.plainText().length)
      for (var key of data.keys) {
        keys.keyClick(key)
      }
      typeText("After")
      require(savedMarkdown() === data.expected,
              JSON.stringify(data.source) + " with " + JSON.stringify(data.keys) + " gave " + JSON.stringify(savedMarkdown()))
      requireAsReopened("landing after " + JSON.stringify(data.source) + " with " + JSON.stringify(data.keys))
    }
  }

  // The toolbar's rule and table go in at once, in one undo step, where the
  // Markdown route puts them — after the caret's block, an empty line
  // included, past a whole code block, splitting a list; the caret lands on
  // a paragraph after them when the note ends there.
  function ruleAndTableNative() {
    var blocks = { rule: "---", table: "|  |  |\n|---|---|\n|  |  |" }
    for (var id of ["rule", "table"]) {
      var block = blocks[id]
      var cases = [
        { source: "Before\n\nAfter\n", at: "efore", expected: "Before\n\n" + block + "\n\nAfter\n", stays: true },
        { source: "Before\n", at: "efore", expected: "Before\n\n" + block + "\n", lands: true },
        { source: "Before\n", enter: true, expected: "Before\n\n\u00a0\n\n" + block + "\n", lands: true },
        { source: "Before\n\n\u00a0\n\nAfter\n", at: "\u00a0", expected: "Before\n\n\u00a0\n\n" + block + "\n\nAfter\n", stays: true },
        { source: "- a\n- b\n", at: "a", expected: "- a\n\n" + block + "\n\n- b\n", stays: true },
        { source: "```\nx\ny\n```\n\nAfter\n", at: "x", expected: "```\nx\ny\n```\n\n" + block + "\n\nAfter\n", stays: true },
        { source: "> q\n\nAfter\n", at: "q", expected: "> q\n\n" + block + "\n\nAfter\n", stays: true }
      ]
      for (var data of cases) {
        var label = id + " in " + JSON.stringify(data.source) + (data.enter ? " after Enter" : "")
        load({ source: data.source })
        if (data.enter) {
          editor.setCursorPosition(editor.plainText().length)
          keys.keyClick(Qt.Key_Return)
        } else {
          editor.setCursorPosition(editor.plainText().indexOf(data.at) + (data.at === "\u00a0" ? 0 : 1))
        }
        var caret = editor.cursorPosition()
        editor.updateInTable()
        editor.updateInList()
        var original = editor.documentHtml()
        require(editor.tool(id), label + ": not executable")
        require(editor.documentHtml() !== original, label + ": did not apply as the click landed")
        require(savedMarkdown() === data.expected, label + " gave " + JSON.stringify(savedMarkdown()))
        if (data.stays) {
          require(editor.cursorPosition() === caret, label + " moved the caret")
        }
        if (data.lands) {
          require(editor.cursorPosition() === editor.plainText().length, label + " did not land the caret after the block")
          typeText("x")
          require(savedMarkdown() === data.expected + "\nx\n", label + " typed elsewhere: " + JSON.stringify(savedMarkdown()))
        }
        var edited = editor.documentHtml()
        editor.undo()
        if (data.lands) {
          editor.undo()
        }
        require(editor.documentHtml() === original, label + ": undo did not restore the note")
        editor.redo()
        if (data.lands) {
          editor.redo()
        }
        require(editor.documentHtml() === edited, label + ": redo changed the result")
        requireAsReopened(label)
      }
    }
  }

  // The Code block tool turns prose into code and back in place, at once
  // and in one undo step, with the text the Markdown route gives: code is
  // the visible text, a line per paragraph or soft break; prose is each
  // line read as Markdown reads it, whitespace collapsed and a deep indent
  // kept as the dialect's. What that route would lose, it does itself.
  function codeBlockNative() {
    var cases = [
      { source: "word\n", expected: "```\nword\n```\n" },
      { source: "**bold** and *it*\n\nsecond\n", all: true, expected: "```\nbold and it\nsecond\n```\n" },
      { source: "a\n\n\u00a0\n\nb\n", all: true, expected: "```\na\n\nb\n```\n" },
      { source: "# Title\n", expected: "```\nTitle\n```\n" },
      { source: "> q\n", expected: "```\nq\n```\n" },
      { source: "one\\\ntwo\n", expected: "```\none\ntwo\n```\n" },
      { source: "```\nold\n```\n\nnew\n", at: "new", expected: "```\nold\nnew\n```\n" },
      { source: "```\nword\n```\n", expected: "word\n" },
      { source: "```\na    b\n\n\t\tdeep\n**x**\n```\n", expected: "a b\n\n\u00a0\n\n" + "\u00a0".repeat(8) + "deep\n\n\\*\\*x\\*\\*\n" },
      // An indent too shallow for the dialect's goes, trailing whitespace
      // goes, and a tab reaches the next fourth column (expandtabs).
      { source: "```\n  lead\ntrail  \n \tx\n```\n", expected: "lead\n\ntrail\n\n" + "\u00a0".repeat(4) + "x\n" }
    ]
    for (var data of cases) {
      var label = "Code block on " + JSON.stringify(data.source)
      load({ source: data.source })
      var body = keys.findChild(editor, "noteBody")
      if (data.all) {
        body.select(0, editor.plainText().length)
      } else {
        editor.setCursorPosition(editor.plainText().indexOf(data.at || editor.plainText().replace(/^\s+/, "").charAt(0)) + 1)
      }
      editor.updateInTable()
      editor.updateInList()
      var original = editor.documentHtml()
      require(editor.tool("codeblock"), label + ": not executable")
      require(editor.documentHtml() !== original, label + ": did not apply as the click landed")
      require(savedMarkdown() === data.expected, label + " gave " + JSON.stringify(savedMarkdown()))
      var edited = editor.documentHtml()
      editor.undo()
      require(editor.documentHtml() === original, label + ": undo did not restore the note")
      editor.redo()
      require(editor.documentHtml() === edited, label + ": redo changed the result")
      requireAsReopened(label)
    }

    // A caret on a line whose text shrinks stays on it, as far as it reaches.
    load({ source: "```\na    b\n```\n" })
    editor.setCursorPosition(editor.plainText().indexOf("b") + 1)
    editor.updateInTable()
    editor.updateInList()
    require(editor.tool("codeblock"), "Code block in code: not executable")
    require(editor.cursorPosition() === editor.plainText().indexOf("b") + 1, "the caret left its line: " + editor.cursorPosition())

    // Spaces too few to be an indent are a gap between blocks to Markdown:
    // that route, not the native one, reads the line.
    load({ source: "```\nx\n  \ny\n```\n" })
    editor.setCursorPosition(1)
    editor.updateInTable()
    editor.updateInList()
    require(editor.tool("codeblock"), "Code block on a spaces line: not executable")
    keys.tryVerify(function() { return savedMarkdown() !== "```\nx\n  \ny\n```\n" }, 3000)
    require(savedMarkdown() === "x\n\ny\n", "the Markdown route did not read the spaces line: " + JSON.stringify(savedMarkdown()))
  }

  // Edges of the native quote: text sized like a heading without being one
  // reads as a heading in the dialect, so it takes the Markdown route and
  // still comes out quoted; a paragraph holding an image quotes in place.
  function quoteToolEdges() {
    load({ html: '<p><span style="font-size:xx-large; font-weight:700;">Big</span></p>' })
    require(savedMarkdown() === "# Big\n", "fixture is not a sized heading: " + savedMarkdown())
    editor.setCursorPosition(1)
    clickEditingTool("quote")
    keys.tryVerify(function() { return editor.blockInfoAt(0).kind === "quote" }, 3000)
    require(savedMarkdown() === "> Big\n", "sized text lost its quote: " + savedMarkdown())

    var image = "Text ![alt](missing.png)\n"
    load({ source: image })
    editor.setCursorPosition(1)
    clickEditingTool("quote")
    require(editor.blockInfoAt(0).kind === "quote", "a paragraph with an image was not quoted")
    require(savedMarkdown() === "> " + image, "quoting changed the image: " + savedMarkdown())
  }

  function blockToolTargeting(id) {
    var kind = id === "quote" ? "quote" : "code"
    var formatted = id === "quote" ? "> Target" : "```\nTarget\n```"
    var table = "| Header |\n|---|\n| Cell |\n"
    var sources = ["Above\n\nTarget\n\nBelow\n", table + "\nAbove\n\nTarget\n\nBelow\n"]
    for (var source of sources) {
      load({ source: source })
      var position = editor.plainText().indexOf("Target") + 3
      editor.setCursorPosition(position)
      clickEditingTool(id)
      keys.tryVerify(function() { return editor.blockInfoAt(editor.cursorPosition()).kind === kind }, 3000)
      require(savedMarkdown() === source.replace("Target", formatted), id + " did not transform the current paragraph")
      require(editor.cursorPosition() === position, id + " moved the caret in existing text")
    }

    // Qt's trailing table paragraph is initially omitted from HTML. Typing
    // into it makes it a real paragraph without adding a U+2029 separator.
    for (var offset of [0, 3, 6]) {
      load({ source: table })
      editor.setCursorPosition(editor.plainText().length)
      typeText("Above")
      keys.keyClick(Qt.Key_Return)
      typeText("Target")
      var position = editor.plainText().indexOf("Target") + offset
      editor.setCursorPosition(position)
      var original = editor.documentHtml()
      clickEditingTool(id)
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      require(savedMarkdown() === table + "\nAbove\n\n" + formatted + "\n",
              id + " formatted the paragraph above the caret: " + savedMarkdown())
      require(editor.cursorPosition() === editor.plainText().indexOf("Target") + offset,
              id + " moved the caret within the transformed paragraph")
      require(editor.blockInfoAt(editor.cursorPosition()).kind === kind, "the caret is outside the transformed block")
      editor.undo()
      require(editor.documentHtml() === original, "undo did not restore text typed below the table")
    }
  }

  function quoteEnter() {
    load({ source: "> First\n" })
    editor.setCursorPosition(editor.plainText().length)
    keys.keyClick(Qt.Key_Return)
    var position = editor.cursorPosition()
    require(editor.blockInfoAt(position).kind === "quote", "Enter did not continue the quote")
    require(savedMarkdown() === "> First\n\n> \u00a0\n", "saving lost the new empty quote line")
    var continued = editor.documentHtml()
    keys.keyClick(Qt.Key_Return)
    keys.tryVerify(function() { return editor.blockInfoAt(position).kind !== "quote" }, 3000)
    require(editor.cursorPosition() === position, "leaving the quote moved the caret")
    require(savedMarkdown() === "> First\n", "leaving the quote changed its text")
    editor.undo()
    require(editor.documentHtml() === continued, "undo did not restore the empty quote line")
    editor.redo()
    typeText("After")
    require(savedMarkdown() === "> First\n\nAfter\n", "typing after leaving the quote kept quote formatting")

    load({ source: ">\n" })
    require(editor.blockInfoAt(0).kind === "quote", "a bare Markdown quote did not load")
    editor.setCursorPosition(0)
    keys.keyClick(Qt.Key_Return)
    keys.tryVerify(function() { return editor.blockInfoAt(0).kind !== "quote" }, 3000)
    typeText("Plain")
    require(savedMarkdown() === "Plain\n", "Enter did not leave a quote containing only an empty line")
  }

  // Backspace at the start of a quote line takes the quote off that line and
  // leaves the caret on it; only the next Backspace joins the line above.
  function quoteBackspace() {
    load({ source: "Above\n\n> Quote\n" })
    var start = editor.plainText().indexOf("Quote")
    editor.setCursorPosition(start + "Quote".length)
    for (var i = 0; i < "Quote".length; i++) {
      keys.keyClick(Qt.Key_Backspace)
    }
    require(editor.blockInfoAt(start).kind === "quote", "deleting the text took the quote off early")
    var emptied = editor.documentHtml()
    keys.keyClick(Qt.Key_Backspace)
    require(editor.cursorPosition() === start && editor.blockInfoAt(start).kind !== "quote",
            "Backspace did not take the quote off its own line: " + editor.cursorPosition())
    require(editor.plainText().indexOf("Above") === 0 && editor.plainText().length > "Above".length,
            "Backspace removed the quote's line: " + JSON.stringify(editor.plainText()))
    typeText("Plain")
    require(savedMarkdown() === "Above\n\nPlain\n", "the line kept quote formatting: " + savedMarkdown())
    editor.undo()
    editor.undo()
    require(editor.documentHtml() === emptied, "undo did not restore the empty quote line")

    load({ source: "Above\n\n> First\n\n> Second\n" })
    var second = editor.plainText().indexOf("Second")
    editor.setCursorPosition(second)
    keys.keyClick(Qt.Key_Backspace)
    require(editor.cursorPosition() === second && savedMarkdown() === "Above\n\n> First\n\nSecond\n",
            "Backspace at a quote line's start did not take only that line out: " + savedMarkdown())
  }

  // With the caret in a table or a code block Quote is hidden; a selection
  // that holds only such lines and ends at the next paragraph's start
  // still offers it, and gets the reason instead of an edit.
  function quoteUnavailable() {
    var body = keys.findChild(editor, "noteBody")
    var sources = ["| Header |\n|---|\n| Target |\n\nAfter\n", "```\nTarget\n```\n\nAfter\n"]
    for (var source of sources) {
      load({ source: source })
      body.select(editor.plainText().indexOf("Target"), editor.plainText().indexOf("After"))
      test.statusMessages = []
      clickEditingTool("quote")
      keys.tryVerify(function() { return test.statusMessages.length > 0 }, 3000)
      require(test.statusMessages.length === 1, "unsupported quote formatting failed silently")
      require(savedMarkdown() === source, "refused quote formatting changed the note")
    }
  }

  function blockToolWithoutHelper(id) {
    var kind = id === "quote" ? "quote" : "code"
    var empty = id === "quote" ? "> \u00a0\n" : "```\n\n```\n"
    var filled = id === "quote" ? "> Target\n" : "```\nTarget\n```\n"
    helperlessLoad("", "")
    helperlessEditor.tools.execute(id)
    keys.tryVerify(function() { return helperlessEditor.blockInfoAt(0).kind === kind }, 3000)
    require(helperlessMarkdown() === empty, "the empty block was lost without the native helper")
    helperlessEditor.updateDecorations()
    require((id === "quote" ? helperlessEditor.quoteBars : helperlessEditor.codeSlabs).length === 1, "the HTML scan missed the empty block's decoration")
    helperlessEditor.tools.execute(id)
    keys.tryVerify(function() { return helperlessEditor.blockInfoAt(0).kind !== kind }, 3000)
    require(helperlessMarkdown() === "", "the empty block could not be toggled off without the native helper")

    var table = "| Header |\n|---|\n| Cell |\n"
    helperlessLoad(table, "")
    editor.visible = false
    helperlessEditor.visible = true
    try {
      helperlessEditor.focusEditor()
      helperlessEditor.setCursorPosition(helperlessEditor.plainText().length)
      typeText("Above")
      keys.keyClick(Qt.Key_Return)
      typeText("Target")
      helperlessEditor.setCursorPosition(helperlessEditor.plainText().indexOf("Target"))
      helperlessEditor.tools.execute(id)
      keys.tryVerify(function() { return helperlessEditor.blockInfoAt(helperlessEditor.cursorPosition()).kind === kind }, 3000)
      require(helperlessMarkdown() === table + "\nAbove\n\n" + filled,
              "the HTML fallback formatted the paragraph above the cursor: " + helperlessMarkdown())
      helperlessEditor.updateDecorations()
      require((id === "quote" ? helperlessEditor.quoteBars : helperlessEditor.codeSlabs).length === 1, "the HTML scan lost the block below a table")
    } finally {
      helperlessEditor.visible = false
      editor.visible = true
      editor.focusEditor()
    }
  }

  function codeBlockEmptyParagraphs() {
    for (var source of ["", "Above\n"]) {
      load({ source: source })
      editor.setCursorPosition(editor.plainText().length)
      if (source) {
        keys.keyClick(Qt.Key_Return)
      }
      var position = editor.cursorPosition(), original = editor.documentHtml()
      var prefix = source + (source ? "\n" : "")
      clickEditingTool("codeblock")
      keys.tryVerify(function() { return editor.blockInfoAt(position).kind === "code" }, 3000)
      require(editor.cursorPosition() === position, "Code block moved the empty paragraph's caret")
      var saved = savedMarkdown()
      require(saved === prefix + "```\n\n```\n", "Code block inserted another paragraph: " + saved)
      editor.undo()
      require(editor.documentHtml() === original, "Code block did not undo in one step")
      editor.redo()
      require(savedMarkdown() === saved, "redo did not restore the empty code block")
      load({ source: saved })
      editor.setCursorPosition(position)
      clickEditingTool("codeblock")
      keys.tryVerify(function() { return editor.blockInfoAt(position).kind !== "code" }, 3000)
      require(savedMarkdown() === source, "toggling off an empty code block changed surrounding text")
      editor.undo()
      editor.setCursorPosition(position)
      typeText("Target")
      require(savedMarkdown() === prefix + "```\nTarget\n```\n", "typing escaped the empty code block")
    }
  }

  function blockToolSelections() {
    var body = keys.findChild(editor, "noteBody")
    for (var id of ["quote", "codeblock"]) {
      for (var reversed of [false, true]) {
        load({ source: "Above\n\nFirst\n\nSecond\n\nBelow\n" })
        var text = editor.plainText()
        var from = text.indexOf("First") + 2, to = text.indexOf("Below")
        body.select(reversed ? to : from, reversed ? from : to)
        var caret = editor.cursorPosition(), original = editor.documentHtml()
        clickEditingTool(id)
        keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
        var formatted = id === "quote" ? "> First\n\n> Second" : "```\nFirst\nSecond\n```"
        require(savedMarkdown() === "Above\n\n" + formatted + "\n\nBelow\n",
                id + " did not transform exactly the touched paragraphs: " + savedMarkdown())
        require(editor.cursorPosition() === caret, id + " moved the selection's caret")
        editor.undo()
        require(editor.documentHtml() === original, id + " selection did not undo in one step")
        editor.redo()
        require(savedMarkdown() === "Above\n\n" + formatted + "\n\nBelow\n", id + " selection redo changed text")
      }
    }
  }

  function codeBlockContent() {
    var cases = [
      { source: "**bold** and [link](https://example.com)\n", expected: "```\nbold and link\n```\n" },
      { source: "## Heading\n", expected: "```\nHeading\n```\n" },
      { source: "> Quoted\n", expected: "```\nQuoted\n```\n" },
      { source: "- First\n- Second\n", expected: "```\nFirst\nSecond\n```\n" },
      { source: "First\n\n\u00a0\n\nSecond\n", expected: "```\nFirst\n\nSecond\n```\n" },
      { source: "First\n\n\u00a0\n", expected: "```\nFirst\n\n```\n" },
      { html: '<p>```</p><p># literal &lt;tag&gt;</p><p style="white-space:pre-wrap;">  indented</p>',
        expected: "````\n```\n# literal <tag>\n  indented\n````\n" },
      { source: "Above\n\n```\nFirst\nSecond\n```\n\nBelow\n", select: "ve\u2029First",
        expected: "```\nAbove\nFirst\nSecond\n```\n\nBelow\n" },
      { source: "Above\n\n```\nFirst\nSecond\n```\n\nBelow\n", select: "ond\u2029Bel",
        expected: "Above\n\n```\nFirst\nSecond\nBelow\n```\n" }
    ]
    for (var data of cases) {
      load(data)
      selectText(data.select || editor.plainText())
      var original = editor.documentHtml()
      clickEditingTool("codeblock")
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      require(savedMarkdown() === data.expected, "Code block changed visible text: " + JSON.stringify(savedMarkdown()))
      editor.undo()
      require(editor.documentHtml() === original, "Code block did not restore original formatting on undo: " + JSON.stringify(data))
      editor.redo()
      require(savedMarkdown() === data.expected, "Code block redo changed visible text")
      load({ source: data.expected })
      require(savedMarkdown() === data.expected, "Code block content changed on reload")
    }

    for (var id of ["quote", "codeblock"]) {
      load({ html: "<p>Above</p><p>First<br>Second</p><p>Below</p>" })
      var position = editor.plainText().indexOf("Second") + 3
      editor.setCursorPosition(position)
      var original = editor.documentHtml()
      clickEditingTool(id)
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      var formatted = id === "quote" ? "> First  \n> Second" : "```\nFirst\nSecond\n```"
      require(savedMarkdown() === "Above\n\n" + formatted + "\n\nBelow\n",
              id + " did not include the entire soft-broken paragraph: " + savedMarkdown())
      require(editor.cursorPosition() === editor.plainText().indexOf("Second") + 3,
              id + " moved the caret within a soft-broken paragraph")
    }
  }

  function codeBlockUnavailable() {
    var cases = [
      { source: "| Header |\n|---|\n| Target |\n" },
      { source: "Before\n\n---\n\nAfter\n" },
      { html: '<p>Before <img src="' + Qt.resolvedUrl("../packaging/desktop/io.github.andreivinca.note-note.svg") + '" /> After</p>' }
    ]
    for (var data of cases) {
      load(data)
      selectText(editor.plainText())
      var original = editor.documentHtml()
      test.statusMessages = []
      clickEditingTool("codeblock")
      keys.tryVerify(function() { return test.statusMessages.length > 0 }, 3000)
      require(test.statusMessages.length === 1, "unsupported code block conversion failed silently")
      require(editor.documentHtml() === original, "Code block conversion destroyed non-text content")
    }
  }

  function codeBlockToggleSelection() {
    var body = keys.findChild(editor, "noteBody")
    for (var reversed of [false, true]) {
      load({ source: "```\n# First\n**Second**\n```\n\nBelow\n" })
      var text = editor.plainText()
      var from = text.indexOf("First"), to = text.indexOf("Below")
      body.select(reversed ? to : from, reversed ? from : to)
      var original = editor.documentHtml(), caret = editor.cursorPosition()
      clickEditingTool("codeblock")
      keys.tryVerify(function() { return editor.documentHtml() !== original }, 3000)
      require(editor.blockInfoAt(0).kind === "", "selected code did not toggle off")
      require(editor.plainText() === text, "toggling off code interpreted literal formatting characters")
      require(editor.cursorPosition() === caret, "toggling off selected code moved the caret")
      editor.undo()
      require(editor.documentHtml() === original, "undo did not restore the selected code block")
    }
  }

  // The suites of real-key scenarios (tests/transition_selftest.py,
  // --suite), each a list of { name, run } in the order they run. Each has
  // a harness and a deadline of its own, so none outgrows its time.
  readonly property var suites: ({
    tools: function() { return test.toolCases() },
    lists: function() { return test.listCases() },
    blocks: function() { return test.blockCases() },
    toolbar: function() { return test.toolbarCases() },
    diacritics: function() { return test.diacriticsCases() },
    tables: function() { return test.tableCases() },
    keys: function() { return test.keyCases() }
  })

  // Every built-in tool on a word: its saved Markdown, then undo and redo.
  function toolCases() {
    var table = "| A | B |\n|---|---|\n| one | two |\n"
    var cases = [
      { id: "bold", select: "word", expected: "**word**\n" },
      { id: "italic", select: "word", expected: "*word*\n" },
      { id: "underline", select: "word", expected: "_word_\n" },
      { id: "strikeout", select: "word", expected: "~~word~~\n" },
      { id: "highlight", select: "word", expected: "==word==\n" },
      { id: "code", select: "word", expected: "`word`\n" },
      { id: "h1", expected: "# word\n" },
      { id: "h2", expected: "## word\n" },
      { id: "h3", expected: "### word\n" },
      { id: "p", source: "## word\n", expected: "word\n" },
      { id: "ul", source: "one\n\ntwo\n", select: "one two", expected: "- one\n- two\n" },
      { id: "ol", expected: "1. word\n" },
      { id: "todo", expected: "- [ ] word\n" },
      { id: "indent", expected: "    word\n" },
      { id: "outdent", source: "    word\n", expected: "word\n" },
      { id: "quote", expected: "> word\n" },
      { id: "codeblock", expected: "```\nword\n```\n" },
      { id: "codeblock", source: "```\nword\n```\n", expected: "word\n" },
      { id: "rule", expected: "word\n\n---\n" },
      { id: "table", expected: "word\n\n|  |  |\n|---|---|\n|  |  |\n",
        plainText: "﷐﷐﷐﷐﷑" },
      { id: "addRow", source: table, cursorText: "one", expected: table + "|  |  |\n" },
      { id: "delRow", source: table, cursorText: "one", expected: "| A | B |\n|---|---|\n" },
      { id: "addCol", source: table, cursorText: "one", expected: "| A | B |  |\n|---|---|---|\n| one | two |  |\n" },
      { id: "delCol", source: table, cursorText: "two", expected: "| A |\n|---|\n| one |\n" }
    ]
    return cases.map(function(data) {
      return { name: "modular " + data.id + " saves and undoes", run: function() { toolRoundTrip(data) } }
    }).concat([
      { name: "undoing a tool puts the caret back where the tool ran", run: toolUndoCaret },
      { name: "a tool's change is reported as an edit, and a tool that changes nothing reports none", run: toolEdits },
      { name: "Highlight over two paragraphs highlights both, in one undo step", run: highlightAcrossParagraphs },
      { name: "a plain paste and a link inside a heading stay heading text", run: headingInsertions },
      { name: "a pasted picture takes a line of its own, in place of the selection", run: pictureLine },
      { name: "a note holding what the editor cannot write back says why as it opens", run: unkeptReason },
      { name: "Shift+Enter in a heading starts the next line, as Enter does", run: headingShiftEnter },
      { name: "turning Bold off survives saving, undo, redo and reopening", run: unboldReload }
    ])
  }

  function listCases() {
    var checks = [listToolTargeting, listToolSelections, listToolTables, listToolTyping, listToolBoundaries,
                  listToolBackspace, listToolShortcut, listToolWithoutHelper]
    var scenarios = [
      { name: "split list buttons offer every marker and preserve it on reload", run: listStyleChoices },
      { name: "Tab cycles bullets and Shift+Tab restores their levels", run: function() { listIndentCycle("ul", [-1, -2, -3]) } },
      { name: "Tab cycles numbering and Shift+Tab restores their levels", run: function() { listIndentCycle("ol", [-4, -5, -7]) } },
      { name: "Tab joins the sublist an earlier item opened", run: listIndentJoinsSublist },
      { name: "a paragraph indented with list items takes no-break spaces", run: listIndentWithParagraph },
      { name: "list styles respect selections, numbering, table cells and read-only notes", run: listStyleSelectionAndTables },
      { name: "styled lists continue on Enter and indent at empty and boundary positions", run: styledListTyping },
      { name: "block tools transform selected styled-list items and preserve their neighbours", run: styledListBlockTools },
      { name: "Space after a typed list prefix starts that list", run: typedListPrefixes },
      { name: "a typed list prefix before text or in code stays text", run: typedListPrefixesStayText },
      { name: "Backspace right after a typed list gives the prefix back", run: typedListBackspace },
      { name: "lists sit flush with paragraphs and close to the margin", run: listSpacing },
      { name: "a typed list prefix works in table cells and keeps a pending style", run: typedListEdges }
    ]
    ;["todo", "ul", "ol"].forEach(function(id) {
      checks.forEach(function(check) {
        scenarios.push({ name: id + " " + check.name, run: function() { check(id) } })
      })
    })
    return scenarios
  }

  function blockCases() {
    return [
      { name: "Quote starts on empty paragraphs, saves, reloads, toggles and undoes", run: quoteToolEmptyParagraphs },
      { name: "Quote preserves paragraph boundaries in both toggle directions", run: quoteToolParagraphs },
      { name: "Quote transforms the current paragraph, including text typed below tables", run: function() { blockToolTargeting("quote") } },
      { name: "Enter continues a quote and leaves its empty last line with undo", run: quoteEnter },
      { name: "Backspace at a quote line's start takes the quote off and keeps the line", run: quoteBackspace },
      { name: "Quote applies in place, in one undo step, to paragraphs and list items", run: quoteToolNative },
      { name: "Quote keeps sized text and images", run: quoteToolEdges },
      { name: "Enter on a quote's empty last line leaves it in place", run: quoteLeaveNative },
      { name: "Indent and Outdent move plain paragraphs in place", run: indentNative },
      { name: "a list across a table styles neither block around the table", run: listAcrossTable },
      { name: "the Heading menu restyles in place as the note reopens", run: headingNative },
      { name: "leaving and stepping past code and rules land in place as the note reopens", run: landingNative },
      { name: "rules and tables go in place where the Markdown route puts them", run: ruleAndTableNative },
      { name: "Code block turns prose into code and back in place as the note reopens", run: codeBlockNative },
      { name: "Quote explains a selection holding only table or code lines", run: quoteUnavailable },
      { name: "a code block hides the tools that would style or restyle its lines", run: toolsInCode },
      { name: "a table cell hides the block styles that cannot reach its lines", run: toolsInTable },
      { name: "Quote works on empty paragraphs and text below tables without the native helper", run: function() { blockToolWithoutHelper("quote") } },
      { name: "Code block transforms the current paragraph, including text typed below tables", run: function() { blockToolTargeting("codeblock") } },
      { name: "Code block transforms empty paragraphs, saves, reloads, toggles and undoes", run: codeBlockEmptyParagraphs },
      { name: "Quote and Code block transform selected paragraphs with an exclusive selection end", run: blockToolSelections },
      { name: "Code block preserves visible text, blank lines, literal fences and soft breaks", run: codeBlockContent },
      { name: "Code block explains unsupported tables, rules and images without losing content", run: codeBlockUnavailable },
      { name: "Code block toggles selected code off without interpreting literal text or the final paragraph break", run: codeBlockToggleSelection },
      { name: "Code block transforms and toggles without the native helper", run: function() { blockToolWithoutHelper("codeblock") } },
      { name: "Right after inserting blocks leaves an empty line through typing and undo", run: insertedBlockLanding }
    ]
  }

  function toolbarCases() {
    return [
      { name: "text color palette applies, resets, saves, undoes and rejects stale contexts", run: textColorTool },
      { name: "tools enforce provider and document permissions on every entry point", run: toolPermissions },
      { name: "one added file supplies its action, toolbar button, shortcut and help", run: toolDiscovery },
      { name: "tool rebinding updates keys and labels and unbinding preserves toolbar actions", run: toolRebinding },
      { name: "tool-owned link panel preserves context and undo", run: toolLinkPanel },
      { name: "invalid tools are isolated and cannot take app shortcuts", run: toolRegistryValidation },
      { name: "one heading dropdown previews and applies all four styles and respects provider and list restrictions", run: toolMenuAndTyping },
      { name: "narrow toolbars scroll on one row with Insert pinned and menus inside the editor", run: toolbarOverflow },
      { name: "settings rearrange groups and dropdowns without changing actions or documents", run: toolLayout },
      { name: "nested menus support pointer and keyboard navigation and dismiss with editor changes", run: toolSubmenus },
      { name: "calendar dates follow locale, leap years and month boundaries", run: calendarDates },
      { name: "current month inserts through its menu, saves and restores with undo", run: function() { calendarInsertion("currentMonth") } },
      { name: "next month inserts through its menu, saves and restores with undo", run: function() { calendarInsertion("nextMonth") } },
      { name: "custom month collects input and inserts ordinary or nested calendars with undo", run: customMonthInsertion },
      { name: "custom month validates input, cancels and rejects changed editor contexts", run: customMonthPanelGuards }
    ]
  }

  function diacriticsCases() {
    return [
      { name: "diacritics preselect the system timezone's language and preserve language-specific letter cases", run: diacriticsRegions },
      { name: "diacritics insert through Insert with mouse and keys, formatting, saving and undo", run: diacriticsInsertion },
      { name: "diacritics offer every language, which the timezone only preselects", run: diacriticsLanguageChoice },
      { name: "diacritics cancel and reject changed notes, carets, regions and read-only contexts", run: diacriticsGuards },
      { name: "diacritics retain formatting and code blocks without the native helper", run: diacriticsWithoutHelper }
    ]
  }

  // Scenarios that run one check over each of its cases, named by the case.
  function each(cases, check) {
    return cases.map(function(data) {
      return { name: data.name, run: function() { check(data) } }
    })
  }

  function tableCases() {
    var table = "| a | b |\n|---|---|\n| 1 | 2 |\n"
    var blank = "|  |  |\n"
    var legacyEmptyCell = "<table><tr><td>a</td><td>b</td></tr><tr><td>1</td><td> </td></tr></table><p>After</p>"
    var rows = [
      { name: "table ends the note", source: table, expected: table + blank, columns: 2 },
      { name: "paragraph follows the table", source: table + "\nAfter\n",
        expected: table + blank + "\nAfter\n", columns: 2 },
      { name: "blank landing follows the table", source: table + "\n \n",
        expected: table + blank + "\n \n", columns: 2 },
      { name: "first of two tables", source: table + "\nBetween\n\n" + table,
        expected: table + blank + "\nBetween\n\n" + table, columns: 2 },
      { name: "second of two tables", source: table + "\nBetween\n\n" + table + "\nAfter\n",
        expected: table + "\nBetween\n\n" + table + blank + "\nAfter\n", columns: 2, tableIndex: 1 },
      { name: "header-only table", source: "| a | b |\n|---|---|\n\nAfter\n",
        expected: "| a | b |\n|---|---|\n" + blank + "\nAfter\n", columns: 2 },
      { name: "one column", source: "| a |\n|---|\n| 1 |\n\nAfter\n",
        expected: "| a |\n|---|\n| 1 |\n|  |\n\nAfter\n", columns: 1 },
      { name: "empty cell", source: "| a | b |\n|---|---|\n| 1 |  |\n\nAfter\n",
        expected: "| a | b |\n|---|---|\n| 1 |  |\n" + blank + "\nAfter\n", columns: 2 },
      { name: "legacy empty cell before its filler", html: legacyEmptyCell,
        expected: "| a | b |\n|---|---|\n| 1 |  |\n" + blank + "\nAfter\n", columns: 2, beforeFiller: true },
      { name: "legacy empty cell after its filler", html: legacyEmptyCell,
        expected: "| a | b |\n|---|---|\n| 1 |  |\n" + blank + "\nAfter\n", columns: 2 },
      { name: "table-shaped code before the table", source: "```\n" + table + "```\n\n" + table + "\nAfter\n",
        expected: "```\n" + table + "```\n\n" + table + blank + "\nAfter\n", columns: 2 },
      { name: "empty paragraph in an earlier table",
        html: "<p>Before</p><table><tr><td><p>a</p><p>\u00a0</p><p>b</p></td></tr></table>"
            + "<p>Between</p><table><tr><td><p>c</p></td></tr></table><p>After</p>",
        expected: "Before\n\n<table><tr><td><p>a</p><p>\u00a0</p><p>b</p></td></tr></table>"
                + "\n\nBetween\n\n| c |\n|---|\n|  |\n\nAfter\n",
        columns: 1, tableIndex: 1 },
      { name: "keypad Enter", source: table + "\nAfter\n",
        expected: table + blank + "\nAfter\n", columns: 2, key: Qt.Key_Enter },
      { name: "several paragraphs in earlier cells",
        html: "<p>Before</p><table><tr><td><p>a</p><p>more</p></td><td><p>b</p></td></tr>"
            + "<tr><td><p>1</p><p>extra</p></td><td><p>2</p></td></tr></table><p>After</p>",
        expected: "Before\n\n<table><tr><td><p>a</p><p>more</p></td><td><p>b</p></td></tr>"
                + "<tr><td><p>1</p><p>extra</p></td><td><p>2</p></td></tr>"
                + "<tr><td><p></p></td><td><p></p></td></tr></table>\n\nAfter\n", columns: 2 }
    ]
    var ordinary = [
      { name: "last cell of an earlier row", source: table, cellText: "b" },
      { name: "earlier cell of the last row", source: table, cellText: "1" },
      { name: "Shift+Enter stays inside the last cell", source: table, cellText: "2", modifiers: Qt.ShiftModifier }
    ]
    return [
      { name: "tables insert and edit inside another table without changing neighbouring cells", run: function() { nestedTableInsertion("table") } },
      { name: "calendar tables insert and edit inside another table without losing dates", run: function() { nestedTableInsertion("currentMonth") } },
      { name: "fixed tables accept text but refuse structural changes", run: fixedTableStructure },
      { name: "double Enter adds a row to the innermost table and undoes", run: nestedTableEnter },
      { name: "tables and calendars insert into empty cells and reload without extra content", run: nestedTableEmptyCell },
      { name: "Backspace after a table removes it, preserving neighbours and undo", run: tableBackspace },
      { name: "typing below loaded tables preserves the text and caret through keyboard and API undo", run: tableTypingHistory },
      { name: "table Backspace respects cell boundaries, text selections and read-only notes", run: tableBackspaceBoundaries },
      { name: "Backspace removes table checkboxes without stray markers and restores their state on undo", run: checkboxBackspace }
    ].concat(each(rows, addRow), each(ordinary, ordinaryEnter))
  }

  function keyCases() {
    var code = "```\ncode\n```\n"
    var escapes = [
      { name: "Right leaves code without a space", source: code },
      { name: "Right leaves multiline code without a space", source: "Before\n\n```\nfirst\nsecond\n```\n" },
      { name: "Right leaves empty code without a space", source: "```\n\n```\n" },
      { name: "Right leaves a rule without a space", source: "---\n" },
      { name: "Enter leaves code without a space", source: code, key: Qt.Key_Return },
      { name: "Enter leaves an empty code block from its only line", source: "```\n\n```\n",
        key: Qt.Key_Return, direct: true }
    ]
    var pastes = [
      { name: "paste lands as code and the block still leaves", source: code,
        html: "<span style=\"font-family:'Nimbus Sans';\">function void test() {</span>",
        text: "function void test() {", expected: "```\ncodefunction void test() {\n```\n", caret: 26, leave: true },
      { name: "paste of several lines adds code lines", source: code,
        html: "<p>function void test() {</p><p>}</p>", text: "function void test() {\n}",
        expected: "```\ncodefunction void test() {\n}\n```\n", caret: 28, leave: true },
      { name: "plain paste lands as code", source: code, plain: true, text: "a\nb",
        expected: "```\ncodea\nb\n```\n", caret: 7 },
      { name: "paste replaces the selection", source: code, selectBack: 2, text: "X",
        expected: "```\ncoX\n```\n", caret: 3 },
      { name: "paste into an empty code line", source: "```\n\n```\n", text: "x",
        expected: "```\nx\n```\n", caret: 2 },
      { name: "paste in prose is Qt's own", source: "para\n", html: "<b>bold</b>", text: "bold",
        expected: "para**bold**\n", caret: 8 }
    ]
    // Notion's and OneNote's tools (their Provider.qml), and the local
    // notebook's: every tool, and pictures.
    var notionTools = ["bold", "italic", "underline", "strikeout", "highlight", "code", "h1", "h2", "h3", "p",
                       "ul", "ol", "todo", "indent", "outdent", "quote", "codeblock", "rule", "link"]
    var oneNoteTools = ["bold", "italic", "underline", "strikeout", "highlight", "textColor", "h1", "h2", "h3",
                        "p", "ul", "ol", "todo", "indent", "outdent", "table", "link"]
    var table = "<table border=\"1\"><tr><td>Name</td><td>Qty</td></tr><tr><td>Milk</td><td>2</td></tr></table>"
    var coloured = "<p>plain <span style=\"color:#ff0000;\">red</span> <b>bold</b></p>"
    var fits = [
      { name: "a table pasted into a notebook without tables goes in as plain text", tools: notionTools,
        html: table, text: "Name\tQty\nMilk\t2", expected: "paraName\tQty  \nMilk\t2\n", said: "cannot store tables" },
      { name: "a picture pasted into a notebook without pictures goes in as plain text", tools: notionTools,
        html: "<p>see <img src=\"https://example.com/cat.png\" /> here</p>", text: "see here",
        expected: "parasee here\n", said: "cannot store pictures" },
      { name: "a clipboard holding text beside a picture pastes the text", tools: notionTools, image: true,
        html: "<p>cells</p>", text: "cells", expected: "paracells\n" },
      { name: "a heading deeper than the notebook's tools goes in as plain text", tools: notionTools,
        html: "<p>before</p><h4>Deep heading</h4>", text: "before\nDeep heading",
        expected: "parabefore  \nDeep heading\n", said: "cannot store headings" },
      { name: "a list marker the notebook cannot choose goes in as plain text", tools: notionTools,
        html: "<ol type=\"a\"><li>first</li></ol>", text: "first",
        expected: "parafirst\n", said: "cannot store custom list markers" },
      { name: "a list in its default marker still pastes as a list", tools: notionTools,
        html: "<ol><li>first</li></ol>", text: "first", expected: "para\n\n1. first\n" },
      { name: "a colour without a colour tool comes off a paste, the rest of its formatting stays",
        tools: notionTools, html: coloured, text: "plain red bold", expected: "paraplain red **bold**\n" },
      { name: "inline code pasted into a notebook without it goes in as plain text", tools: oneNoteTools,
        canImages: true, html: "<p>run <code>make</code></p>", text: "run make", expected: "pararun make\n",
        said: "cannot store inline code" },
      { name: "a notebook that stores everything keeps a pasted colour", tools: null, canImages: true,
        html: coloured, text: "plain red bold",
        expected: "paraplain <span style=\"color:#ff0000;\">red</span> **bold**\n" },
      { name: "a notebook that stores everything keeps a pasted table", tools: null, canImages: true,
        html: table, text: "Name\tQty\nMilk\t2", expected: "para\n\n| Name | Qty |\n|---|---|\n| Milk | 2 |\n" }
    ]
    var ordered = "1. **one**\n2. two\n"
    var listHtml = "<ol><li><b>one</b></li><li>two</li></ol>"
    var deletions = [
      { name: "Delete before a blank filler preserves numbering", source: " \n\n" + ordered, expected: ordered },
      { name: "Delete after a blank filler preserves numbering", source: " \n\n" + ordered, cursor: 1, expected: ordered },
      { name: "Delete an empty heading preserves list text styles",
        html: '<h1 style="-qt-paragraph-type:empty;"><br /></h1>' + listHtml, expected: ordered },
      { name: "Delete a heading filler preserves list text styles",
        html: '<h1><span style="font-size:xx-large; font-weight:700;"> </span></h1>' + listHtml,
        cursor: 1, expected: ordered },
      { name: "Delete before a single-item list preserves its marker",
        source: " \n\n1. one\n", expected: "1. one\n" },
      { name: "Delete before a bullet list preserves its markers",
        source: " \n\n- one\n- two\n", expected: "- one\n- two\n" },
      { name: "Delete before a checklist preserves check states",
        source: " \n\n- [x] one\n- [ ] two\n", expected: "- [x] one\n- [ ] two\n" },
      { name: "Delete before a numbered list preserves its start",
        html: '<p> </p><ol start="7"><li>one</li><li>two</li></ol>', expected: "7. one\n8. two\n" },
      { name: "Delete before a list preserves nested code",
        source: " \n\n1. Run\n\n   ```\n   command\n   ```\n2. Done\n",
        expected: "1. Run\n\n   ```\n   command\n   ```\n2. Done\n" },
      { name: "keyboard undo replays list formatting without edits", source: "Lead\n\n" + ordered, cursor: 4 },
      { name: "API undo replays list formatting without edits", source: "Lead\n\n" + ordered, cursor: 4, api: true }
    ]
    var shopping = "Before\n\n- Coffee beans\n- Oat milk\n  - the barista one\n- Bread\n\nAfter\n"
    var listEdits = [
      { name: "typing before a nested list preserves spacing", source: shopping, word: "Before" },
      { name: "typing in a nested item preserves spacing", source: shopping, word: "barista" },
      { name: "typing after a nested list preserves spacing", source: shopping, word: "After" },
      { name: "splitting a nested item preserves canonical spacing", source: shopping, word: "barista", split: true },
      { name: "splitting the first outer item preserves canonical spacing", source: shopping, word: "Coffee", split: true },
      { name: "splitting the last outer item preserves canonical spacing", source: shopping, word: "Bread", split: true },
      { name: "typing preserves spacing when a list ends with deeper items",
        source: "Before\n\n- parent\n  - child\n    - grandchild\n\nAfter\n", word: "After" }
    ]
    return [
      { name: "notebook controls and list refreshes remain usable", run: notebookChrome },
      { name: "note wheel and scrollbar dragging preserve editing and respect content bounds", run: noteScrolling },
      { name: "typed URLs track their own destination and undo together", run: typedLinks },
      { name: "URL detection respects punctuation, code and named links", run: linkBoundaries },
      { name: "plain-text notes detect URLs without adding markup", run: plainLinks },
      { name: "URL highlighting leaves cursor movement and editing unchanged", run: linkCaretEditing },
      { name: "URLs open in wrapped lines and tables without changing Markdown", run: linkPresentation },
      { name: "new list items do not inherit a link", run: linkInheritance },
      { name: "links preview and open without editing or intercepting selection", run: links }
    ].concat(each(escapes, escapeBlock), each(pastes, pasteIntoCode), [
      { name: "undoing a paste puts the caret back where it began, and redo replays it", run: pasteHistory }
    ], each(fits, pasteFits), [
      { name: "retyping an emptied code line keeps it code", run: retypeCodeLine },
      { name: "a note released from read-only stays at its top", run: releasedAtTop },
      { name: "Down from the title lands on the first line; a reload keeps the view", run: titleDownAndViewState },
      { name: "Ctrl+Home from the note's end shows the title", run: firstLineShowsTheTop },
      { name: "typing on a rule creates one undo step", run: typeAfterRule }
    ], each(deletions, deleteParagraph), each(listEdits, editNestedList), [
      { name: "conflict passages and all actions work through the real editor", run: conflictPanel },
      { name: "a conflict review outlasts the notices cleared over it and reopens with its note", run: conflictReviewStays },
      { name: "typing taken back to what the provider holds sends no save", run: unchangedNoteUnsent }
    ])
  }

  // Each scenario starts from the editor every other one starts from.
  function resetEditor() {
    notebookPreview.visible = false
    editor.visible = true
    viewBar.visible = true
    editor.toolbarLayout = ToolbarSettings.defaults()
    editor.enabledTools = null
    editor.plain = false
    editor.hasNote = true
    editor.readOnly = false
    editor.clearNotice()
  }

  // The suite's scenarios still to run, and what is running: what a
  // deadline that fires first reports (tests/transitions.qml).
  property var queue: []
  property string running: ""
  property bool stopped: false

  function start() {
    test.running = "loading the editing tools"
    try {
      plugins.load({})
      keys.tryVerify(function() { return editor.tools.ready }, 10000)
      require(editor.tools.ready && editor.tools.errors.length === 0, "editing tools did not load: " + editor.tools.errors.join("; "))
    } catch (error) {
      test.checked("editing tools load", false, error.message)
      test.running = ""
      test.finished()
      return
    }
    test.queue = test.suites[test.suite]()
    Qt.callLater(test.runNext)
  }

  // Ends the run once what is running has returned. Nothing may quit under
  // it: a scenario waits on its events in a nested event loop, and
  // Quickshell, made to quit there, starts the shell over instead
  // (tests/transitions.qml, report).
  function stop() {
    test.stopped = true
  }

  // One scenario for each turn of the event loop, so a run stopped by its
  // deadline ends with the scenario it is in rather than keeping the harness
  // alive until its very last one.
  function runNext() {
    if (test.stopped || test.queue.length === 0) {
      test.running = ""
      test.finished()
      return
    }
    var scenario = test.queue.shift()
    test.running = scenario.name
    try {
      scenario.run()
      test.checked(scenario.name, true, "")
    } catch (error) {
      test.checked(scenario.name, false, error.message)
    } finally {
      test.resetEditor()
    }
    Qt.callLater(test.runNext)
  }

  Timer {
    interval: 100
    running: true
    onTriggered: {
      if (test.runKeys) {
        test.start()
      } else {
        test.finished()
      }
    }
  }
}
