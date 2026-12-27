import QtQuick
import gui 1.0

/*
    Run's warning that Discord refused the main account's token. The run has
    stopped and nothing is retried: only a new token helps. Goes away once the
    account has a different token, or on the next Connect.
*/
NoticeBox {
    id: notice

    property string account: ""

    function refresh() { account = App.refusedTokenName() }

    Connections {
        target: App
        function onRefusedTokenChanged() { notice.refresh() }
        function onConfigChanged() { notice.refresh() }
    }
    Component.onCompleted: refresh()

    visible: account !== ""
    tone: Theme.bad
    title: "Discord refused " + account + "'s token"
    detail: "The macro stopped and won't retry. Paste a new token on Accounts, then connect again."
    action: "Open Accounts"
}
