// Text field for the Quorate Field sign-in screen (Basic style, no Plasma dependencies).
import QtQuick
import QtQuick.Controls.Basic

TextField {
    id: f
    implicitHeight: 42
    leftPadding: 12
    rightPadding: 12
    font.family: "Noto Sans"
    font.pixelSize: 15
    color: "#E8EAEC"
    placeholderTextColor: "#6B737A"
    selectionColor: "#2F6BD8"
    selectedTextColor: "#FFFFFF"
    selectByMouse: true
    passwordCharacter: "\u2022"
    background: Rectangle {
        radius: 6
        color: "#0E1113"
        border.width: f.activeFocus ? 2 : 1
        border.color: f.activeFocus ? "#5B8DEF" : "#2C3338"
    }
}
