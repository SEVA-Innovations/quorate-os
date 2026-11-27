# Quorate 2.0 Server (consumer-server, Fedora 45, x86_64) - installer kickstart.
# Made by build/editions.py from kickstart/quorate.ks.in, editions/consumer-server.yaml and the fragments
# base-fedora, core, server, hardware, branding, network, identity, directory, ai, ai-drivers, files, cipher, apps. Edit those, not the made file.
# The installer asks only for what this file leaves out: the system disk and the administrator account (and
# optionally the language and disk encryption). Everything else is set here. No accounts, passwords, keys or
# personal paths are in this file.

graphical
lang en_US.UTF-8
keyboard --vckeymap=us --xlayouts='us'
network --bootproto=dhcp --device=link --activate --hostname=quorate
selinux --enforcing
firewall --enabled --service=ssh,cockpit,mdns
firstboot --disable
bootloader --append="rhgb quiet"
# No root password here on purpose: the installer then insists on an administrator account (Create Account), which
# uses sudo and Cockpit's administrative access. Root stays locked unless someone sets a password in the installer.

# Where the packages come from. The online image: Fedora 45 and its updates from the Fedora mirrors, Docker CE from Docker's repository, the Quorate packages from this image.
# The offline image (build.sh --offline) replaces this block with its own repository: every package, on the image.
# BEGIN sources
url --metalink=https://mirrors.fedoraproject.org/metalink?repo=fedora-45&arch=$basearch&protocol=https
repo --name=updates --metalink=https://mirrors.fedoraproject.org/metalink?repo=updates-released-f45&arch=$basearch&protocol=https
repo --name=docker-ce-stable --baseurl=https://download.docker.com/linux/fedora/45/$basearch/stable
repo --name=quorate --baseurl=file:///run/install/repo/quorate-repo
# END sources

services --enabled=sshd,cockpit.socket,docker,containerd,smartd,tuned,firewalld,quorate-firstboot,quorate-heal.timer,quorate-images,quorate-update.timer,tailscaled

%packages
@core
@standard
quorate-release
quorate-os
cockpit
cockpit-storaged
cockpit-networkmanager
cockpit-packagekit
cockpit-selinux
cockpit-files
quorate-cockpit-branding
docker-ce
docker-ce-cli
containerd.io
docker-buildx-plugin
docker-compose-plugin
nginx
openssl
samba
samba-common-tools
lm_sensors
smartmontools
nvme-cli
exfatprogs
hdparm
ntfs-3g
ntfsprogs
tuned
mokutil
pciutils
usbutils
fwupd
kernel-devel
quorate-hardware
bolt
linux-firmware
amd-gpu-firmware
amd-ucode-firmware
intel-gpu-firmware
mt7xxx-firmware
realtek-firmware
iwlwifi-mvm-firmware
atheros-firmware
brcmfmac-firmware
iwlwifi-mld-firmware
iwlbluetooth-firmware
kernel-modules-extra
quorate-logos
quorate-logos-httpd
plymouth-theme-quorate
plymouth-plugin-two-step
plymouth-theme-spinner
rsms-inter-fonts
NetworkManager
firewalld
nftables
dnsmasq
curl
iproute
tailscale
python3-cryptography
shadow-utils
util-linux
sssd
sssd-ipa
sssd-ad
sssd-tools
realmd
adcli
oddjob-mkhomedir
krb5-workstation
openldap-clients
nginx-mod-stream
sssd-winbind-idmap
freeipa-client
freeipa-client-samba
quorate-ai-worker
mesa-vulkan-drivers
vulkan-loader
acl
quorate-release-consumer-server
-podman
-podman-docker
-generic-logos
-generic-logos-httpd
-fedora-logos
-fedora-logos-httpd
-fedora-release*
-fedora-release-identity*
%end

%post --log=/root/quorate-ks-post.log
export QUORATE_EDITION=consumer-server QUORATE_FAMILY=consumer QUORATE_BASE=fedora QUORATE_BASE_RELEASE=45 QUORATE_ARCH=x86_64 QUORATE_OFFLINE=0 QUORATE_VERSION=2.0.0 QUORATE_DOMAIN=quorate.home.arpa

%end
%post --log=/root/quorate-ks-post-server.log
# from editions/fragments/server.yaml
export QUORATE_EDITION=consumer-server QUORATE_FAMILY=consumer QUORATE_BASE=fedora QUORATE_BASE_RELEASE=45 QUORATE_ARCH=x86_64 QUORATE_OFFLINE=0 QUORATE_VERSION=2.0.0 QUORATE_DOMAIN=quorate.home.arpa
# The edition and the base, for Quorate Setup (also in /etc/os-release from quorate-release-<edition>).
install -d -m 0755 /etc/quorate
[ -s /etc/quorate/edition ] || echo "$QUORATE_EDITION" > /etc/quorate/edition
# Docker CE comes from Docker's own repository; the installed system keeps using it through
# /etc/yum.repos.d/docker-ce.repo (from quorate-os) with its key in /etc/pki/rpm-gpg.
rpm --import /etc/pki/rpm-gpg/quorate-docker-ce.gpg || :
systemctl preset quorate-firstboot.service quorate-heal.timer quorate-fans.service quorate-images.service quorate-update.timer || :
%end

# The offline image carries the app images (quorate-images/ on the image): copied to the new system, where
# quorate-images.service loads them into Docker at the first start. Nothing to do on the online image.
%post --nochroot --log=/tmp/quorate-ks-images.log
src=/run/install/repo/quorate-images
dest="${ANA_INSTALL_PATH:-/mnt/sysroot}/var/lib/quorate/images"
if [ -f "$src/index.json" ]; then
  mkdir -p "$dest"
  cp -v "$src"/* "$dest"/
  chmod 700 "$dest"
  ls -l "$dest"
fi
cp /tmp/quorate-ks-images.log "${ANA_INSTALL_PATH:-/mnt/sysroot}/root/" 2>/dev/null || :
%end
