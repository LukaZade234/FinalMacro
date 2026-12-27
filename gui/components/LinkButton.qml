import QtQuick
import QtQuick.Controls
import gui 1.0

// A quiet text button, for showing more or opening a small choice.
AbstractButton {
    id: link

    hoverEnabled: true

    contentItem: Text {
        text: link.text
        color: Theme.accentPrimary
        font.pixelSize: 12
        font.underline: link.hovered || link.visualFocus
    }

    HoverHandler { cursorShape: Qt.PointingHandCursor }
}
