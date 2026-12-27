import QtQuick
import gui 1.0

/*
    Run's warning that Mudae is set up so the macro can't read something it
    needs. Takes no room at all while there is nothing to say.

    Red when a rule in the preset can't work, amber when the sheets that would
    tell haven't been fetched here. Settings that merely differ stay on the
    Mudae page.
*/
NoticeBox {
    id: notice

    property var report: ({})

    readonly property var counts: report.counts || ({})
    readonly property int toFix: counts.bad || 0
    readonly property bool unread: toFix === 0 && (counts.unread || 0) > 0
    tone: toFix > 0 ? Theme.bad : Theme.warn
    title: toFix > 0
        ? toFix + (toFix === 1 ? " setting" : " settings") + " to fix"
        : "Settings not checked"
    action: "Open checks"
    detail: {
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
}
