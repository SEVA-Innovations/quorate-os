// Flat button for the Quorate Field sign-in screen (Basic style, no Plasma dependencies).
import QtQuick
import QtQuick.Controls.Basic

Button {
    id: b
    property bool primary: false
    implicitHeight: 40
    leftPadding: 18
    rightPadding: 18
    font.family: "Noto Sans"
    font.pixelSize: 14
    font.weight: b.primary ? Font.DemiBold : Font.Medium
    contentItem: Text {
        text: b.text
        font: b.font
        color: b.primary ? "#FFFFFF" : "#E8EAEC"
        opacity: b.enabled ? 1 : 0.6
        horizontalAlignment: Text.AlignHCenter
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    background: Rectangle {
        radius: 6
        color: b.primary ? (b.down ? "#255BBE" : (b.hovered ? "#3A76E0" : "#2F6BD8"))
                         : (b.down ? "#262C31" : (b.hovered ? "#22282C" : "#1E2327"))
        border.width: b.activeFocus ? 2 : 1
        border.color: b.activeFocus ? "#9CBBF5" : (b.primary ? "#2F6BD8" : "#2C3338")
    }
    Keys.onReturnPressed: b.clicked()
    Keys.onEnterPressed: b.clicked()
    Accessible.role: Accessible.Button
    Accessible.name: b.text
}
