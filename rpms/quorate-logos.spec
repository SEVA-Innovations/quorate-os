# quorate-source: src/boot,rpms/LICENSE
# Quorate logos, boot splash and installer look - what fedora-logos / generic-logos (Fedora) and almalinux-logos /
# rocky-logos (EL) provide, with Quorate artwork. Owner: U2.
# One template, two specs: rpms/quorate-logos.spec (consumer) and rpms/quorate-logos-dod.spec (DOD), identical but
# for the variant line below; src/boot/tools/gen_boot.py writes the DOD copy and tests check they stay in step.
# The two variants install the same paths, so they conflict; every edition installs exactly one.
%global variant consumer

%if "%{variant}" == "dod"
%global pkgname quorate-logos-dod
%global other   quorate-logos
%global plytheme quorate-dod
%global pretty  Quorate DOD (Quorate Field colors, flat steel mark)
%else
%global pkgname quorate-logos
%global other   quorate-logos-dod
%global plytheme quorate
%global pretty  Quorate (Quorate Night colors, gradient mark)
%endif
# The version other packages see for system-logos / redhat-logos: above what Fedora's and EL's own logos give.
%global compat %{?fedora:%{fedora}.0}%{?rhel:%{rhel}0.0}%{!?fedora:%{!?rhel:1.0}}

Name:           %{pkgname}
Version:        %{?quorate_version}%{!?quorate_version:2.0.0}
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate logos, boot and installer artwork
License:        MIT
BuildArch:      noarch
Source0:        %{name}-src.tar

BuildRequires:  librsvg2-tools

Provides:       system-logos = %{compat}
Provides:       redhat-logos = %{compat}
Provides:       system-logos-icewm = %{compat}
Conflicts:      %{other}
Conflicts:      fedora-logos
Conflicts:      generic-logos
Conflicts:      almalinux-logos
Conflicts:      rocky-logos
Conflicts:      centos-logos
Conflicts:      redhat-logos
Conflicts:      anaconda-images <= 10
Obsoletes:      generic-logos < 100
Requires:       coreutils

%description
The pictures a Linux system shows of its vendor (in the installer, at boot, in
Cockpit, in "About this system" and on web server test pages) as Quorate's:
%{pretty}.
Provides system-logos and redhat-logos as Fedora's generic-logos and
fedora-logos and the EL logos packages do, with the same file paths. The
installer's web interface and its GTK interface are styled too. No Fedora,
Red Hat, Rocky Linux or AlmaLinux trademarks, and no official insignia.

%package httpd
Summary:        "Powered by Quorate" badge for web server test pages
Provides:       system-logos-httpd = %{compat}
Provides:       system-logos(httpd-logo-ng)
Conflicts:      %{other}-httpd
Conflicts:      fedora-logos-httpd
Conflicts:      generic-logos-httpd
Conflicts:      almalinux-logos-httpd
Conflicts:      rocky-logos-httpd
Obsoletes:      generic-logos-httpd < 100

%description httpd
The "Powered by Quorate" badge that nginx and httpd test pages show. The nginx
package needs one system-logos-httpd package installed.

%package -n plymouth-theme-%{plytheme}
Summary:        Quorate boot splash: the mark with a turning orbit
Requires:       plymouth-plugin-two-step
Requires:       plymouth-theme-spinner
Requires(post): plymouth-scripts
Requires(postun): plymouth-scripts

%description -n plymouth-theme-%{plytheme}
The Quorate boot splash for Plymouth (two-step): the Quorate mark with an
orbit turning around it, the disk unlock prompt in the same style, and plain
words for updates. Installing it makes it the boot splash, unless another
theme was chosen on purpose.

%if "%{variant}" == "consumer"
%package -n quorate-grub2-theme
Summary:        Quorate look for the GRUB boot menu (opt-in)
Requires:       grub2-tools
Requires:       grub2-tools-extra
Requires:       fontconfig

%description -n quorate-grub2-theme
A Quorate theme for the GRUB menu. Off until "quorate-grub-theme enable" (and
back off with "disable"). Fedora and EL hide the menu unless a key is held or
the last boot failed, and boot entries are Boot Loader Specification snippets,
so the theme only changes how the menu looks.

%endif

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build
TOP=$PWD
cd src/boot/art
grep -v '^#' ../render.list | while read -r svg out w h; do
  [ -n "$svg" ] || continue
  case "$svg" in
    %{variant}/*) ;;
    grub/*) [ "%{variant}" = consumer ] || continue ;;
    *) continue ;;
  esac
  mkdir -p "$TOP/render$(dirname "$out")"
  if [ "$w" = 0 ] && [ "$h" = 0 ]; then
    cp -p "$svg" "$TOP/render$out"
  elif [ "$w" = 0 ]; then
    rsvg-convert -h "$h" -o "$TOP/render$out" "$svg"
  elif [ "$h" = 0 ]; then
    rsvg-convert -w "$w" -o "$TOP/render$out" "$svg"
  else
    rsvg-convert -w "$w" -h "$h" -o "$TOP/render$out" "$svg"
  fi
done

%install
TOP=$PWD
B=%{buildroot}
cp -a $TOP/render/. $B/
%if 0%{?rhel} >= 10
# EL 10's plymouth-theme-spinner ships its own spinner/watermark.png (Fedora's takes it from the logos
# package): two different files at one path stop the install (rpm file conflict).
rm -f $B/usr/share/plymouth/themes/spinner/watermark.png
%endif
cd src/boot
A=art/%{variant}
# Scalable logos under the names other software asks for
for f in /usr/share/icons/hicolor/scalable/apps/fedora-logo-icon.svg /usr/share/icons/hicolor/scalable/apps/start-here.svg \
         /usr/share/icons/hicolor/scalable/places/start-here.svg /usr/share/pixmaps/fedora-logo-sprite.svg; do
  install -Dpm 0644 $A/logos/mark.svg $B$f
done
install -Dpm 0644 $A/logos/lockup-white.svg $B/usr/share/pixmaps/fedora_whitelogo.svg
install -d $B/usr/share/%{pkgname}
install -pm 0644 $A/logos/mark.svg $A/logos/lockup-white.svg $A/logos/lockup-ink.svg $B/usr/share/%{pkgname}/
# Installer: web interface (anaconda-webui reads webui.css through Cockpit's branding) and GTK interface
install -Dpm 0644 $A/anaconda/webui.css $B/usr/share/anaconda/pixmaps/webui.css
install -Dpm 0644 $A/anaconda/quorate.css $B/usr/share/anaconda/pixmaps/quorate.css
# Plymouth theme: its settings, and the keyboard-layout picture the spinner theme ships
install -Dpm 0644 plymouth/%{plytheme}/%{plytheme}.plymouth $B/usr/share/plymouth/themes/%{plytheme}/%{plytheme}.plymouth
ln -s ../spinner/keymap-render.png $B/usr/share/plymouth/themes/%{plytheme}/keymap-render.png
%if "%{variant}" == "consumer"
install -Dpm 0644 grub/quorate/theme.txt $B/usr/share/grub/themes/quorate/theme.txt
install -Dpm 0755 grub/quorate-grub-theme $B%{_sbindir}/quorate-grub-theme
%endif
install -Dpm 0644 $TOP/rpms/LICENSE $B/usr/share/licenses/%{name}/LICENSE

%post -n plymouth-theme-%{plytheme}
# Quorate's splash replaces the distribution's default, never an administrator's own choice. The initramfs picks it
# up the next time it is built (the installer builds it after installing packages; on a running system: dracut -f).
if [ -x /usr/sbin/plymouth-set-default-theme ]; then
  current=$(/usr/sbin/plymouth-set-default-theme 2>/dev/null || :)
  case "$current" in
    ""|bgrt|spinner|charge|details|text|tribar|quorate|quorate-dod)
      /usr/sbin/plymouth-set-default-theme %{plytheme} >/dev/null 2>&1 || : ;;
  esac
fi

%postun -n plymouth-theme-%{plytheme}
if [ $1 -eq 0 ] && [ -x /usr/sbin/plymouth-set-default-theme ]; then
  if [ "$(/usr/sbin/plymouth-set-default-theme 2>/dev/null)" = "%{plytheme}" ]; then
    /usr/sbin/plymouth-set-default-theme --reset >/dev/null 2>&1 || :
  fi
fi

%files
%license /usr/share/licenses/%{name}/LICENSE
%config(noreplace) /etc/favicon.png
/usr/share/%{pkgname}/
/usr/share/anaconda/boot/splash.png
/usr/share/anaconda/boot/syslinux-splash.png
/usr/share/anaconda/pixmaps/anaconda_header.png
/usr/share/anaconda/pixmaps/progress_first.png
/usr/share/anaconda/pixmaps/sidebar-bg.png
/usr/share/anaconda/pixmaps/sidebar-logo.png
/usr/share/anaconda/pixmaps/splash.png
/usr/share/anaconda/pixmaps/topbar-bg.png
/usr/share/anaconda/pixmaps/webui-header-logo.png
/usr/share/anaconda/pixmaps/webui.css
/usr/share/anaconda/pixmaps/quorate.css
/usr/share/icons/hicolor/*/apps/quorate.png
/usr/share/icons/hicolor/*/apps/fedora-logo-icon.png
/usr/share/icons/hicolor/*/places/start-here.png
/usr/share/icons/hicolor/scalable/apps/quorate.svg
/usr/share/icons/hicolor/scalable/apps/fedora-logo-icon.svg
/usr/share/icons/hicolor/scalable/apps/start-here.svg
/usr/share/icons/hicolor/scalable/places/start-here.svg
/usr/share/pixmaps/bootloader/bootlogo_128.png
/usr/share/pixmaps/bootloader/bootlogo_256.png
/usr/share/pixmaps/fedora-gdm-logo.png
/usr/share/pixmaps/fedora-logo-small.png
/usr/share/pixmaps/fedora-logo-sprite.png
/usr/share/pixmaps/fedora-logo-sprite.svg
/usr/share/pixmaps/fedora-logo.png
/usr/share/pixmaps/fedora_logo_med.png
/usr/share/pixmaps/fedora_whitelogo.svg
/usr/share/pixmaps/fedora_whitelogo_med.png
/usr/share/pixmaps/system-logo-white.png
%if !(0%{?rhel} >= 10)
%dir /usr/share/plymouth/themes/spinner
/usr/share/plymouth/themes/spinner/watermark.png
%endif

%files httpd
/usr/share/pixmaps/poweredby.png

%files -n plymouth-theme-%{plytheme}
/usr/share/plymouth/themes/%{plytheme}/

%if "%{variant}" == "consumer"
%files -n quorate-grub2-theme
/usr/share/grub/themes/quorate/
%{_sbindir}/quorate-grub-theme
%endif

%changelog
* Thu Nov 26 2026 Quorate OS <quorate@localhost> - 2.0.0-1
- Quorate logos, Plymouth theme, installer branding (web and GTK), opt-in GRUB theme; consumer and DOD variants
