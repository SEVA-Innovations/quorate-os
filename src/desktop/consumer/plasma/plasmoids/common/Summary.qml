// Reads /run/quorate/summary.json: the public, world-readable summary Quorate Heal writes (blueprint 3.8a).
// No root, no network: `cat` of one fixed local file through Plasma's executable data engine, every 15 seconds.
// Shared by org.quorate.status and org.quorate.apps (gen_desktop.py copies it; edit it in plasmoids/common/).
// SPDX-License-Identifier: MIT
import QtQuick
import org.kde.plasma.plasma5support as P5Support

Item {
    id: source

    readonly property string path: "/run/quorate/summary.json"
    property int interval: 15000
    property var summary: ({})              // the parsed file ("data" would shadow Item.data)
    property bool available: false
    property date lastRead: new Date(NaN)
    property string problem: ""

    function parse(text) {
        try {
            const parsed = JSON.parse(text);
            if (parsed === null || typeof parsed !== "object") {
                throw new Error("not an object");
            }
            summary = parsed;
            available = true;
            problem = "";
        } catch (e) {
            available = false;
            problem = "The server status could not be read.";
        }
        lastRead = new Date();
    }

    function refresh() {
        // The command is fixed; nothing from the file or the person reaches the shell.
        executable.connectSource("cat /run/quorate/summary.json");
    }

    P5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: (sourceName, result) => {
            disconnectSource(sourceName);
            if (result["exit code"] === 0 && result.stdout) {
                source.parse(result.stdout);
            } else {
                source.available = false;
                source.problem = "Quorate has not reported its status yet.";
                source.lastRead = new Date();
            }
        }
    }

    Timer {
        interval: source.interval
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: source.refresh()
    }
}
