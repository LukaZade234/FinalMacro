import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// How to get a token that lasts, folded under the token field on Accounts.
// Discord has been cancelling tokens copied from its desktop app since
// December 2026 (discord.py-self issue 954).
FoldRow {
    id: help

    title: "Getting a token"
    summary: "Use a browser, not the Discord app. Chrome is recommended"
    onToggled: open = !open

    readonly property var steps: [
        "Log in to Discord in a browser, on the same internet connection as this app. Chrome is recommended.",
        "Don't use a token from the Discord app. Discord may cancel it and log that device out.",
        "Paste the token above and press Save.",
        "Close the browser window without logging out. Logging out cancels the token.",
        "If a new token is refused too, stop and wait. Trying again and again can put the account at risk."
    ]

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 6

        Repeater {
            model: help.steps

            RowLayout {
                required property int index
                required property string modelData

                Layout.fillWidth: true
                spacing: 8

                Label {
                    Layout.alignment: Qt.AlignTop
                    text: (parent.index + 1) + "."
                    color: Theme.fgMuted
                    font.pixelSize: Theme.sizeSmall
                }
                Label {
                    Layout.fillWidth: true
                    text: parent.modelData
                    color: Theme.fgSecondary
                    font.pixelSize: Theme.sizeSmall
                    wrapMode: Text.WordWrap
                }
            }
        }
    }
}
