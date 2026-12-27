pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// Kakera with smart on: what it clicks right now, and the few choices it leaves.
// The answer is macro/smart_kakera.py's own, for
// the Run account, so it can't drift from what the macro does.
ColumnLayout {
    id: root

    property var rules: ({})
    property var kakeraOptions: []
    property string presetId: ""

    signal fieldChanged(string key, var value)

    property var preview: ({})
    readonly property bool ready: !!(preview && preview.ready)
    // Until it has seen enough of the account's rolls there is nothing true to show.
    readonly property bool knows: ready && !preview.learning
    readonly property bool hasPerk8: knows && preview.need_perk8 !== null

    property bool showValues: false
    property bool choosing: false
    readonly property var never: rules.smart_never || []

    spacing: 14

    function refreshPreview() {
        if (!visible || !presetId)
            return
        try {
            preview = JSON.parse(App.smartKakeraPreview(presetId))
        } catch (e) {
            preview = ({})
        }
    }

    function short_(n) {
        return n >= 10000 ? Math.round(n / 1000) + "k" : (n >= 1000 ? (n / 1000).toFixed(1) + "k" : String(n))
    }

    function least(need) {
        return need > 0 ? short_(need) : "anything"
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

    function takes(perk8) {
        if (!knows)
            return []
        return preview.colours
            .filter(function(c) { var v = perk8 ? c.perk8 : c.normal; return v && v.take })
            .map(function(c) { return c.colour })
    }

    function situation() {
        if (!ready)
            return "Needs $bonus for the Run account. Until it is read, your own colours are used."
        if (!knows)
            return "Learning your rolls: " + preview.buttons_seen + " of " + preview.buttons_needed
                + " kakera buttons seen. Until then it uses typical colour rates. What it clicks will show here."
        return "It changes by itself with your power, $dk" + (hasPerk8 ? ", perk-8 clicks" : "")
            + " and how much you roll (about " + preview.rolls_a_day + " a day lately)."
    }

    // Stands in for the icons when they would say nothing.
    function clickWords(perk8) {
        var n = takes(perk8).length
        return n === 0 ? "only purple " : (n === preview.colours.length ? "every colour " : "")
    }

    onRulesChanged: Qt.callLater(refreshPreview)
    onPresetIdChanged: Qt.callLater(refreshPreview)
    onVisibleChanged: if (visible) refreshPreview()

    ColumnLayout {
        Layout.fillWidth: true
        visible: root.presetId !== ""
        spacing: 3

        Flow {
            Layout.fillWidth: true
            visible: root.knows
            spacing: 6

            Text { text: "Right now it clicks"; color: Theme.fgPrimary; font.pixelSize: 13 }
            KakeraIcons { visible: root.clickWords(false) === ""; colours: root.takes(false); size: 18 }
            Text {
                text: root.clickWords(false) + "on normal rolls"
                    + (root.hasPerk8 ? " and" : ".")
                color: Theme.fgPrimary
                font.pixelSize: 13
            }
            KakeraIcons { visible: root.hasPerk8 && root.clickWords(true) === ""; colours: root.takes(true); size: 18 }
            Text {
                visible: root.hasPerk8
                text: root.clickWords(true) + "on perk-8 rolls."
                color: Theme.fgPrimary
                font.pixelSize: 13
            }
        }

        Label {
            Layout.fillWidth: true
            text: root.situation()
            color: root.ready ? Theme.fgSecondary : Theme.warning
            font.pixelSize: 11
            wrapMode: Text.WordWrap
        }

        LinkButton {
            visible: root.knows
            text: root.showValues ? "Hide the values" : "Show the value of every colour"
            onClicked: root.showValues = !root.showValues
        }
    }

    GridLayout {
        visible: root.knows && root.showValues
        columns: 3
        columnSpacing: 28
        rowSpacing: 5

        Label {
            text: root.knows ? (root.preview.typical.keys > 0 ? root.preview.typical.keys + "+ keys" : "few keys")
                + (root.preview.typical.starwish ? ", starwish" : "") : ""
            color: Theme.fgMuted
            font.pixelSize: 11
        }
        Label { text: "normal roll"; color: Theme.fgMuted; font.pixelSize: 11 }
        Label { text: root.hasPerk8 ? "perk-8 roll" : ""; color: Theme.fgMuted; font.pixelSize: 11 }

        Repeater {
            model: root.knows ? root.preview.colours.length * 3 : 0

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
        Label { text: root.knows ? root.least(root.preview.need) : ""; color: Theme.fgSecondary; font.pixelSize: 11 }
        Label { text: root.hasPerk8 ? root.least(root.preview.need_perk8) : ""; color: Theme.fgSecondary; font.pixelSize: 11 }
    }

    Label {
        Layout.fillWidth: true
        visible: root.knows && root.showValues
        text: "For the rolls you see most. The same colour is worth less with fewer keys or no starwish, and can be skipped there."
        color: Theme.fgMuted
        font.pixelSize: 11
        wrapMode: Text.WordWrap
    }

    SettingRow {
        text: "Use $dk when power runs out"
        checked: !!root.rules.auto_use_dk
        onToggled: function(value) { root.fieldChanged("auto_use_dk", value) }
    }

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 6

        RowLayout {
            Layout.fillWidth: true
            spacing: 12

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 1

                Label { text: "Never click"; color: Theme.fgPrimary; font.pixelSize: 12 }
                Label {
                    Layout.fillWidth: true
                    text: root.never.length
                        ? root.never.map(function(id) { return root.label(id).toLowerCase() }).join(", ")
                        : "No exceptions."
                    color: Theme.fgMuted
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
            LinkButton {
                text: root.choosing ? "Done" : "Choose colours"
                onClicked: root.choosing = !root.choosing
            }
        }
        ColorChipPicker {
            visible: root.choosing
            controlled: true
            title: ""
            options: root.kakeraOptions.filter(function(o) { return o.id !== "kakeraP" })
            selected: root.never
            onSelectionChanged: function(ids) { root.fieldChanged("smart_never", ids) }
        }
    }
}
