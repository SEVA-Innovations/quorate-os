// Quorate Field splash (ksplashqml, Plasma 6). Only QtQuick: no Plasma or Kirigami imports.
// `stage` goes from 1 to 6 while the session starts. The classification banner (quorate-marking) starts with the
// session and is drawn above this screen.
import QtQuick

Rectangle {
    id: root
    color: "#0E1113"
    property int stage

    Image {
        anchors.fill: parent
        source: "/usr/share/wallpapers/QuorateField/contents/images_dark/1920x1080.png"
        fillMode: Image.PreserveAspectCrop
        opacity: 0.55
        asynchronous: true
    }

    Column {
        anchors.centerIn: parent
        spacing: 22

        Image {
            anchors.horizontalCenter: parent.horizontalCenter
            source: "images/quorate-mark-dod.svg"
            sourceSize.width: 96
            sourceSize.height: 96
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: "Quorate DOD Desktop"
            color: "#E8EAEC"
            font.family: "Noto Sans"
            font.pixelSize: 26
            font.weight: Font.DemiBold
        }
        Rectangle {
            anchors.horizontalCenter: parent.horizontalCenter
            width: 240
            height: 3
            radius: 2
            color: "#2C3338"
            Rectangle {
                width: parent.width * Math.min(1, Math.max(0.08, root.stage / 6))
                height: parent.height
                radius: 2
                color: "#5B8DEF"
                Behavior on width { NumberAnimation { duration: 400; easing.type: Easing.OutCubic } }
            }
        }
        Text {
            anchors.horizontalCenter: parent.horizontalCenter
            text: root.stage < 6 ? "Starting your session" : "Ready"
            color: "#8F969C"
            font.family: "Noto Sans"
            font.pixelSize: 14
        }
    }
}
