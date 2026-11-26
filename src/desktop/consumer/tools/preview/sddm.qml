import QtQuick
Item {
    id: h
    width: 1920; height: 1080
    property QtObject sddm: QtObject {
        property string hostName: "quorate"
        property bool canSuspend: true; property bool canReboot: true; property bool canPowerOff: true
        signal loginFailed(); signal loginSucceeded(); signal informationMessage(string message)
        function login(u, p, s) { console.log("login", u, "session", s); loginFailed() }
        function suspend() {} function reboot() {} function powerOff() {}
    }
    property var config: ({ background: "/scratch/qt/root/usr/share/wallpapers/QuorateNight/contents/images/1920x1080.png", backgroundColor: "#0B0E14", font: "Inter",
                            accent: "#7C5CFF", accent2: "#22D3EE", showServerStatus: "true", clock24: "true" })
    property ListModel userModel: ListModel {
        property int lastIndex: 0; property string lastUser: "jim"
        ListElement { name: "jim"; realName: "Jim"; icon: ""; needsPassword: true }
        ListElement { name: "sam"; realName: "Sam Rivera"; icon: ""; needsPassword: true }
        ListElement { name: "kids"; realName: "Kids"; icon: ""; needsPassword: true }
    }
    property ListModel sessionModel: ListModel {
        property int lastIndex: 0
        ListElement { name: "Plasma (Wayland)"; file: "plasma.desktop" }
        ListElement { name: "Plasma (X11)"; file: "plasmax11.desktop" }
    }
    property QtObject keyboard: QtObject { property bool capsLock: false }
    Loader { id: l; anchors.fill: parent; source: "root/usr/share/sddm/themes/quorate/Main.qml" }
    Timer { interval: 1200; running: true; onTriggered: h.grabToImage(function(r) { r.saveToFile(Qt.application.arguments[Qt.application.arguments.length-1] === "fail" ? "sddm-fail.png" : "sddm.png"); Qt.quit() }) }
}
