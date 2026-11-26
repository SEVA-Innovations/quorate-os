import QtQuick
Item {
    id: h
    width: 1920; height: 1080
    Loader { id: l; anchors.fill: parent; source: "root/usr/share/plasma/look-and-feel/org.quorate.desktop/contents/splash/Splash.qml"
             onLoaded: { item.stage = 2; stager.start() } }
    Timer { id: stager; interval: 300; onTriggered: l.item.stage = 4 }
    Timer { interval: 2600; running: true; onTriggered: h.grabToImage(r => { r.saveToFile("splash.png"); Qt.quit() }) }
}
