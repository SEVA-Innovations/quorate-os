// The Quorate status card: how the server on this machine is doing, in plain words.
// Used as the widget's full view (on the desktop, or the popup from the dock). Pure view: main.qml feeds it.
// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents3
import "Logic.js" as Logic

Item {
    id: view

    property var summary: ({})
    property bool available: false
    property date lastRead: new Date(NaN)
    property string problem: ""
    property string fallbackControlCenter: "https://localhost:9090/quorate"
    signal openUrl(string url)

    readonly property var info: Logic.health(summary, available)
    readonly property var counts: Logic.counts(summary)
    readonly property var upd: Logic.updates(summary)
    readonly property var aiState: Logic.ai(summary)
    readonly property string controlCenter: Logic.controlCenter(summary, fallbackControlCenter)
    readonly property string homeUrl: Logic.home(summary)
    readonly property color levelColor: info.level === "ok" ? Kirigami.Theme.positiveTextColor
                                      : info.level === "warning" ? Kirigami.Theme.neutralTextColor
                                      : info.level === "error" ? Kirigami.Theme.negativeTextColor
                                      : Kirigami.Theme.disabledTextColor

    implicitWidth: Kirigami.Units.gridUnit * 21
    implicitHeight: column.implicitHeight + Kirigami.Units.largeSpacing * 2

    // "Checked 12 seconds ago" stays fresh between reads.
    property int tick: 0
    Timer { interval: 5000; running: view.visible; repeat: true; onTriggered: view.tick++ }

    ColumnLayout {
        id: column
        anchors.fill: parent
        anchors.margins: Kirigami.Units.largeSpacing
        spacing: Kirigami.Units.largeSpacing

        // Header: the mark, the machine's name, what it is.
        RowLayout {
            Layout.fillWidth: true
            spacing: Kirigami.Units.largeSpacing
            Image {
                source: Qt.resolvedUrl("../images/quorate-mark.svg")
                sourceSize: Qt.size(Kirigami.Units.gridUnit * 2.4, Kirigami.Units.gridUnit * 2.4)
                Layout.preferredWidth: Kirigami.Units.gridUnit * 2.4
                Layout.preferredHeight: Kirigami.Units.gridUnit * 2.4
                Accessible.ignored: true
            }
            ColumnLayout {
                spacing: 0
                Layout.fillWidth: true
                Kirigami.Heading {
                    level: 3
                    text: (view.summary && view.summary.hostname) ? view.summary.hostname : "Quorate"
                    font.weight: Font.DemiBold
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
                PlasmaComponents3.Label {
                    text: {
                        const s = view.summary || {};
                        const parts = [s.edition_name || "Quorate", s.domain || ""].filter(p => p !== "");
                        return parts.join("  ·  ");
                    }
                    opacity: 0.7
                    font: Kirigami.Theme.smallFont
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }
            }
        }

        // The one thing to know: is everything all right?
        Rectangle {
            Layout.fillWidth: true
            implicitHeight: banner.implicitHeight + Kirigami.Units.largeSpacing * 2
            radius: Kirigami.Units.cornerRadius * 2.5
            color: Qt.rgba(view.levelColor.r, view.levelColor.g, view.levelColor.b, 0.12)
            border.width: 1
            border.color: Qt.rgba(view.levelColor.r, view.levelColor.g, view.levelColor.b, 0.35)
            Accessible.role: Accessible.StaticText
            Accessible.name: view.info.label + ". " + Logic.appsText(view.summary)
            RowLayout {
                id: banner
                anchors.fill: parent
                anchors.margins: Kirigami.Units.largeSpacing
                spacing: Kirigami.Units.largeSpacing
                StatusDot { level: view.info.level; size: Kirigami.Units.gridUnit * 0.6 }
                ColumnLayout {
                    spacing: 0
                    Layout.fillWidth: true
                    PlasmaComponents3.Label {
                        text: view.info.label
                        font.weight: Font.DemiBold
                        font.pixelSize: Math.round(Kirigami.Theme.defaultFont.pixelSize * 1.15)
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                    PlasmaComponents3.Label {
                        text: view.available ? Logic.appsText(view.summary)
                                             : (view.problem || "The status appears here once the server has checked itself.")
                        opacity: 0.75
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
            }
        }

        // Three tiles: apps, updates, AI.
        RowLayout {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing * 2
            Repeater {
                model: [
                    { icon: "apps", value: view.counts.total > 0 ? view.counts.ok + "/" + view.counts.total : "–",
                      caption: "Apps running", level: view.counts.problems.length > 0 ? "warning" : (view.counts.total > 0 ? "ok" : "unknown") },
                    { icon: "updates", value: view.upd.value, caption: view.upd.caption, level: view.upd.level },
                    { icon: "ai", value: view.aiState.value, caption: view.aiState.caption, level: view.aiState.level }
                ]
                delegate: Rectangle {
                    required property var modelData
                    Layout.fillWidth: true
                    Layout.preferredWidth: 1
                    implicitHeight: tile.implicitHeight + Kirigami.Units.largeSpacing * 2
                    radius: Kirigami.Units.cornerRadius * 2.5
                    color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.05)
                    border.width: 1
                    border.color: Qt.rgba(Kirigami.Theme.textColor.r, Kirigami.Theme.textColor.g, Kirigami.Theme.textColor.b, 0.08)
                    Accessible.role: Accessible.StaticText
                    Accessible.name: modelData.value + " " + modelData.caption
                    ColumnLayout {
                        id: tile
                        anchors.fill: parent
                        anchors.margins: Kirigami.Units.largeSpacing
                        spacing: Kirigami.Units.smallSpacing
                        RowLayout {
                            spacing: Kirigami.Units.smallSpacing
                            Image {
                                // light ink on dark color schemes, dark ink on light ones
                                source: Qt.resolvedUrl("../images/" + modelData.icon
                                                       + (Kirigami.Theme.textColor.hslLightness > 0.5 ? "-light.svg" : "-dark.svg"))
                                sourceSize: Qt.size(Kirigami.Units.iconSizes.small, Kirigami.Units.iconSizes.small)
                                Layout.preferredWidth: Kirigami.Units.iconSizes.small
                                Layout.preferredHeight: Kirigami.Units.iconSizes.small
                                opacity: 0.75
                                Accessible.ignored: true
                            }
                            Item { Layout.fillWidth: true }
                            StatusDot { level: modelData.level; size: Kirigami.Units.gridUnit * 0.32 }
                        }
                        PlasmaComponents3.Label {
                            text: modelData.value
                            font.weight: Font.DemiBold
                            font.pixelSize: Math.round(Kirigami.Theme.defaultFont.pixelSize * 1.45)
                            elide: Text.ElideRight
                            Layout.fillWidth: true
                        }
                        PlasmaComponents3.Label {
                            text: modelData.caption
                            font: Kirigami.Theme.smallFont
                            opacity: 0.7
                            elide: Text.ElideRight
                            maximumLineCount: 2
                            wrapMode: Text.WordWrap
                            Layout.fillWidth: true
                        }
                    }
                }
            }
        }

        // What is wrong, if anything.
        ColumnLayout {
            visible: view.counts.problems.length > 0
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing
            Repeater {
                model: view.counts.problems.slice(0, 4)
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: Kirigami.Units.smallSpacing * 2
                    StatusDot { level: modelData.level; size: Kirigami.Units.gridUnit * 0.3 }
                    PlasmaComponents3.Label {
                        text: modelData.name + (modelData.level === "error" ? " is not working" : " needs attention")
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                }
            }
        }

        Item { Layout.fillHeight: true; Layout.minimumHeight: 0 }

        RowLayout {
            Layout.fillWidth: true
            spacing: Kirigami.Units.smallSpacing * 2
            GradientButton {
                text: "Open Control Center"
                Layout.fillWidth: true
                onClicked: view.openUrl(view.controlCenter)
            }
            PlasmaComponents3.Button {
                visible: view.homeUrl !== ""
                text: "Home"
                icon.name: "go-home-symbolic"
                Layout.preferredHeight: Math.round(Kirigami.Units.gridUnit * 2.1)
                onClicked: view.openUrl(view.homeUrl)
            }
        }

        PlasmaComponents3.Label {
            text: { view.tick; return Logic.since(view.lastRead); }
            visible: text !== ""
            font: Kirigami.Theme.smallFont
            opacity: 0.55
            Layout.alignment: Qt.AlignHCenter
        }
    }
}
