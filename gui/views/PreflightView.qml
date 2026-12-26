import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0
import "../components"

/*
    Mudae › checks — can the macro read what it needs?

    Shows `macro/preflight.py`'s report for the scope bar's pair: what to fix
    first, then what is worth knowing, what hasn't been fetched, and what is
    fine. It only reads and suggests. Copy puts the command on the clipboard;
    nothing here sends anything.
*/
Item {
    id: root
    clip: true

    property var report: ({ checks: [], counts: {}, unread_sheets: [], others: [] })
    signal accountPicked(string id)

    readonly property var counts: report.counts || ({})
    readonly property int bad: counts.bad || 0
    readonly property int warn: counts.warn || 0
    readonly property int unread: counts.unread || 0
    readonly property bool known: (report.checks || []).length > 0

    readonly property var groups: [
        { title: "To fix", status: "bad" },
        { title: "Worth knowing", status: "warn" },
        { title: "Not read yet", status: "unread" },
        { title: "Fine", status: "ok" }
    ].map(function (g) {
        g.rows = (root.report.checks || []).filter(function (c) { return c.status === g.status })
        return g
    }).filter(function (g) { return g.rows.length > 0 })

    function things(n, word) { return n + " " + word + (n === 1 ? "" : "s") }

    function toneFor(status) {
        if (status === "bad") return Theme.bad
        if (status === "warn") return Theme.warn
        return status === "ok" ? Theme.good : Theme.mute
    }

    function otherText(c) {
        if (c.bad > 0) return c.bad + " to fix"
        if (c.unread > 0) return "not read"
        return c.warn > 0 ? things(c.warn, "note") : "all good"
    }

    readonly property string headline: {
        if (!known) return "Nothing to check"
        if (bad > 0) return things(bad, "setting") + " to fix"
        if (unread > 0) return things(unread, "check") + " waiting"
        return warn > 0 ? "Nothing to fix now" : "All good"
    }
    readonly property string subline: {
        if (!known) return "Pick an account and a server first."
        if (bad > 0) return "Rules you have on can't work until these change."
        if (unread > 0) return "Fetch " + (report.unread_sheets || []).join(" and ")
            + " for " + report.account_name + " to finish."
        return warn > 0 ? things(warn, "setting") + " to know about."
                        : "The macro can read everything it needs."
    }

    PanelCard {
        anchors.fill: parent
        fillContentVertically: true

        ScrollView {
            id: scroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            ColumnLayout {
                width: scroll.availableWidth
                spacing: 0

                Flow {
                    Layout.fillWidth: true
                    spacing: 14

                    Label {
                        text: root.headline
                        color: root.bad > 0 ? Theme.bad
                            : (root.known && root.warn + root.unread === 0 ? Theme.good : Theme.fg)
                        font.pixelSize: Theme.sizeLarge
                        font.weight: Font.DemiBold
                    }
                    Label {
                        text: root.subline
                        color: Theme.dim
                        font.pixelSize: Theme.sizeBody
                    }
                }

                Repeater {
                    model: root.groups

                    delegate: ColumnLayout {
                        id: group
                        required property var modelData

                        Layout.fillWidth: true
                        Layout.topMargin: 16
                        spacing: 0

                        Label {
                            text: Theme.sectionLabel(group.modelData.title)
                            color: Theme.accent
                            font.pixelSize: Theme.sizeSmall
                            font.weight: Font.DemiBold
                            font.letterSpacing: Theme.tracking(Theme.sizeSmall)
                        }

                        Repeater {
                            model: group.modelData.rows

                            delegate: ColumnLayout {
                                id: entry
                                required property var modelData
                                required property int index
                                readonly property color tone: root.toneFor(modelData.status)

                                Layout.fillWidth: true
                                spacing: 0

                                Rectangle {
                                    Layout.fillWidth: true
                                    Layout.preferredHeight: 1
                                    visible: entry.index > 0
                                    color: Theme.line
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.topMargin: 9
                                    Layout.bottomMargin: 9
                                    spacing: 12

                                    Rectangle {
                                        Layout.preferredWidth: 4
                                        Layout.preferredHeight: 15
                                        Layout.alignment: Qt.AlignTop
                                        Layout.topMargin: 1
                                        radius: 2
                                        color: entry.tone
                                    }

                                    ColumnLayout {
                                        Layout.preferredWidth: 200
                                        Layout.minimumWidth: 200
                                        Layout.maximumWidth: 200
                                        Layout.alignment: Qt.AlignTop
                                        spacing: 1

                                        Label {
                                            Layout.fillWidth: true
                                            text: entry.modelData.label
                                            color: Theme.fg
                                            font.pixelSize: Theme.sizeBody
                                            wrapMode: Text.WordWrap
                                        }
                                        Label {
                                            text: entry.modelData.sheet
                                            color: Theme.dim
                                            font.pixelSize: Theme.sizeSmall
                                        }
                                    }

                                    Label {
                                        Layout.preferredWidth: 140
                                        Layout.minimumWidth: 140
                                        Layout.maximumWidth: 140
                                        Layout.alignment: Qt.AlignTop
                                        text: entry.modelData.value
                                        color: entry.tone
                                        font.pixelSize: Theme.sizeBody
                                        font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        Layout.preferredWidth: 1
                                        Layout.alignment: Qt.AlignTop
                                        spacing: 1

                                        Label {
                                            Layout.fillWidth: true
                                            text: entry.modelData.why
                                            color: Theme.fg
                                            font.pixelSize: Theme.sizeBody
                                            wrapMode: Text.WordWrap
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            visible: (entry.modelData.used_by || []).length > 0
                                            text: "used by " + (entry.modelData.used_by || []).join(", ")
                                                + ", on in preset “" + root.report.preset + "”"
                                            color: Theme.dim
                                            font.pixelSize: Theme.sizeSmall
                                            wrapMode: Text.WordWrap
                                        }
                                        Label {
                                            Layout.fillWidth: true
                                            visible: entry.modelData.admin && fix.visible
                                            text: "server setting: needs a Mudae admin on this server"
                                            color: Theme.dim
                                            font.pixelSize: Theme.sizeSmall
                                            wrapMode: Text.WordWrap
                                        }
                                    }

                                    RowLayout {
                                        id: fix
                                        Layout.alignment: Qt.AlignTop
                                        visible: entry.modelData.status === "bad"
                                            || entry.modelData.status === "warn"
                                        spacing: 6

                                        MudaeCommandChip { command: entry.modelData.command }

                                        ThemedButton {
                                            implicitHeight: 26
                                            text: copied.running ? "Copied" : "Copy"
                                            onClicked: {
                                                App.copyToClipboard(entry.modelData.command)
                                                copied.restart()
                                            }
                                            Timer { id: copied; interval: 1500 }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.topMargin: 10
                    Layout.preferredHeight: 1
                    visible: others.visible
                    color: Theme.line
                }

                Flow {
                    id: others
                    Layout.fillWidth: true
                    Layout.topMargin: 10
                    visible: (root.report.others || []).length > 0
                    spacing: 8

                    Label {
                        height: 28
                        verticalAlignment: Text.AlignVCenter
                        text: "Also on this server:"
                        color: Theme.dim
                        font.pixelSize: Theme.sizeBody
                    }

                    Repeater {
                        model: root.report.others || []
                        delegate: ThemedButton {
                            required property var modelData
                            implicitHeight: 28
                            text: modelData.name + " · " + root.otherText(modelData.counts)
                            onClicked: root.accountPicked(modelData.id)
                        }
                    }
                }
            }
        }
    }
}
