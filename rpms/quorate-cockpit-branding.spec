# quorate-source: src/cockpit/branding
# Quorate branding for Cockpit's login page (U1). Cockpit picks /usr/share/cockpit/branding/quorate-<VARIANT_ID>/
# first, then quorate/ (os-release ID=quorate), file by file; /etc/cockpit/branding/ overrides both (the compliance
# module puts the DOD classification level there as quorate-classification.css).
Name:           quorate-cockpit-branding
Version:        2.0.0
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate look for the Cockpit login page
License:        MIT AND OFL-1.1
BuildArch:      noarch
Source0:        quorate-cockpit-branding-src.tar
Requires:       cockpit-ws

%description
Logo, colors, fonts and layout for Cockpit's login page on every Quorate
edition: Quorate Night for Quorate Server and Desktop, Quorate Field with
classification strips and room for the DoD notice and consent banner for the
DOD editions. No official DoD or service insignia.

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build

%install
src=$(find . -type d -path '*cockpit/branding' | head -n 1)
install -d %{buildroot}%{_datadir}/cockpit/branding
cp -a "$src"/quorate* %{buildroot}%{_datadir}/cockpit/branding/

%files
%{_datadir}/cockpit/branding/quorate/
%{_datadir}/cockpit/branding/quorate-dod-server/
%{_datadir}/cockpit/branding/quorate-dod-desktop/

%changelog
* Thu Nov 26 2026 Quorate OS <quorate@localhost> - 2.0.0-1
- Quorate login page branding for every edition
