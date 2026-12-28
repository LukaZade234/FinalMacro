import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0
import "../components"

/*
    Advisor › Invest — what to spend kakera on next.

    `macro/invest.py` plans from the stored `$k`, `$kt` and `$lk`. This page
    lists the commands to copy; it never sends one.
*/
Item {
    id: root
    clip: true

    property string channelProfileId: ""
    property string accountId: ""

    property var payload: ({ ready: false, missing: [] })
    readonly property bool ready: payload.ready === true
    readonly property var plan: payload.plan || ({ rows: [], stage: 0 })
    readonly property var options: payload.options || ({})
    readonly property bool narrow: width < 860
    property string copied: ""

    function whole(n) { return Math.round(n).toLocaleString(Qt.locale("en_US"), "f", 0) }

    function icon(name) {
        return Qt.resolvedUrl("../assets/invest/" + name + ".webp")
    }

    function readAt() {
        var when = new Date(payload.read_at || "")
        if (isNaN(when.getTime())) return ""
        var today = when.toDateString() === new Date().toDateString()
        return "read " + (today ? "today at " + Qt.formatTime(when, "HH:mm") : Qt.formatDateTime(when, "d MMM, HH:mm"))
    }

    function heading() {
        if (plan.stage === 2) return "Time for the reset"
        return (plan.rows.length ? "Buy now with " : "Nothing to buy yet with ") + whole(payload.balance) + " kakera"
    }

    function closing() {
        var out = "", next = plan.next
        if (next) {
            out = (plan.rows.length ? "Then save for " : "Save for ") + next.title
                + (next.why ? " (" + next.why + ")" : "") + ": " + whole(next.cost) + ", "
                + whole(next.missing) + " to go"
                + (next.refund_pending ? ", before what the loots pay back" : "") + "."
        } else {
            out = "Leaves " + (plan.stage === 2 ? "about " : "") + whole(plan.left) + " kakera."
        }
        if (plan.stage === 3 && options.split > 0 && options.split < 100 && plan.tower_spent + plan.loots_spent > 0)
            out += " Since you set this split: " + whole(plan.tower_spent) + " on the tower, "
                + whole(plan.loots_spent) + " on loots."
        return out
    }

    function place(n) {
        if (n === 1) return "buy next"
        return n + (n === 2 ? "nd" : n === 3 ? "rd" : "th")
    }

    function change(key, value) {
        var patch = {}
        patch[key] = value
        App.setInvestOptions(channelProfileId, accountId, JSON.stringify(patch))
    }

    function refresh() {
        try {
            payload = JSON.parse(App.investJson(channelProfileId, accountId))
        } catch (e) {
            payload = { ready: false, missing: [] }
        }
        copied = ""
    }

    function later() { Qt.callLater(refresh) }
    onChannelProfileIdChanged: later()
    onAccountIdChanged: later()
    Component.onCompleted: later()

    Connections {
        target: App
        function onServersChanged() { root.later() }
        function onScopeFetchChanged() { root.later() }
        function onInvestChanged() { root.later() }
    }

    component Pic: Image {
        property int size: 22
        Layout.preferredWidth: size
        Layout.preferredHeight: size
        Layout.alignment: Qt.AlignVCenter
        width: size
        height: size
        fillMode: Image.PreserveAspectFit
        sourceSize.width: size * 2
        smooth: true
        mipmap: true
    }

    component Note: Label {
        Layout.fillWidth: true
        color: Theme.dim
        font.pixelSize: Theme.sizeSmall
        wrapMode: Text.WordWrap
    }

    component Head: Label {
        color: Theme.mute
        font.pixelSize: Theme.sizeMicro
        font.letterSpacing: Theme.tracking(Theme.sizeMicro)
    }

    // A number typed into a field, kept only when it reads as one.
    component NumberField: ThemedTextField {
        id: numberField
        property string key: ""
        property real shown: 0
        property int least: 0
        Layout.preferredWidth: 120
        horizontalAlignment: Text.AlignRight
        text: root.whole(shown)
        onEditingFinished: {
            var typed = text.replace(/[^0-9]/g, "")
            var value = Math.max(least, Number(typed))
            if (typed !== "" && value !== shown) root.change(key, value)
            text = Qt.binding(function () { return root.whole(numberField.shown) })
        }
    }

    ScrollablePage {
        anchors.fill: parent
        contentSpacing: Theme.gap

        PanelCard {
            Layout.fillWidth: true
            visible: !root.ready
            title: "Kakera investor"

            Note {
                text: root.accountId === "" || root.channelProfileId === ""
                    ? "Pick an account and a server first."
                    : "Read " + ((root.payload.missing || []).join(", ") || "$k, $kt, $lk")
                      + " once and this page works out what to spend your kakera on: badges, tower floors or loots. "
                      + "You copy the commands yourself; nothing is bought for you."
            }
            RowLayout {
                ScopeFetchButton {
                    command: "invest"
                    commandLabel: "$k · $kt · $lk"
                    accountId: root.accountId
                    channelProfileId: root.channelProfileId
                }
                Item { Layout.fillWidth: true }
            }
        }

        Flow {
            Layout.fillWidth: true
            visible: root.ready
            spacing: 8
            Repeater {
                model: root.payload.stages || []
                delegate: Label {
                    required property string modelData
                    required property int index
                    readonly property bool done: index < root.plan.stage
                    text: (index ? "→  " : "") + (done ? "✓ " : "") + modelData
                    color: done ? Theme.good : index === root.plan.stage ? Theme.fg : Theme.mute
                    font.pixelSize: Theme.sizeSmall
                    font.weight: index === root.plan.stage ? Font.DemiBold : Font.Normal
                }
            }
        }

        GridLayout {
            Layout.fillWidth: true
            visible: root.ready
            columns: root.narrow ? 1 : 2
            columnSpacing: Theme.gap
            rowSpacing: Theme.gap

            // The plan takes up whatever height Settings has to spare, and the
            // badges sit under it, so no gap is left beside Settings.
            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: Theme.gap

                PanelCard {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    title: root.ready ? root.heading() : ""
                    titleSize: Theme.sizeLarge

                    NoticeBox {
                        Layout.fillWidth: true
                        visible: root.plan.stage === 2
                        title: "Do these in order, and wait for Mudae's reply to each"
                        detail: (root.plan.refund > 0
                                 ? "Your towers pay back " + root.whole(root.plan.refund) + ". Their bonuses are gone until you rebuild." : "")
                            + (root.plan.short > 0 ? " Save " + root.whole(root.plan.short) + " more first, so $kl 2000 fits." : "")
                    }

                    Repeater {
                        model: root.ready ? root.plan.rows : []
                        delegate: ColumnLayout {
                            id: buy
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            spacing: 10

                            Rectangle {
                                Layout.fillWidth: true
                                implicitHeight: 1
                                color: Theme.line
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 12

                                Pic { size: 30; source: root.icon(buy.modelData.icon) }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Label {
                                        Layout.fillWidth: true
                                        text: buy.modelData.title
                                        color: Theme.fg
                                        font.pixelSize: Theme.sizeBody
                                        wrapMode: Text.WordWrap
                                    }
                                    Note { visible: text !== ""; text: buy.modelData.why }
                                }
                                Label {
                                    text: buy.modelData.cost < 0 ? "+" + root.whole(-buy.modelData.cost) : root.whole(buy.modelData.cost)
                                    color: buy.modelData.cost < 0 ? Theme.good : Theme.fg
                                    font.family: Theme.monoFamily
                                    font.pixelSize: Theme.sizeBody
                                }
                                ThemedButton {
                                    Layout.preferredWidth: 176
                                    implicitHeight: 32
                                    accent: root.copied === buy.modelData.command
                                    text: root.copied === buy.modelData.command
                                        ? "Copied"
                                        : buy.modelData.command + (buy.modelData.times > 1 ? "  × " + buy.modelData.times : "")
                                    ToolTip.visible: hovered
                                    ToolTip.delay: 400
                                    ToolTip.text: "Copy " + buy.modelData.command
                                    Accessible.name: "Copy " + buy.modelData.command
                                    onClicked: {
                                        App.copyToClipboard(buy.modelData.command)
                                        root.copied = buy.modelData.command
                                    }
                                }
                            }
                        }
                    }

                    Note { text: root.ready ? root.closing() : "" }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        ScopeFetchButton {
                            command: "invest"
                            commandLabel: "$k · $kt · $lk"
                            accountId: root.accountId
                            channelProfileId: root.channelProfileId
                        }
                        Note { text: root.readAt() + ". Fetch again after buying."; color: Theme.mute }
                    }
                }

                PanelCard {
                    Layout.fillWidth: true
                    readonly property var open: (root.payload.badges || []).filter(function (b) { return b.level < 4 })
                    readonly property var maxed: (root.payload.badges || []).filter(function (b) { return b.level === 4 })
                    id: badgeCard

                    Flow {
                        Layout.fillWidth: true
                        spacing: 24

                        Label {
                            height: 34
                            verticalAlignment: Text.AlignVCenter
                            text: "Badges"
                            color: Theme.fg
                            font.pixelSize: Theme.sizeLarge
                            font.weight: Font.DemiBold
                        }
                        Repeater {
                            model: badgeCard.open
                            delegate: Row {
                                required property var modelData
                                spacing: 9
                                Pic { size: 32; source: root.icon(modelData.icon); opacity: modelData.level ? 1 : 0.4 }
                                Column {
                                    spacing: 4
                                    Label { text: modelData.name; color: Theme.fg; font.pixelSize: Theme.sizeSmall }
                                    Label { text: "next " + root.whole(modelData.price); color: Theme.dim; font.pixelSize: Theme.sizeMicro }
                                }
                            }
                        }
                        Row {
                            visible: badgeCard.maxed.length > 0
                            spacing: 7
                            Label {
                                height: 34
                                verticalAlignment: Text.AlignVCenter
                                text: badgeCard.open.length ? "maxed" : "all maxed"
                                color: Theme.dim
                                font.pixelSize: Theme.sizeSmall
                            }
                            Repeater {
                                model: badgeCard.maxed
                                delegate: Pic {
                                    required property var modelData
                                    size: 32
                                    source: root.icon(modelData.icon)
                                    Accessible.name: modelData.name + ", " + modelData.gives
                                    HoverHandler { id: over }
                                    ToolTip.visible: over.hovered
                                    ToolTip.text: modelData.name + ": " + modelData.gives
                                }
                            }
                        }
                    }
                }
            }

            PanelCard {
                Layout.fillWidth: root.narrow
                Layout.preferredWidth: root.narrow ? -1 : 290
                Layout.fillHeight: true
                title: "Settings"
                titleSize: Theme.sizeLarge

                RowLayout {
                    Layout.fillWidth: true
                    Note { text: "Kakera to keep" }
                    NumberField { key: "keep"; shown: root.options.keep || 0; Accessible.name: "Kakera to keep" }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Note { text: "Price of one loot" }
                    NumberField { key: "loot_price"; least: 1; shown: root.options.loot_price || 500; Accessible.name: "Price of one loot" }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Note { text: "Tower's share, %" }
                    ThemedSpinBox {
                        from: 0
                        to: 100
                        stepSize: 5
                        value: root.options.split === undefined ? 50 : root.options.split
                        Accessible.name: "Tower's share in percent"
                        onValueModified: root.change("split", value)
                    }
                }
                Note {
                    text: root.plan.stage < 3 ? "The rest goes to loots. The split starts after the reset."
                        : root.options.dear_floors ? "The rest goes to loots. Floors cost 10 times as much from tower 76."
                        : "The rest goes to loots."
                    color: root.options.dear_floors ? Theme.warn : Theme.mute
                }
                Note { text: "Floor order" }
                ThemedTextField {
                    Layout.fillWidth: true
                    text: root.options.order || ""
                    placeholderText: "automatic"
                    Accessible.name: "Floor order"
                    onEditingFinished: if (text !== (root.options.order || "")) root.change("order", text)
                }
            }
        }

        PanelCard {
            Layout.fillWidth: true
            visible: root.ready
            title: "Tower: " + root.whole(root.payload.towers || 0) + " full"
                + (root.payload.floors ? ", " + root.payload.floors + " of 12 floors in the next" : "")
            titleSize: Theme.sizeLarge

            Note { visible: text !== ""; text: (root.payload.notes || []).join(" ") }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0

                RowLayout {
                    Layout.fillWidth: true
                    Layout.bottomMargin: 4
                    spacing: 12
                    Head { Layout.preferredWidth: 54; text: Theme.sectionLabel("floor") }
                    Head { Layout.fillWidth: true; Layout.preferredWidth: 3; text: Theme.sectionLabel("you have") }
                    Head { Layout.fillWidth: true; Layout.preferredWidth: 2; text: Theme.sectionLabel("next one gives") }
                    Head { Layout.preferredWidth: 84; text: Theme.sectionLabel("in tower " + ((root.payload.towers || 0) + 1)) }
                }
                Repeater {
                    model: root.payload.tower || []
                    delegate: ColumnLayout {
                        id: floor
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 0
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: Theme.line }
                        RowLayout {
                            Layout.fillWidth: true
                            Layout.topMargin: 5
                            Layout.bottomMargin: 5
                            spacing: 12
                            Item {
                                Layout.preferredWidth: 54
                                implicitHeight: 26
                                Pic {
                                    size: 26
                                    source: root.icon(floor.modelData.icon)
                                    Accessible.name: "Floor " + floor.modelData.perk
                                }
                            }
                            Label {
                                Layout.fillWidth: true
                                Layout.preferredWidth: 3
                                text: floor.modelData.have
                                color: Theme.fg
                                font.pixelSize: Theme.sizeSmall
                                wrapMode: Text.WordWrap
                            }
                            Label {
                                Layout.fillWidth: true
                                Layout.preferredWidth: 2
                                text: floor.modelData.gives
                                color: Theme.dim
                                font.pixelSize: Theme.sizeSmall
                                wrapMode: Text.WordWrap
                            }
                            Label {
                                Layout.preferredWidth: 84
                                text: floor.modelData.built ? "built" : root.place(floor.modelData.place)
                                color: floor.modelData.built ? Theme.good : floor.modelData.place === 1 ? Theme.fg : Theme.mute
                                font.pixelSize: Theme.sizeSmall
                            }
                        }
                    }
                }
            }
        }

        PanelCard {
            Layout.fillWidth: true
            visible: root.ready
            title: "Loots: " + root.whole(root.payload.loots || 0) + " opened"
            titleSize: Theme.sizeLarge

            GridLayout {
                id: lootGrid
                Layout.fillWidth: true
                columns: Math.max(2, Math.floor(root.width / 210))
                columnSpacing: 16
                rowSpacing: 12
                uniformCellWidths: true
                Repeater {
                    model: root.payload.loot_rows || []
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 9
                        Pic { size: 26; source: root.icon(modelData.icon) }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            Label { Layout.fillWidth: true; text: modelData.label; color: Theme.dim; font.pixelSize: Theme.sizeMicro; elide: Text.ElideRight }
                            Label { Layout.fillWidth: true; text: modelData.value; color: Theme.fg; font.pixelSize: Theme.sizeSmall; elide: Text.ElideRight }
                        }
                    }
                }
            }
        }
    }
}
