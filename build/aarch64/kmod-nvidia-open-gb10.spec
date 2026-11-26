# EXPERIMENTAL (S6): NVIDIA's open GPU kernel modules, built for the GB10 kernel of build/aarch64/build-gb10.sh.
# Written for Quorate (not copied from Red Hat's article, which describes the same idea). Builds on EL 10 and Fedora.
#   rpmbuild -bb --define "kernel_release 6.12.0-249.gb10.0.el10.aarch64" --define "driver_version 620.70.10" \
#            --define "_disable_source_fetch 0" kmod-nvidia-open-gb10.spec
# Provides nvidia-kmod (epoch 3) like NVIDIA's kmod-nvidia-open-dkms and RPM Fusion's kmod-nvidia, so NVIDIA's
# driver packages (EL: NVIDIA's CUDA repository; Fedora: RPM Fusion) install on top at exactly this version.
%{!?driver_version: %global driver_version 620.70.10}
%{!?kernel_release: %global kernel_release %(ls /usr/src/kernels 2>/dev/null | grep -E 'gb10' | sort -V | tail -n 1)}
%global debug_package %{nil}
%global kmod_dir /lib/modules/%{kernel_release}/extra/nvidia

Name:           kmod-nvidia-open-gb10
Version:        %{driver_version}
Release:        1%{?dist}
Epoch:          3
Summary:        NVIDIA open GPU kernel modules for the NVIDIA GB10 kernel %{kernel_release}
License:        MIT OR GPL-2.0-only
URL:            https://github.com/NVIDIA/open-gpu-kernel-modules
Source0:        https://github.com/NVIDIA/open-gpu-kernel-modules/archive/refs/tags/%{driver_version}.tar.gz
ExclusiveArch:  aarch64
BuildRequires:  gcc, make, kmod, elfutils-libelf-devel
%if %{?uname_provides}%{!?uname_provides:1}
# The RHEL/Fedora kernel packaging (make dist-rpms) provides these; the kernel's own binrpm-pkg does not
# (build-gb10.sh --source nvidia passes --define "uname_provides 0").
BuildRequires:  kernel-devel-uname-r = %{kernel_release}
Requires:       kernel-uname-r = %{kernel_release}
%endif
Requires(post): kmod
Provides:       nvidia-kmod = %{epoch}:%{version}
Provides:       kmod-nvidia-open = %{epoch}:%{version}
Provides:       kmod-nvidia-latest-dkms = %{epoch}:%{version}
Conflicts:      kmod-nvidia-open-dkms, kmod-nvidia-latest-dkms, akmod-nvidia

%description
The NVIDIA open GPU kernel modules (nvidia, nvidia-modeset, nvidia-drm, nvidia-uvm, nvidia-peermem) version
%{version}, built for the NVIDIA GB10 kernel %{kernel_release}. EXPERIMENTAL: for the Quorate aarch64 installer on
DGX Spark and the other GB10 machines; NVIDIA supports GB10 on DGX OS only.

%prep
%setup -q -n open-gpu-kernel-modules-%{driver_version}

%build
make %{?_smp_mflags} modules SYSSRC=/usr/src/kernels/%{kernel_release} SYSOUT=/usr/src/kernels/%{kernel_release} \
     TARGET_ARCH=aarch64

%install
install -d %{buildroot}%{kmod_dir}
install -m 0644 kernel-open/nvidia.ko kernel-open/nvidia-modeset.ko kernel-open/nvidia-drm.ko \
     kernel-open/nvidia-uvm.ko kernel-open/nvidia-peermem.ko %{buildroot}%{kmod_dir}/
install -Dm 0644 /dev/stdin %{buildroot}/usr/lib/modprobe.d/quorate-gb10-nvidia.conf <<'EOF'
# Quorate GB10 (experimental): NVIDIA's driver, not nouveau; the display through nvidia-drm.
blacklist nouveau
options nvidia-drm modeset=1 fbdev=1
EOF
install -Dm 0644 /dev/stdin %{buildroot}/usr/lib/dracut/dracut.conf.d/60-quorate-gb10-nvidia.conf <<'EOF'
omit_drivers+=" nouveau "
EOF

%post
/sbin/depmod -a %{kernel_release} || :

%postun
/sbin/depmod -a %{kernel_release} || :

%files
%license COPYING
%dir %{kmod_dir}
%{kmod_dir}/*.ko
/usr/lib/modprobe.d/quorate-gb10-nvidia.conf
/usr/lib/dracut/dracut.conf.d/60-quorate-gb10-nvidia.conf

%changelog
* Thu Nov 26 2026 Quorate OS <quorate@localhost> - 3:620.70.10-1
- First build for the Quorate GB10 repository (experimental)
