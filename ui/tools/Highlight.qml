import QtQuick
import "../editing"
import "../Dialect.js" as Dialect

Tool {
  id: tool
  toolId: "highlight"
  label: "Highlight"
  icon: "󰙒"
  available: !editor.inCode
  shortcutKey: Qt.Key_H
  shortcutModifiers: Qt.ControlModifier | Qt.ShiftModifier

  function execute() {
    var range = editor.selection()
    if (range.from === range.to) {
      return
    }
    // Off: only the marker background goes; text keeps its colour and code
    // its chip.
    if (Dialect.hasHighlight(range.html, editor.codeChipColour)) {
      editor.replaceInline(Dialect.withoutBackground(range.html, editor.codeChipColour, true), true)
      return
    }
    editor.wrapEachParagraph(function(html) {
      return '<span style="background-color:' + editor.highlightColour + ';">' + html + "</span>"
    }, true)
  }
}
