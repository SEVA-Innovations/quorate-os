#!/bin/bash
# Real Qt 6 / Plasma 6 previews of the packaged Quorate Desktop files (how docs/decisions/desktop-consumer.md's
# screenshots were made). Needs Docker and ~1.2 GB scratch; nothing here is installed by the RPMs.
#
#   1. A fedora:45 container "u2-f45" with /scratch mounted, and in it (no weak deps): qt6-qtdeclarative qt6-qtsvg
#      qt6-qt5compat libplasma kf6-kirigami plasma5support plasma-integration rsms-inter-fonts jetbrains-mono-fonts,
#      plus bin/qml from qt6-qtdeclarative-devel (rpm2cpio) in /scratch/qtdev.
#   2. /scratch/qt/root = the built quorate-desktop-consumer, quorate-logos and papirus-icon-theme(-dark) RPMs
#      unpacked (rpm2cpio | cpio -idm); this folder's QML files and summary.sample.json copied to /scratch/qt;
#      night-blur.png / day-blur.png = the 1920x1080 wallpapers blurred (stdDeviation 28) for the glass emulation.
#   3. ./render.sh desktop.qml -- night out.png      (also: -- day out.png with CFG=cfgday, -- night popup nowindow out.png)
#      ./render.sh sddm.qml ; ./render.sh splash.qml ; ./render.sh summary.qml (prints what Summary.qml read)
# CFG=cfgday: a config home whose kdeglobals is QuorateDay.colors + [Icons] Theme=Quorate-Light.
docker exec -e QT_QPA_PLATFORM=offscreen -e QT_FORCE_STDERR_LOGGING=1 -e QT_LOGGING_RULES=qml.debug=true \
  -e XDG_RUNTIME_DIR=/tmp -e XDG_CONFIG_HOME=/scratch/qt/${CFG:-cfgnew} -e XDG_CONFIG_DIRS=/scratch/qt/root/etc/xdg:/etc/xdg \
  -e XDG_DATA_DIRS=/scratch/qt/root/usr/share:/usr/share -e QML_XHR_ALLOW_FILE_READ=1 -e QT_QUICK_BACKEND=software \
  -e QT_QPA_PLATFORMTHEME=kde -w /scratch/qt u2-f45 timeout 90 /scratch/qtdev/usr/lib64/qt6/bin/qml "$@"
