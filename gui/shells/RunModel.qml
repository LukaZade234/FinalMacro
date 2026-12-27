import QtQuick

import gui 1.0
import "../clock.js" as Clock

/*
    Everything the Run designs display, read from the App bridge once and
    formatted once.

    The three Run pages differ only in how they arrange this data, so all of the
    parsing, unit formatting and severity classification lives here rather than
    being repeated (and drifting) in each design.

    Values that the macro has not learned yet are reported as -1 for numbers and
    "—" for text, so a design can choose between hiding a gauge and showing a
    placeholder.
*/
Item {
    id: model

    visible: false
    width: 0
    height: 0

    // ---- raw payloads ------------------------------------------------------

    property var stateData: ({})
    property var summary: ({})
    property var activeRules: ({})
    property var entries: []

    // ---- connection --------------------------------------------------------

    readonly property bool connected: App.connected
    readonly property bool connecting: App.connecting
    readonly property bool disconnecting: App.disconnecting
    readonly property bool standby: App.notificationStandby
    readonly property bool engineRunning: App.macroEngineRunning
    readonly property bool sessionActive: App.sessionActive
    readonly property string phase: App.macroPhase
    readonly property bool macroRunning: phase === "Rolling"
        || phase === "Checking $tu"
        || phase === "Post-roll"
        || phase === "Stopping"

    readonly property bool klBusy: App.runActionPending === "kl"
    readonly property bool minigameBusy: klBusy
        || App.runActionPending === "oh"
        || App.runActionPending === "oc"
        || App.runActionPending === "oq"
        || App.runActionPending === "minigames"
    readonly property bool checkBusy:
        App.runActionPending === "tu"
        || App.runActionPending === "us_check"
    readonly property bool canStartHourly: connected && !engineRunning
        && App.runActionPending !== "start" && !checkBusy && !minigameBusy
    readonly property bool canStartUs: connected && !engineRunning
        && App.runActionPending !== "us" && !checkBusy && !minigameBusy
    readonly property bool canForceDivorce: connected && !engineRunning
        && App.runActionPending !== "forcedivorce" && !checkBusy && !minigameBusy
    readonly property bool canCheck: connected && !engineRunning
        && !checkBusy && !minigameBusy
    readonly property bool canPlayMinigame: connected && !engineRunning
        && !minigameBusy && !checkBusy
    // The $kl button doubles as its own stop while a run is going.
    readonly property bool canUseKl: klBusy || canPlayMinigame
    readonly property string klLabel: klBusy ? "Stop $kl" : "$kl"
    function toggleKl() {
        if (klBusy) App.stopKakeraLoot()
        else App.runKakeraLoot()
    }

    readonly property string connectLabel: {
        if (connecting) return "Connecting…"
        if (disconnecting) return "Disconnecting…"
        return connected ? "Disconnect" : "Connect"
    }
    readonly property string statusLine: {
        if (connecting) return "connecting…"
        if (standby) return "standby"
        if (!connected) return "disconnected"
        return sessionElapsedText !== "" ? "connected " + sessionElapsedText : "connected"
    }

    // ---- rolls -------------------------------------------------------------

    readonly property int rollsLeft: App.macroRollsLeft
    readonly property int rollsMax: App.macroRollsMax
    readonly property int usBonus: numberOr(stateData.rolls_us_bonus, 0)
    readonly property real usStacked: numberOr(stateData.us_stacked, 0)

    readonly property string rollsText: {
        if (rollsMax > 0)
            return (rollsLeft >= 0 ? rollsLeft : "—") + "/" + rollsMax
        return rollsLeft >= 0 ? String(rollsLeft) : "—"
    }
    // -1 when $settings has never been read, so the gauge has no scale.
    readonly property real rollsFraction: (rollsLeft >= 0 && rollsMax > 0)
        ? Math.min(1, rollsLeft / rollsMax)
        : -1
    readonly property string usText: {
        if (usBonus <= 0 && usStacked <= 0) return "—"
        var parts = []
        if (usBonus > 0) parts.push("+" + usBonus)
        if (usStacked > 0) parts.push(Math.round(usStacked) + " stacked")
        return parts.join(" · ")
    }

    readonly property int resetSeconds: Clock.remainingSeconds(stateData.rolls_reset_at, nowMs)
    readonly property int resetMinutes: resetSeconds >= 0
        ? minutesFromSeconds(resetSeconds)
        : numberOr(stateData.rolls_reset_minutes, -1)
    readonly property string resetText: resetMinutes >= 0 ? durationFromMinutes(resetMinutes) : "—"
    readonly property real resetFraction: resetSeconds >= 0
        ? Math.min(1, Math.max(0, (3600 - resetSeconds) / 3600))
        : (resetMinutes >= 0 ? Math.min(1, Math.max(0, (60 - resetMinutes) / 60)) : -1)

    readonly property string claimStatus: App.macroClaimStatus
    readonly property int claimCooldownSeconds: Clock.remainingSeconds(stateData.claim_cooldown_at, nowMs)
    readonly property int claimCooldownMinutes: claimCooldownSeconds >= 0
        ? minutesFromSeconds(claimCooldownSeconds)
        : numberOr(stateData.claim_cooldown_minutes, -1)
    readonly property int nextClaimSeconds: Clock.remainingSeconds(stateData.claim_reset_at, nowMs)
    readonly property int nextClaimMinutes: nextClaimSeconds >= 0
        ? minutesFromSeconds(nextClaimSeconds)
        : numberOr(stateData.next_claim_reset_minutes, -1)
    readonly property bool claimReady: claimStatus === "can claim"
        || claimCooldownSeconds === 0
        || (claimCooldownMinutes === 0 && numberOr(stateData.claim_cooldown_minutes, -1) >= 0)

    readonly property string claimText: {
        if (claimReady) return "Ready"
        if (claimCooldownMinutes >= 0) return durationFromMinutes(claimCooldownMinutes)
        if (claimStatus === "on cooldown") return "Cooldown"
        return "—"
    }
    readonly property string nextClaimText: nextClaimMinutes >= 0
        ? durationFromMinutes(nextClaimMinutes)
        : "—"
    readonly property string claimTone: claimReady ? "good" : (claimCooldownMinutes >= 0 ? "warn" : "neutral")

    // ---- power and dk ------------------------------------------------------

    readonly property int powerPercent: Clock.livePowerPercent(
        stateData.power_percent,
        stateData.power_updated_at,
        powerMax,
        nowMs
    )
    readonly property real powerMax: numberOr(stateData.power_max_percent, 155)
    readonly property string powerText: powerPercent >= 0 ? powerPercent + "%" : "—"
    readonly property real powerFraction: (powerPercent >= 0 && powerMax > 0)
        ? Math.min(1, powerPercent / powerMax)
        : -1
    readonly property string powerTone: powerPercent < 0 ? "neutral" : (powerPercent < 30 ? "warn" : "good")

    readonly property int dkStock: App.macroDkStock
    readonly property string dkText: dkStock >= 0 ? String(dkStock) : "—"
    readonly property int dkNextSeconds: Clock.remainingSeconds(stateData.dk_reset_at, nowMs)
    readonly property int dkNextMinutes: dkNextSeconds >= 0
        ? Math.ceil(dkNextSeconds / 60)
        : numberOr(stateData.dk_next_minutes, -1)

    // $rt: Mudae shows one reset claim at a time — ready, or the cooldown left.
    readonly property int rtNextSeconds: Clock.remainingSeconds(stateData.rt_reset_at, nowMs)
    readonly property int rtNextMinutes: rtNextSeconds >= 0
        ? Math.ceil(rtNextSeconds / 60)
        : numberOr(stateData.rt_next_minutes, -1)
    readonly property bool rtReady: stateData.rt_available === true
    readonly property string rtText: rtReady ? "ready"
        : (rtNextMinutes > 0 ? durationFromMinutes(rtNextMinutes) : "—")

    // ---- alts --------------------------------------------------------------

    readonly property bool altsOn: App.altsOn
    property var alts: []

    // ---- perks -------------------------------------------------------------

    readonly property var today: summary.today || ({})
    readonly property int perk8Used: numberOr(today.perk8_used, 0)
    readonly property int perk8Max: numberOr(today.perk8_max, -1)
    readonly property string perk8Text: perk8Max > 0 ? perk8Used + " / " + perk8Max : String(perk8Used)
    readonly property real perk8Fraction: perk8Max > 0 ? Math.min(1, perk8Used / perk8Max) : -1
    readonly property int perk9Used: numberOr(today.perk9_used, numberOr(today.perk9_spheres, 0))
    readonly property int perk9Max: numberOr(today.perk9_max, 20)
    readonly property string perk9Text: perk9Max > 0 ? perk9Used + " / " + perk9Max : String(perk9Used)
    readonly property real perk9Fraction: perk9Max > 0 ? Math.min(1, perk9Used / perk9Max) : -1
    readonly property int perk9Today: perk9Used

    readonly property var powerSave: summary.power_save || null
    // Smart kakera, when the preset uses it, takes the smart saver's place.
    readonly property var smartKakera: summary.smart_kakera || null
    readonly property bool smartKakeraOn: !!(smartKakera && smartKakera.enabled)
    readonly property string saverTitle: smartKakeraOn ? "Smart kakera" : "Smart saver"
    // A line of kakera icons, by whichever is shorter: what it clicks, or what
    // it leaves.
    function smartClicks(label, perk8) {
        function ids(take) {
            return smartKakera.colours
                .filter(function(c) { var v = perk8 ? c.perk8 : c.normal; return !!(v && v.take) === take })
                .map(function(c) { return c.colour })
        }
        var takes = ids(true), leaves = ids(false)
        if (!takes.length)
            return { label: label, value: "only purple", tone: "" }
        if (!leaves.length)
            return { label: label, value: "every colour", tone: "" }
        return takes.length > 6
            ? { label: label + ", all but", value: "", tone: "", icons: leaves }
            : { label: label, value: "", tone: "", icons: takes }
    }
    function smartLeast(need) {
        return need > 0 ? compact(need) : "anything"
    }
    readonly property var smartRows: {
        if (!smartKakera || !smartKakera.ready)
            return [{ label: "colour lists", value: "until $bonus is read", tone: "" }]
        var s = smartKakera
        if (s.learning)
            return [
                { label: "learning your rolls", value: s.buttons_seen + " / " + s.buttons_needed, tone: "accent" },
                { label: "until then", value: "typical colour rates", tone: "" }
            ]
        var typical = (s.typical.keys > 0 ? s.typical.keys + "+ keys" : "few keys")
            + (s.typical.starwish ? ", starwish" : "")
        var perk8 = s.need_perk8 !== null
        var rows = [{ label: "rolls with", value: typical, tone: "" }, smartClicks("clicking", false)]
        if (perk8)
            rows.push(smartClicks("on perk 8", true))
        rows.push({ label: "least it takes", value: smartLeast(s.need), tone: "" })
        if (perk8)
            rows.push({ label: "on perk 8", value: smartLeast(s.need_perk8), tone: "" })
        rows.push(s.price > 0
            ? { label: "1% power is worth", value: compact(s.price), tone: "" }
            : { label: "power", value: "enough for all", tone: "good" })
        return rows
    }
    readonly property bool powerSaveOn: smartKakeraOn || !!(powerSave && powerSave.enabled)
    readonly property var powerSaveRows: {
        if (smartKakeraOn)
            return smartRows
        if (!powerSaveOn)
            return []
        var s = powerSave
        var spend = "—"
        if (s.spendable_percent !== null && s.spendable_percent !== undefined) {
            var n = Number(s.spendable_percent)
            var bar = Number(s.power_percent)
            spend = (isFinite(bar) && n >= bar - 0.5)
                ? "all (" + Math.round(n) + "%)"
                : (Math.round(n) + "%")
        }
        return [
            { label: "perk-8 priority", value: s.perk8_priority ? "on" : "off", tone: s.perk8_priority ? "accent" : "" },
            { label: "normal kakera", value: s.normal_clicks ? "allowed" : "held", tone: s.normal_clicks ? "good" : "" },
            { label: "saving power", value: s.power_blocked ? "blocking" : "open", tone: s.power_blocked ? "" : "good" },
            { label: "clicks", value: s.kakera_free ? "free" : "limited", tone: s.kakera_free ? "good" : "" },
            { label: "can spend", value: spend, tone: "" }
        ]
    }

    // ---- force-divorce farm -------------------------------------------------

    readonly property var forceDivorce: summary.force_divorce || null
    readonly property bool forceDivorceOn: !!(forceDivorce && forceDivorce.enabled)
    readonly property string forceDivorceTarget: forceDivorceOn ? (forceDivorce.target || "") : ""
    // One row array, rendered generically by every shell — the same shape the
    // perk-8 and perk-9 status blocks use.
    readonly property var forceDivorceRows: {
        if (!forceDivorceOn)
            return []
        var s = forceDivorce
        var phaseTone = s.phase === "stopped" ? "bad"
            : (s.phase === "hunting" || s.phase === "held" ? "accent" : "")
        var altCycles = numberOr(s.alt_cycles, 0)
        var rows = [
            { label: "target", value: s.target || "—", tone: "" },
            { label: "state", value: s.phase === "held" ? "with an alt" : (s.phase || "—"), tone: phaseTone },
            { label: "cycles today",
              value: String(numberOr(s.cycles, 0)) + (altCycles > 0 ? " (" + altCycles + " by alts)" : ""), tone: "" },
            { label: "kakera banked", value: compact(numberOr(s.kakera, 0)), tone: "good" }
        ]
        if (s.stop_reason)
            rows.push({ label: "stopped", value: s.stop_reason, tone: "bad" })
        return rows
    }

    // ---- adaptive perk 9 ---------------------------------------------------

    readonly property var perk9Adaptive: summary.perk9_adaptive || null
    readonly property bool perk9AdaptiveOn: !!(perk9Adaptive && perk9Adaptive.enabled)

    readonly property var perk9AdaptiveRows: {
        if (!perk9AdaptiveOn)
            return []
        var s = perk9Adaptive
        var spawns = String(numberOr(s.spawns_seen, 0))
        if (s.spawns_total)
            spawns += " / " + s.spawns_total
        var left = (s.spawns_left === null || s.spawns_left === undefined)
            ? "unknown" : String(s.spawns_left)
        // The pool remainder the forecast sits under, so a much smaller
        // "left today" than "rolled / pool" implies does not read as a bug.
        if (s.spawns_ceiling !== null && s.spawns_ceiling !== undefined
                && s.spawns_ceiling !== s.spawns_left)
            left += " of " + s.spawns_ceiling
        var bar = (s.threshold === null || s.threshold === undefined)
            ? "—" : ("≥ " + s.threshold + " SP")
        if (s.spend_down)
            bar = "spending down"
        return [
            { label: "clicks", value: s.clicks_used + " / " + (s.clicks_max || "?"),
              tone: numberOr(s.clicks_left, 1) === 0 ? "" : "accent" },
            { label: "spawns seen", value: spawns, tone: "" },
            { label: "left today", value: left, tone: "" },
            { label: "EV bar", value: bar, tone: s.spend_down ? "accent" : "good" }
        ]
    }

    // Sphere-id lists; the shells draw these as artwork, not text.
    readonly property var perk9Allowed: perk9AdaptiveOn ? (perk9Adaptive.allowed || []) : []
    readonly property var perk9History: perk9AdaptiveOn ? (perk9Adaptive.history || []) : []
    readonly property var perk9LooserAdds: perk9AdaptiveOn ? (perk9Adaptive.looser_adds || []) : []
    readonly property var perk9StricterDrops: perk9AdaptiveOn ? (perk9Adaptive.stricter_drops || []) : []

    readonly property string perk9LooserText: {
        if (!perk9AdaptiveOn || !perk9Adaptive.looser_at)
            return ""
        return "at " + perk9Adaptive.looser_at + " spawns left"
    }
    readonly property string perk9StricterText: {
        if (!perk9AdaptiveOn || !perk9Adaptive.stricter_at)
            return ""
        var n = perk9Adaptive.stricter_at
        return "with " + n + " click" + (n === 1 ? "" : "s") + " left"
    }
    readonly property int perk9UnknownClicks: perk9AdaptiveOn
        ? numberOr(perk9Adaptive.unknown_clicks, 0) : 0

    // ---- session haul ------------------------------------------------------

    readonly property var session: summary.session || ({})
    readonly property int sessionKakera: numberOr(session.kakera, 0)
    readonly property int sessionSpheres: numberOr(session.spheres, 0)
    readonly property int sessionKeys: numberOr(session.keys, 0)
    readonly property int sessionClaims: numberOr(session.claims, 0)

    readonly property var lastClaim: summary.last_claim || null
    readonly property string lastClaimName: lastClaim ? lastClaim.character : ""
    readonly property string lastClaimDetail: lastClaim ? lastClaim.detail : ""
    readonly property string lastClaimTime: lastClaim ? lastClaim.time : ""

    property double nowMs: Date.now()
    readonly property string sessionElapsedText: {
        var started = session.started_at
        if (!connected || !started) return ""
        var startMs = Date.parse(started)
        if (isNaN(startMs)) return ""
        return durationFromSeconds(Math.max(0, (nowMs - startMs) / 1000))
    }

    // ---- preset rules ------------------------------------------------------

    readonly property bool claimRuleOn: ruleEnabled("character_claim")
    readonly property bool kakeraRuleOn: ruleEnabled("kakera_reaction")
    readonly property bool sphereRuleOn: ruleEnabled("sphere_reaction")

    // ---- activity feed -----------------------------------------------------

    property string filterKind: "all"

    readonly property var feed: decorateEntries(entries)
    readonly property var counts: countByKind(feed)
    readonly property var visibleFeed: filterKind === "all"
        ? feed
        : feed.filter(function(e) { return e.kind === model.filterKind })

    // ---- helpers -----------------------------------------------------------

    function numberOr(value, fallback) {
        if (value === undefined || value === null) return fallback
        var n = Number(value)
        return isNaN(n) ? fallback : n
    }

    function ruleEnabled(block) {
        return !!(activeRules[block] && activeRules[block].enabled)
    }

    function durationFromMinutes(minutes) {
        if (minutes < 0) return "—"
        if (minutes < 60) return Math.round(minutes) + "m"
        var h = Math.floor(minutes / 60)
        var m = Math.round(minutes % 60)
        return m > 0 ? h + "h " + m + "m" : h + "h"
    }

    function minutesFromSeconds(seconds) {
        if (seconds <= 0) return 0
        return Math.max(1, Math.floor(seconds / 60))
    }

    function durationFromSeconds(seconds) {
        var total = Math.floor(seconds)
        var h = Math.floor(total / 3600)
        var m = Math.floor((total % 3600) / 60)
        var s = total % 60
        if (h > 0)
            return m > 0 ? h + "h " + m + "m" : h + "h"
        if (m > 0)
            return s > 0 ? m + "m " + s + "s" : m + "m"
        return s + "s"
    }

    function compact(value) {
        var n = Number(value) || 0
        if (Math.abs(n) < 10000) return n.toLocaleString(Qt.locale(), "f", 0)
        if (Math.abs(n) < 1000000) return (n / 1000).toFixed(n < 100000 ? 1 : 0) + "k"
        return (n / 1000000).toFixed(1) + "M"
    }

    // The activity log only carries a coarse severity, but the designs colour
    // commands differently from ordinary lines, so commands are recognised here.
    function classify(entry) {
        var severity = entry.severity || "info"
        if (severity === "error") return "error"
        if (severity === "claim") return "claim"
        if (severity === "click") return "kakera"
        if (severity === "skip") return "skip"
        var text = String(entry.text || "")
        if (/\(\$k\)/i.test(text))
            return "kakera"
        if (/^roll\s+\d+:\s*\$/i.test(text)
                || /^(sent|checked|playing|running)\s+\$/i.test(text)
                || /\$\w+/.test(text.split(" ")[0]))
            return "cmd"
        return "info"
    }

    function glyphFor(kind) {
        switch (kind) {
        case "cmd": return "$"
        case "claim": return "★"
        case "kakera": return "◆"
        case "error": return "!"
        default: return "·"
        }
    }

    function colorFor(kind) {
        switch (kind) {
        case "claim": return Theme.good
        case "kakera": return Theme.accent2
        case "error": return Theme.bad
        case "cmd": return Theme.accent
        case "skip": return Theme.mute
        default: return Theme.dim
        }
    }

    function timeOf(entry) {
        if (!entry.ts) return ""
        var ms = Date.parse(entry.ts)
        if (isNaN(ms)) return ""
        return Qt.formatTime(new Date(ms), "HH:mm:ss")
    }

    function decorateEntries(list) {
        var out = []
        for (var i = 0; i < list.length; i++) {
            var entry = list[i]
            var kind = classify(entry)
            out.push({
                text: String(entry.text || ""),
                kind: kind,
                glyph: glyphFor(kind),
                time: timeOf(entry)
            })
        }
        return out
    }

    function countByKind(list) {
        var out = { all: list.length, claim: 0, kakera: 0, skip: 0, error: 0, cmd: 0, info: 0 }
        for (var i = 0; i < list.length; i++)
            out[list[i].kind] = (out[list[i].kind] || 0) + 1
        return out
    }

    // ---- loading -----------------------------------------------------------

    function reloadState() {
        stateData = parseJson(App.macroStateJson, {})
    }

    function reloadAlts() {
        alts = parseJson(App.altsLiveJson(), [])
    }

    function reloadSummary() {
        summary = parseJson(App.runSummaryJson, {})
    }

    function reloadFeed() {
        entries = parseJson(App.macroActivityLogJson, [])
    }

    function reloadRules() {
        var presets = parseJson(App.presetsJson, {})
        var id = presets.active_preset_id
        activeRules = id ? parseJson(App.getPresetRulesJson(id), {}) : {}
    }

    function parseJson(text, fallback) {
        try {
            var parsed = JSON.parse(text)
            return parsed === null ? fallback : parsed
        } catch (e) {
            return fallback
        }
    }

    Connections {
        target: App
        function onMacroStateChanged() { model.reloadState() }
        function onMacroLogChanged() { model.reloadFeed() }
        function onRunSummaryChanged() { model.reloadSummary() }
        function onConfigChanged() { model.reloadRules(); model.reloadSummary() }
        function onConnectedChanged() { model.reloadSummary(); model.reloadAlts() }
        function onAltsLiveChanged() { model.reloadAlts() }
        function onAltsChanged() { model.reloadAlts() }
    }

    Timer {
        interval: 1000
        running: model.connected
        repeat: true
        onTriggered: model.nowMs = Date.now()
    }

    Component.onCompleted: {
        reloadState()
        reloadSummary()
        reloadFeed()
        reloadRules()
        reloadAlts()
    }
}
