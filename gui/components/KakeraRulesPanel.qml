import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// How a preset picks kakera: smart, or the user's own colours. Used by
// Presets › Kakera and the preset wizard. Switching keeps the other side saved.
ColumnLayout {
    id: root

    // The preset's `kakera_reaction` block.
    property var rules: ({})
    property var kakeraOptions: []
    // Empty while the preset isn't saved (the wizard): no live preview then.
    property string presetId: ""

    signal fieldChanged(string key, var value)

    readonly property bool smart: !!(rules && rules.smart)

    spacing: 14

    Label {
        Layout.fillWidth: true
        text: "How should it choose what to click?"
        color: Theme.fgPrimary
        font.pixelSize: 12
    }

    RowLayout {
        Layout.fillWidth: true
        Layout.topMargin: -6
        spacing: 10

        ChoiceCard {
            text: "Smart"
            tag: "recommended"
            note: "Works out what each button is worth and saves power for the good ones. Nothing to set up."
            checked: root.smart
            onClicked: root.fieldChanged("smart", true)
        }
        ChoiceCard {
            text: "My own colours"
            note: "You pick the colours, and can fine-tune perk 8, chaos keys and power saving."
            checked: !root.smart
            onClicked: root.fieldChanged("smart", false)
        }
    }

    SmartKakeraPanel {
        Layout.fillWidth: true
        visible: root.smart
        rules: root.rules || ({})
        kakeraOptions: root.kakeraOptions
        presetId: root.presetId
        onFieldChanged: function(key, value) { root.fieldChanged(key, value) }
    }

    OwnKakeraPanel {
        Layout.fillWidth: true
        visible: !root.smart
        rules: root.rules || ({})
        kakeraOptions: root.kakeraOptions
        onFieldChanged: function(key, value) { root.fieldChanged(key, value) }
    }
}
