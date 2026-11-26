// The Quorate primary button: the violet-to-cyan gradient of the mark, white text, a clear focus ring.
// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami

Rectangle {
    id: button
    property string text: ""
    property string iconName: ""
    signal clicked()

    implicitHeight: Math.round(Kirigami.Units.gridUnit * 2.1)
    implicitWidth: row.implicitWidth + Kirigami.Units.gridUnit * 2
    radius: Kirigami.Units.cornerRadius * 2
    activeFocusOnTab: true
    Accessible.role: Accessible.Button
    Accessible.name: text
    Accessible.onPressAction: button.clicked()
    Keys.onReturnPressed: button.clicked()
    Keys.onEnterPressed: button.clicked()
    Keys.onSpacePressed: button.clicked()

    gradient: Gradient {
        orientation: Gradient.Horizontal
        GradientStop { position: 0.0; color: mouse.pressed ? "#6A4BF5" : "#7C5CFF" }
        GradientStop { position: 1.0; color: mouse.pressed ? "#0EA5C6" : "#22D3EE" }
    }
    // Keeps white text readable over the cyan end of the gradient (WCAG AA for the label).
    Rectangle {
        anchors.fill: parent
        radius: parent.radius
        color: "#000000"
        opacity: mouse.containsMouse ? 0.10 : 0.18
    }
    Rectangle {                                      // focus ring
        anchors.fill: parent
        anchors.margins: -3
        radius: parent.radius + 3
        color: "transparent"
        border.width: 2
        border.color: Kirigami.Theme.focusColor
        visible: button.activeFocus
    }
    RowLayout {
        id: row
        anchors.centerIn: parent
        spacing: Kirigami.Units.smallSpacing * 1.5
        Kirigami.Icon {
            visible: button.iconName !== ""
            source: button.iconName
            color: "#FFFFFF"
            isMask: true
            Layout.preferredWidth: Kirigami.Units.iconSizes.small
            Layout.preferredHeight: Kirigami.Units.iconSizes.small
        }
        Text {
            text: button.text
            color: "#FFFFFF"
            font.weight: Font.DemiBold
            font.pixelSize: Math.round(Kirigami.Theme.defaultFont.pixelSize * 1.0)
            font.family: Kirigami.Theme.defaultFont.family
        }
    }
    MouseArea {
        id: mouse
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: button.clicked()
    }
}
