# quorate-source: src/desktop/consumer,rpms/LICENSE
# Quorate Desktop (consumer-desktop): the Quorate look for KDE Plasma 6. Owner: U2. Built for every base; it is only
# installed by the consumer-desktop edition (editions/fragments/desktop-consumer.yaml).
%global qsrc src/desktop/consumer

Name:           quorate-desktop-consumer
Version:        %{?quorate_version}%{!?quorate_version:2.0.0}
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        The Quorate Desktop look for KDE Plasma 6
License:        MIT
BuildArch:      noarch
Source0:        %{name}-src.tar

BuildRequires:  librsvg2-tools
BuildRequires:  systemd-rpm-macros

Requires:       plasma-workspace >= 6.0
Requires:       plasma-breeze
Requires:       plasma5support
Requires:       kf6-kirigami
Requires:       sddm >= 0.21
Requires:       breeze-cursor-theme
Requires:       papirus-icon-theme
Requires:       papirus-icon-theme-dark
Requires:       quorate-logos
Requires:       python3
Requires:       xdg-utils
%if 0%{?fedora}
Requires:       rsms-inter-fonts
Requires:       jetbrains-mono-fonts
%else
Requires:       google-noto-sans-fonts
Requires:       google-noto-sans-mono-fonts
%endif
Requires(post): systemd
Recommends:     sddm-wayland-plasma
Recommends:     sddm-kcm
Recommends:     konsole
Recommends:     firefox

%description
The look of Quorate Desktop on KDE Plasma 6: Quorate Night and Quorate Day
global themes (color schemes, a glass Plasma style with blur, Breeze window
decorations in Quorate colors, Papirus icons with violet folders, Inter and
JetBrains Mono), a floating dock and an optional top status strip, the
quorum-ring wallpapers, the Quorate status and Quorate apps widgets (they read
the public server summary; no root, no network), the Quorate sign-in screen
for SDDM, the splash and lock screen, a Konsole profile, launchers for the
Control Center and Quorate Home, and Firefox bookmarks for the server's apps.

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build
# The wallpapers are drawn as SVG (tools/gen_desktop.py) and turned into PNGs here.
TOP=$PWD
cd %{qsrc}
grep -v '^#' render.list | while read -r svg png w h; do
  [ -n "$svg" ] || continue
  mkdir -p "$TOP/render$(dirname "$png")"
  rsvg-convert -w "$w" -h "$h" -o "$TOP/render$png" "$svg"
done

%install
TOP=$PWD
cd %{qsrc}
B=%{buildroot}
D=$B%{_datadir}
cp -a $TOP/render/. $B/
# Plasma: global themes, Plasma style, panel templates, widgets, color schemes, wallpapers
install -d $D/plasma $D/color-schemes $D/wallpapers
cp -a plasma/look-and-feel plasma/desktoptheme plasma/layout-templates $D/plasma/
install -d $D/plasma/plasmoids
cp -a plasma/plasmoids/org.quorate.status plasma/plasmoids/org.quorate.apps $D/plasma/plasmoids/
install -pm 0644 color-schemes/*.colors $D/color-schemes/
for w in Quorate QuorateNight QuorateDay; do
  install -Dpm 0644 wallpapers/$w/metadata.json $D/wallpapers/$w/metadata.json
done
# "Quorate" follows the color scheme: Day pictures in images/, Night in images_dark/.
install -d $D/wallpapers/Quorate/contents
ln -s ../../QuorateDay/contents/images $D/wallpapers/Quorate/contents/images
ln -s ../../QuorateNight/contents/images $D/wallpapers/Quorate/contents/images_dark
ln -s ../../QuorateNight/contents/screenshot.png $D/wallpapers/Quorate/contents/screenshot.png
# Sign-in screen
install -d $D/sddm/themes
cp -a sddm/quorate $D/sddm/themes/quorate
install -Dpm 0644 sddm.conf.d/10-quorate.conf $B%{_sysconfdir}/sddm.conf.d/10-quorate.conf
# Icons: the Quorate themes (Papirus with violet folders, by symlink) and the launcher icons
for t in Quorate Quorate-Light; do install -Dpm 0644 icons/$t/index.theme $D/icons/$t/index.theme; done
grep -v '^#' icons/papirus-violet-links.txt | while read -r theme path target; do
  [ -n "$theme" ] || continue
  install -d "$D/icons/$theme/$(dirname "$path")"
  ln -s "$target" "$D/icons/$theme/$path"
done
install -Dpm 0644 icons/hicolor/quorate-control-center.svg $D/icons/hicolor/scalable/apps/quorate-control-center.svg
install -Dpm 0644 icons/hicolor/quorate-home.svg $D/icons/hicolor/scalable/apps/quorate-home.svg
# Defaults for every new user (KDE reads /etc/xdg after the person's own settings)
install -d $B%{_sysconfdir}/xdg
install -pm 0644 xdg/* $B%{_sysconfdir}/xdg/
install -Dpm 0644 autostart/org.quorate.desktop-session.desktop $B%{_sysconfdir}/xdg/autostart/org.quorate.desktop-session.desktop
install -Dpm 0644 konsole/Quorate.profile $D/konsole/Quorate.profile
install -Dpm 0644 konsole/QuorateNight.colorscheme $D/konsole/QuorateNight.colorscheme
install -Dpm 0644 fontconfig/60-quorate-fonts.conf $D/fontconfig/conf.avail/60-quorate-fonts.conf
install -d $B%{_sysconfdir}/fonts/conf.d
ln -s ../../../usr/share/fontconfig/conf.avail/60-quorate-fonts.conf $B%{_sysconfdir}/fonts/conf.d/60-quorate-fonts.conf
# Launchers, helpers, Firefox
install -d $D/applications
install -pm 0644 applications/*.desktop $D/applications/
install -d $B%{_libexecdir}/quorate-desktop
install -pm 0755 libexec/* $B%{_libexecdir}/quorate-desktop/
install -Dpm 0644 firefox/policies.json $B%{_sysconfdir}/firefox/policies/policies.json
install -Dpm 0644 systemd/quorate-desktop-sync.path $B%{_unitdir}/quorate-desktop-sync.path
install -Dpm 0644 systemd/quorate-desktop-sync.service $B%{_unitdir}/quorate-desktop-sync.service
install -Dpm 0644 summary.sample.json $D/doc/%{name}/summary.sample.json
install -Dpm 0644 $TOP/rpms/LICENSE $D/licenses/%{name}/LICENSE

%post
%systemd_post quorate-desktop-sync.path
# Start following the server summary right away on a running system (the path unit fires on the next change).
if [ $1 -eq 1 ] && [ -d /run/systemd/system ]; then
  systemctl start quorate-desktop-sync.path >/dev/null 2>&1 || :
fi

%preun
%systemd_preun quorate-desktop-sync.path quorate-desktop-sync.service

%postun
%systemd_postun quorate-desktop-sync.path quorate-desktop-sync.service

%files
%license %{_datadir}/licenses/%{name}/LICENSE
%doc %{_datadir}/doc/%{name}/summary.sample.json
%{_datadir}/plasma/look-and-feel/org.quorate.desktop/
%{_datadir}/plasma/look-and-feel/org.quorate.desktop.light/
%{_datadir}/plasma/desktoptheme/quorate/
%{_datadir}/plasma/layout-templates/org.quorate.dock/
%{_datadir}/plasma/layout-templates/org.quorate.statusstrip/
%{_datadir}/plasma/plasmoids/org.quorate.status/
%{_datadir}/plasma/plasmoids/org.quorate.apps/
%{_datadir}/color-schemes/QuorateNight.colors
%{_datadir}/color-schemes/QuorateDay.colors
%{_datadir}/wallpapers/Quorate/
%{_datadir}/wallpapers/QuorateNight/
%{_datadir}/wallpapers/QuorateDay/
%{_datadir}/sddm/themes/quorate/
%{_datadir}/icons/Quorate/
%{_datadir}/icons/Quorate-Light/
%{_datadir}/icons/hicolor/scalable/apps/quorate-control-center.svg
%{_datadir}/icons/hicolor/scalable/apps/quorate-home.svg
%{_datadir}/konsole/Quorate.profile
%{_datadir}/konsole/QuorateNight.colorscheme
%{_datadir}/fontconfig/conf.avail/60-quorate-fonts.conf
%config(noreplace) %{_sysconfdir}/fonts/conf.d/60-quorate-fonts.conf
%{_datadir}/applications/org.quorate.ControlCenter.desktop
%{_datadir}/applications/org.quorate.Home.desktop
%{_libexecdir}/quorate-desktop/
%{_unitdir}/quorate-desktop-sync.path
%{_unitdir}/quorate-desktop-sync.service
%config(noreplace) %{_sysconfdir}/sddm.conf.d/10-quorate.conf
%config(noreplace) %{_sysconfdir}/xdg/kdeglobals
%config(noreplace) %{_sysconfdir}/xdg/plasmarc
%config(noreplace) %{_sysconfdir}/xdg/ksplashrc
%config(noreplace) %{_sysconfdir}/xdg/kcminputrc
%config(noreplace) %{_sysconfdir}/xdg/kwinrc
%config(noreplace) %{_sysconfdir}/xdg/breezerc
%config(noreplace) %{_sysconfdir}/xdg/kscreenlockerrc
%config(noreplace) %{_sysconfdir}/xdg/konsolerc
%config(noreplace) %{_sysconfdir}/xdg/kicker-extra-favoritesrc
%config(noreplace) %{_sysconfdir}/xdg/autostart/org.quorate.desktop-session.desktop
%dir %{_sysconfdir}/firefox
%dir %{_sysconfdir}/firefox/policies
%config(noreplace) %{_sysconfdir}/firefox/policies/policies.json

%changelog
* Thu Nov 26 2026 Quorate OS <quorate@localhost> - 2.0.0-1
- Quorate Desktop look for Plasma 6: global themes, Plasma style, dock, widgets, wallpapers, SDDM theme
