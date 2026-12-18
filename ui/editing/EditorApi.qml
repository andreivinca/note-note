import QtQuick
import "../MarkdownBlocks.js" as MarkdownBlocks
import "../Dialect.js" as Dialect
import "../QuoteBars.js" as QuoteBars

// The document API shared by tools. The host and TextEdit are implementation
// details; tool files use the operations below, never the host's QML ids.
QtObject {
  id: api
  required property var host
  required property var textArea

  readonly property bool writable: host.hasNote && !host.readOnly && !host.plain && !host.showingNotice
  readonly property var enabledTools: host.enabledTools
  readonly property int noteToken: host.noteToken
  readonly property bool inTable: host.inTable
  readonly property bool canResizeTable: inTable && !host.fixedTableStructure
  readonly property bool inList: host.inList
  readonly property bool inCode: host.inCode
  readonly property bool bold: pending && pending.bold !== undefined ? pending.bold : textArea.cursorSelection.font.bold
  readonly property bool italic: pending && pending.italic !== undefined ? pending.italic : textArea.cursorSelection.font.italic
  readonly property bool underline: pending && pending.underline !== undefined ? pending.underline : textArea.cursorSelection.font.underline
  readonly property bool strikeout: pending && pending.strikeout !== undefined ? pending.strikeout : textArea.cursorSelection.font.strikeout
  readonly property color foreground: host.foreground
  readonly property color accent: host.accent
  readonly property string fontFamily: host.fontFamily
  readonly property string noteFontFamily: host.noteFontFamily
  readonly property int bodyFontSize: host.bodyFontSize
  readonly property string highlightColour: host.highlightColour
  readonly property string highlightInk: host.highlightInk
  readonly property string codeChipColour: host.codeChipColour
  readonly property string linkColour: host.linkColour
  readonly property string nbsp4: Dialect.INDENT_TEXT

  readonly property bool canColorText: host.canColorText
  readonly property bool canStyleLists: host.canStyleLists

  function setTextColor(color) {
    if (!canColorText || !acceptsInline()) {
      return false
    }
    var range = selection()
    if (range.from === range.to) {
      if (!pending) {
        pending = ({})
      }
      pending.color = color
      pendingLen = textArea.length
      pendingCursor = textArea.cursorPosition
      return true
    }
    clearPending()
    var changed = false
    // The colour is one undo step on its own; the bracket gives that step
    // the caret to come back to.
    host.atomic(function() {
      changed = host.setTextColor(range.from, range.to, color)
    })
    return changed
  }

  function supports(capability) {
    return !capability || enabledTools === null || enabledTools.indexOf(capability) >= 0
  }

  // Brings inTable, inList and inCode up to the caret before a tool runs.
  function updateContext() {
    host.updateContext()
  }

  function selection() {
    var from = Math.min(textArea.selectionStart, textArea.selectionEnd)
    var to = Math.max(textArea.selectionStart, textArea.selectionEnd)
    return { from: from, to: to, text: textArea.selectedText,
             html: inlineFragment(textArea.getFormattedText(from, to)) }
  }

  function capture() {
    return host.editContext()
  }

  function current(context) {
    return writable && host.contextCurrent(context)
  }

  function focus() {
    host.focusEditor()
  }

  function report(message) {
    host.statusRequested(message)
  }

  function cursorPosition() {
    return textArea.cursorPosition
  }

  function blockAt(position) {
    return host.blockAt(position)
  }

  function blockInfoAt(position) {
    return host.blockInfoAt(position)
  }

  function blockEndLine(map, line) {
    return host.blockEndLine(map, line)
  }

  function lastBlockThrough(map, line) {
    return host.lastBlockThrough(map, line)
  }

  function caretLine(map) {
    return host.caretLine(map)
  }

  function lineAt(map, position) {
    return host.lineAt(map, position)
  }

  // Both conversion stages reject a changed note, document or selection.
  // Replacement is one undo transaction, including the optional landing edit.
  function withMarkdown(edit, asText, paragraphs) {
    host.withMarkdown(edit, asText, paragraphs)
  }

  function replaceDocument(markdown, caret, then) {
    host.replaceDoc(markdown, caret, then)
  }

  function insertSnippet(markdown) {
    host.insertSnippet(markdown)
  }

  function insertTable(markdown) {
    host.insertSnippet(markdown, true)
  }

  // The Code block tool in place through the native helper: whether it
  // took the selection (NoteEditor.makeCodeBlock, unmakeCodeBlock).
  function makeCodeBlock() {
    return writable && host.makeCodeBlock()
  }

  function unmakeCodeBlock() {
    return writable && host.unmakeCodeBlock()
  }

  // The toolbar's rule and empty table, in place through the native helper:
  // whether it put them in (NoteEditor.insertRule, insertEmptyTable). A
  // host without it, and a caret in a table, take the tool's Markdown.
  function insertRule() {
    return writable && host.insertRule()
  }

  function insertEmptyTable() {
    return writable && host.insertEmptyTable()
  }

  // Code lines take no inline formatting, and no HTML: text put in as HTML
  // loses the code font, which ends the block (docs/engine-notes.md).
  function acceptsInline() {
    return writable && !host.refusesInline()
  }

  function selectionInCode(includeFinalBreak) {
    return host.selectionInCode(includeFinalBreak)
  }

  function typeInCode(from, to, text) {
    return host.typeInCode(from, to, text)
  }

  // Insert after the selection before removing it, preserving list and
  // paragraph formats. Undo takes both strokes back together.
  function replaceInline(html, keepSelection) {
    if (!acceptsInline()) {
      return
    }
    var range = selection()
    host.atomic(function() {
      textArea.insert(range.to, Dialect.documentHtml(html))
      textArea.remove(range.from, range.to)
    })
    if (keepSelection) {
      textArea.select(range.from, range.to)
    }
  }

  // `wrap` around each paragraph's part of the selection: an inline element
  // cannot hold paragraphs, so a style made with one — the highlight's
  // background, which a paragraph does not take from a span around it —
  // goes on each part. Undo takes all of them back together.
  function wrapEachParagraph(wrap, keepSelection) {
    if (!acceptsInline()) {
      return
    }
    var range = selection()
    var spans = QuoteBars.blockSpans(textArea.getText(0, textArea.length))
    host.atomic(function() {
      var i, from, to
      for (i = spans.starts.length - 1; i >= 0; i--) {
        from = Math.max(range.from, spans.starts[i])
        to = Math.min(range.to, spans.ends[i])
        if (from >= to) {
          continue
        }
        textArea.insert(to, Dialect.documentHtml(wrap(inlineFragment(textArea.getFormattedText(from, to)))))
        textArea.remove(from, to)
      }
    })
    if (keepSelection) {
      textArea.select(range.from, range.to)
    }
  }

  function insertHtml(html) {
    if (!acceptsInline()) {
      return
    }
    var range = selection()
    host.atomic(function() {
      if (range.from !== range.to) {
        textArea.remove(range.from, range.to)
      }
      textArea.insert(range.from, Dialect.documentHtml(html))
    })
  }

  // A link over `text`, in the text's own formats: the label goes in the
  // way typing puts it there, then that run is put back as its own fragment
  // inside the anchor, so a link made in a heading or a bold run keeps that
  // text's size and weight. Whatever link the run held gives way to this one.
  function insertLink(text, url) {
    if (!acceptsInline() || !text) {
      return
    }
    var from = selection().from, to = from + text.length
    host.atomic(function() {
      textArea.cursorSelection.text = text
      var fragment = inlineFragment(textArea.getFormattedText(from, to)).replace(/<\/?a\b[^>]*>/gi, "")
      textArea.insert(to, Dialect.documentHtml('<a href="' + escapeHtml(url) + '" style="-qt-foreground:none;">'
                                               + fragment + "</a>"))
      textArea.remove(from, to)
    })
    textArea.cursorPosition = to
  }

  // TextSelection replaces literal text in the caret's character and block
  // formats, including code and highlights, without parsing it as HTML.
  function insertText(text) {
    if (!writable || !text) {
      return false
    }
    if (typePending(text)) {
      return true
    }
    var from = selection().from
    host.atomic(function() {
      textArea.cursorSelection.text = text
      textArea.cursorPosition = from + text.length
    })
    return true
  }

  function escapeHtml(text) {
    return text.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;")
  }

  function inlineFragment(html) {
    var f = ((html.split("<body>")[1] || "").split("</body>")[0])
              .replace(/<!--(Start|End)Fragment-->/g, "").trim()
    // A fragment that starts with a list gets a phantom empty paragraph in
    // front from Qt's serialiser; it is not part of the selection.
    f = f.replace(/^<p[^>]*-qt-paragraph-type:empty[^>]*>\s*<br\s*\/?>\s*<\/p>\s*(?=<[uo]l\b)/, "")
    var wrap = /^<(p|li|ul|ol|h[1-6]|blockquote|pre|table|tbody|tr|td|th)(\s[^>]*)?>([\s\S]*)<\/\1>$/
    for (var m = wrap.exec(f); m; m = wrap.exec(f)) {
      if (m[3].indexOf("</" + m[1] + ">") >= 0) {
        break
      }
      f = m[3].trim()
    }
    return f
  }

  function withoutChip(html) {
    return Dialect.withoutBackground(html, api.codeChipColour, false)
  }

  function textOfBlocks(first, last) {
    // Ranged getText can return the whole table when it touches a cell.
    var text = textArea.getText(0, textArea.length)
    var spans = QuoteBars.blockSpans(text)
    return text.substring(spans.starts[first], spans.ends[last])
  }

  function textLines() {
    // A soft break can become a paragraph break when text becomes code.
    // Anchor the caret to its visible line, using the exported block order
    // to account for Qt's implicit paragraphs around tables.
    return QuoteBars.blockSpans(textArea.getText(0, textArea.length).replace(/\u2028/g, "\u2029"))
  }

  // Block tools share selection boundaries, stale-context checks and one
  // undoable replacement. The edit returns Markdown lines, or nothing when
  // the selected blocks cannot be changed. asText unfences existing code.
  function editBlocks(edit, asText, paragraphs) {
    var caret = textArea.cursorPosition
    var before = textLines(), caretLine = 0
    while (caretLine + 1 < before.starts.length && before.starts[caretLine + 1] <= caret) {
      caretLine++
    }
    var caretOffset = caret - before.starts[caretLine]
    withMarkdown(function(lines, map) {
      var start = Math.min(textArea.selectionStart, textArea.selectionEnd)
      var end = Math.max(textArea.selectionStart, textArea.selectionEnd)
      var from = blockAt(start), to = blockAt(end > start ? end - 1 : end)
      var first = host.lineOfBlock(map, from), last = host.lineOfBlock(map, to)
      // Every soft-broken line belongs to the same document paragraph.
      while (last + 1 < lines.length && map.blocks[last + 1] === map.blocks[last]) {
        last++
      }
      var out = edit(lines, map, { first: first, last: last, from: from, to: to })
      if (!out) {
        return
      }
      replaceDocument(out.join("\n"), caret, function() {
        var after = api.textLines()
        var line = Math.min(caretLine, after.starts.length - 1)
        textArea.cursorPosition = Math.min(after.starts[line] + caretOffset, after.ends[line])
      })
    }, asText, paragraphs)
  }

  function transformBlocks(transform, options) {
    options = options || ({})
    var restyle = function(line) {
      return transform(api.blockParts(line))
    }
    editBlocks(function(lines, map, range) {
      var first = range.first, last = range.last, changed = false
      var code = MarkdownBlocks.fences(map)
      var isList = !!options.list
      // Selected paragraphs arrive with Markdown's blank separator lines
      // between them, and a separator restyled is an empty item — the extra
      // checkbox after every row. Under a list style a separator is never
      // restyled: dropped when the lines on both sides come out as items
      // (the transform toggles, so a click can also *strip* markers — a freed
      // paragraph needs its separator back or the two would lazily merge),
      // kept blank otherwise — before a table or a fence, or beside a line
      // toggling off. Separators own no document block, so the caret's
      // position never counted them and dropping them moves nothing.
      var itemRx = /^\s*([-*+]|\d+[.)])[ \t]/
      var out = [], prevItem = false, prevFreed = false
      for (var i = 0; i < lines.length; i++) {
        // Table rows/HTML tables and fenced code are never restyled. A
        // Markdown separator is not a paragraph; only lists may remove it.
        if (i < first || i > last || code[i] || MarkdownBlocks.isStructured(map, i)
            || (!isList && (map.kinds || [])[i] === "separator")) {
          out.push(lines[i])
          prevItem = false
          prevFreed = false
          continue
        }
        if (isList && lines[i] === "") {
          var j = i + 1
          while (j <= last && j < lines.length && lines[j] === "") {
            j++
          }
          if (prevItem && j <= last && j < lines.length && !code[j] && !MarkdownBlocks.isStructured(map, j)
              && itemRx.test(restyle(lines[j]))) {
            changed = true
            continue
          }
          out.push(lines[i])
          prevItem = false
          prevFreed = false
          continue
        }
        var next = restyle(lines[i])
        if (next !== lines[i]) {
          changed = true
        }
        // The toggle's other direction: two adjacent items freed of their
        // markers are two paragraphs, and paragraphs need the separator a
        // tight list never had — without it Markdown lazily reads them as
        // one line.
        var freed = isList && itemRx.test(lines[i]) && !itemRx.test(next)
        if (freed && prevFreed) {
          out.push("")
        }
        out.push(next)
        prevItem = isList && itemRx.test(next)
        prevFreed = freed
      }
      if (!changed) {
        if (options.unchangedMessage) {
          api.report(options.unchangedMessage)
        }
        return
      }
      return out
    }, undefined, true)
  }

  // The list styles as Markdown writes them: what shows a line is of the
  // style already, and what makes it one. An unchecked checkbox is checked
  // before it comes off, as OneNote does.
  readonly property var listStyles: ({
    todo: { marked: /\[[ xX]\]/, prefix: "- [ ] ", unchecked: /\[ \]/, checked: "- [x] " },
    ol: { marked: /^\d+[.)][ \t]/, prefix: "1. " },
    ul: { marked: /^[-*+][ \t](?!\[)/, prefix: "- " }
  })

  // `todo`, `ul` or `ol` on the paragraphs under the caret or the selection;
  // asked of paragraphs that are all of that style already, it takes it off.
  // A checkbox goes three ways: added, then checked, then taken off.
  function toggleListStyle(style) {
    var markdown = listStyles[style]
    if (!writable || !markdown || host.toggleListStyle(style)) {
      return
    }
    // A shell installation without the native helper rewrites the Markdown,
    // and a Markdown table cell cannot hold a list.
    host.updateInTable()
    if (inTable) {
      report("Build the native text helper to format lists in table cells")
      return
    }
    transformBlocks(function(line) {
      return line.indent + toggledPrefix(markdown, line.prefix) + (line.content || Dialect.EMPTY_ITEM)
    }, { list: true })
  }

  function toggledPrefix(markdown, prefix) {
    if (markdown.unchecked && markdown.unchecked.test(prefix)) {
      return markdown.checked
    }
    return markdown.marked.test(prefix) ? "" : markdown.prefix
  }

  // The Quote tool and the Heading menu in place through the native helper:
  // whether it took the selection (NoteEditor.toggleQuote, setHeading).
  function toggleQuote() {
    return writable && host.toggleQuote()
  }

  function setHeading(level) {
    return writable && host.setHeading(level)
  }

  function setListStyle(style) {
    if (!writable || !canStyleLists) {
      return
    }
    host.toggleListStyle(style, false)
  }

  function indentBlocks(direction) {
    return writable && host.indentBlocks(direction)
  }

  function blockParts(line) {
    var m = /^([ \t]*)((?:#{1,6}[ \t]+)|(?:[-*+][ \t]+(?:\[[ xX]\][ \t]+)?)|(?:\d+[.)][ \t]+)|(?:>[ \t]+))?([\s\S]*)$/.exec(line)
    var indent = m[1] || "", prefix = m[2] || "", content = m[3] || ""
    var isList = /^([-*+]|\d+[.)])[ \t]/.test(prefix)
    return { indent: indent, prefix: prefix, content: content, isList: isList }
  }

  // Native table operations address the innermost QTextTable. The older
  // Markdown transform remains the plain-table fallback without the helper.
  function tableContext() {
    return host.tableContext()
  }

  function changeTable(operation, index, count) {
    return host.changeTable(operation, index, count)
  }

  function transformTable(transform) {
    if (!writable || host.fixedTableStructure || !supports("table")) {
      return
    }
    if (!inTable) {
      report("Put the cursor in a table cell first")
      return
    }
    withMarkdown(function(lines, map) {
      api.rewriteTable(transform, lines, map)
    })
  }

  function rewriteTable(transform, lines, map) {
    var at = Math.min(caretLine(map), lines.length - 1)
    if ((map.kinds || [])[at] === "html") {
      report("Build the native text helper to edit nested table rows and columns")
      return
    }
    while (at >= 0 && !MarkdownBlocks.isRow(map, at)) {
      at--
    }
    if (at < 0) {
      return
    }
    var table = MarkdownBlocks.runs(map, "table")[at]
    var first = table.start, last = table.end
    var rows = lines.slice(first, last + 1).map(function(line) { return api.host.splitRow(line) }), cols = rows[0].length
    var cell = host.caretCell()
    var rowIdx = cell < 0 ? 0 : Math.floor(cell / cols), colIdx = cell < 0 ? 0 : cell % cols
    if (rowIdx > 0) {
      rowIdx += 1  // the separator row is not a document row
    }
    if (transform(rows, rowIdx, colIdx) === false) {
      return
    }
    var rebuilt = rows.map(function(cells, k) {
      return k === 1 ? "|" + cells.map(function() { return "---" }).join("|") + "|" : api.host.joinRow(cells)
    })
    var out = lines.slice(0, first).concat(rebuilt, lines.slice(last + 1))
    replaceDocument(out.join("\n"), textArea.cursorPosition)
  }

  // ---- formatting (Ctrl+B / I / U)
  // With a selection, Qt applies the format directly. With no selection Qt
  // cannot carry a format into text typed next, so we remember a pending
  // style and apply it to every new run of typed text until the caret moves.
  property var pending: null
  property int pendingLen: 0
  property int pendingCursor: -1
  property bool applying: false

  function clearPending() {
    pending = null
    pendingCursor = -1
  }

  function toggleFont(kind) {
    if (!(kind === "bold" || kind === "italic" || kind === "underline" || kind === "strikeout")) {
      return
    }
    if (!acceptsInline()) {
      return
    }
    var f = textArea.cursorSelection.font
    if (textArea.selectionStart !== textArea.selectionEnd) {
      f[kind] = !f[kind]
      textArea.cursorSelection.font = f
      return
    }
    if (!pending) {
      pending = { bold: f.bold, italic: f.italic, underline: f.underline, strikeout: f.strikeout }
    }
    var next = Object.assign({}, pending)
    next[kind] = !(pending[kind] === undefined ? f[kind] : pending[kind])
    pending = next
    pendingLen = textArea.length
    pendingCursor = textArea.cursorPosition
  }

  // Runs an edit that is not typing — a typed prefix becoming a list item —
  // without ending the pending style: the text typed after it takes it.
  function keepingPending(edit) {
    if (!pending) {
      edit()
      return
    }
    applying = true
    try {
      edit()
    } finally {
      applying = false
      pendingLen = textArea.length
      pendingCursor = textArea.cursorPosition
    }
  }

  function typePending(text) {
    if (!pending || !writable || !host.canColorText) {
      return false
    }
    var range = selection()
    applying = true
    try {
      var position = host.insertFormattedText(range.from, range.to, text, pending)
      if (position < 0) {
        return false
      }
      textArea.cursorPosition = position
      pendingLen = textArea.length
      pendingCursor = position
      return true
    } finally {
      applying = false
    }
  }

  function applyPendingToInsertion() {
    if (!pending || applying) {
      return
    }
    var n = textArea.length - pendingLen
    var pos = textArea.cursorPosition
    pendingLen = textArea.length
    if (n <= 0 || pos - n < 0) {
      pendingCursor = pos
      return
    }
    applying = true
    textArea.select(pos - n, pos)
    // Formatting belongs to the keystroke that inserted this run, including
    // a combination of pending font attributes and text color.
    host.atomic(function() {
      var f = textArea.cursorSelection.font
      var hasFont = false
      for (var kind of ["bold", "italic", "underline", "strikeout"]) {
        if (api.pending[kind] !== undefined) {
          f[kind] = api.pending[kind]
          hasFont = true
        }
      }
      if (hasFont) {
        textArea.cursorSelection.font = f
      }
      if (api.pending.color !== undefined) {
        api.host.setTextColor(pos - n, pos, api.pending.color)
      }
    }, true)
    textArea.deselect()
    textArea.cursorPosition = pos
    pendingCursor = pos
    applying = false
  }

}
