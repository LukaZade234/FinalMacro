pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// Presets › Kakera with smart kakera on: the few choices it leaves, and what it
// would click right now. The table is macro/smart_kakera.py's own answer for
// the Run account, so it can't drift from what the macro does.
ColumnLayout {
    id: root

    property var rules: ({})
    property var kakeraOptions: []
    property string presetId: ""

    signal fieldChanged(string key, var value)

    property var preview: ({})
    readonly property bool ready: !!(preview && preview.ready)
    readonly property bool hasPerk8: ready && preview.need_perk8 !== null

    spacing: 10

    function refreshPreview() {
        try {
            preview = JSON.parse(App.smartKakeraPreview(presetId))
        } catch (e) {
            preview = ({})
        }
    }

    function short_(n) {
        return n >= 10000 ? Math.round(n / 1000) + "k" : (n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n))
    }

    function cellText(cell) {
        if (!cell)
            return "—"
        if (cell.never)
            return "never"
        return (cell.take ? "click · " : "skip · ") + short_(cell.value)
    }

    function label(id) {
        for (var i = 0; i < kakeraOptions.length; i++)
            if (kakeraOptions[i].id === id)
                return kakeraOptions[i].label
        return id
    }

    function situation() {
        var bits = [preview.learning ? "Still learning how you roll" : "About " + preview.rolls_a_day + " rolls a day lately"]
        bits.push("bar at " + preview.power + "% of " + preview.max_power + "%")
        if (preview.clicks_left !== null)
            bits.push(preview.clicks_left + " perk-8 clicks left")
        return bits.join(", ") + "."
    }

    onRulesChanged: Qt.callLater(refreshPreview)
    onPresetIdChanged: Qt.callLater(refreshPreview)
    onVisibleChanged: if (visible) refreshPreview()

    ColorChipPicker {
        Layout.fillWidth: true
        controlled: true
        title: "Never click (optional). Purple is free, so it is always clicked."
        options: root.kakeraOptions.filter(function(o) { return o.id !== "kakeraP" }).reverse()
        selected: root.rules.smart_never || []
        onSelectionChanged: function(ids) { root.fieldChanged("smart_never", ids) }
    }

    ThemedCheckBox {
        Layout.fillWidth: true
        text: "Use $dk when reaction power runs out"
        checked: !!root.rules.auto_use_dk
        onToggled: root.fieldChanged("auto_use_dk", checked)
    }

    Label {
        Layout.fillWidth: true
        Layout.topMargin: 4
        text: "What it would do now"
        color: Theme.fgPrimary
        font.pixelSize: 12
        font.weight: Font.DemiBold
    }

    Label {
        Layout.fillWidth: true
        text: root.ready ? root.situation()
            : "Needs $bonus for the Run account. Until it is read, the colour lists are used."
        color: root.ready ? Theme.fgSecondary : Theme.warning
        font.pixelSize: 11
        wrapMode: Text.WordWrap
    }

    GridLayout {
        visible: root.ready
        columns: 3
        columnSpacing: 28
        rowSpacing: 5

        Label {
            text: root.ready ? (root.preview.typical.keys > 0 ? root.preview.typical.keys + "+ keys" : "few keys")
                + (root.preview.typical.starwish ? ", starwish" : "") : ""
            color: Theme.fgMuted
            font.pixelSize: 11
        }
        Label { text: "normal roll"; color: Theme.fgMuted; font.pixelSize: 11 }
        Label { text: root.hasPerk8 ? "perk-8 roll" : ""; color: Theme.fgMuted; font.pixelSize: 11 }

        Repeater {
            model: root.ready ? root.preview.colours.length * 3 : 0

            delegate: Row {
                id: cell

                required property int index
                readonly property var entry: root.preview.colours[Math.floor(index / 3)]
                readonly property int column: index % 3
                readonly property var verdict: column === 1 ? entry.normal : entry.perk8

                spacing: 6

                KakeraIcons {
                    visible: cell.column === 0
                    anchors.verticalCenter: parent.verticalCenter
                    colours: cell.column === 0 ? [cell.entry.colour] : []
                }
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    visible: cell.column < 2 || root.hasPerk8
                    text: cell.column === 0 ? root.label(cell.entry.colour) : root.cellText(cell.verdict)
                    color: cell.column === 0 ? Theme.fgPrimary
                        : (cell.verdict && cell.verdict.take ? Theme.success : Theme.fgMuted)
                    font.pixelSize: 11
                }
            }
        }

        Label { text: "least it takes"; color: Theme.fgMuted; font.pixelSize: 11 }
        Label { text: root.ready ? root.short_(root.preview.need) : ""; color: Theme.fgSecondary; font.pixelSize: 11 }
        Label { text: root.hasPerk8 ? root.short_(root.preview.need_perk8) : ""; color: Theme.fgSecondary; font.pixelSize: 11 }
    }

    Label {
        Layout.fillWidth: true
        visible: root.ready
        text: "For the rolls you see most. The same colour is worth less with fewer keys or no starwish, and can be skipped there."
        color: Theme.fgMuted
        font.pixelSize: 11
        wrapMode: Text.WordWrap
    }
}
