import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// A group of settings folded into one line that says what they are set to.
ColumnLayout {
    id: fold

    property string title: ""
    property string summary: ""
    property bool open: false
    default property alias content: body.data

    signal toggled()

    Layout.fillWidth: true
    spacing: 0

    Rectangle {
        Layout.fillWidth: true
        implicitHeight: 1
        color: Theme.border
    }

    AbstractButton {
        id: header

        Layout.fillWidth: true
        padding: 9
        leftPadding: 4
        rightPadding: 4
        hoverEnabled: true
        Accessible.name: fold.title + ": " + (fold.summary || "off")
        onClicked: fold.toggled()

        background: Rectangle {
            radius: Theme.radiusSm
            color: header.hovered ? Theme.bgLight : "transparent"
            border.color: Theme.accentPrimary
            border.width: header.visualFocus ? 1 : 0
        }

        contentItem: RowLayout {
            spacing: 12

            Text {
                Layout.preferredWidth: 140
                Layout.alignment: Qt.AlignTop
                text: fold.title
                color: Theme.fgPrimary
                font.pixelSize: 12
                font.weight: Font.DemiBold
            }
            Text {
                Layout.fillWidth: true
                text: fold.summary || "off"
                color: fold.summary ? Theme.fgSecondary : Theme.fgMuted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
            }
            Text {
                Layout.alignment: Qt.AlignTop
                text: fold.open ? "▾" : "▸"
                color: Theme.fgSecondary
                font.pixelSize: 14
            }
        }
    }

    ColumnLayout {
        id: body

        visible: fold.open
        Layout.fillWidth: true
        Layout.leftMargin: 4
        Layout.rightMargin: 4
        Layout.topMargin: 4
        Layout.bottomMargin: 14
        spacing: 12
    }
}
