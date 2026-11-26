// Quorate status: the server on this machine at a glance. In the dock: the Quorate mark with a status dot;
// click for the card. On the desktop: the card itself. Reads /run/quorate/summary.json (no root, no network).
// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents3
import org.kde.kirigami as Kirigami
import "Logic.js" as Logic

PlasmoidItem {
    id: root

    readonly property var info: Logic.health(serverSummary.summary, serverSummary.available)
    readonly property string controlCenter: Logic.controlCenter(serverSummary.summary, Plasmoid.configuration.controlCenterUrl)

    function open(url) {
        // Only http(s) addresses from the summary or the widget settings are opened.
        if (/^https?:\/\//.test(url)) {
            Qt.openUrlExternally(url);
            root.expanded = false;
        }
    }

    Summary { id: serverSummary }

    Plasmoid.icon: Qt.resolvedUrl("../images/quorate-mark.svg")
    Plasmoid.title: "Quorate"
    Plasmoid.status: info.level === "warning" || info.level === "error"
                     ? PlasmaCore.Types.NeedsAttentionStatus : PlasmaCore.Types.ActiveStatus
    Plasmoid.backgroundHints: PlasmaCore.Types.DefaultBackground | PlasmaCore.Types.ConfigurableBackground
    toolTipMainText: "Quorate"
    toolTipSubText: info.label + (serverSummary.available ? "\n" + Logic.appsText(serverSummary.summary) : "")

    switchWidth: Kirigami.Units.gridUnit * 16
    switchHeight: Kirigami.Units.gridUnit * 14

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: "Open Control Center"
            icon.name: "configure"
            onTriggered: root.open(root.controlCenter)
        }
    ]

    compactRepresentation: MouseArea {
        id: compact
        readonly property bool horizontal: Plasmoid.formFactor === PlasmaCore.Types.Horizontal
        Layout.minimumWidth: horizontal ? row.implicitWidth : Kirigami.Units.iconSizes.small
        Layout.minimumHeight: horizontal ? Kirigami.Units.iconSizes.small : row.implicitHeight
        hoverEnabled: true
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: "Quorate: " + root.info.label
        Keys.onReturnPressed: root.expanded = !root.expanded
        Keys.onSpacePressed: root.expanded = !root.expanded
        onClicked: root.expanded = !root.expanded

        RowLayout {
            id: row
            anchors.centerIn: parent
            height: parent.height
            spacing: Kirigami.Units.smallSpacing
            Item {
                Layout.preferredHeight: Math.min(compact.height, Kirigami.Units.iconSizes.medium)
                Layout.preferredWidth: Layout.preferredHeight
                Kirigami.Icon {
                    anchors.fill: parent
                    anchors.margins: Math.round(parent.height * 0.1)
                    source: Qt.resolvedUrl("../images/quorate-mark.svg")
                    active: compact.containsMouse
                }
                Rectangle {           // the status dot, ringed with the panel colour so it reads on any icon
                    width: Math.max(8, Math.round(parent.height * 0.34)); height: width; radius: width / 2
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    color: root.info.level === "ok" ? Kirigami.Theme.positiveTextColor
                         : root.info.level === "warning" ? Kirigami.Theme.neutralTextColor
                         : root.info.level === "error" ? Kirigami.Theme.negativeTextColor
                         : Kirigami.Theme.disabledTextColor
                    border.width: 2
                    border.color: Kirigami.Theme.backgroundColor
                }
            }
            PlasmaComponents3.Label {
                visible: Plasmoid.configuration.showLabel && compact.horizontal
                text: root.info.label
            }
        }
    }

    fullRepresentation: StatusView {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 18
        Layout.preferredWidth: Kirigami.Units.gridUnit * 21
        Layout.minimumHeight: implicitHeight
        Layout.preferredHeight: implicitHeight
        summary: serverSummary.summary
        available: serverSummary.available
        lastRead: serverSummary.lastRead
        problem: serverSummary.problem
        fallbackControlCenter: Plasmoid.configuration.controlCenterUrl
        onOpenUrl: url => root.open(url)
    }
}
