# quorate-source: src/desktop/dod/notices,rpms/LICENSE
# The system-use notice templates (U3's texts; U6 split them out, wave 3): the DoD Notice and Consent Banner and the
# CUI system-use notice, for DOD Server and DOD Desktop alike. The compliance module carries the same texts; the
# Control Center, SDDM and the console read these files. The active notice is /etc/quorate/notice.txt.
Name:           quorate-notices
Version:        2.0.0
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate system-use notice templates (DoD Notice and Consent Banner, CUI notice)
License:        MIT
BuildArch:      noarch
Source0:        %{name}-src.tar

%description
The notice texts Quorate DOD editions show before every sign-in: the
Standard Mandatory DoD Notice and Consent Banner (word for word) and a CUI
system-use notice for an organization's own systems (NIST SP 800-171 3.1.9).

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build

%install
src=$(find . -type d -path '*desktop/dod/notices' | head -n 1)
install -d %{buildroot}%{_datadir}/quorate/notices
install -pm 0644 "$src"/*.txt %{buildroot}%{_datadir}/quorate/notices/
lic=$(find . -name LICENSE -path '*rpms/*' | head -n 1)
install -Dpm 0644 "$lic" %{buildroot}%{_datadir}/licenses/%{name}/LICENSE

%files
%license %{_datadir}/licenses/%{name}/LICENSE
%dir %{_datadir}/quorate
%{_datadir}/quorate/notices/

%changelog
* Thu Nov 26 2026 Quorate <quorate@localhost> - 2.0.0-1
- Notice templates in their own package so DOD Server has them too
