# quorate-source: src/release,rpms/LICENSE
# Quorate OS - release identity, for both bases (A2).
#   Fedora: built from Fedora's generic-release-common files, replaces fedora-release (a Fedora Remix, as Quorate 1).
#   EL:     built from the vendor's release, repos and gpg-keys files without the vendor's name and marks; replaces
#           those three packages (AlmaLinux OS or Rocky Linux: editions/bases.yaml).
# One identity subpackage per edition of the base, quorate-release-<edition>: /usr/lib/os-release (VARIANT_ID) and
# /etc/quorate/edition. Exactly one is installed; `dnf swap` moves a machine to another edition of its base.
# The build (build/inside.sh) gives: SOURCE0 quorate-release-src.tar (this line's paths, by the 3.8a convention),
# SOURCE1 base-root.tar (the base's release files), and --define quorate_version / el_* values.

%{!?quorate_version: %global quorate_version 2.0.0}
%global short_version %(echo %{quorate_version} | cut -d. -f1,2)
%if 0%{?rhel}
%{!?el_vendor: %global el_vendor almalinux}
%{!?el_vendor_version: %global el_vendor_version %{rhel}}
%{!?el_anaconda_product: %global el_anaconda_product AlmaLinux}
%{!?el_efi_dir: %global el_efi_dir %{el_vendor}}
%global base_version %{el_vendor_version}
%global base_major %{rhel}
%global el_minor %(echo %{el_vendor_version}. | cut -d. -f2)
%else
%global base_version %{fedora}
%global base_major %{fedora}
%endif

Name:           quorate-release
Version:        %{quorate_version}
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate OS release files
License:        MIT
BuildArch:      noarch
Source0:        quorate-release-src.tar
Source1:        base-root.tar

Requires:       quorate-release-identity = %{version}-%{release}
%if 0%{?rhel}
Provides:       system-release = %{el_vendor_version}
Provides:       system-release(releasever) = %{rhel}
Provides:       system-release(releasever_major) = %{rhel}
Provides:       system-release(releasever_minor) = %{el_minor}
Provides:       redhat-release = %{el_vendor_version}
Provides:       centos-release = %{el_vendor_version}
Provides:       redhat-release-eula
Provides:       base-module(platform:el%{rhel})
Obsoletes:      %{el_vendor}-release < 100
Obsoletes:      %{el_vendor}-repos < 100
Obsoletes:      %{el_vendor}-gpg-keys < 100
Conflicts:      %{el_vendor}-release %{el_vendor}-repos %{el_vendor}-gpg-keys
%else
Provides:       system-release
Provides:       system-release(%{fedora})
Provides:       system-release(releasever) = %{fedora}
Provides:       base-module(platform:f%{fedora})
Requires:       fedora-repos(%{fedora})
Requires:       redhat-systemd-presets
Conflicts:      fedora-release-common
Conflicts:      generic-release-common
Conflicts:      generic-release
%endif

%description
Release files for Quorate OS %{short_version}, which turns a machine into a
private server: Docker, Cockpit, the Quorate Control Center and the self-hosted
app stacks. On Fedora it is a Fedora Remix and is not a product of the Fedora
Project nor supported by it. On the EL base it is built from
%{?rhel:%{el_anaconda_product}}%{!?rhel:EL} packages and is not made, supported
or endorsed by the AlmaLinux OS Foundation, the Rocky Enterprise Software
Foundation or Red Hat. Install one quorate-release-<edition> package with it.

%if 0%{?rhel}
%package dod-server
Summary:        Quorate OS DOD Server identity (os-release, /etc/quorate/edition)
Requires:       quorate-release = %{version}-%{release}
Provides:       quorate-release-identity = %{version}-%{release}
Conflicts:      quorate-release-identity

%description dod-server
Makes this machine Quorate OS DOD Server (edition dod-server):
VARIANT_ID=dod-server in /etc/os-release and the edition in
/etc/quorate/edition, which Quorate Setup reads.

%package dod-desktop
Summary:        Quorate OS DOD Desktop identity (os-release, /etc/quorate/edition)
Requires:       quorate-release = %{version}-%{release}
Provides:       quorate-release-identity = %{version}-%{release}
Conflicts:      quorate-release-identity

%description dod-desktop
Makes this machine Quorate OS DOD Desktop (edition dod-desktop):
VARIANT_ID=dod-desktop in /etc/os-release and the edition in
/etc/quorate/edition, which Quorate Setup reads.

%global editions dod-server:DOD_Server dod-desktop:DOD_Desktop
%else
%package consumer-server
Summary:        Quorate OS Server identity (os-release, /etc/quorate/edition)
Requires:       quorate-release = %{version}-%{release}
Provides:       quorate-release-identity = %{version}-%{release}
Conflicts:      quorate-release-identity

%description consumer-server
Makes this machine Quorate OS Server (edition consumer-server):
VARIANT_ID=consumer-server in /etc/os-release and the edition in
/etc/quorate/edition, which Quorate Setup reads.

%package consumer-desktop
Summary:        Quorate OS Desktop identity (os-release, /etc/quorate/edition)
Requires:       quorate-release = %{version}-%{release}
Provides:       quorate-release-identity = %{version}-%{release}
Conflicts:      quorate-release-identity

%description consumer-desktop
Makes this machine Quorate OS Desktop (edition consumer-desktop):
VARIANT_ID=consumer-desktop in /etc/os-release and the edition in
/etc/quorate/edition, which Quorate Setup reads.

%global editions consumer-server:Server consumer-desktop:Desktop
%endif

%prep
%setup -q -c -T
tar -xf %{SOURCE0}
mkdir base && tar -C base -xf %{SOURCE1}

%build
fill() {  # fill <template> <edition> <variant>
  sed -e "s|@@VERSION@@|%{quorate_version}|g" -e "s|@@SHORT_VERSION@@|%{short_version}|g" \
      -e "s|@@BASE_VERSION@@|%{base_version}|g" -e "s|@@BASE_MAJOR@@|%{base_major}|g" \
      -e "s|@@EDITION@@|$2|g" -e "s|@@VARIANT@@|$3|g" \
%if 0%{?rhel}
      -e "s|@@VENDOR_PRODUCT@@|%{el_anaconda_product}|g" -e "s|@@EFI_DIR@@|%{el_efi_dir}|g" \
%endif
      "$1"
}
mkdir -p made
for ev in %{editions}; do
  ed=${ev%%%%:*}; variant=$(echo "${ev#*:}" | tr _ ' ')
%if 0%{?rhel}
  fill src/release/el/os-release "$ed" "$variant" > made/os-release-$ed
%if 0%{?rhel} >= 10
  # EL 10's installer reads profile.d (matched on the installer's os-release); EL 9's reads product.d (below).
  fill src/release/el/anaconda-profile.conf "$ed" "$variant" | sed "s|@@VENDOR_PROFILE@@|%{el_vendor}|" > made/quorate-$ed.conf
%endif
%else
  fill src/release/os-release "$ed" "$variant" > made/os-release-$ed
  case "$ed" in *desktop) profile=fedora-kde ;; *) profile=fedora-server ;; esac
  fill src/release/anaconda-profile.conf "$ed" "$variant" | sed "s|@@BASE_PROFILE@@|$profile|" > made/quorate-$ed.conf
%endif
done
fill src/release/quorate-release.txt - - > made/quorate-release.txt
fill src/release/system-release-cpe - - > made/system-release-cpe
%if 0%{?rhel}
fill src/release/el/anaconda-product.conf - - > made/anaconda-product.conf
%else
# The Fedora template names the Fedora release: it must be the one this is built for.
grep -qx 'VERSION_ID=%{fedora}' src/release/os-release || { echo "src/release/os-release is not for Fedora %{fedora}"; exit 1; }
%endif
! grep -l '@@' made/* || { echo "unfilled template values"; exit 1; }

%install
cp -a base/. %{buildroot}/
# Nothing of the base's own identity stays: Quorate's os-release, release text, issue, CPE and EULA replace it.
rm -rf %{buildroot}%{_datadir}/licenses/generic-release-common %{buildroot}%{_prefix}/lib/os-release \
       %{buildroot}%{_sysconfdir}/os-release
install -d %{buildroot}%{_prefix}/lib/os-release.d %{buildroot}%{_prefix}/lib/quorate/edition.d \
           %{buildroot}%{_sysconfdir}/quorate
for ev in %{editions}; do
  ed=${ev%%%%:*}
  install -pm 0644 made/os-release-$ed %{buildroot}%{_prefix}/lib/os-release.d/os-release-$ed
  echo "$ed" > %{buildroot}%{_prefix}/lib/quorate/edition.d/$ed
%if !0%{?rhel} || 0%{?rhel} >= 10
  install -Dpm 0644 made/quorate-$ed.conf %{buildroot}%{_sysconfdir}/anaconda/profile.d/quorate-$ed.conf
%endif
done
ln -s ../usr/lib/os-release %{buildroot}%{_sysconfdir}/os-release
touch %{buildroot}%{_prefix}/lib/os-release %{buildroot}%{_sysconfdir}/quorate/edition
install -Dpm 0644 made/system-release-cpe %{buildroot}%{_prefix}/lib/system-release-cpe
%if 0%{?rhel}
# The vendor's release text, CPE, issue, EULA and every file named after the vendor go; its presets, rpm macros
# (with the vendor's name replaced), repo files and keys stay.
find %{buildroot} -depth \( -iname '*almalinux*' -o -iname '*rocky*' \) ! -path '*/yum.repos.d/*' \
     ! -path '*/rpm-gpg/*' -exec rm -rf {} +
rm -f %{buildroot}%{_sysconfdir}/{redhat-release,system-release,system-release-cpe,issue,issue.net} \
      %{buildroot}%{_datadir}/redhat-release
sed -i -e 's|^%%dist_vendor .*|%%dist_vendor         Quorate OS|' -e 's|^%%dist_name .*|%%dist_name           Quorate OS|' \
       -e '/^%%dist_home_url/d' -e '/^%%dist_bug_report_url/d' %{buildroot}%{_prefix}/lib/rpm/macros.d/macros.dist
install -Dpm 0644 made/quorate-release.txt %{buildroot}%{_sysconfdir}/quorate-release
ln -s quorate-release %{buildroot}%{_sysconfdir}/redhat-release
ln -s quorate-release %{buildroot}%{_sysconfdir}/system-release
ln -s ../usr/lib/system-release-cpe %{buildroot}%{_sysconfdir}/system-release-cpe
install -pm 0644 src/release/issue %{buildroot}%{_sysconfdir}/issue
install -pm 0644 src/release/issue %{buildroot}%{_sysconfdir}/issue.net
install -Dpm 0644 src/release/el/EULA %{buildroot}%{_datadir}/quorate-release/EULA
ln -s quorate-release %{buildroot}%{_datadir}/redhat-release
%if 0%{?rhel} < 10
install -Dpm 0644 made/anaconda-product.conf %{buildroot}%{_sysconfdir}/anaconda/product.d/quorate.conf
%endif
grep -v '^enable tailscaled' src/release/80-quorate.preset > made/80-quorate.preset
%else
install -Dpm 0644 made/quorate-release.txt %{buildroot}%{_prefix}/lib/fedora-release
cp src/release/80-quorate.preset made/80-quorate.preset
%endif
# server behaviour (as Fedora Server)
install -Dpm 0644 made/80-quorate.preset %{buildroot}%{_prefix}/lib/systemd/system-preset/80-quorate.preset
install -Dpm 0644 src/release/90-quorate-timeouts.conf \
        %{buildroot}%{_prefix}/lib/systemd/system.conf.d/90-quorate-timeouts.conf
install -Dpm 0644 rpms/LICENSE %{buildroot}%{_datadir}/licenses/quorate-release/LICENSE
# The common package: every file but the identities.
cd %{buildroot}
find . -mindepth 1 \( -type f -o -type l \) | sed 's|^\.||' | sort \
  | grep -vE '^(/usr/lib/os-release|/etc/quorate/edition|/usr/lib/os-release\.d/.*|/usr/lib/quorate/edition\.d/.*)$' \
  > %{_builddir}/quorate-release.files
sed -i -e 's|^\(/etc/issue.*\)$|%config(noreplace) \1|' -e 's|^\(/etc/yum.repos.d/.*\)$|%config(noreplace) \1|' \
       -e 's|^\(/etc/dnf/vars/.*\)$|%config(noreplace) \1|' %{_builddir}/quorate-release.files
# The vendor's repo files name the vendor (repository names): that is where the packages come from, not branding.
! grep -rlI -iE 'almalinux|rocky' . | grep -vE '^\./etc/(yum\.repos\.d|pki/rpm-gpg)/|macros\.dist$|anaconda/product\.d/|anaconda/profile\.d/|quorate-release/EULA$' \
  || { echo "vendor names left in quorate-release"; exit 1; }

%files -f %{_builddir}/quorate-release.files
%dir %{_prefix}/lib/os-release.d
%dir %{_prefix}/lib/quorate
%dir %{_prefix}/lib/quorate/edition.d
%dir %{_sysconfdir}/quorate
%ghost %{_prefix}/lib/os-release
%ghost %{_sysconfdir}/quorate/edition

%if 0%{?rhel}
%post dod-server -p <lua>
os.remove("%{_prefix}/lib/os-release")
posix.symlink("os-release.d/os-release-dod-server", "%{_prefix}/lib/os-release")
posix.mkdir("%{_sysconfdir}/quorate")
local f = io.open("%{_sysconfdir}/quorate/edition", "w")
if f then f:write("dod-server" .. string.char(10)); f:close() end

%files dod-server
%{_prefix}/lib/os-release.d/os-release-dod-server
%{_prefix}/lib/quorate/edition.d/dod-server

%post dod-desktop -p <lua>
os.remove("%{_prefix}/lib/os-release")
posix.symlink("os-release.d/os-release-dod-desktop", "%{_prefix}/lib/os-release")
posix.mkdir("%{_sysconfdir}/quorate")
local f = io.open("%{_sysconfdir}/quorate/edition", "w")
if f then f:write("dod-desktop" .. string.char(10)); f:close() end

%files dod-desktop
%{_prefix}/lib/os-release.d/os-release-dod-desktop
%{_prefix}/lib/quorate/edition.d/dod-desktop

%else
%post consumer-server -p <lua>
os.remove("%{_prefix}/lib/os-release")
posix.symlink("os-release.d/os-release-consumer-server", "%{_prefix}/lib/os-release")
posix.mkdir("%{_sysconfdir}/quorate")
local f = io.open("%{_sysconfdir}/quorate/edition", "w")
if f then f:write("consumer-server" .. string.char(10)); f:close() end

%files consumer-server
%{_prefix}/lib/os-release.d/os-release-consumer-server
%{_prefix}/lib/quorate/edition.d/consumer-server

%post consumer-desktop -p <lua>
os.remove("%{_prefix}/lib/os-release")
posix.symlink("os-release.d/os-release-consumer-desktop", "%{_prefix}/lib/os-release")
posix.mkdir("%{_sysconfdir}/quorate")
local f = io.open("%{_sysconfdir}/quorate/edition", "w")
if f then f:write("consumer-desktop" .. string.char(10)); f:close() end

%files consumer-desktop
%{_prefix}/lib/os-release.d/os-release-consumer-desktop
%{_prefix}/lib/quorate/edition.d/consumer-desktop

%endif

%changelog
* Thu Nov 26 2026 Quorate OS <quorate@localhost> - 2.0.0-1
- Quorate 2.0: four editions on two bases; one identity subpackage per edition
* Wed Nov 25 2026 Quorate OS <quorate@localhost> - 45-1
- Quorate OS 45, a Fedora Remix
