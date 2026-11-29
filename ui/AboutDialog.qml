import QtQuick
import "../design"
import "../design/controls"

// Says which Note Note this is: its name and the version the host runs, on
// the card every form popup has (PopupForm), on a popup's surface. It asks
// nothing, so its one button closes it, as Escape, Enter and a click outside
// the card do. The workspace hands it the keys (handleKey), and its button
// does not take the keyboard, so that is where it was once this closes.
// While it is open it is the only thing that answers: every other key and
// every button and wheel over the window stop at it.
FocusScope {
  id: dialog
  property bool opened: false
  property string version: ""
  property color accent: Colors.accent
  property color scrim: Colors.menu.scrim
  property string fontFamily: Style.font.menuFamily
  signal closeRequested()
  visible: opened
  function handleKey(event) {
    if (!opened) {
      return false
    }
    if (event.key === Qt.Key_Escape || event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
      closeRequested()
    }
    // Any other key stops here too: nothing under the card answers it.
    return true
  }

  ChromePopupStyle {
    id: popupStyle
  }

  Rectangle {
    anchors.fill: parent
    color: dialog.scrim
    MouseArea {
      anchors.fill: parent
      acceptedButtons: Qt.AllButtons
      onClicked: dialog.closeRequested()
      onWheel: function(wheel) {
        wheel.accepted = true
      }
    }
  }

  BorderSurface {
    id: card
    readonly property real inset: popupStyle.padding + Border.width(popupStyle.borderSpec)
    anchors.centerIn: parent
    width: Math.min(parent.width - Style.space(32), form.implicitWidth + inset * 2)
    height: form.implicitHeight + inset * 2
    color: popupStyle.fill
    borderSpec: popupStyle.borderSpec
    radius: popupStyle.radius

    // A click on the card is not a click outside it.
    MouseArea {
      anchors.fill: parent
      acceptedButtons: Qt.AllButtons
      onWheel: function(wheel) {
        wheel.accepted = true
      }
    }

    PopupForm {
      id: form
      anchors.fill: parent
      anchors.margins: card.inset
      iconText: "󰋽"
      title: "Note Note"
      hint: "Esc to close"
      confirmText: "Close"
      accent: dialog.accent
      fontFamily: dialog.fontFamily
      submitButton.objectName: "aboutClose"
      submitButton.focusable: false
      onSubmitted: dialog.closeRequested()

      Text {
        objectName: "aboutVersion"
        width: parent.width
        text: "Version " + dialog.version
        textFormat: Text.PlainText
        color: form.foreground
        font.family: form.fontFamily
        font.pixelSize: Style.font.bodySmall
      }
    }
  }
}
