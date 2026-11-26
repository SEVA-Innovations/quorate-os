// Quorate apps: every app on this Quorate server, one click away (opens it in the browser by its gateway name).
// Reads the service list from /run/quorate/summary.json (no root, no network).
// SPDX-License-Identifier: MIT
import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.kirigami as Kirigami
import "Logic.js" as Logic

PlasmoidItem {
    id: root

    function open(url) {
        if (/^https?:\/\//.test(url)) {
            Qt.openUrlExternally(url);
            root.expanded = false;
        }
    }

    Summary { id: serverSummary }

    Plasmoid.icon: "view-app-grid-symbolic"
    Plasmoid.title: "Quorate apps"
    Plasmoid.backgroundHints: PlasmaCore.Types.DefaultBackground | PlasmaCore.Types.ConfigurableBackground
    toolTipMainText: "Quorate apps"
    toolTipSubText: Logic.appsText(serverSummary.summary)
    switchWidth: Kirigami.Units.gridUnit * 14
    switchHeight: Kirigami.Units.gridUnit * 10

    fullRepresentation: AppsGrid {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 14
        Layout.preferredWidth: Kirigami.Units.gridUnit * 21
        Layout.minimumHeight: Kirigami.Units.gridUnit * 10
        Layout.preferredHeight: Math.min(implicitHeight, Kirigami.Units.gridUnit * 24)
        summary: serverSummary.summary
        available: serverSummary.available
        onOpenUrl: url => root.open(url)
    }
}
