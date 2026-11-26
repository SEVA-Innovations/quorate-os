// Quorate splash: shown while Plasma starts after sign-in. The mark with an orbit turning around it, the name,
// and a thin line that fills as the desktop comes up (ksplash sets `stage` from 1 to 6).
// SPDX-License-Identifier: MIT
import QtQuick
import org.kde.kirigami as Kirigami

Rectangle {
    id: root
    color: "#0B0E14"

    property int stage

    onStageChanged: {
        if (stage === 2) {
            intro.running = true;
        } else if (stage === 5) {
            outro.running = true;
        }
    }

    Image {
        anchors.fill: parent
        source: "file:///usr/share/wallpapers/QuorateNight/contents/images/1920x1080.png"
        fillMode: Image.PreserveAspectCrop
        asynchronous: true
        opacity: 0.45
    }

    // The wallpaper's rings are centred at 60 % of its width; the emblem sits in their middle. The picture fills
    // the screen (cropped), so that point is 10 % of the picture's width right of the screen's centre.
    readonly property real ringOffset: 0.10 * Math.max(width, height * 16 / 9)

    Item {
        id: content
        anchors.fill: parent
        opacity: 0

        Item {
            id: emblem
            readonly property real size: Kirigami.Units.gridUnit * 7.5
            width: size; height: size
            anchors.centerIn: parent
            anchors.horizontalCenterOffset: root.ringOffset
            anchors.verticalCenterOffset: 0

            Image {
                anchors.centerIn: parent
                source: "images/quorate-mark.svg"
                sourceSize: Qt.size(emblem.size * 0.56, emblem.size * 0.56)
            }
            Image {
                id: orbit
                anchors.fill: parent
                source: "images/orbit.svg"
                sourceSize: Qt.size(emblem.size, emblem.size)
                RotationAnimator on rotation {
                    from: 0; to: 360
                    duration: 2400           // fixed: the splash should not speed up or slow down with settings
                    loops: Animation.Infinite
                    running: Kirigami.Units.longDuration > 1
                }
            }
        }

        Text {
            id: name
            anchors.top: emblem.bottom
            anchors.topMargin: Kirigami.Units.gridUnit * 0.6
            anchors.horizontalCenter: emblem.horizontalCenter
            text: "Quorate"
            color: "#E6EAF2"
            font.family: "Inter"
            font.pixelSize: Kirigami.Units.gridUnit * 1.7
            font.weight: Font.DemiBold
            font.letterSpacing: -0.5
            Accessible.role: Accessible.StaticText
            Accessible.name: "Quorate is starting"
        }

        Rectangle {
            id: track
            anchors.top: name.bottom
            anchors.topMargin: Kirigami.Units.gridUnit * 1.0
            anchors.horizontalCenter: emblem.horizontalCenter
            width: Kirigami.Units.gridUnit * 7
            height: 3
            radius: 1.5
            color: Qt.rgba(1, 1, 1, 0.08)
            Rectangle {
                height: parent.height
                radius: parent.radius
                width: parent.width * Math.min(1, Math.max(0.08, root.stage / 6))
                gradient: Gradient {
                    orientation: Gradient.Horizontal
                    GradientStop { position: 0; color: "#7C5CFF" }
                    GradientStop { position: 1; color: "#22D3EE" }
                }
                Behavior on width { NumberAnimation { duration: 450; easing.type: Easing.OutCubic } }
            }
        }
    }

    OpacityAnimator {
        id: intro
        target: content
        from: 0; to: 1
        duration: Kirigami.Units.veryLongDuration * 2
        easing.type: Easing.InOutQuad
    }
    OpacityAnimator {
        id: outro
        target: content
        from: 1; to: 0
        duration: Kirigami.Units.longDuration * 2
        easing.type: Easing.InOutQuad
    }
}
