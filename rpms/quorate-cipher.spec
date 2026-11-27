# quorate-source: src/cipher
# The CIPHER kit for Quorate (owner: S5): the CIPHER release zip in src/cipher/kit/ at build time, installed to
# /usr/share/quorate/cipher/, where the cipher module finds it and installs CIPHER into /srv/cipher. The DOD editions
# install this package (editions/fragments/cipher.yaml). CIPHER is SEVA Innovations' proprietary software: this package
# is for SEVA Innovations' own images only, never publish it. The zip is not in the repository; build/cipher-images.sh
# --kit puts it in src/cipher/kit/ (docs/decisions/cipher.md). Without a kit the package holds only its README.
%global kitversion %(tar -tf %{_sourcedir}/quorate-cipher-src.tar 2>/dev/null | grep -E '^src/cipher/kit/CIPHER-[0-9][0-9.]*[.]zip$' | sed -e 's|^src/cipher/kit/CIPHER-||' -e 's|[.]zip$||' | sort -V | tail -n 1)
%if "%{kitversion}" == ""
%global pkgversion 0
%else
%global pkgversion %{kitversion}
%endif

Name:           quorate-cipher
Version:        %{pkgversion}
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        The CIPHER kit for Quorate (SEVA Innovations)
License:        LicenseRef-SEVA-Innovations-Proprietary
BuildArch:      noarch
Source0:        %{name}-src.tar
Requires:       quorate-os
Requires:       python3
Requires:       bash
Requires:       curl

%description
The CIPHER release kit (SEVA Innovations' offline audio/video capture and AI
analysis platform) that Quorate's cipher module installs into /srv/cipher and
runs with CIPHER's own scripts, behind the Quorate gateway.
%if "%{kitversion}" == ""
This build had no CIPHER kit: the package holds only a README, and the Control
Center asks for a kit.
%endif

%prep
%setup -q -c -T
tar -xf %{SOURCE0}
%if "%{kitversion}" == ""
echo "quorate-cipher: no CIPHER kit in src/cipher/kit/ - the package holds only its README (build/cipher-images.sh --kit)" >&2
%endif

%build

%install
install -d -m 0755 %{buildroot}%{_datadir}/quorate/cipher
install -m 0644 src/cipher/README.md %{buildroot}%{_datadir}/quorate/cipher/README.md
%if "%{kitversion}" != ""
install -m 0644 src/cipher/kit/CIPHER-%{kitversion}.zip %{buildroot}%{_datadir}/quorate/cipher/CIPHER-%{kitversion}.zip
%endif

%files
%dir %{_datadir}/quorate/cipher
%{_datadir}/quorate/cipher/README.md
%if "%{kitversion}" != ""
%{_datadir}/quorate/cipher/CIPHER-%{kitversion}.zip
%endif

%changelog
* Thu Nov 26 2026 Quorate <quorate@localhost> - 0.20.1-1
- The CIPHER kit for Quorate 2.0 (CIPHER 0.20.1 at the time of writing)
