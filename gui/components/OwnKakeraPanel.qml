import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import gui 1.0

// Kakera by the user's own colours. Only the colours and $dk are always open;
// the rest is three folds that say what they are set to.
ColumnLayout {
    id: root

    property var rules: ({})
    property var kakeraOptions: []

    signal fieldChanged(string key, var value)

    // "" | rolls | perk8 | power
    property string openFold: ""

    readonly property bool ownPerk8: !!rules.perk_8_budget_mode
    readonly property bool perk8First: ownPerk8 && rules.perk_8_priority !== false
    readonly property bool savesPower: perk8First && rules.perk_8_power_save !== false
    readonly property int saveHours: Math.round(rules.perk_8_power_window_hours || 4)
    readonly property var lowPower: rules.low_power || null
    readonly property bool hasMinSpheres: rules.min_spheres !== null && rules.min_spheres !== undefined

    spacing: 14

    function flip(name) {
        openFold = openFold === name ? "" : name
    }

    function names(ids) {
        if (!ids || !ids.length)
            return "any colour"
        return kakeraOptions
            .filter(function(o) { return ids.indexOf(o.id) !== -1 })
            .map(function(o) { return o.label.toLowerCase() })
            .join(", ")
    }

    function setLowPower(key, value) {
        var next = { below_percent: lowPower.below_percent, types_allowed: lowPower.types_allowed || [] }
        next[key] = value
        fieldChanged("low_power", next)
    }

    function rollsSummary() {
        var bits = []
        if (rules.require_chaos_key)
            bits.push("chaos key needed, except for " + names(chaosExceptions()))
        if (rules.require_perk_8)
            bits.push("perk-8 characters only")
        if (hasMinSpheres)
            bits.push(rules.min_spheres + "+ spheres")
        return bits.join(" · ")
    }

    // The macro reads an empty list as purple only, here and in perk8Others.
    function chaosExceptions() {
        var ids = rules.require_chaos_key_bypass_types || []
        return ids.length ? ids : ["kakeraP"]
    }

    function perk8Others() {
        var ids = rules.perk_8_budget_bypass_types || []
        return ids.length ? ids : ["kakeraP"]
    }

    function perk8Summary() {
        if (!ownPerk8)
            return ""
        return names(rules.perk_8_types_allowed)
            + (perk8First ? " · other kakera wait until the 40 clicks are used" : "")
    }

    function powerSummary() {
        var bits = []
        if (savesPower)
            bits.push("keeps enough for the first " + saveHours + " h of a new day")
        if (lowPower)
            bits.push("below " + lowPower.below_percent + "%: " + names(lowPower.types_allowed))
        return bits.join(" · ")
    }

    ColorChipPicker {
        controlled: true
        title: "Colours to click. Pick none to click any colour."
        options: root.kakeraOptions
        selected: root.rules.types_allowed || []
        onSelectionChanged: function(ids) { root.fieldChanged("types_allowed", ids) }
    }

    SettingRow {
        text: "Use $dk when power runs out"
        checked: !!root.rules.auto_use_dk
        onToggled: function(value) { root.fieldChanged("auto_use_dk", value) }
    }

    ColumnLayout {
        Layout.fillWidth: true
        spacing: 0

        Label {
            text: "Fine-tuning"
            color: Theme.fgPrimary
            font.pixelSize: 12
            font.weight: Font.DemiBold
        }
        Label {
            Layout.bottomMargin: 6
            text: "Optional. Each line shows what is set now."
            color: Theme.fgMuted
            font.pixelSize: 11
        }

        FoldRow {
            title: "Which rolls"
            summary: root.rollsSummary()
            open: root.openFold === "rolls"
            onToggled: root.flip("rolls")

            SettingRow {
                text: "Only characters with a chaos key"
                checked: !!root.rules.require_chaos_key
                onToggled: function(value) { root.fieldChanged("require_chaos_key", value) }
            }
            ColorChipPicker {
                Layout.leftMargin: 14
                visible: !!root.rules.require_chaos_key
                controlled: true
                title: "Click these without one too"
                options: root.kakeraOptions
                selected: root.chaosExceptions()
                onSelectionChanged: function(ids) { root.fieldChanged("require_chaos_key_bypass_types", ids) }
            }
            SettingRow {
                text: "Only perk-8 characters"
                checked: !!root.rules.require_perk_8
                onToggled: function(value) { root.fieldChanged("require_perk_8", value) }
            }
            RowLayout {
                Layout.fillWidth: true
                Label {
                    Layout.fillWidth: true
                    text: "Least spheres on the roll"
                    color: Theme.fgPrimary
                    font.pixelSize: 12
                }
                ThemedTextField {
                    Layout.preferredWidth: 90
                    placeholderText: "off"
                    validator: IntValidator { bottom: 0 }
                    text: root.hasMinSpheres ? String(root.rules.min_spheres) : ""
                    onEditingFinished: root.fieldChanged("min_spheres", text === "" ? null : parseInt(text))
                }
            }
        }

        FoldRow {
            title: "Perk-8 characters"
            summary: root.perk8Summary()
            open: root.openFold === "perk8"
            onToggled: root.flip("perk8")

            SettingRow {
                text: "Use other colours on perk-8 characters"
                checked: root.ownPerk8
                onToggled: function(value) { root.fieldChanged("perk_8_budget_mode", value) }
            }
            ColorChipPicker {
                Layout.leftMargin: 14
                visible: root.ownPerk8
                controlled: true
                title: "Colours on perk-8 characters. Pick none to click any colour."
                options: root.kakeraOptions
                selected: root.rules.perk_8_types_allowed || []
                onSelectionChanged: function(ids) { root.fieldChanged("perk_8_types_allowed", ids) }
            }
            SettingRow {
                Layout.leftMargin: 14
                visible: root.ownPerk8
                text: "Perk 8 first"
                note: "Skip other paid kakera until the day's 40 perk-8 clicks are used."
                checked: root.rules.perk_8_priority !== false
                onToggled: function(value) { root.fieldChanged("perk_8_priority", value) }
            }
            ColorChipPicker {
                Layout.leftMargin: 14
                visible: root.perk8First
                controlled: true
                title: "Click these on other characters anyway"
                options: root.kakeraOptions
                selected: root.perk8Others()
                onSelectionChanged: function(ids) { root.fieldChanged("perk_8_budget_bypass_types", ids) }
            }
        }

        FoldRow {
            title: "Saving power"
            summary: root.powerSummary()
            open: root.openFold === "power"
            onToggled: root.flip("power")

            SettingRow {
                enabled: root.perk8First
                text: "Keep power and $dk for perk 8"
                note: root.perk8First
                    ? "Enough for a new day's 40 perk-8 clicks. Today's clicks always come first."
                    : "Needs “Perk 8 first”, under Perk-8 characters."
                checked: root.savesPower
                onToggled: function(value) { root.fieldChanged("perk_8_power_save", value) }
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 14
                visible: root.savesPower
                Label {
                    Layout.fillWidth: true
                    text: "Hours after the daily reset"
                    color: Theme.fgPrimary
                    font.pixelSize: 12
                }
                ThemedSpinBox {
                    from: 1
                    to: 12
                    value: root.saveHours
                    onValueModified: root.fieldChanged("perk_8_power_window_hours", value)
                }
            }
            SettingRow {
                text: "Click fewer colours when power is low"
                checked: !!root.lowPower
                onToggled: function(value) {
                    root.fieldChanged("low_power", value ? { below_percent: 30, types_allowed: [] } : null)
                }
            }
            RowLayout {
                Layout.fillWidth: true
                Layout.leftMargin: 14
                visible: !!root.lowPower
                Label {
                    Layout.fillWidth: true
                    text: "Below this power %"
                    color: Theme.fgPrimary
                    font.pixelSize: 12
                }
                ThemedSpinBox {
                    from: 0
                    // The bar goes past 100% with upgrades.
                    to: 999
                    value: root.lowPower ? root.lowPower.below_percent : 30
                    onValueModified: root.setLowPower("below_percent", value)
                }
            }
            ColorChipPicker {
                Layout.leftMargin: 14
                visible: !!root.lowPower
                controlled: true
                title: "Colours then. Pick none to click any colour."
                options: root.kakeraOptions
                selected: root.lowPower ? (root.lowPower.types_allowed || []) : []
                onSelectionChanged: function(ids) { root.setLowPower("types_allowed", ids) }
            }
        }

        Rectangle {
            Layout.fillWidth: true
            implicitHeight: 1
            color: Theme.border
        }
    }
}
