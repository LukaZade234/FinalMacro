import QtQuick
import QtQuick.Layouts
import gui 1.0

// Live smart-saver strip. Folds to its title line via the corner chevron, and
// shows only that line when the preset toggle is off.
Item {
    id: root

    property var status: null
    // Smart kakera, when the preset uses it, is shown here instead.
    property var smart: null
    property bool collapsed: false

    readonly property bool on: smartOn || !!(status && status.enabled)
    readonly property bool smartOn: !!(smart && smart.enabled)
    readonly property bool smartKnows: !!(smart && smart.ready && !smart.learning)

    function short_(n) {
        return n <= 0 ? "anything" : n >= 1000 ? Math.round(n / 1000) + "k" : String(n)
    }

    function takes(perk8) {
        return smart.colours
            .filter(function(c) { var v = perk8 ? c.perk8 : c.normal; return v && v.take })
            .map(function(c) { return c.colour })
    }
    readonly property bool showBody: on && !collapsed

    implicitHeight: col.implicitHeight
    implicitWidth: col.implicitWidth
    Layout.fillWidth: true
    Layout.preferredHeight: col.implicitHeight

    function yn(flag, yes, no) {
        return flag ? yes : no
    }

    function spendText() {
        if (!status || status.spendable_percent === null || status.spendable_percent === undefined)
            return "—"
        var spend = Number(status.spendable_percent)
        var bar = Number(status.power_percent)
        if (isFinite(bar) && spend >= bar - 0.5)
            return "all (" + Math.round(spend) + "%)"
        return Math.round(spend) + "%"
    }

    ColumnLayout {
        id: col
        width: parent.width
        spacing: 6

        RowLayout {
            Layout.fillWidth: true
            spacing: 6

            Text {
                text: root.smartOn ? "Smart kakera" : "Smart saver"
                color: Theme.fgMuted
                font.pixelSize: 11
                font.weight: Font.DemiBold
            }

            Item { Layout.fillWidth: true }

            Text {
                text: root.on ? "on" : "off"
                color: root.on ? Theme.success : Theme.fgMuted
                font.pixelSize: 10
                font.weight: Font.DemiBold
            }

            PanelCollapseButton {
                visible: root.on
                collapsed: root.collapsed
                onToggled: root.collapsed = !root.collapsed
            }
        }

        Flow {
            Layout.fillWidth: true
            visible: root.showBody && root.smartOn
            spacing: 6

            StatusChip {
                visible: !(root.smart && root.smart.ready)
                label: "Colour lists"
                value: "until $bonus is read"
                tone: "warn"
            }
            StatusChip {
                visible: !!(root.smart && root.smart.ready && root.smart.learning)
                label: "Learning your rolls"
                value: visible ? root.smart.buttons_seen + " / " + root.smart.buttons_needed : ""
                tone: "active"
            }
            StatusChip {
                visible: root.smartKnows
                label: "Takes from"
                value: visible ? root.short_(root.smart.need) : ""
            }
            StatusChip {
                visible: root.smartKnows && root.smart.need_perk8 !== null
                label: "On perk 8 from"
                value: visible ? root.short_(root.smart.need_perk8) : ""
            }
            KakeraIcons {
                height: 24
                colours: root.smartKnows ? root.takes(false) : []
            }
        }

        Flow {
            Layout.fillWidth: true
            visible: root.showBody && !root.smartOn
            spacing: 6

            StatusChip {
                label: "Perk-8 priority"
                value: root.yn(root.status && root.status.perk8_priority, "on", "off")
                tone: (root.status && root.status.perk8_priority) ? "active" : "neutral"
            }
            StatusChip {
                label: "Normal clicks"
                value: root.yn(root.status && root.status.normal_clicks, "allowed", "held")
                tone: (root.status && root.status.normal_clicks) ? "good" : "warn"
            }
            StatusChip {
                label: "Saving power"
                value: root.yn(root.status && root.status.power_blocked, "blocking reacts", "open")
                tone: (root.status && root.status.power_blocked) ? "warn" : "good"
            }
            StatusChip {
                label: "Kakera"
                value: root.yn(root.status && root.status.kakera_free, "free", "limited")
                tone: (root.status && root.status.kakera_free) ? "good" : "active"
            }
            StatusChip {
                label: "Can spend"
                value: root.spendText()
            }
        }
    }
}
