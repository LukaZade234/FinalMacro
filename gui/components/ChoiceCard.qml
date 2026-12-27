import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// One of a few mutually exclusive ways to do something, with what it means.
RadioButton {
    id: card

    property string note: ""
    property string tag: ""

    Layout.fillWidth: true
    Layout.fillHeight: true
    // Equal widths, however long each note is.
    Layout.preferredWidth: 1
    padding: 12
    leftPadding: 38
    hoverEnabled: true

    background: Rectangle {
        radius: Theme.radiusSm
        color: card.checked ? Qt.alpha(Theme.accentPrimary, 0.08) : (card.hovered ? Theme.bgLight : "transparent")
        border.color: card.checked || card.activeFocus ? Theme.accentPrimary : Theme.border
        border.width: card.visualFocus ? 2 : 1
    }

    indicator: Rectangle {
        x: 13
        y: card.topPadding + 1
        width: 14
        height: 14
        radius: 7
        color: "transparent"
        border.color: card.checked ? Theme.accentPrimary : Theme.fgMuted
        border.width: card.checked ? 4 : 2
    }

    contentItem: ColumnLayout {
        spacing: 2

        RowLayout {
            spacing: 8

            Text {
                text: card.text
                color: Theme.fgPrimary
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }
            Text {
                visible: card.tag !== ""
                text: card.tag
                color: Theme.success
                font.pixelSize: 11
            }
        }
        Text {
            Layout.fillWidth: true
            text: card.note
            color: Theme.fgSecondary
            font.pixelSize: 11
            wrapMode: Text.WordWrap
        }
        Item { Layout.fillHeight: true }
    }
}
