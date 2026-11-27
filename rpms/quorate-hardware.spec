# quorate-source: src/hardware,build/hardware-updates.sh,docs/decisions/hardware.md,rpms/LICENSE
# Quorate hardware support (H1): USB4/Thunderbolt authorization (installed system, initramfs, installer), no sleep in
# the installer and on servers, the AMD APU USB-after-sleep fix (Strix Halo / Gorgon Halo, kernel bug 221073), and
# the hardware report. Installed on every edition and in both installers (lorax --installpkgs). Its installer-runtime
# files are also in /usr/share/quorate/installer-updates/ as a root overlay (made by build/hardware-updates.sh): the
# Master copies that into every entry's updates image, so installers built before this package get them too.
# docs/decisions/hardware.md.
# Fedora's build hardlinks identical files (brp linkdupes); the overlay's copies sit on another file system in the
# installer image (rpmlint: hardlink-across-partition), so keep them as files.
%undefine __brp_linkdupes

Name:           quorate-hardware
Version:        2.0.0
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate hardware support (USB4, sleep, USB after resume, hardware report)
License:        MIT
BuildArch:      noarch
Source0:        quorate-hardware-src.tar

BuildRequires:  systemd-rpm-macros
BuildRequires:  python3
Requires:       python3
Requires:       systemd
Requires:       systemd-udev
Requires:       pciutils
Requires:       usbutils
Recommends:     bolt

%description
Hardware support for every Quorate edition and its installer: USB4 and
Thunderbolt devices are authorized as the edition's policy says (every device
on Quorate Server and Desktop; on the DOD editions only with DMA protection by
the IOMMU), also in the initramfs so a system installed on a USB4 drive
starts; the installer and the server editions never go to sleep; on AMD Ryzen
AI Max machines the USB controller that can die after sleep is switched to
legacy interrupts and restarted after resume when needed; a hardware report
command writes what the hardware, its firmware and the last resume looked like.

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build
python3 -m py_compile src/hardware/lib/quorate_hw.py
sh -n src/hardware/lib/quorate-hw-lib.sh
sh -n src/hardware/libexec/quorate-usb4-authorize
sh -n src/hardware/libexec/quorate-hw-power
sh -n src/hardware/system-sleep/quorate-xhci
bash -n src/hardware/dracut/90quorate-usb4/module-setup.sh

%install
s=src/hardware
install -Dpm 0644 $s/conf/hardware.conf %{buildroot}%{_sysconfdir}/quorate/hardware.conf
install -Dpm 0644 $s/udev/90-quorate-usb4.rules %{buildroot}%{_udevrulesdir}/90-quorate-usb4.rules
install -d %{buildroot}%{_libexecdir}/quorate %{buildroot}%{_prefix}/lib/quorate/hardware %{buildroot}%{_sbindir}
install -pm 0755 $s/libexec/quorate-usb4-authorize $s/libexec/quorate-hw-power $s/libexec/quorate-xhci \
    $s/libexec/quorate-hw-report %{buildroot}%{_libexecdir}/quorate/
install -pm 0644 $s/lib/quorate-hw-lib.sh $s/lib/quorate_hw.py %{buildroot}%{_prefix}/lib/quorate/hardware/
ln -s ../libexec/quorate/quorate-hw-report %{buildroot}%{_sbindir}/quorate-hw-report
install -d %{buildroot}%{_unitdir}/sysinit.target.wants %{buildroot}%{_unitdir}/multi-user.target.wants
install -pm 0644 $s/systemd/*.service %{buildroot}%{_unitdir}/
# Always on where the package is (also in the installer, which applies no presets): the programs decide what to do
ln -s ../quorate-hw-power.service %{buildroot}%{_unitdir}/sysinit.target.wants/quorate-hw-power.service
ln -s ../quorate-xhci.service %{buildroot}%{_unitdir}/multi-user.target.wants/quorate-xhci.service
install -Dpm 0755 $s/system-sleep/quorate-xhci %{buildroot}%{_prefix}/lib/systemd/system-sleep/quorate-xhci
install -Dpm 0755 $s/dracut/90quorate-usb4/module-setup.sh \
    %{buildroot}%{_prefix}/lib/dracut/modules.d/90quorate-usb4/module-setup.sh
install -Dpm 0644 docs/decisions/hardware.md %{buildroot}%{_docdir}/%{name}/hardware.md
install -Dpm 0644 rpms/LICENSE %{buildroot}%{_datadir}/licenses/%{name}/LICENSE
# The installer-runtime overlay for the Master's updates images (the same files, from the same sources)
bash build/hardware-updates.sh --out %{buildroot}%{_datadir}/quorate/installer-updates >/dev/null
install -d -m 0755 %{buildroot}%{_sharedstatedir}/quorate/hardware
install -d -m 0755 %{buildroot}%{_localstatedir}/log/quorate/hardware

%post
# New udev rule: used for the next device (a USB4 device plugged in now is authorized when plugged in again)
udevadm control --reload >/dev/null 2>&1 || :
# Not in the installer's chroot of a new system (its /run is the installer's) nor in the installer image
if [ -d /run/systemd/system ] && [ ! -e /.buildstamp ] && ! systemd-detect-virt --chroot -q 2>/dev/null; then
    systemctl daemon-reload >/dev/null 2>&1 || :
    /usr/libexec/quorate/quorate-hw-power apply --reload >/dev/null 2>&1 || :
fi

%postun
if [ "$1" = 0 ]; then
    rm -f /run/systemd/logind.conf.d/90-quorate-sleep.conf /run/systemd/sleep.conf.d/90-quorate-sleep.conf
    udevadm control --reload >/dev/null 2>&1 || :
fi

%files
%license %{_datadir}/licenses/%{name}/LICENSE
%doc %{_docdir}/%{name}/hardware.md
%dir %{_sysconfdir}/quorate
%config(noreplace) %{_sysconfdir}/quorate/hardware.conf
%{_udevrulesdir}/90-quorate-usb4.rules
%dir %{_libexecdir}/quorate
%{_libexecdir}/quorate/quorate-usb4-authorize
%{_libexecdir}/quorate/quorate-hw-power
%{_libexecdir}/quorate/quorate-xhci
%{_libexecdir}/quorate/quorate-hw-report
%{_sbindir}/quorate-hw-report
%dir %{_prefix}/lib/quorate
%{_prefix}/lib/quorate/hardware/
%{_unitdir}/quorate-hw-power.service
%{_unitdir}/quorate-xhci.service
%{_unitdir}/quorate-xhci-recheck.service
%{_unitdir}/sysinit.target.wants/quorate-hw-power.service
%{_unitdir}/multi-user.target.wants/quorate-xhci.service
%{_prefix}/lib/systemd/system-sleep/quorate-xhci
%{_prefix}/lib/dracut/modules.d/90quorate-usb4/
%dir %{_datadir}/quorate
%{_datadir}/quorate/installer-updates/
%dir %{_sharedstatedir}/quorate
%dir %{_sharedstatedir}/quorate/hardware
%dir %{_localstatedir}/log/quorate
%dir %{_localstatedir}/log/quorate/hardware

%changelog
* Thu Nov 26 2026 Quorate <quorate@localhost> - 2.0.0-1
- USB4/Thunderbolt authorization, sleep policy, AMD APU USB fix after resume, hardware report (wave 4, H1)
