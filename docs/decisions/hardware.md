# Hardware support (H1, wave 4): USB4 devices, sleep, the AMD USB-after-sleep fix, firmware and display drivers

Owner: H1. Research date: 26 Nov 2026. Nothing here ran on a real machine (blueprint 4.6): it was built and checked
in AlmaLinux 10.3 and Fedora 45 containers and with fake `/sys` trees; section 9 says what only hardware can prove.

| Path | What |
|---|---|
| `rpms/quorate-hardware.spec` | noarch package `quorate-hardware`, every edition and both installers |
| `src/hardware/udev/90-quorate-usb4.rules`, `libexec/quorate-usb4-authorize`, `lib/quorate-hw-lib.sh` | USB4/Thunderbolt authorization (POSIX sh: also in the initramfs and the installer) |
| `src/hardware/dracut/90quorate-usb4/` | dracut module: the same rule, helper and settings in every initramfs |
| `src/hardware/libexec/quorate-hw-power`, `systemd/quorate-hw-power.service` | sleep policy, written to `/run` before systemd-logind starts |
| `src/hardware/lib/quorate_hw.py`, `libexec/quorate-xhci`, `systemd/quorate-xhci*.service`, `system-sleep/quorate-xhci` | the AMD APU USB-after-sleep fix |
| `src/hardware/libexec/quorate-hw-report` (`quorate-hw-report` in the PATH) | the hardware report |
| `src/hardware/conf/hardware.conf` | `/etc/quorate/hardware.conf`: `USB4_AUTHORIZE`, `USB4_ALLOW`, `SLEEP`, `XHCI_RESUME_FIX` |
| `src/quorate/modules/hardware.py` | setup module `hardware` (Control Center: Setup > Advanced > *Sleep and USB devices*, with a *Make a hardware report* button) |
| `editions/fragments/hardware.yaml` | the package, `bolt`, firmware and display packages; `installer_packages: quorate-hardware` (lorax `--installpkgs`) |
| `build/hardware-updates.sh` | the installer-runtime files as a tree (and `--img`) for the Master's updates images |
| `tests/test_hardware_*.py`, `tests/hwtools.py` | tests (fake Strix Halo `/sys`, both shells' policies, the module, the package) |

## 1. What Jim found, and what Quorate does now

| Found on the 495 (Strix Halo family) | Cause | Now |
|---|---|---|
| DOD Desktop (EL 10, 6.12.0-264): keyboard, mouse, USB drives gone after suspend | kernel.org bug 221073: the APU's own xHCI races the GPU's long resume and gets no interrupts; fixed in amdgpu only from Linux 7.3 | affected controllers on legacy interrupts (INTx) at start; a controller that dies is restarted after resume (§5) |
| USB4 NVMe enclosure not offered by either installer | nothing authorizes the device's PCIe tunnel (no bolt in the installers, servers, initramfs) | udev rule + helper on the installed system, in its initramfs and in both installers (§2, §3) |
| Installers suspend on lid close / suspend key; stage2 then fails with I/O errors | the runtimes' logind settings only set `ReserveVT=2` | the installer never sleeps; the server editions never sleep; desktops keep suspend (§4) |
| "All drivers and device detection from the start, display drivers on both desktops" | firmware/drivers came only through `linux-firmware`'s weak dependencies | named in the fragment, per base and architecture, resolved against the real repositories (§7) |

## 2. USB4 and Thunderbolt devices

**Why devices stayed invisible.** On AMD USB4 hosts Linux runs the software connection manager with security level
`user`: display and USB 3 tunnels come up by themselves, a PCIe tunnel (NVMe enclosure, dock with PCIe devices) only
after someone writes `1` to the device's `authorized` attribute. On a desktop bolt does that for enrolled devices
(and the desktop asks for new ones); the installers, the servers and the initramfs have nothing that does it. And the
connection manager resets the host router when it starts (`thunderbolt.host_reset`, default true: present in both
kernels' `modinfo`), so the tunnel the firmware booted from is torn down and comes back unauthorized.
Checked: EL 10's kernel has `CONFIG_USB4=y` (built in), Fedora 45's 7.3.4 `CONFIG_USB4=m` (`thunderbolt.ko` in
kernel-modules-core); neither has `CONFIG_PM_ADVANCED_DEBUG`.

**The policy** (`USB4_AUTHORIZE`, Jim's brief):

| Where | `auto` means | Without DMA protection |
|---|---|---|
| Quorate Server / Desktop, the Fedora installer | `all`: every device is authorized when plugged in | authorized |
| DOD Server / Desktop, the EL installer | `protected`: authorized when the USB4 domain reports `iommu_dma_protection=1` (the IOMMU keeps the device away from memory it was not given) | **not** authorized; the journal (`journalctl -t quorate-usb4`) says why and exactly how: `sudo boltctl authorize <id>`, or `echo 1 \| sudo tee /sys/bus/thunderbolt/devices/<dev>/authorized`, or add the id to `USB4_ALLOW`; and that the firmware's IOMMU / Kernel DMA Protection setting turns protection on |
| `manual` (any edition, by choice) | never by itself | waits for an administrator |

`USB4_ALLOW` lists device ids (`unique_id`) authorized whatever the policy (e.g. the USB4 drive a DOD system starts
from on a machine without DMA protection; rebuild the initramfs after changing it: `sudo dracut -f`, which the
Control Center's Apply does). Security levels `none`, `dponly`, `usbonly`, `nopcie` need nothing; `secure` is handled
like `user` (writing `1` approves without a key). In the installer the **base** decides (the Master's installers
carry a Server edition's identity); on an installed system the **edition** (`/etc/quorate/edition`), else the base.
The shell side (udev, initramfs, installer) and the Python side (report, Control Center) implement the same rules;
a test runs both over 100 combinations.

**bolt keeps working**: `bolt` is now on every edition (`boltctl`; the Desktop also has `plasma-thunderbolt` from
`@kde-desktop`). bolt sees a device the rule authorized as authorized (if both write, the second write fails
harmlessly and is logged as "authorized meanwhile"). The rule only acts on `add` with `authorized == 0`.

**DOD compliance.** USBGuard does not see PCIe-tunnelled devices, so a USB4 NVMe drive is removable media outside
USBGuard's control. The `hardware` module reports this through the compliance `controls` contract on DOD machines
that have a USB4 domain: 3.8.7 and 3.8.8 are **partial** with `protected` (the default), **met** with `manual`,
**not met** with `all`; none on machines without USB4. Partial costs no points (the matrix scores `not_met` only);
3.8.7 is a 1-point requirement (POA&M-eligible), 3.8.8 a 3-point one (not POA&M-eligible): an organisation that
bans removable storage sets USB4 to *Only when an administrator allows it*. Recorded in compliance.md (H1 note).

## 3. Starting from a USB4 NVMe enclosure (initramfs)

`90quorate-usb4` is in **every** initramfs (check() returns 0, host-only images too: a Quorate disk moved into a
USB4 enclosure later still starts; the cost is a rule, two small scripts and, on Fedora, `thunderbolt.ko`). It
installs the rule, `quorate-usb4-authorize`, `quorate-hw-lib.sh`, `/etc/quorate/hardware.conf` and
`/etc/quorate/edition`, and `instmods thunderbolt` (Fedora: the module goes in; EL: built in, instmods skips it
without an error). Checked with dracut 107 (EL 10.3, kernel 6.12.0-264.20.1) and dracut 111 (Fedora 45, 7.3.4):
images built, contents listed with `lsinitrd`, and the helper run inside the unpacked Fedora initramfs (its bash,
no other tools) authorizing a fake device under both policies. The installer builds the new system's initramfs
after installing the packages, so the module and the settings are in it from the first start. Nothing touches FIPS:
no `hostonly`, `fips` or `boot=` settings; the `fips` dracut module and its HMAC check stay as they are.

## 4. Sleep: the installer and the servers never sleep, desktops do

`quorate-hw-power.service` (`DefaultDependencies=no`, `Before=systemd-logind.service sysinit.target`, statically
in `sysinit.target.wants` because the installer applies no presets) runs `quorate-hw-power apply`, which writes
`/run/systemd/logind.conf.d/90-quorate-sleep.conf` (`HandleLidSwitch`, `HandleLidSwitchExternalPower`,
`HandleLidSwitchDocked`, `HandleSuspendKey`, `HandleSuspendKeyLongPress`, `HandleHibernateKey`,
`HandleHibernateKeyLongPress`, `IdleAction` = `ignore`) and `/run/systemd/sleep.conf.d/90-quorate-sleep.conf`
(`AllowSuspend`, `AllowHibernation`, `AllowSuspendThenHibernate`, `AllowHybridSleep` = `no`), or removes them.

* **Detector**: `/.buildstamp` (lorax writes it into the installer's runtime, `pylorax/__init__.py`
  `buildstamp.write(joinpaths(self.inroot, ".buildstamp"))`, and puts it in the installer's initramfs too:
  `DRACUT_DEFAULT = [..., "--install", "/.buildstamp", ...]`; checked in lorax 45.4 and 40.5.19), or `inst.stage2=`
  / `inst.repo=` on the boot line. No installed system has either. The package's own scriptlet runs inside the installer's chroot of the new system,
  whose `/run` is the installer's: there (`/run/install` and no `/.buildstamp`, or `systemd-detect-virt --chroot`)
  nothing is written, so a Desktop's install cannot lift the installer's no-sleep settings.
* **Policy** (`SLEEP`): `auto` = the installer and `consumer-server` / `dod-server` never; desktops allowed;
  `never` / `allow` override. Only `/run` is written: nothing in `/etc` changes, and the package's removal takes it
  away. The Control Center's Apply reloads logind (systemd 256+; older ones at their next start).
* Checked: every key exists in systemd 257 (EL 10.3) and 262.1 (Fedora 45); `systemd-analyze cat-config` merges both
  drop-ins; with them, `systemd-sleep suspend` and `hibernate` answer *disabled by configuration, refusing* (EL 10).
* The files are made with umask 022 (systemd warns about world-writable settings).

Not changed: the desktops' own idle-sleep (Plasma's PowerDevil), which is U2's/U3's; see §10.

## 5. AMD Ryzen AI Max: the USB controller that dies after sleep

**The bug** (kernel.org [221073](https://bugzilla.kernel.org/show_bug.cgi?id=221073), "xHCI host controller dies on
resume from s2idle on AMD Strix Halo [1022:1587]", Feb-Sep 2026; Framework Desktop, ASUS Z13, ThinkPad T14 Gen 6):
the xHCI built into the APU's GPU device (c1:00.4 next to the GPU at c1:00.0) completes its resume while the GPU is
still in its long resume; it then gets no MSI-X interrupts (the controller did the work: the events are in its
ring, `USBSTS.EINT` set, the handler never ran: Mathias Nyman, Michał Pecio), times out, "HC died", and every USB
device on it is gone until `xhci_hcd` is unbound and bound. Failure rate grows with the BIOS iGPU memory
reservation (96 GB: 3 of 4 resumes; 0.5 GB: not reproduced). 6.12 fails intermittently (~40 %), 6.18 almost always.

**Upstream**: Mario Limonciello's PCI D3cold-delay patch (the Phoronix article) was tested and **did not help**
(bug comments 50-51; his own reply on the list: the approach needs rethinking). The fix that landed is amdgpu
commit **75c8746b9d0a0** "drm/amd: Create a device link between APU display and XHCI devices" (smu_v14_0_0: the
xHCI under the GPU's root port becomes a consumer of the GPU, `DL_FLAG_STATELESS | DL_FLAG_PM_RUNTIME`, so the GPU
resumes first; Tested-by three reporters, 146-500 clean cycles; Cc stable). Checked in the real modules: Fedora
45's 7.3.4 `amdgpu.ko` has it ("D0 power state depends on"), EL 10's 6.12.0-264.20.1 does not.

**Work-arounds weighed** (all from the bug):

| Option | Evidence | Used |
|---|---|---|
| `d3cold_allowed=0` on the controller | the D3cold theory was dropped (the delay patch did not fix it); nobody tested it; can keep the SoC out of its deepest s2idle state | no |
| `xhci_hcd.quirks=0x80` (reset on resume) | "doesn't help", 58 s resumes (comment 13) | no |
| `power/control=on`, IRQ affinity to CPU0 | no effect (comments 32, 40) | no |
| MSI instead of MSI-X (kernel patch) | 300 cycles clean (comment 40) | (not possible without a kernel patch) |
| **INTx** (`xhci_hcd.quirks=0x40`) | fixes it for two reporters (comments 19/29, 44); "harmless in principle" (Pecio) | **yes, per controller** |
| device link GPU -> xHCI | the upstream fix | kernel only; Quorate detects it |
| **unbind/bind after a failure** | recovers every time (reporter, comments 0, 70) | **yes, as recovery** |
| small BIOS iGPU memory (0.5 GB) + TTM | lowers the failure rate; AMD's own advice for these APUs (ROCm "RDNA3.5 system optimization") | advice in the report and the Control Center |

**What Quorate does** (`XHCI_RESUME_FIX`, `auto`):

* **Which controllers**: an AMD xHCI (vendor 0x1022, class 0x0c0330) in the **same PCI device** as an AMD display
  function (vendor 0x1002) on an AMD family 0x1A CPU (Zen 5: Strix Point, Krackan, Strix Halo and its Gorgon Halo
  refresh) - the topology the upstream fix targets (it is in amdgpu's SMU 14.0.x code). Other xHCIs, other CPUs:
  never touched at start.
* **Kernels without the device link** (no `supplier:pci:<gpu>` link in the controller's sysfs folder: EL 10 today),
  on machines that may sleep (not the servers: their sleep policy is `never`, so there is nothing to prevent):
  at start (`quorate-xhci.service`, after udev and local file systems, before the display manager and USBGuard), the
  controller's `msi_bus` is set to 0 and the controller unbound and bound once: Linux then gives it a legacy
  interrupt (6.12 source: `msi_bus_store` sets `pdev->no_msi` "for future drivers"; `xhci_try_enable_msi` falls
  back to `legacy_irq` when `pci_alloc_irq_vectors` fails). That is `quirks=0x40` for that one controller, with no
  kernel command line change and no reboot. Skipped while a disk on that controller is mounted, swap or under
  device-mapper/RAID (switched at its next restart), and in the installer. It waits up to 10 s for amdgpu to bind
  (it makes the link when it loads) unless `nomodeset` / `amdgpu.modeset=0` / a blacklist is on the boot line.
* **Every kernel, every xHCI**: `/usr/lib/systemd/system-sleep/quorate-xhci` snapshots each controller's driver and
  devices before sleep; after resume it restarts (unbind/bind) a controller the kernel says died ("HC died",
  "not responding, assume dead", "not responding to stop endpoint command" after the pre-sleep log position), that
  lost its driver (if it had `xhci_hcd` before), or lost its root hubs; `quorate-xhci-recheck.service` looks again
  after 20 and 45 s and, for affected controllers, also restarts one that silently lost every device it had. Once per
  controller per resume; controllers held by another driver (vfio-pci) are left alone. Every restart is logged
  (`journalctl -t quorate-xhci`), kept in `/var/lib/quorate/hardware/xhci-events.json`, and a hardware report is
  written. Devices come back re-enumerated (a USB disk mounted on a dead controller was already lost).
* `on` / `recover` / `off` override; the Control Center shows the choice only where an affected controller exists.
* By hand, kernel-wide: `xhci_hcd.quirks=0x40` on the kernel command line does the same for every xHCI.

## 6. The hardware report

`sudo quorate-hw-report` (or Setup > Advanced > Sleep and USB devices > *Make a hardware report*, or automatically
after a USB controller restart) writes `/var/log/quorate/hardware/hardware-report-<host>-<time>.txt` (0600; in the
installer `/tmp/quorate-hardware/`; the newest 10 kept) and prints its path; `--stdout`, `--out DIR`. Offline, both
bases, the installer too (Python 3.9+, standard library). Contents: kernel and its command line, edition, settings;
DMI (vendor, product, board, BIOS version/date, EC; **no serial numbers or UUIDs**); CPU family/model/microcode;
GPUs with the GC IP version from `ip_discovery`, VRAM/GTT sizes and the 0.5 GB advice; `lspci -nnk`; every xHCI
(driver, root hubs, devices, IRQ mode, `msi_bus`, power state, `d3cold_allowed`, runtime PM, device links,
affected/fixed/Quorate mode) and Quorate's restarts; `lsusb -t`; USB4 domains (security, `iommu_dma_protection`,
deauthorization) and devices (authorized, boot, generation, id), Quorate's authorizations, `boltctl list`;
`/sys/power/state`, `mem_sleep`, `suspend_stats`, the sleep policy, every kernel message since the last suspend;
firmware load problems; kernel errors; the journal of Quorate's hardware services. Kernel messages come from the
journal (`journalctl -k -b`) when it has more than the kernel's ring buffer, else `/dev/kmsg`, else `dmesg`.

## 7. Firmware, display drivers, device detection (verified package sets)

Resolved with `dnf --assumeno` against the real repositories, every edition's whole plan (x86_64), with the built
`quorate-hardware` and the base's own release/logos standing in for Quorate's (26 Nov 2026):
AlmaLinux 10.3: dod-server 889 packages, dod-desktop 1540; Fedora 45: consumer-server 857, consumer-desktop 1967.

| | Fedora 45 | AlmaLinux 10.3 |
|---|---|---|
| kernel | 7.3.4-300.fc45 (`CONFIG_USB4=m`, UCSI modules) | 6.12.0-264.20.1.el10_3 (`CONFIG_USB4=y`, `CONFIG_TYPEC_UCSI=y`) |
| linux-firmware | 20261019, split; Recommends amd-gpu, amd-ucode, intel-gpu, nvidia-gpu, mt7xxx, realtek, atheros, brcmfmac, cirrus/intel audio... | 20261026 (BaseOS), split the same way; **amd-gpu-, intel-gpu-, nvidia-gpu-firmware are in AppStream** |
| fragment adds (x86_64, all editions) | amd-gpu, amd-ucode, intel-gpu, mt7xxx, realtek, iwlwifi-mvm, atheros, brcmfmac firmware; iwlwifi-mld, iwlbluetooth firmware; kernel-modules-extra | the same, without the Fedora-only names |
| desktops add | nvidia-gpu-firmware, mesa-dri-drivers, mesa-vulkan-drivers, libva, mesa-va-drivers (provided by mesa-dri-drivers in F45), alsa-sof, cirrus-audio, intel-audio firmware | the same, **no VA-API drivers exist in EL 10** (Mesa 26.1 there has no `*_drv_video.so`) |
| everywhere | quorate-hardware, bolt, usbutils, pciutils, fwupd, linux-firmware | same |
| installer runtime | lorax installs every `*-firmware` except sound/DVB/scanner ones, plus kernel-modules-extra, pciutils, usbutils | the same (`80-rhel` templates) |

* Named, not left to weak dependencies, so every image and every offline repository carries them whatever
  `install_weak_deps` says. aarch64 adds only the architecture-independent pieces: S6's gb10 fragment keeps the GB10's
  kernel, firmware and drivers.
* `kernel-modules-extra`: on Fedora it holds `xpad` (Xbox controllers), other joysticks and usbip, so it is on the
  consumer editions; on EL 10 it holds only netfilter/l2tp/CAN modules: not added.
* **Radeon 8060S / 8065S firmware**: both bases' `amd-gpu-firmware` have `amdgpu/gc_11_5_1_{imu,me,mec,mes1,mes_2,
  pfp,rlc}`, `dcn_3_5_1_dmcub`, `psp_14_0_{0,1,4,5}_{ta,toc}`, `sdma_6_1_1`, `vcn_4_0_5/4_0_6`, `vpe_6_1_1`,
  `isp_4_1_1` and the NPU's `amdnpu/17f0_*`; both kernels' `amdgpu.ko` request exactly those (modinfo). So **EL 10's
  amdgpu supports the 395's GPU (GC 11.5.1, gfx1151)** for display; compute (KFD) fixes need 6.18.4-level code (AMD's
  RDNA3.5 page), unverified on EL. Both kernels also request `gc_11_5_4_*`, which **neither** firmware package has yet.
* **The 495 (Gorgon Halo)**: a refresh of the Strix Halo die (Radeon 8065S, higher clocks, up to 192 GB); no public
  source gives its GPU IP version or PCI IDs (its NPU is AIE2 revision 9, Linux 7.4). Expected: GC 11.5.1 as the 395.
  If Jim's report shows another GC version (11.5.4 would mean missing firmware on both bases today), the fix is a
  newer `amd-gpu-firmware`. Quorate matches the machine structurally (CPU family, PCI topology), never by ID.
* **NVIDIA dGPU**: the desktops show a picture through nouveau/NVK with `nvidia-gpu-firmware` (GSP) until NVIDIA's
  driver is installed by ai-drivers (online, or from a driver pack: §8).

## 8. The Master, older installers, and the NVIDIA driver pack

* New installers carry `quorate-hardware` (`installer_packages`, so `INSTALLER_PKGS`), and every image's Quorate
  repository has it (`repo-select`). Installers built before that get the same runtime files from an updates image:
  the package ships them as a root overlay in `/usr/share/quorate/installer-updates/` (M5's interface: the Master
  copies that subtree out of the base's Quorate packages into every entry's updates image), made at build time by
  `build/hardware-updates.sh` from the same sources (`/usr/...` only, never `/lib` or `/bin`; `--out DIR` for a tree,
  `--img FILE` for a gzip'd newc cpio). The overlay holds the USB4 rule and helper, the sleep unit (with its
  `sysinit.target.wants` link) and program, the report, and the default settings; not the xHCI fix (no sleep there).
  Fedora's build would hardlink the overlay's copies to the real files (rpmlint error), so the spec turns
  `__brp_linkdupes` off. Anaconda's dracut unpacks `inst.updates=` into `/updates`, and dracut's
  `apply-live-updates.sh` copies it over the runtime root before switching to it, so the unit is there when systemd
  starts (Anaconda takes one `inst.updates=`: merge this tree with the Desktop identity tree, as M5 does).
* Firmware for the Master's updates images: `x-master-firmware` in the fragment (MediaTek and Realtek Wi-Fi/Bluetooth,
  about 40 MB): only drivers that start in stage 2 can use firmware from an updates image; amdgpu and wired NICs start
  in the installer's initramfs with the firmware that installer was built with.
* **The NVIDIA driver pack is not on the x86 Master today**: `build/master.sh` puts only the two installers, the two
  Quorate repositories, the kickstarts and the Desktop updates images on it; the pack is made only by offline
  edition builds (`inside.sh --offline`), and the ai-drivers fragment copies it only on `offline` images. Details for
  the Master builder in the project's coordination notes ("From H1").

## 9. Verified, and not verified on hardware

Verified (containers, fake `/sys`): RPM builds on AlmaLinux 10.3 and Fedora 45, rpmlint with `build/rpmlint.toml`
0 errors, installs and runs (`quorate-hw-power`, `quorate-xhci status`, `quorate-hw-report`); `udevadm verify` and
`systemd-analyze verify` clean on both; the logind/sleep keys in systemd 257 and 262.1, `systemd-sleep` refusing;
dracut images on both bases, the helper inside the Fedora initramfs; the package sets of §7; the kernel facts of
§2, §5, §7 from the real kernel and firmware RPMs; 6.12 source for `msi_bus` and the xHCI MSI fallback.

**Not verified on real hardware** (needs Jim's 395/495):
* that `msi_bus=0` + rebind puts c1:00.4 on INTx and that INTx stops the failures on 6.12 (reporters saw it on 6.19+);
  that the boot-time rebind is unnoticed (keyboard and mouse pause about a second before the sign-in screen);
* that the after-resume restart brings keyboard/mouse/drives back on EL 10 (the bug's reporters did it by hand);
* USB4: `iommu_dma_protection` on these boards, the authorization in the installers and in the initramfs with a real
  USB4 NVMe enclosure (ASM2464-class), starting from it, on both bases;
* the installers: the unit running before logind in Anaconda's runtime (from the package and from an updates image),
  lid close ignored;
* the 495's GPU IP version; display on EL 10 and Fedora 45 on both machines; NVIDIA desktops on nouveau.

## 10. For Jim to decide

* **DOD and USB4 storage**: `protected` (now: USB4 drives work where DMA protection is on; 3.8.7/3.8.8 partial) or
  `manual` (an administrator allows each device; 3.8.7/3.8.8 met, docks and drives need `boltctl`).
* **Idle sleep on the desktops**: they are servers too; Plasma's own idle timer can still suspend them while people
  use their apps. Suggest: no idle suspend on Quorate Desktop / DOD Desktop (U2/U3), manual suspend kept.
* **BIOS iGPU memory**: keep it at the minimum (0.5 GB / Auto) on the Halo boxes and let Quorate's memory tuning give
  the GPU its memory (AMD's advice; makes the USB failure rare even before Quorate's fix).
* **NVIDIA on DOD**: S7's `x-driver-pack` leaves NVIDIA out of DOD packs; Jim's 26 Nov decision covers consumer x86_64
  and GB10 only.

## Sources

kernel.org bug [221073](https://bugzilla.kernel.org/show_bug.cgi?id=221073) (comments 0-72, REST API) ·
amdgpu fix [75c8746b9d0a0](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/patch/?id=75c8746b9d0a0) ·
the D3cold patch and replies [patchew](https://patchew.org/linux/20260708152650.536604-2-mario.limonciello@amd.com/),
[Phoronix](https://www.phoronix.com/news/Linux-Delay-D3cold-Patch-Fix) ·
Linux 6.12 [pci-sysfs.c](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/plain/drivers/pci/pci-sysfs.c?h=v6.12)
(`msi_bus_store`) and [xhci-pci.c](https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git/plain/drivers/usb/host/xhci-pci.c?h=v6.12)
(`xhci_try_enable_msi`) · Thunderbolt sysfs ABI (`Documentation/admin-guide/thunderbolt.rst`,
`Documentation/ABI/testing/sysfs-bus-thunderbolt`) ·
[bolt](https://gitlab.freedesktop.org/bolt/bolt) README and `90-bolt.rules` ·
dracut-ng `modules.d/*dmsquash-live/apply-live-updates.sh`; Anaconda `dracut/anaconda-lib.sh` (`unpack_updates_img`) ·
lorax 45.4 / 40.5.19 `pylorax/__init__.py` (`.buildstamp`), `runtime-install.tmpl`, `runtime-cleanup.tmpl` ·
AMD [RDNA3.5 system optimization](https://rocm.docs.amd.com/en/latest/reference/system-optimization/rdna3-5.html) ·
[Phoronix: Gorgon Halo NPU in Linux 7.4](https://www.phoronix.com/news/AMD-Gorgon-Halo-NPU-LInux) ·
Mesa `amdgpu_asic_addr.h` · package lists: AlmaLinux 10.3 BaseOS/AppStream/CRB/EPEL 10 and Fedora 45 + updates
(`dnf repoquery`, `rpm -qpl`, `modinfo` on the downloaded kernel and firmware RPMs).
