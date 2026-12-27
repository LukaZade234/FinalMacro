import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0
import "../components"

/*
    Advisor › Kakera — what one button of each colour should pay.

    `macro/kakera_value.py` does the sums from the stored `$bonus`, `$shop` and
    `$settings`; this page picks the situation (keys, starwish, perk 8, event)
    and shows each bonus as its own column. "Your clicks" compares every logged
    click with what *its own* situation should have paid, so it reads near 100%
    whatever is picked at the top. Nothing here changes how the macro plays.
*/
Item {
    id: root
    clip: true

    property string channelProfileId: ""
    property string accountId: ""

    property int keys: 400
    property string kind: "starwish"
    property bool perk8: false
    property real event: 0          // 0 = the detected rate
    property string openColour: ""

    property var payload: ({ rows: [], missing: [], stale_shop: false, bonuses: {} })
    readonly property var rows: payload.rows || []
    readonly property var bonuses: payload.bonuses || ({})

    readonly property var names: ({
        kakeraP: "purple", kakera: "blue", kakeraT: "teal", kakeraG: "green",
        kakeraY: "yellow", kakeraO: "orange", kakeraR: "red", kakeraW: "rainbow",
        kakeraL: "light", kakeraC: "chaos", kakeraD: "dark"
    })

    // One list for the header and every row, so they can't drift apart.
    readonly property var columns: [
        { key: "base", title: "base", width: 62 },
        { key: "keys", title: "keys", width: 50 },
        { key: "button", title: "$bk" + (perk8 && kind !== "other" && bonuses.perk8 > 0 ? "\n+ shop 8" : ""), width: 66 },
        { key: "starwish", title: "starwish", width: 70 },
        { key: "flat", title: "fixed\nextra", width: 66 },
        { key: "server", title: "premium\n+ server", width: 70 },
        { key: "event", title: "event", width: 50 },
        { key: "expected", title: "expected", width: 86 },
        { key: "per_power", title: "per 1%\npower", width: 72 },
        { key: "clicks", title: "your clicks\nvs expected", width: 150 }
    ]

    function whole(n) { return Math.round(n).toLocaleString(Qt.locale(), "f", 0) }
    function times(n) { return "×" + String(Number(Number(n).toFixed(3))) }
    function percent(n) { return "+" + whole(Number(n || 0) * 100) + "%" }

    function step(row, keys) {
        return (row.steps || []).filter(function (s) { return keys.indexOf(s.key) !== -1 })
    }

    function cell(row, key) {
        var about = row.estimated ? "~" : ""
        if (key === "base") return about + whole(row.base)
        if (key === "expected") return about + whole(row.expected)
        if (key === "per_power") return row.per_power === null ? "free" : whole(row.per_power)
        if (key === "clicks") {
            var c = row.clicks
            if (!c || c.pct === null) return "–"
            return Math.round(c.pct) + "% · " + c.clicks + (c.clicks === 1 ? " click" : " clicks")
        }
        if (row.colour === "kakeraD") return "·"
        if (key === "flat") {
            if (row.applies.indexOf("flat") === -1) return "–"
            var extra = step(row, ["red_rainbow", "chaos"])
            return extra.length ? "+" + whole(extra[0].flat) : "+0"
        }
        if (key === "keys" && row.applies.indexOf("keys") === -1) return "–"
        var parts = step(row, key === "server" ? ["premium", "server"]
                            : key === "starwish" ? ["starwish", "starwish_share"] : [key])
        return times(parts.reduce(function (total, s) { return total * s.factor }, 1))
    }

    function faint(row, key) {
        var text = cell(row, key)
        return text === "–" || text === "·" || text === "×1" || text === "+0"
    }

    function stepName(key) {
        return ({ chaos: "chaos bonus", keys: "character keys",
                  button: perk8 && kind !== "other" && bonuses.perk8 > 0 ? "$bk + shop perk 8" : "$bk",
                  starwish: "starwish", starwish_share: "starwish share",
                  red_rainbow: "red and rainbow bonus", premium: "premium",
                  server: "server bonus", event: "event" })[key] || key
    }

    function stepNote(key) {
        if (key === "chaos") return "$kt, joins the base"
        if (key === "keys") return keys + "+ keys"
        if (key === "button")
            return percent(bonuses.button) + (perk8 && kind !== "other" && bonuses.perk8 > 0
                ? " and " + percent(bonuses.perk8) + ", added together" : "")
        if (key === "starwish") return percent(bonuses.starwish)
        if (key === "starwish_share")
            return "shop perk 8 gives " + whole(bonuses.starwish_share * 100) + "% of the starwish bonus"
        if (key === "red_rainbow") return "$kt, not raised by keys, $bk or starwish"
        if (key === "premium") return percent(bonuses.premium)
        if (key === "server") return percent(bonuses.server)
        if (key === "event") return "on kakera buttons"
        return ""
    }

    function baseNote(row) {
        if (row.colour === "kakeraP") return "always 100"
        if (row.colour === "kakeraL") return bonuses.light_pieces + " pieces on average, about 174 each"
        return row.colour === "kakeraC" ? "measured from logged clicks" : "average of Mudae's range"
    }

    function refresh() {
        try {
            payload = JSON.parse(App.kakeraValuesJson(channelProfileId, accountId, JSON.stringify(
                { keys: keys, kind: kind, perk8: perk8, event: event })))
        } catch (e) {
            payload = { rows: [], missing: [], stale_shop: false, bonuses: {} }
        }
    }

    // Several properties change together; one read is enough.
    function later() { Qt.callLater(refresh) }
    onChannelProfileIdChanged: later()
    onAccountIdChanged: later()
    onKeysChanged: later()
    onKindChanged: later()
    onPerk8Changed: later()
    onEventChanged: later()
    Component.onCompleted: later()

    Connections {
        target: App
        function onServersChanged() { root.later() }
        function onKakeraChanged() { root.later() }
        function onScopeFetchChanged() { root.later() }
    }

    component Choice: ColumnLayout {
        id: choice
        property string title: ""
        property var options: []
        property var current
        signal picked(var value)
        spacing: 4

        Label {
            text: Theme.sectionLabel(choice.title)
            color: Theme.mute
            font.pixelSize: Theme.sizeMicro
            font.weight: Font.DemiBold
            font.letterSpacing: Theme.tracking(Theme.sizeMicro)
        }
        Row {
            spacing: 4
            Repeater {
                model: choice.options
                delegate: ThemedButton {
                    required property var modelData
                    implicitHeight: 28
                    accent: choice.current === modelData.value
                    text: modelData.text
                    Accessible.checked: accent
                    onClicked: choice.picked(modelData.value)
                }
            }
        }
    }

    ScrollablePage {
        anchors.fill: parent
        contentSpacing: Theme.gap

        PanelCard {
            Layout.fillWidth: true

            Flow {
                Layout.fillWidth: true
                spacing: 22

                Choice {
                    title: "character's keys"
                    options: [{ text: "under 10", value: 0 }, { text: "10+", value: 10 },
                              { text: "50+", value: 50 }, { text: "200+", value: 200 },
                              { text: "400+", value: 400 }]
                    current: root.keys
                    onPicked: function (value) { root.keys = value }
                }
                Choice {
                    title: "character is"
                    options: [{ text: "a starwish", value: "starwish" },
                              { text: "an upgraded wish", value: "wish" },
                              { text: "not upgraded", value: "other" }]
                    current: root.kind
                    onPicked: function (value) { root.kind = value }
                }
                Choice {
                    title: "perk 8 button"
                    options: [{ text: "yes", value: true }, { text: "no", value: false }]
                    current: root.perk8
                    onPicked: function (value) { root.perk8 = value }
                }
                Choice {
                    title: "event"
                    readonly property real found: Number(root.payload.event || 1)
                    options: found > 1
                        ? [{ text: "none", value: 1 },
                           { text: root.percent(found - 1) + " · detected", value: found }]
                        : [{ text: "none", value: 1 }, { text: "+50%", value: 1.5 }]
                    current: Number(root.payload.used_event || 1)
                    onPicked: function (value) { root.event = value }
                }
            }
        }

        PanelCard {
            Layout.fillWidth: true
            visible: (root.payload.missing || []).length > 0 || root.payload.stale_bonus === true
                || root.payload.stale_shop === true

            Label {
                Layout.fillWidth: true
                text: (root.payload.missing || []).length > 0
                    ? root.payload.missing.join(" and ") + " not read for this account yet, so those bonuses count as zero."
                    : root.payload.stale_bonus === true
                    ? "Your latest clicks don't pay what the saved $bonus says, so a bonus has probably changed or premium has run out. Fetch it again."
                    : "The saved $shop is from before Mudae added the starwish share to perk 8, so that share counts as zero. Fetch it again."
                color: Theme.warn
                font.pixelSize: Theme.sizeSmall
                wrapMode: Text.WordWrap
            }
        }

        PanelCard {
            Layout.fillWidth: true

            RowLayout {
                Layout.fillWidth: true
                Layout.bottomMargin: 4
                spacing: 8

                Label {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignBottom
                    text: Theme.sectionLabel("kakera")
                    color: Theme.mute
                    font.pixelSize: Theme.sizeMicro
                    font.letterSpacing: Theme.tracking(Theme.sizeMicro)
                }
                Repeater {
                    model: root.columns
                    delegate: Label {
                        required property var modelData
                        Layout.preferredWidth: modelData.width
                        Layout.alignment: Qt.AlignBottom
                        horizontalAlignment: Text.AlignRight
                        text: Theme.sectionLabel(modelData.title)
                        color: Theme.mute
                        font.pixelSize: Theme.sizeMicro
                        font.letterSpacing: Theme.tracking(Theme.sizeMicro)
                    }
                }
            }

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 0
                Repeater {
                    model: root.rows

                    delegate: ColumnLayout {
                        id: entry
                        required property var modelData
                        readonly property bool open: root.openColour === modelData.colour

                        Layout.fillWidth: true
                        spacing: 0

                        Rectangle {
                            Layout.fillWidth: true
                            Layout.preferredHeight: 1
                            color: Theme.line
                        }

                        AbstractButton {
                            id: line
                            Layout.fillWidth: true
                            implicitHeight: 34
                            hoverEnabled: true
                            Accessible.name: root.names[entry.modelData.colour]
                            onClicked: root.openColour = entry.open ? "" : entry.modelData.colour

                            background: Rectangle {
                                color: line.hovered || line.visualFocus ? Theme.raised : "transparent"
                            }

                            contentItem: RowLayout {
                                spacing: 8

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8

                                    // Fitted, not filled: dark is half as wide as
                                    // the others and would stretch.
                                    Image {
                                        Layout.preferredWidth: 18
                                        Layout.preferredHeight: 18
                                        source: MudaeEmoji.kakeraUrl(entry.modelData.colour)
                                        sourceSize.height: 36
                                        fillMode: Image.PreserveAspectFit
                                        smooth: true
                                    }
                                    Label {
                                        Layout.fillWidth: true
                                        text: root.names[entry.modelData.colour]
                                        color: Theme.fg
                                        font.pixelSize: Theme.sizeSmall
                                        elide: Text.ElideRight
                                    }
                                }

                                Repeater {
                                    model: root.columns
                                    delegate: Label {
                                        required property var modelData
                                        readonly property bool odd: modelData.key === "clicks"
                                            && !!entry.modelData.clicks && entry.modelData.clicks.odd > 0

                                        Layout.preferredWidth: modelData.width
                                        horizontalAlignment: Text.AlignRight
                                        text: root.cell(entry.modelData, modelData.key)
                                        color: odd ? Theme.warn
                                             : root.faint(entry.modelData, modelData.key) ? Theme.mute : Theme.fg
                                        font.family: Theme.monoFamily
                                        font.pixelSize: Theme.sizeSmall
                                        font.weight: modelData.key === "expected" ? Font.Bold : Font.Normal
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            visible: entry.open
                            color: Theme.bg
                            implicitHeight: work.implicitHeight + 20

                            ColumnLayout {
                                id: work
                                anchors.left: parent.left
                                anchors.right: parent.right
                                anchors.top: parent.top
                                anchors.margins: 10
                                anchors.leftMargin: 26
                                spacing: 3

                                Label {
                                    Layout.fillWidth: true
                                    visible: entry.modelData.colour === "kakeraD"
                                    text: "Dark turns into one of the other 10 colours, about equally often, so its value is their average."
                                    color: Theme.dim
                                    font.pixelSize: Theme.sizeSmall
                                    wrapMode: Text.WordWrap
                                }

                                Repeater {
                                    model: entry.modelData.colour === "kakeraD" ? [] :
                                        [{ name: "base", change: "", total: root.cell(entry.modelData, "base"),
                                           note: root.baseNote(entry.modelData) }]
                                        .concat((entry.modelData.steps || []).map(function (s) {
                                            return { name: root.stepName(s.key),
                                                     change: s.factor === null ? "+" + root.whole(s.flat) : root.times(s.factor),
                                                     total: root.whole(s.after), note: root.stepNote(s.key) }
                                        }))
                                        .concat([{ name: "expected", change: "", sum: true, note: "",
                                                   total: root.cell(entry.modelData, "expected") }])

                                    delegate: RowLayout {
                                        id: sumLine
                                        required property var modelData
                                        readonly property bool sum: modelData.sum === true
                                        spacing: 12

                                        Repeater {
                                            model: [
                                                { text: sumLine.modelData.name, width: 190, right: false },
                                                { text: sumLine.modelData.change, width: 80, right: true },
                                                { text: sumLine.modelData.total, width: 90, right: true }
                                            ]
                                            delegate: Label {
                                                required property var modelData
                                                Layout.preferredWidth: modelData.width
                                                horizontalAlignment: modelData.right ? Text.AlignRight : Text.AlignLeft
                                                text: modelData.text
                                                color: Theme.fg
                                                font.family: modelData.right ? Theme.monoFamily : Theme.fontFamily
                                                font.pixelSize: Theme.sizeSmall
                                                font.weight: sumLine.sum ? Font.Bold : Font.Normal
                                            }
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            text: sumLine.modelData.note
                                            color: Theme.dim
                                            font.pixelSize: Theme.sizeSmall
                                            elide: Text.ElideRight
                                        }
                                    }
                                }

                                Label {
                                    Layout.fillWidth: true
                                    Layout.topMargin: 4
                                    visible: !!entry.modelData.clicks && entry.modelData.clicks.odd > 0
                                    text: visible ? entry.modelData.clicks.odd + " of " + entry.modelData.clicks.clicks
                                        + " logged clicks paid an amount these bonuses can't explain. Clicks from before each one's bonuses were saved are checked against today's." : ""
                                    color: Theme.warn
                                    font.pixelSize: Theme.sizeSmall
                                    wrapMode: Text.WordWrap
                                }
                            }
                        }
                    }
                }

            }

            Label {
                Layout.fillWidth: true
                Layout.topMargin: 4
                text: "– means that bonus never applies to the colour. ~ means part of the figure is measured from logged clicks. "
                    + "Your clicks are the last 30 days, each compared with what its own character should have paid. "
                    + "Not counted for chaos: shop perk 7's chance to double it, and its rolls, spheres and power discounts."
                color: Theme.dim
                font.pixelSize: Theme.sizeMicro
                wrapMode: Text.WordWrap
            }

            RowLayout {
                Layout.fillWidth: true
                Layout.topMargin: 4
                ScopeFetchButton {
                    command: "kakera"
                    commandLabel: "$bonus · $shop · $settings"
                    accountId: root.accountId
                    channelProfileId: root.channelProfileId
                }
                Item { Layout.fillWidth: true }
            }
        }
    }
}
