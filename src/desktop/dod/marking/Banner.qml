// The banner strip itself. `marking` is set by quorate-marking (level, text, bg, fg, bottom, barHeight).
import QtQuick
import QtQuick.Window

Window {
    id: banner
    property string edge: "top"

    title: "Classification: " + marking.text
    color: marking.bg
    height: marking.barHeight
    minimumHeight: marking.barHeight
    maximumHeight: marking.barHeight

    // A thin darker line on the side that faces the desktop, so the strip reads as a frame, not a window.
    Rectangle {
        anchors.left: parent.left
        anchors.right: parent.right
        height: 1
        y: banner.edge === "top" ? parent.height - 1 : 0
        color: Qt.darker(marking.bg, 1.35)
    }

    Text {
        anchors.centerIn: parent
        text: marking.text
        color: marking.fg
        font.family: "Noto Sans"
        font.pixelSize: 13
        font.weight: Font.Bold
        font.letterSpacing: 1.6
        textFormat: Text.PlainText
        elide: Text.ElideRight
        width: Math.min(implicitWidth, parent.width - 24)
        horizontalAlignment: Text.AlignHCenter
        renderType: Text.NativeRendering
        Accessible.role: Accessible.StaticText
        Accessible.name: "Classification " + marking.text
    }
}
