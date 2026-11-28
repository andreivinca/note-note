import QtQuick
import "../editing"

Tool {
  id: tool
  toolId: "outdent"
  label: "Outdent"
  icon: "󰉵"
  available: (!editor.inTable || editor.inList) && !editor.inCode

  function execute() {
    if (editor.indentBlocks(-1)) {
      return
    }
    editor.transformBlocks(function(line) {
      if (line.isList) {
        return line.indent.substring(2) + line.prefix + line.content
      }
      var content = line.content.indexOf(editor.nbsp4) === 0 ? line.content.substring(editor.nbsp4.length) : line.content
      return line.indent + line.prefix + content
    })
  }
}
