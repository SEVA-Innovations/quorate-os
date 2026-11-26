// The apps on this Quorate server as a grid of tiles: the app's icon when the icon theme has one, otherwise a
// monogram on a Quorate gradient. A small dot marks an app that is not well. Pure view: main.qml feeds it.
// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents3
import "Logic.js" as Logic

Item {
    id: grid

    property var summary: ({})
    property bool available: false
    signal openUrl(string url)

    readonly property var apps: Logic.apps(summary)
    readonly property int tileSize: Math.round(Kirigami.Units.gridUnit * 2.9)

    implicitWidth: Kirigami.Units.gridUnit * 21
    implicitHeight: header.implicitHeight + view.contentHeight + Kirigami.Units.largeSpacing * 3

    RowLayout {
        id: header
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: Kirigami.Units.largeSpacing }
        Kirigami.Heading {
            level: 4
            text: "Apps"
            font.weight: Font.DemiBold
            Layout.fillWidth: true
        }
        PlasmaComponents3.Label {
            text: grid.apps.length > 0 ? Logic.appsText(grid.summary) : ""
            opacity: 0.6
            font: Kirigami.Theme.smallFont
        }
    }

    GridView {
        id: view
        anchors { left: parent.left; right: parent.right; top: header.bottom; bottom: parent.bottom
                  margins: Kirigami.Units.largeSpacing; topMargin: Kirigami.Units.smallSpacing * 2 }
        clip: true
        interactive: contentHeight > height
        keyNavigationEnabled: true
        activeFocusOnTab: true
        readonly property int columns: Math.max(3, Math.floor(width / (grid.tileSize + Kirigami.Units.gridUnit * 1.6)))
        cellWidth: Math.floor(width / columns)
        cellHeight: grid.tileSize + Kirigami.Units.gridUnit * 2.2
        model: grid.apps
        Accessible.role: Accessible.List
        Accessible.name: "Apps on this server"

        delegate: Item {
            id: cell
            required property var modelData
            required property int index
            width: view.cellWidth
            height: view.cellHeight
            readonly property string level: Logic.serviceLevel(modelData)
            readonly property var colors: Logic.pair(modelData.name)
            Accessible.role: Accessible.Button
            Accessible.name: modelData.name + (modelData.about ? ", " + modelData.about : "")
            Accessible.onPressAction: grid.openUrl(modelData.url)
            Keys.onReturnPressed: grid.openUrl(modelData.url)

            Rectangle {                                    // hover / keyboard highlight
                anchors.fill: parent
                anchors.margins: 2
                radius: Kirigami.Units.cornerRadius * 2.5
                color: Kirigami.Theme.highlightColor
                opacity: mouse.containsMouse || (view.activeFocus && view.currentIndex === cell.index) ? 0.18 : 0
                Behavior on opacity { NumberAnimation { duration: Kirigami.Units.shortDuration } }
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: parent.width - Kirigami.Units.smallSpacing * 2
                spacing: Kirigami.Units.smallSpacing
                Item {
                    Layout.alignment: Qt.AlignHCenter
                    Layout.preferredWidth: grid.tileSize
                    Layout.preferredHeight: grid.tileSize
                    Rectangle {                            // monogram tile, when there is no icon
                        anchors.fill: parent
                        radius: Math.round(width * 0.28)
                        visible: icon.status !== Kirigami.Icon.Ready
                        gradient: Gradient {
                            orientation: Gradient.Vertical
                            GradientStop { position: 0; color: cell.colors[0] }
                            GradientStop { position: 1; color: cell.colors[1] }
                        }
                        Rectangle {
                            anchors.fill: parent; radius: parent.radius
                            color: "transparent"; border.width: 1; border.color: Qt.rgba(1, 1, 1, 0.22)
                        }
                        Text {
                            anchors.centerIn: parent
                            text: Logic.monogram(cell.modelData.name)
                            color: "#FFFFFF"
                            font.family: Kirigami.Theme.defaultFont.family
                            font.weight: Font.DemiBold
                            font.pixelSize: Math.round(grid.tileSize * 0.36)
                            style: Text.Raised
                            styleColor: Qt.rgba(0, 0, 0, 0.18)
                        }
                    }
                    Kirigami.Icon {
                        id: icon
                        anchors.fill: parent
                        source: cell.modelData.icon_path ? "file://" + cell.modelData.icon_path : (cell.modelData.icon || "")
                        fallback: ""              // no "unknown" placeholder: the monogram tile shows instead
                        visible: status === Kirigami.Icon.Ready
                        active: mouse.containsMouse
                    }
                    StatusDot {
                        visible: cell.level === "warning" || cell.level === "error"
                        level: cell.level
                        size: Math.round(grid.tileSize * 0.16)
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: -size * 0.4
                    }
                }
                PlasmaComponents3.Label {
                    text: cell.modelData.name
                    horizontalAlignment: Text.AlignHCenter
                    elide: Text.ElideRight
                    font: Kirigami.Theme.smallFont
                    Layout.fillWidth: true
                }
            }
            MouseArea {
                id: mouse
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: grid.openUrl(cell.modelData.url)
                PlasmaComponents3.ToolTip.text: cell.modelData.about || cell.modelData.url
                PlasmaComponents3.ToolTip.visible: containsMouse && !!(cell.modelData.about || cell.modelData.url)
                PlasmaComponents3.ToolTip.delay: Kirigami.Units.toolTipDelay
            }
        }
    }

    PlasmaComponents3.Label {
        anchors.centerIn: view
        width: view.width
        visible: grid.apps.length === 0
        horizontalAlignment: Text.AlignHCenter
        wrapMode: Text.WordWrap
        opacity: 0.7
        text: grid.available ? "No apps yet. Add some in the Control Center."
                             : "The apps appear here once the server has checked itself."
    }
}
