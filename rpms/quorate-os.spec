# quorate-source: src/quorate,src/libexec,src/stacks,src/cockpit/quorate,src/files,rpms/LICENSE
# Quorate OS - the server: the setup engine (Python package `quorate`), Quorate Setup's commands, the Control
# Center (Cockpit), Quorate Heal, quiet fans, the app stacks. Builds on both bases (A2).
# The build (build/inside.sh) gives: SOURCE0 quorate-os-src.tar (this line's paths, blueprint 3.8a), SOURCE1
# quorate-docker-ce.gpg (the key of Docker's repository for this base) and --define quorate_version.
# Everything under src/files, src/libexec and src/quorate is packaged as it is, whatever files appear there.

%{!?quorate_version: %global quorate_version 2.0.0}
%global pydir %{_prefix}/lib/quorate/python

Name:           quorate-os
Version:        %{quorate_version}
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate setup engine, Control Center, Quorate Heal and the app stacks
License:        MIT
BuildArch:      noarch
Source0:        quorate-os-src.tar
Source1:        quorate-docker-ce.gpg

BuildRequires:  systemd-rpm-macros
BuildRequires:  python3
Requires:       quorate-release
Requires:       python3
Requires:       cockpit-system cockpit-ws cockpit-bridge
Requires:       docker-ce docker-ce-cli containerd.io docker-compose-plugin
Requires:       samba samba-common-tools
Requires:       firewalld
Requires:       nginx openssl
Requires:       lm_sensors smartmontools mokutil pciutils
Requires:       iproute iputils util-linux
Requires:       git-core
Requires(post): systemd
%if !0%{?rhel}
# Consumer editions (Fedora): Tailscale is Quorate 1's remote access. The DOD editions (EL) do not pull it in:
# WireGuard is not FIPS-approved, so it is only offered later, off by default (blueprint 1.1).
Requires:       tailscale
%endif

%description
Everything that makes a machine a Quorate server: the setup engine (the Python
package quorate, in /usr/lib/quorate/python), Quorate Setup's commands, the
Control Center in Cockpit, Quorate Heal, which restarts whatever stops
answering, the watchdog and panic settings that bring the server back after a
hard hang, and the Docker Compose stacks. No accounts, passwords or keys are in
this package: they are made on the server or asked for in the Control Center.

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build
%if 0%{?rhel}
# Docker's repository for RHEL instead of Fedora's (same key, same package names).
sed -i 's|download.docker.com/linux/fedora/\$releasever/|download.docker.com/linux/rhel/$releasever/|' \
    src/files/etc/yum.repos.d/docker-ce.repo
%endif
# The Python package must compile with this base's Python (EL 9: 3.9; Fedora 45: 3.14).
if [ -d src/quorate ]; then python3 -m compileall -q -f src/quorate; fi

%install
install -d %{buildroot}%{_libexecdir}/quorate %{buildroot}%{_datadir}/quorate %{buildroot}%{_datadir}/cockpit \
           %{buildroot}%{pydir} %{buildroot}%{_sysconfdir}/quorate %{buildroot}%{_sharedstatedir}/quorate \
           %{buildroot}%{_localstatedir}/log/quorate
install -pm 0755 src/libexec/* %{buildroot}%{_libexecdir}/quorate/
cp -a src/stacks %{buildroot}%{_datadir}/quorate/stacks
cp -a src/cockpit/quorate %{buildroot}%{_datadir}/cockpit/quorate
cp -a src/files/. %{buildroot}/
if [ -d src/quorate ]; then cp -a src/quorate %{buildroot}%{pydir}/quorate; fi
find %{buildroot}%{pydir} -name __pycache__ -prune -exec rm -rf {} +
# Modules that are also run as scripts (inside the AI containers) keep their execute bit.
find %{buildroot}%{pydir} -name '*.py' -exec grep -lq '^#!' {} \; -exec chmod 0755 {} \;
%if 0%{?py_byte_compile:1}
%py_byte_compile /usr/bin/python3 %{buildroot}%{pydir}
%endif
install -Dpm 0644 %{SOURCE1} %{buildroot}%{_sysconfdir}/pki/rpm-gpg/quorate-docker-ce.gpg
install -Dpm 0644 rpms/LICENSE %{buildroot}%{_datadir}/licenses/%{name}/LICENSE
# The file list: every file installed above (so new files in src/files need no spec change). Files in /etc are
# configuration the administrator may change, except the repository key.
cd %{buildroot}
find . -mindepth 1 \( -type f -o -type l \) | sed 's|^\.||' | sort | grep -v '^/usr/share/licenses/' \
  | sed -e 's|^\(/etc/.*\)$|%config(noreplace) \1|' -e 's|^%config(noreplace) \(/etc/pki/rpm-gpg/.*\)$|\1|' \
  > %{_builddir}/quorate-os.files
# ... and the folders of Quorate's own trees.
find ./usr/share/quorate ./usr/share/cockpit/quorate ./usr/libexec/quorate ./usr/lib/quorate -mindepth 1 -type d \
  | sed 's|^\.|%dir |' | grep -v '^%dir /usr/lib/quorate/python$' >> %{_builddir}/quorate-os.files

%post
%systemd_post quorate-firstboot.service quorate-heal.timer quorate-fans.service quorate-images.service quorate-update.timer
%sysctl_apply 60-quorate.conf
if [ -x /usr/bin/firewall-cmd ] && firewall-cmd --state >/dev/null 2>&1; then firewall-cmd --reload >/dev/null || :; fi

%preun
%systemd_preun quorate-firstboot.service quorate-heal.timer quorate-fans.service quorate-images.service quorate-update.timer

%postun
%systemd_postun quorate-firstboot.service quorate-heal.service quorate-fans.service quorate-images.service quorate-update.service

%files -f %{_builddir}/quorate-os.files
%license %{_datadir}/licenses/%{name}/LICENSE
%dir %{_libexecdir}/quorate
%dir %{_datadir}/quorate
%dir %{_datadir}/cockpit/quorate
%dir %{_prefix}/lib/quorate
%dir %{pydir}
%dir %{_sysconfdir}/quorate
%dir %{_sharedstatedir}/quorate
%dir %{_localstatedir}/log/quorate

%changelog
* Fri Nov 27 2026 Quorate OS <quorate@localhost> - 2.0.0-2
- quorate-update: Quorate's packages from GitHub (the packages branch) or a Quorate stick; release numbers from
  the build (quorate_release)
* Thu Nov 26 2026 Quorate OS <quorate@localhost> - 2.0.0-1
- Quorate 2.0: both bases, the quorate Python package in /usr/lib/quorate/python, generic file list
* Wed Nov 25 2026 Quorate OS <quorate@localhost> - 45.1-1
- Quorate OS 45, a Fedora Remix
