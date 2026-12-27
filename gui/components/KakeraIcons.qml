import QtQuick

// A row of kakera emoji, by Mudae's names ("kakera", "kakeraR", …).
Row {
    id: root

    property var colours: []
    property int size: 16

    spacing: 3

    function source(colour) {
        var name = "K" + colour.slice(1)
        var animated = colour === "kakeraC" || colour === "kakeraD"
        return "../assets/kakera/" + name + (animated ? ".webp" : ".png")
    }

    Repeater {
        model: root.colours

        Image {
            required property string modelData

            source: root.source(modelData)
            width: root.size
            height: root.size
            sourceSize.width: root.size * 2
            fillMode: Image.PreserveAspectFit
            smooth: true
        }
    }
}
