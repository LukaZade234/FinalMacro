import QtQuick

// The live feed's list. Rows are added and dropped one by one instead of
// swapping the whole model: a swapped model puts the view back at its first
// row, which showed the oldest lines for a frame on every new one.
ListView {
    id: list

    // [{ time, glyph, kind, text }], oldest first.
    property var entries: []
    // Follow the newest line until the reader scrolls up.
    property bool stickToBottom: true

    clip: true
    boundsBehavior: Flickable.StopAtBounds
    model: ListModel { id: rows }

    function row(entry) {
        return {
            time: String(entry.time || ""),
            glyph: String(entry.glyph || ""),
            kind: String(entry.kind || ""),
            text: String(entry.text || "")
        }
    }

    function same(index, entry) {
        var old = rows.get(index)
        var next = row(entry)
        return old.time === next.time && old.kind === next.kind
            && old.glyph === next.glyph && old.text === next.text
    }

    // How many of the oldest rows have gone, or -1 when this is another list.
    function droppedRows(next) {
        for (var drop = 0; drop < rows.count; drop++) {
            var kept = rows.count - drop
            if (kept > next.length)
                continue
            var i = 0
            while (i < kept && same(drop + i, next[i]))
                i++
            if (i === kept)
                return drop
        }
        return -1
    }

    function sync() {
        var next = entries || []
        var drop = rows.count > 0 ? droppedRows(next) : 0
        if (drop < 0) {
            rows.clear()
            drop = 0
        }
        for (var i = rows.count - drop; i < next.length; i++)
            rows.append(row(next[i]))
        if (drop > 0)
            rows.remove(0, drop)
        follow()
    }

    function follow() {
        if (!stickToBottom)
            return
        forceLayout()
        positionViewAtEnd()
        // Once more after this frame's own layout, for wrapped rows.
        Qt.callLater(positionViewAtEnd)
    }

    function updateStickToBottom() {
        if (moving || flicking)
            stickToBottom = contentY + height >= originY + contentHeight - 24
    }

    onEntriesChanged: sync()
    onMovingChanged: updateStickToBottom()
    onFlickingChanged: updateStickToBottom()
    onHeightChanged: follow()
    Component.onCompleted: follow()
}
