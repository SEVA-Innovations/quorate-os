# quorate-source: src/desktop/dod,src/brand,rpms/LICENSE
# Quorate DOD Desktop (U3): Quorate Field Plasma look, classification banner, system-use notice at sign-in,
# smart card (CAC/PIV) sign-in for local accounts, session controls and the DOD work set's settings.
# Builds on EL 10 (Plasma 6 from EPEL 10) and EL 9; on EL 9 EPEL only has Plasma 5.27, so the banner program
# (Qt 6 + LayerShellQt 6) is not built there and the package is only useful for its smart card and notice tools.

%if 0%{?fedora} || 0%{?rhel} >= 10
%bcond_without marking
%else
%bcond_with marking
%endif

Name:           quorate-desktop-dod
Version:        2.0.0
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate DOD Desktop: classification banner, notice, smart card, look
# MIT: Quorate code and artwork. LGPL-2.1-or-later: the protocol glue generated into quorate-marking from
# plasma-wayland-protocols' kde-lockscreen-overlay-v1.xml.
License:        MIT AND LGPL-2.1-or-later
URL:            https://quorate.internal/
Source0:        %{name}-src.tar

%if %{without marking}
BuildArch:      noarch
%endif
BuildRequires:  python3
BuildRequires:  python3-rpm-macros
BuildRequires:  systemd-rpm-macros
BuildRequires:  desktop-file-utils
%if %{with marking}
BuildRequires:  cmake
BuildRequires:  gcc-c++
BuildRequires:  qt6-rpm-macros
BuildRequires:  qt6-qtbase-devel
BuildRequires:  qt6-qtbase-private-devel
BuildRequires:  qt6-qtdeclarative-devel
BuildRequires:  qt6-qtwayland-devel
BuildRequires:  layer-shell-qt-devel
BuildRequires:  plasma-wayland-protocols-devel
BuildRequires:  wayland-devel
# The banner uses QPlatformNativeInterface (Qt private API): pin the Qt it was built with.
Requires:       qt6-qtbase%{?_isa} = %{_qt6_version}
Requires:       layer-shell-qt%{?_isa}
Requires:       qt6-qtdeclarative%{?_isa}
Requires:       qt6-qtsvg%{?_isa}
Requires:       plasma-workspace >= 6
Requires:       kscreenlocker >= 6
Requires:       sddm >= 0.21
%endif

Requires:       python3
# Firefox on EL requires redhat-indexhtml (its start page); the vendor's almalinux-indexhtml carries the vendor's
# marks and is left out, so this package gives Firefox a plain Quorate page instead.
Provides:       redhat-indexhtml = %{version}
Conflicts:      almalinux-indexhtml rocky-indexhtml
Requires:       quorate-notices = %{version}-%{release}
Requires:       openssl
Requires:       authselect
Requires:       sssd
Requires:       sssd-proxy
Requires:       sssd-tools
Requires:       opensc
Requires:       pcsc-lite
Requires:       pcsc-lite-ccid
Requires:       p11-kit
Requires:       gnutls-utils
Requires:       google-noto-sans-fonts
Requires:       xdg-utils
Recommends:     firefox
Recommends:     okular
Recommends:     remmina-plugins-rdp
# Names that differ between EL 9 and EL 10 are weak dependencies here, so the edition fragment can list only names
# both have (the build has no EL-major selector yet).
%if 0%{?rhel} >= 10 || 0%{?fedora}
Recommends:     konsole
Recommends:     jetbrains-mono-fonts
Recommends:     plasma-print-manager
%else
Recommends:     konsole5
Recommends:     libreoffice-writer
Recommends:     libreoffice-calc
Recommends:     libreoffice-impress
%endif
Requires(post): systemd
Requires(preun): systemd
Requires(postun): systemd

%description
The desktop half of Quorate DOD Desktop, for defense contractors who handle
Controlled Unclassified Information:

* quorate-marking: the classification banner (UNCLASSIFIED or CUI, from
  /etc/quorate/classification.json) at the top, and optionally the bottom, of
  every screen, above full-screen windows and above the lock screen;
* the Quorate Field sign-in screen (SDDM): the system-use notice
  (/etc/quorate/notice.txt; DoD Notice and Consent Banner or an organization
  CUI notice) must be acknowledged before signing in;
* quorate-smartcard: CAC/PIV sign-in for local accounts through SSSD, with
  certificate mapping and DoD PKI import;
* session controls: lock after 15 minutes, no user switching, no automatic
  sign-in, kiosk restrictions;
* the Quorate Field Plasma 6 look (dark and light), wallpapers, launchers for
  CIPHER and the Control Center, Firefox policies and Dolphin places for the
  Quorate services.

Quorate is not accredited for classified information. It helps meet NIST SP
800-171 / CMMC Level 2 requirements; it does not make a system compliant by
itself.

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build
%if %{with marking}
%cmake -S src/desktop/dod/marking -B %{_vpath_builddir}
%cmake_build
%endif

%install
D=src/desktop/dod
# programs
install -d %{buildroot}%{_libexecdir}/quorate %{buildroot}%{_sbindir}
install -pm 0755 $D/libexec/* %{buildroot}%{_libexecdir}/quorate/
for t in quorate-smartcard quorate-classification quorate-notice; do
    ln -s ../libexec/quorate/$t %{buildroot}%{_sbindir}/$t
done
%if %{with marking}
install -pm 0755 %{_vpath_builddir}/quorate-marking %{buildroot}%{_libexecdir}/quorate/quorate-marking
%endif
install -d %{buildroot}%{_prefix}/lib/quorate/python/quorate_dod_desktop
install -pm 0644 $D/lib/quorate_dod_desktop/*.py %{buildroot}%{_prefix}/lib/quorate/python/quorate_dod_desktop/
%py_byte_compile %{python3} %{buildroot}%{_prefix}/lib/quorate/python/quorate_dod_desktop

# notices: the templates are in quorate-notices (U6, wave 3: DOD Server needs them too)

# Plasma look
install -d %{buildroot}%{_datadir}/plasma/look-and-feel %{buildroot}%{_datadir}/plasma/desktoptheme \
           %{buildroot}%{_datadir}/color-schemes %{buildroot}%{_datadir}/wallpapers
cp -a $D/plasma/look-and-feel/org.quorate.dod $D/plasma/look-and-feel/org.quorate.dod.light \
      %{buildroot}%{_datadir}/plasma/look-and-feel/
cp -a $D/plasma/look-and-feel/org.quorate.dod/contents/layouts \
      %{buildroot}%{_datadir}/plasma/look-and-feel/org.quorate.dod.light/contents/
install -Dpm 0644 src/brand/quorate-mark-dod.svg \
      %{buildroot}%{_datadir}/plasma/look-and-feel/org.quorate.dod/contents/splash/images/quorate-mark-dod.svg
cp -a $D/plasma/desktoptheme/quorate-field %{buildroot}%{_datadir}/plasma/desktoptheme/
install -pm 0644 $D/plasma/color-schemes/*.colors %{buildroot}%{_datadir}/color-schemes/
cp -a $D/plasma/wallpapers/QuorateField %{buildroot}%{_datadir}/wallpapers/

# sign-in screen
install -d %{buildroot}%{_datadir}/sddm/themes
cp -a $D/sddm/quorate-field %{buildroot}%{_datadir}/sddm/themes/
install -Dpm 0644 src/brand/quorate-mark-dod.svg %{buildroot}%{_datadir}/sddm/themes/quorate-field/assets/quorate-mark-dod.svg
ln -s /run/quorate/desktop-dod/sddm-theme.conf %{buildroot}%{_datadir}/sddm/themes/quorate-field/theme.conf.user
install -d %{buildroot}%{_sysconfdir}/sddm.conf.d
install -pm 0644 $D/config/sddm.conf.d/10-quorate-dod.conf %{buildroot}%{_sysconfdir}/sddm.conf.d/

# icons and launchers
install -d %{buildroot}%{_datadir}/icons/hicolor/scalable/apps %{buildroot}%{_datadir}/applications
install -pm 0644 src/brand/quorate-mark-dod.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/quorate-dod.svg
install -pm 0644 $D/icons/*.svg %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/
for f in $D/applications/*.desktop; do
    desktop-file-install --dir=%{buildroot}%{_datadir}/applications $f
done

# KDE system defaults, kiosk and session controls; autostart
install -d %{buildroot}%{_sysconfdir}/xdg/autostart
install -pm 0644 $D/config/xdg/kdeglobals $D/config/xdg/kscreenlockerrc $D/config/xdg/klipperrc \
                 $D/config/xdg/PlasmaUserFeedback %{buildroot}%{_sysconfdir}/xdg/
install -pm 0644 $D/config/autostart/*.desktop %{buildroot}%{_sysconfdir}/xdg/autostart/

# services
install -d %{buildroot}%{_unitdir} %{buildroot}%{_userunitdir} %{buildroot}%{_presetdir} %{buildroot}%{_userpresetdir}
install -pm 0644 $D/config/systemd/system/* %{buildroot}%{_unitdir}/
install -pm 0644 $D/config/systemd/user/* %{buildroot}%{_userunitdir}/
install -pm 0644 $D/config/systemd/system-preset/* %{buildroot}%{_presetdir}/
install -pm 0644 $D/config/systemd/user-preset/* %{buildroot}%{_userpresetdir}/

# Firefox's local start page (Provides: redhat-indexhtml)
install -d %{buildroot}%{_docdir}/HTML
cat > %{buildroot}%{_docdir}/HTML/index.html <<'HTML'
<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Quorate DOD Desktop</title>
<style>body{font-family:sans-serif;background:#0b0e14;color:#e6eaf2;margin:4em}a{color:#8fb4ff}</style></head>
<body><h1>Quorate DOD Desktop</h1>
<p>The Quorate Control Center: <a href="https://localhost:9090/quorate">https://localhost:9090/quorate</a></p>
<p>Quorate is not accredited for classified information.</p></body></html>
HTML

# generated at run time
install -d %{buildroot}%{_sysconfdir}/firefox/policies %{buildroot}%{_sysconfdir}/quorate/smartcard
touch %{buildroot}%{_sysconfdir}/firefox/policies/policies.json

%check
%if %{with marking}
QT_QPA_PLATFORM=offscreen QT_QUICK_BACKEND=software \
    %{buildroot}%{_libexecdir}/quorate/quorate-marking --file /nonexistent --render banner-check.png --width 640
test -s banner-check.png
%endif
desktop-file-validate %{buildroot}%{_datadir}/applications/*.desktop
PYTHONPATH=%{buildroot}%{_prefix}/lib/quorate/python %{python3} -c \
    'from quorate_dod_desktop import marking, notice, smartcard, sync, places, launch'

%post
%systemd_post quorate-dod-desktop-sync.service quorate-dod-desktop-sync.path
%if %{with marking}
%systemd_user_post quorate-marking.service
%endif
%{_libexecdir}/quorate/quorate-dod-desktop-sync >/dev/null 2>&1 || :

%preun
%systemd_preun quorate-dod-desktop-sync.service quorate-dod-desktop-sync.path
%if %{with marking}
%systemd_user_preun quorate-marking.service
%endif

%postun
%systemd_postun quorate-dod-desktop-sync.service
%systemd_postun_with_restart quorate-dod-desktop-sync.path

%files
%license rpms/LICENSE
%dir %{_docdir}/HTML
%{_docdir}/HTML/index.html
%{_libexecdir}/quorate/quorate-smartcard
%{_libexecdir}/quorate/quorate-classification
%{_libexecdir}/quorate/quorate-notice
%{_libexecdir}/quorate/quorate-dod-desktop-sync
%{_libexecdir}/quorate/quorate-dod-places
%{_libexecdir}/quorate/quorate-open
%if %{with marking}
%{_libexecdir}/quorate/quorate-marking
%endif
%{_sbindir}/quorate-smartcard
%{_sbindir}/quorate-classification
%{_sbindir}/quorate-notice
%dir %{_prefix}/lib/quorate
%dir %{_prefix}/lib/quorate/python
%{_prefix}/lib/quorate/python/quorate_dod_desktop/
%{_datadir}/plasma/look-and-feel/org.quorate.dod/
%{_datadir}/plasma/look-and-feel/org.quorate.dod.light/
%{_datadir}/plasma/desktoptheme/quorate-field/
%{_datadir}/color-schemes/QuorateField.colors
%{_datadir}/color-schemes/QuorateFieldDay.colors
%{_datadir}/wallpapers/QuorateField/
%{_datadir}/sddm/themes/quorate-field/
%{_datadir}/icons/hicolor/scalable/apps/quorate-dod.svg
%{_datadir}/icons/hicolor/scalable/apps/org.quorate.cipher.svg
%{_datadir}/icons/hicolor/scalable/apps/org.quorate.controlcenter.svg
%{_datadir}/applications/org.quorate.marking.desktop
%{_datadir}/applications/org.quorate.cipher.desktop
%{_datadir}/applications/org.quorate.controlcenter.desktop
%{_datadir}/applications/org.quorate.files.desktop
%config(noreplace) %{_sysconfdir}/xdg/kdeglobals
%config(noreplace) %{_sysconfdir}/xdg/kscreenlockerrc
%config(noreplace) %{_sysconfdir}/xdg/klipperrc
%config(noreplace) %{_sysconfdir}/xdg/PlasmaUserFeedback
%{_sysconfdir}/xdg/autostart/org.quorate.marking.desktop
%{_sysconfdir}/xdg/autostart/org.quorate.dod-places.desktop
%config(noreplace) %{_sysconfdir}/sddm.conf.d/10-quorate-dod.conf
%dir %{_sysconfdir}/firefox/policies
%ghost %config(noreplace) %{_sysconfdir}/firefox/policies/policies.json
%dir %{_sysconfdir}/quorate
%dir %{_sysconfdir}/quorate/smartcard
%{_unitdir}/quorate-dod-desktop-sync.service
%{_unitdir}/quorate-dod-desktop-sync.path
%{_userunitdir}/quorate-marking.service
%{_presetdir}/80-quorate-desktop-dod.preset
%{_userpresetdir}/80-quorate-desktop-dod.preset

%changelog
* Thu Nov 26 2026 Quorate <quorate@localhost> - 2.0.0-1
- Quorate DOD Desktop: classification banner, consent notice at sign-in, smart card sign-in, Quorate Field look
