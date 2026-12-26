import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

/*
    Run's warning that Mudae is set up so the macro can't read something it
    needs. Takes no room at all while there is nothing to say.

    Red when a rule in the preset can't work, amber when the sheets that would
    tell haven't been fetched here. Settings that merely differ stay on the
    Mudae page.
*/
Rectangle {
    id: notice

    signal opened()

    property var report: ({})

    readonly property var counts: report.counts || ({})
    readonly property int toFix: counts.bad || 0
    readonly property bool unread: toFix === 0 && (counts.unread || 0) > 0
    readonly property color tone: toFix > 0 ? Theme.bad : Theme.warn

    readonly property string detail: {
        if (toFix > 0)
            return (report.checks || [])
                .filter(function (c) { return c.status === "bad" })
                .map(function (c) { return c.label }).join(", ")
        var sheets = report.unread_sheets || []
        return sheets.join(" and ") + (sheets.length > 1 ? " haven't" : " hasn't")
            + " been fully read for this server."
    }

    function refresh() {
        try {
            report = JSON.parse(App.runPreflightJson())
        } catch (e) {
            report = {}
        }
    }

    Connections {
        target: App
        function onServersChanged() { notice.refresh() }
        function onConfigChanged() { notice.refresh() }
        function onConnectedChanged() { notice.refresh() }
    }
    Component.onCompleted: refresh()

    visible: toFix > 0 || unread
    implicitHeight: body.implicitHeight + 20
    radius: Theme.radiusSm
    color: Theme.fade(tone, 0.09)
    border.width: 1
    border.color: tone

    ColumnLayout {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 10
        spacing: 3

        Label {
            Layout.fillWidth: true
            text: notice.toFix > 0
                ? notice.toFix + (notice.toFix === 1 ? " setting" : " settings") + " to fix"
                : "Settings not checked"
            color: notice.tone
            font.pixelSize: Theme.sizeBody
            font.weight: Font.DemiBold
            wrapMode: Text.WordWrap
        }

        Label {
            Layout.fillWidth: true
            text: notice.detail
            color: Theme.dim
            font.pixelSize: Theme.sizeSmall
            wrapMode: Text.WordWrap
        }

        ThemedButton {
            Layout.topMargin: 4
            implicitHeight: 28
            text: "Open checks"
            onClicked: notice.opened()
        }
    }
}
