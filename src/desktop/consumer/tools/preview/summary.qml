import QtQuick
import "root/usr/share/plasma/plasmoids/org.quorate.status/contents/ui" as S
Item {
    S.Summary { id: s; interval: 500 }
    Timer { interval: 2500; running: true; onTriggered: {
        console.log("available", s.available, "health", s.summary.health, "services", (s.summary.services || []).length, "problem", JSON.stringify(s.problem));
        Qt.quit() } }
}
