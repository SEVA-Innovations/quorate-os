// Quorate dock: a floating, centred glass dock that is only as wide as what is in it.
// Launcher (the Quorate mark), pinned apps and open windows, the Quorate server status, system tray, clock.
var panel = new Panel;
panel.location = "bottom";
// Tall enough for 32 px icons with room to breathe; an even number (the panel settings only show even sizes).
panel.height = 2 * Math.ceil(gridUnit * 3.1 / 2);
panel.floating = true;
panel.lengthMode = "fit";
panel.alignment = "center";
panel.hiding = "none";
panel.opacity = "translucent";

var launcher = panel.addWidget("org.kde.plasma.kickoff");
launcher.currentConfigGroup = ["General"];
launcher.writeConfig("icon", "quorate");
launcher.writeConfig("favoritesDisplay", "0");
launcher.writeConfig("applicationsDisplay", "0");
launcher.writeConfig("compactMode", "false");

var tasks = panel.addWidget("org.kde.plasma.icontasks");
tasks.currentConfigGroup = ["General"];
tasks.writeConfig("launchers", ["applications:org.quorate.ControlCenter.desktop",
                                "applications:org.quorate.Home.desktop",
                                "preferred://filemanager",
                                "preferred://browser",
                                "applications:org.kde.konsole.desktop",
                                "applications:systemsettings.desktop"]);
tasks.writeConfig("iconSpacing", "2");
tasks.writeConfig("indicateAudioStreams", "true");

panel.addWidget("org.kde.plasma.marginsseparator");
panel.addWidget("org.quorate.status");
panel.addWidget("org.kde.plasma.systemtray");

var clock = panel.addWidget("org.kde.plasma.digitalclock");
clock.currentConfigGroup = ["Appearance"];
clock.writeConfig("showDate", "true");
clock.writeConfig("dateDisplayFormat", "2");   // below the time
clock.writeConfig("dateFormat", "shortDate");
clock.writeConfig("autoFontAndSize", "false");
clock.writeConfig("fontFamily", "Inter");
clock.writeConfig("fontWeight", "500");
clock.writeConfig("fontSize", "10");
