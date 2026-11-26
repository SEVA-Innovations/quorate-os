// Quorate status strip: an optional thin bar along the top (Add Panel > Quorate status strip).
// The app menu on the left, the clock in the middle, the Quorate server status and the tray on the right.
var panel = new Panel;
panel.location = "top";
panel.height = 2 * Math.ceil(gridUnit * 1.5 / 2);
panel.floating = false;
panel.lengthMode = "fill";
panel.hiding = "none";
panel.opacity = "translucent";

panel.addWidget("org.kde.plasma.appmenu");
panel.addWidget("org.kde.plasma.panelspacer");
var clock = panel.addWidget("org.kde.plasma.digitalclock");
clock.currentConfigGroup = ["Appearance"];
clock.writeConfig("showDate", "true");
clock.writeConfig("dateDisplayFormat", "1");   // beside the time
clock.writeConfig("dateFormat", "custom");
clock.writeConfig("customDateFormat", "ddd d MMM");
panel.addWidget("org.kde.plasma.panelspacer");
var status = panel.addWidget("org.quorate.status");
status.currentConfigGroup = ["General"];
status.writeConfig("showLabel", "true");
panel.addWidget("org.kde.plasma.systemtray");
