import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// A setting with its switch on the right and an optional note underneath.
RowLayout {
    id: row

    property string text: ""
    property string note: ""
    property bool checked: false

    signal toggled(bool value)

    Layout.fillWidth: true
    spacing: 12

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 1

        Label {
            Layout.fillWidth: true
            text: row.text
            color: row.enabled ? Theme.fgPrimary : Theme.fgMuted
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }
        Label {
            Layout.fillWidth: true
            visible: row.note !== ""
            text: row.note
            color: Theme.fgMuted
            font.pixelSize: 11
            wrapMode: Text.WordWrap
        }
    }

    ThemedSwitch {
        checked: row.checked
        Accessible.name: row.text
        onToggled: row.toggled(checked)
    }
}
