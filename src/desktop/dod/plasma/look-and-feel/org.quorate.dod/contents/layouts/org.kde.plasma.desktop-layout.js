// Quorate Field desktop layout (Plasma 6 desktop scripting), used for new users and "Reset to defaults".
// One opaque bottom panel geared to work: launcher, pinned DOD apps, task manager, tray, clock with date, UTC clock.
// The classification banner is NOT a panel: quorate-marking draws it on every screen, above every window and the
// lock screen, and users cannot remove it from here.

function pinned(ids) {
    var out = [];
    for (var i = 0; i < ids.length; i++) {
        if (applicationExists(ids[i])) {
            out.push("applications:" + ids[i]);
        }
    }
    return out;
}

var panel = new Panel;
panel.location = "bottom";
panel.height = 2 * Math.ceil(gridUnit * 2.4 / 2);
panel.floating = false;
panel.opacity = "opaque";
panel.hiding = "none";

var launcher = panel.addWidget("org.kde.plasma.kickoff");
launcher.currentConfigGroup = ["General"];
launcher.writeConfig("icon", "quorate-dod");

var tasks = panel.addWidget("org.kde.plasma.icontasks");
tasks.currentConfigGroup = ["General"];
tasks.writeConfig("launchers", pinned([
    "org.quorate.controlcenter.desktop",
    "org.quorate.cipher.desktop",
    "firefox.desktop",
    "org.kde.dolphin.desktop",
    "org.libreoffice.LibreOffice.writer.desktop",
    "libreoffice-writer.desktop",
    "org.kde.okular.desktop",
    "org.remmina.Remmina.desktop",
    "org.kde.konsole.desktop"
]));
tasks.writeConfig("groupingStrategy", 1);
tasks.writeConfig("wheelEnabled", 0);

panel.addWidget("org.kde.plasma.marginsseparator");
panel.addWidget("org.kde.plasma.systemtray");

var clock = panel.addWidget("org.kde.plasma.digitalclock");
clock.currentConfigGroup = ["Appearance"];
clock.writeConfig("use24hFormat", 2);
clock.writeConfig("showDate", true);
clock.writeConfig("dateFormat", "isoDate");
clock.writeConfig("dateDisplayFormat", 2);
clock.writeConfig("selectedTimeZones", ["Local", "UTC"]);

var utc = panel.addWidget("org.kde.plasma.digitalclock");
utc.currentConfigGroup = ["Appearance"];
utc.writeConfig("use24hFormat", 2);
utc.writeConfig("showDate", false);
utc.writeConfig("selectedTimeZones", ["UTC"]);
utc.writeConfig("lastSelectedTimezone", "UTC");
utc.writeConfig("displayTimezoneFormat", 0);

panel.addWidget("org.kde.plasma.showdesktop");

var desktopsArray = desktopsForActivity(currentActivity());
for (var j = 0; j < desktopsArray.length; j++) {
    desktopsArray[j].wallpaperPlugin = "org.kde.image";
    desktopsArray[j].currentConfigGroup = ["Wallpaper", "org.kde.image", "General"];
    desktopsArray[j].writeConfig("Image", "file:///usr/share/wallpapers/QuorateField/");
}
