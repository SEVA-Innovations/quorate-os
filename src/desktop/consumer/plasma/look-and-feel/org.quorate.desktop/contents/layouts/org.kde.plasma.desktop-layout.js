// Quorate Desktop: the first layout every new user gets (and "Apply" of the Quorate Night global theme with
// "Desktop and window layout" ticked). The quorum-ring wallpaper (Night/Day follow the color scheme), the Quorate
// status card at the top right of the desktop, and the floating glass dock.
var desktops = desktopsForActivity(currentActivity());
for (var i = 0; i < desktops.length; i++) {
    var d = desktops[i];
    d.wallpaperPlugin = "org.kde.image";
    d.currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];
    d.writeConfig("Image", "file:///usr/share/wallpapers/Quorate/");
    d.writeConfig("FillMode", "2");
    if (i === 0) {
        // The status card: 20 grid units wide, a gutter from the top-right corner of the first screen.
        var geo = screenGeometry(d.screen);
        var w = Math.round(gridUnit * 21), h = Math.round(gridUnit * 19);
        var x = Math.max(0, geo.width - w - gridUnit * 2), y = gridUnit * 2;
        d.addWidget("org.quorate.status", x, y, w, h);
        d.addWidget("org.quorate.apps", x, y + h + gridUnit, w, Math.round(gridUnit * 15));
    }
}
loadTemplate("org.quorate.dock");
