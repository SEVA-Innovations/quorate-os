# quorate-source: src/ai-worker,rpms/LICENSE
# Quorate AI worker setup (S7): the files the Control Center hands to other machines that join this Quorate as AI
# workers (Linux: shell + Python agent; Windows: PowerShell + a double-click launcher). The ai-devices module puts
# this Quorate's address and certificate fingerprint into copies of them; nothing here runs on the Quorate itself.
Name:           quorate-ai-worker
Version:        2.0.0
Release:        %{?quorate_release}%{!?quorate_release:1}%{?dist}
Summary:        Quorate AI worker setup files for Linux and Windows machines
License:        MIT
BuildArch:      noarch
Source0:        quorate-ai-worker-src.tar

%description
The setup an AI worker device runs to scan its GPU/NPU, install drivers and an
AI runtime (Lemonade, llama.cpp or vLLM) and join a Quorate with a one-time
join code. The Quorate's ai-devices module serves personalized copies.

%prep
%setup -q -c -T
tar -xf %{SOURCE0}

%build

%install
src=$(find . -type d -path '*src/ai-worker' | head -n 1)
install -d %{buildroot}%{_datadir}/quorate/ai-worker/linux %{buildroot}%{_datadir}/quorate/ai-worker/windows
install -m 0755 "$src"/linux/quorate-ai-worker.sh %{buildroot}%{_datadir}/quorate/ai-worker/linux/
install -m 0644 "$src"/linux/quorate_ai_worker.py %{buildroot}%{_datadir}/quorate/ai-worker/linux/
install -m 0644 "$src"/windows/quorate-ai-worker.ps1 "$src"/windows/quorate-ai-worker.cmd %{buildroot}%{_datadir}/quorate/ai-worker/windows/

%files
%dir %{_datadir}/quorate/ai-worker
%{_datadir}/quorate/ai-worker/linux/
%{_datadir}/quorate/ai-worker/windows/

%changelog
* Thu Nov 26 2026 Quorate <quorate@localhost> - 2.0.0-1
- AI worker setup for Linux and Windows (wave 2)
