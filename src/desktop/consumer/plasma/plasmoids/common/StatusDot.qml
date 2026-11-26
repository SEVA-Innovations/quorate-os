// A status dot with a soft halo; it breathes gently only when something needs attention (and never when the
// person turned animations off). Shared by both Quorate widgets.
// SPDX-License-Identifier: MIT
import QtQuick
import org.kde.kirigami as Kirigami

Item {
    id: dot
    property string level: "unknown"          // ok | warning | error | unknown
    property real size: Kirigami.Units.gridUnit * 0.55
    readonly property color color: level === "ok" ? Kirigami.Theme.positiveTextColor
                                 : level === "warning" ? Kirigami.Theme.neutralTextColor
                                 : level === "error" ? Kirigami.Theme.negativeTextColor
                                 : Kirigami.Theme.disabledTextColor
    implicitWidth: size * 2
    implicitHeight: size * 2
    Accessible.ignored: true

    Rectangle {
        id: halo
        anchors.centerIn: parent
        width: dot.size * 2; height: width; radius: width / 2
        color: dot.color
        opacity: 0.22
        SequentialAnimation on opacity {
            running: (dot.level === "warning" || dot.level === "error") && Kirigami.Units.longDuration > 1
            loops: Animation.Infinite
            NumberAnimation { from: 0.22; to: 0.05; duration: 1400; easing.type: Easing.InOutSine }
            NumberAnimation { from: 0.05; to: 0.22; duration: 1400; easing.type: Easing.InOutSine }
        }
    }
    Rectangle {
        anchors.centerIn: parent
        width: dot.size; height: width; radius: width / 2
        color: dot.color
    }
}
