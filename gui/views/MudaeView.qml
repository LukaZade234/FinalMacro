import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0
import "../components"

/*
    Mudae — the sheets, for one account on one server.

    A hub in the same shape as `StatisticsView`: a pill bar over a `Loader`, so
    every sub-page is a full view rather than a panel squeezed into a shared
    page.

    `checks` comes first: it compares the two settings sheets with what the
    macro needs to read (`macro/preflight.py`), and is where Run's warning box
    leads.

    The other three pills are grouped by what a sheet *is*, not by where it came from.
    `$settings` and `$ov` are settings you configure and copy between servers;
    `$bonus` is what those settings and your account's perks add up to, and sits
    beside them because it is how you check a setting actually landed. `$shop`
    is not a setting at all — it is the sphere economy, and lives on Spheres.
*/
Item {
    id: mudaeRoot
    clip: true

    property int sectionIndex: 0

    // `fetch` is the command the scope bar offers while that pill is open, so
    // the button always fetches the sheet you are looking at.
    readonly property var sections: [
        { label: "checks", component: checksSection, fetch: "checks", fetchLabel: "$settings · $ov" },
        { label: "$settings", component: settingsSection, fetch: "settings" },
        { label: "$ov", component: ovSection, fetch: "ov" },
        { label: "$bonus", component: bonusSection, fetch: "bonus" }
    ]

    // Settings that stop a rule from working, counted on the tab from any pill.
    property var checks: ({ checks: [], counts: {}, unread_sheets: [], others: [] })
    readonly property int toFix: (checks.counts || {}).bad || 0

    function reloadChecks() {
        try {
            checks = JSON.parse(App.preflightJson(scope.channelProfileId, scope.accountId))
        } catch (e) {
            checks = { checks: [], counts: {}, unread_sheets: [], others: [] }
        }
    }

    Connections {
        target: App
        function onServersChanged() { mudaeRoot.reloadChecks() }
        function onConfigChanged() { mudaeRoot.reloadChecks() }
    }
    Component.onCompleted: reloadChecks()

    readonly property string currentFetch: sections[sectionIndex].fetch

    Rectangle {
        anchors.fill: parent
        color: Theme.bg
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: Theme.gap

        ScopeBar {
            id: scope
            onScopeChanged: mudaeRoot.reloadChecks()
            Layout.fillWidth: true
            fetchCommand: mudaeRoot.currentFetch
            fetchLabel: mudaeRoot.sections[mudaeRoot.sectionIndex].fetchLabel || "$" + fetchCommand
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Repeater {
                model: mudaeRoot.sections

                delegate: PresetSectionTab {
                    required property var modelData
                    required property int index

                    text: modelData.label
                    count: index === 0 ? mudaeRoot.toFix : 0
                    stretch: false
                    tabActive: mudaeRoot.sectionIndex === index
                    onClicked: mudaeRoot.sectionIndex = index
                }
            }

            Item { Layout.fillWidth: true }

            Label {
                text: "can the macro read it · server rules · personal settings · totals"
                color: Theme.mute
                font.pixelSize: Theme.sizeSmall
                elide: Text.ElideRight
            }
        }

        Loader {
            id: sectionLoader
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            sourceComponent: mudaeRoot.sections[mudaeRoot.sectionIndex].component
        }
    }

    Component {
        id: checksSection
        PreflightView {
            report: mudaeRoot.checks
            onAccountPicked: function(id) { scope.selectAccount(id) }
        }
    }

    Component {
        id: settingsSection
        MudaeSettingsSheetView {
            channelProfileId: scope.channelProfileId
        }
    }

    Component {
        id: ovSection
        MudaeOvView {
            channelProfileId: scope.channelProfileId
            accountId: scope.accountId
            accountName: scope.accountName
        }
    }

    Component {
        id: bonusSection
        MudaeBonusView {
            channelProfileId: scope.channelProfileId
            accountId: scope.accountId
            accountName: scope.accountName
        }
    }
}
