// Preview harness: the Quorate Desktop composed from the packaged files (wallpaper, Plasma style, color scheme,
// icon theme, the two widgets) with real KSvg/Kirigami/Plasma Components. KWin's blur is emulated with a blurred
// copy of the wallpaper under every glass surface. The Dolphin window is drawn here (no KWin in a container).
import QtQuick
import QtQuick.Layouts
import org.kde.ksvg as KSvg
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PC3
import org.kde.kirigami as Kirigami
import "root/usr/share/plasma/plasmoids/org.quorate.status/contents/ui" as S
import "root/usr/share/plasma/plasmoids/org.quorate.apps/contents/ui" as A

Item {
    id: desk
    width: 1920; height: 1080
    readonly property var args: Qt.application.arguments
    readonly property bool day: args.indexOf("day") >= 0
    readonly property bool popup: args.indexOf("popup") >= 0
    readonly property bool showWindow: args.indexOf("nowindow") < 0
    readonly property string out: args[args.length - 1]
    readonly property string wall: "root/usr/share/wallpapers/Quorate" + (day ? "Day" : "Night") + "/contents/images/1920x1080.png"
    readonly property string blurred: day ? "day-blur.png" : "night-blur.png"
    readonly property real gu: Kirigami.Units.gridUnit
    property var sample: ({})
    Component.onCompleted: {
        const x = new XMLHttpRequest(); x.open("GET", Qt.resolvedUrl("summary.sample.json"), false); x.send();
        const s = JSON.parse(x.responseText);
        // all apps healthy for the hero shot, one update waiting
        s.services.forEach(v => v.health = "ok");
        sample = s;
    }

    Image { anchors.fill: parent; source: desk.wall }

    // ---- a glass surface: blurred wallpaper slice + translucent Plasma frame + its shadow
    component Glass: Item {
        id: g
        property string path: "translucent/widgets/background"
        default property alias content: inner.data
        KSvg.FrameSvgItem {
            imagePath: g.path; prefix: "shadow"
            x: -margins.left; y: -margins.top
            width: g.width + margins.left + margins.right; height: g.height + margins.top + margins.bottom
        }
        Item {
            anchors.fill: parent; anchors.margins: 1; clip: true
            Image { source: desk.blurred; x: -g.x - 1; y: -g.y - 1; width: desk.width; height: desk.height }
        }
        KSvg.FrameSvgItem { id: frame; anchors.fill: parent; imagePath: g.path }
        Item { id: inner; anchors.fill: parent; anchors.leftMargin: frame.margins.left; anchors.rightMargin: frame.margins.right
               anchors.topMargin: frame.margins.top; anchors.bottomMargin: frame.margins.bottom }
        readonly property var m: frame.margins
    }

    // ---- desktop widgets, top right (as the layout script places them)
    Glass {
        id: statusCard
        visible: !desk.popup
        width: Math.round(desk.gu * 21); height: st.implicitHeight + m.top + m.bottom
        x: desk.width - width - desk.gu * 2; y: desk.gu * 2
        S.StatusView { id: st; anchors.fill: parent; summary: desk.sample; available: true; lastRead: new Date(Date.now() - 12000) }
    }
    Glass {
        visible: !desk.popup
        width: statusCard.width; height: ag.implicitHeight + m.top + m.bottom
        x: statusCard.x; y: statusCard.y + statusCard.height + desk.gu
        A.AppsGrid { id: ag; anchors.fill: parent; summary: desk.sample; available: true }
    }

    // ---- a Dolphin window, left
    Item {
        id: win
        visible: desk.showWindow
        x: 150; y: 120; width: 1000; height: 640
        KSvg.FrameSvgItem {
            imagePath: "dialogs/background"; prefix: "shadow"
            x: -margins.left - 10; y: -margins.top - 4
            width: win.width + margins.left + margins.right + 20; height: win.height + margins.top + margins.bottom + 22
        }
        Rectangle {
            anchors.fill: parent; radius: 6
            color: Kirigami.Theme.backgroundColor
            border.width: 1; border.color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.10)
            clip: true
            Kirigami.Theme.colorSet: Kirigami.Theme.Window
            // title bar (Header colours, centred title, Breeze-like buttons)
            Rectangle {
                id: title; width: parent.width; height: 36; color: Kirigami.Theme.backgroundColor
                Kirigami.Theme.colorSet: Kirigami.Theme.Header
                radius: 6
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 8; color: parent.color }
                Kirigami.Icon { source: "org.kde.dolphin"; width: 18; height: 18; x: 10; anchors.verticalCenter: parent.verticalCenter }
                PC3.Label { anchors.centerIn: parent; text: "Home — Dolphin"; font.weight: Font.DemiBold }
                Row {
                    anchors.right: parent.right; anchors.rightMargin: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 10
                    Repeater {
                        model: ["window-minimize-symbolic", "window-maximize-symbolic", "window-close-symbolic"]
                        Rectangle {
                            required property string modelData
                            width: 20; height: 20; radius: 10
                            color: modelData === "window-close-symbolic" ? Qt.rgba(Kirigami.Theme.negativeTextColor.r, Kirigami.Theme.negativeTextColor.g, Kirigami.Theme.negativeTextColor.b, 0.85)
                                                                      : Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.10)
                            Kirigami.Icon { anchors.centerIn: parent; width: 12; height: 12; source: parent.modelData; isMask: true
                                            color: parent.modelData === "window-close-symbolic" ? "white" : Kirigami.Theme.textColor }
                        }
                    }
                }
            }
            // tool bar
            Rectangle {
                id: tools; y: title.height; width: parent.width; height: 44; color: Kirigami.Theme.backgroundColor
                Kirigami.Theme.colorSet: Kirigami.Theme.Header
                RowLayout {
                    anchors.fill: parent; anchors.leftMargin: 10; anchors.rightMargin: 10; spacing: 6
                    PC3.ToolButton { icon.name: "go-previous" }
                    PC3.ToolButton { icon.name: "go-next"; enabled: false }
                    Rectangle {
                        Layout.fillWidth: true; Layout.preferredHeight: 30; radius: 8
                        color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.06)
                        RowLayout { anchors.fill: parent; anchors.leftMargin: 10; spacing: 6
                            Kirigami.Icon { source: "user-home"; Layout.preferredWidth: 16; Layout.preferredHeight: 16 }
                            PC3.Label { text: "Home"; Layout.fillWidth: true } }
                    }
                    PC3.ToolButton { icon.name: "view-list-icons" }
                    PC3.ToolButton { icon.name: "edit-find" }
                    PC3.ToolButton { icon.name: "application-menu" }
                }
                Rectangle { anchors.bottom: parent.bottom; width: parent.width; height: 1; color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.08) }
            }
            // places
            Item {
                id: side; y: tools.y + tools.height; width: 220; height: parent.height - y - 28
                ColumnLayout {
                    anchors.fill: parent; anchors.margins: 8; spacing: 2
                    PC3.Label { text: "Places"; opacity: 0.6; font: Kirigami.Theme.smallFont; Layout.leftMargin: 8; Layout.topMargin: 4 }
                    Repeater {
                        model: [["user-home", "Home", true], ["user-desktop", "Desktop"], ["folder-documents", "Documents"], ["folder-download", "Downloads"],
                                ["folder-music", "Music"], ["folder-pictures", "Pictures"], ["folder-videos", "Videos"], ["folder-videos", "Server media"],
                                ["folder-network", "Shared folders"], ["user-trash", "Trash"]]
                        Rectangle {
                            required property var modelData
                            Layout.fillWidth: true; Layout.preferredHeight: 30; radius: 6
                            color: modelData[2] ? Qt.rgba(Kirigami.Theme.highlightColor.r, Kirigami.Theme.highlightColor.g, Kirigami.Theme.highlightColor.b, 0.30) : "transparent"
                            RowLayout { anchors.fill: parent; anchors.leftMargin: 8; spacing: 8
                                Kirigami.Icon { source: modelData[0]; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
                                PC3.Label { text: modelData[1]; Layout.fillWidth: true } }
                        }
                    }
                    Item { Layout.fillHeight: true }
                }
            }
            // files
            Rectangle {
                x: side.width; y: tools.y + tools.height; width: parent.width - x; height: parent.height - y - 28
                Kirigami.Theme.colorSet: Kirigami.Theme.View
                color: Kirigami.Theme.backgroundColor
                Grid {
                    anchors.fill: parent; anchors.margins: 22; columns: 6; columnSpacing: 18; rowSpacing: 18
                    Repeater {
                        model: [["user-desktop", "Desktop"], ["folder-documents", "Documents"], ["folder-download", "Downloads"], ["folder-music", "Music"],
                                ["folder-pictures", "Pictures"], ["folder-videos", "Videos"], ["folder-games", "Games"], ["folder-publicshare", "Public"],
                                ["folder-templates", "Templates"], ["folder-cloud", "Nextcloud"]]
                        Column {
                            required property var modelData
                            width: 104; spacing: 6
                            Kirigami.Icon { source: modelData[0]; width: 72; height: 72; anchors.horizontalCenter: parent.horizontalCenter }
                            PC3.Label { text: modelData[1]; width: parent.width; horizontalAlignment: Text.AlignHCenter; elide: Text.ElideRight }
                        }
                    }
                }
            }
            // status bar
            Rectangle {
                anchors.bottom: parent.bottom; width: parent.width; height: 28; color: Kirigami.Theme.backgroundColor
                PC3.Label { anchors.verticalCenter: parent.verticalCenter; x: 12; text: "10 folders"; opacity: 0.7; font: Kirigami.Theme.smallFont }
                PC3.Label { anchors.verticalCenter: parent.verticalCenter; anchors.right: parent.right; anchors.rightMargin: 12; text: "1.6 TB free"; opacity: 0.7; font: Kirigami.Theme.smallFont }
            }
        }
    }

    // ---- the dock
    Glass {
        id: dock
        path: "translucent/widgets/panel-background"
        readonly property int thickness: 2 * Math.ceil(desk.gu * 3.1 / 2)
        height: thickness
        width: row.implicitWidth + m.left + m.right
        x: Math.round((desk.width - width) / 2)
        y: desk.height - height - Kirigami.Units.largeSpacing
        RowLayout {
            id: row
            anchors.centerIn: parent
            height: parent.height
            spacing: 4
            Item {      // launcher
                Layout.preferredWidth: dock.thickness - 12; Layout.preferredHeight: dock.thickness - 12
                Kirigami.Icon { anchors.fill: parent; anchors.margins: 5; source: "quorate" }
            }
            Rectangle { Layout.preferredWidth: 1; Layout.preferredHeight: dock.thickness * 0.45; color: Kirigami.Theme.textColor; opacity: 0.15 }
            Repeater {
                model: [["quorate-control-center", false], ["quorate-home", false], ["org.kde.dolphin", true], ["firefox", true],
                        ["org.kde.konsole", true], ["systemsettings", false]]
                Item {
                    required property var modelData
                    Layout.preferredWidth: dock.thickness - 8; Layout.preferredHeight: dock.thickness - 8
                    Rectangle {
                        visible: modelData[0] === "org.kde.dolphin"
                        anchors.fill: parent; radius: 10
                        color: Kirigami.Theme.highlightColor; opacity: 0.22
                    }
                    Kirigami.Icon { anchors.fill: parent; anchors.margins: 5; source: modelData[0] }
                    Rectangle {
                        visible: modelData[1]
                        anchors.horizontalCenter: parent.horizontalCenter; anchors.bottom: parent.bottom; anchors.bottomMargin: -3
                        width: modelData[0] === "org.kde.dolphin" ? 14 : 5; height: 3; radius: 1.5
                        color: Kirigami.Theme.highlightColor
                    }
                }
            }
            Rectangle { Layout.preferredWidth: 1; Layout.preferredHeight: dock.thickness * 0.45; color: Kirigami.Theme.textColor; opacity: 0.15
                        Layout.leftMargin: 4; Layout.rightMargin: 4 }
            Item {      // Quorate status (compact)
                id: statusIcon
                Layout.preferredWidth: 26; Layout.preferredHeight: 26
                Rectangle { visible: desk.popup; anchors.fill: parent; anchors.margins: -6; radius: 8; color: Kirigami.Theme.highlightColor; opacity: 0.25 }
                Kirigami.Icon { anchors.fill: parent; anchors.margins: 2; source: "quorate" }
                Rectangle { width: 10; height: 10; radius: 5; anchors.right: parent.right; anchors.bottom: parent.bottom
                            color: Kirigami.Theme.positiveTextColor; border.width: 2; border.color: Kirigami.Theme.backgroundColor }
            }
            Repeater {
                model: ["network-wired-activated", "bluetooth-active", "audio-volume-high", "notifications", "arrow-up"]
                Kirigami.Icon { required property string modelData; source: modelData; Layout.preferredWidth: 22; Layout.preferredHeight: 22
                                Layout.leftMargin: 3; Layout.rightMargin: 3 }
            }
            ColumnLayout {
                spacing: -2
                Layout.leftMargin: 8; Layout.rightMargin: 6
                PC3.Label { text: "09:41"; font.weight: Font.DemiBold; font.pixelSize: 15; Layout.alignment: Qt.AlignHCenter }
                PC3.Label { text: "26/11/2026"; font.pixelSize: 11; opacity: 0.75; Layout.alignment: Qt.AlignHCenter }
            }
        }
    }

    // ---- the status popup from the dock (Plasma dialog)
    Glass {
        visible: desk.popup
        path: "translucent/dialogs/background"
        width: Math.round(desk.gu * 21) + m.left + m.right; height: pop.implicitHeight + m.top + m.bottom
        x: Math.min(desk.width - width - 8, dock.x + statusIcon.x + dock.m.left - width / 2 + 20)
        y: dock.y - height - 8
        S.StatusView { id: pop; anchors.fill: parent; summary: desk.sample; available: true; lastRead: new Date(Date.now() - 4000) }
    }

    Timer { interval: 2500; running: true; onTriggered: desk.grabToImage(r => { r.saveToFile(desk.out); Qt.quit(); }) }
}
