import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// A tinted box that says what is wrong and, optionally, where to fix it.
Rectangle {
    id: box

    property color tone: Theme.warn
    property string title: ""
    property string detail: ""
    property string action: ""
    property bool compact: false

    signal opened()

    implicitHeight: body.implicitHeight + (compact ? 12 : 20)
    radius: Theme.radiusSm
    color: Theme.fade(tone, 0.09)
    border.width: 1
    border.color: tone

    ColumnLayout {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: box.compact ? 6 : 10
        anchors.leftMargin: box.compact ? 8 : 10
        spacing: box.compact ? 1 : 3

        Label {
            Layout.fillWidth: true
            text: box.title
            color: box.tone
            font.pixelSize: box.compact ? Theme.sizeTiny : Theme.sizeBody
            font.weight: Font.DemiBold
            wrapMode: Text.WordWrap
        }

        Label {
            Layout.fillWidth: true
            visible: box.detail !== ""
            text: box.detail
            color: Theme.dim
            font.pixelSize: box.compact ? Theme.sizeTiny : Theme.sizeSmall
            wrapMode: Text.WordWrap
        }

        ThemedButton {
            Layout.topMargin: 4
            visible: box.action !== ""
            implicitHeight: box.compact ? 24 : 28
            text: box.action
            onClicked: box.opened()
        }
    }
}
