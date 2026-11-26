# Build decisions (A2)

Owner: A2 (build system). Covers `build.sh`, `build/`, `editions/`, `kickstart/`, `rpms/quorate-release.spec`,
`rpms/quorate-os.spec`, `src/release/` (the release package's sources), `VERSION`. Research date: 26 Nov 2026.

> **Wave 3 (I2), 26 Nov 2026**: the EL base is **AlmaLinux 10** for both DOD editions (Jim, 25 Nov; `el.major: 10`
> in `editions/bases.yaml`); EL 9 stays a one-line switch. Section 1 is the wave-1 research behind the choice of
> vendor; section 9 lists what wave 3 changed in the build. Release testing (boots, the live test): 
> `docs/decisions/release-testing.md`.

## 1. The EL base: AlmaLinux OS 9 (wave-1 research; now AlmaLinux 10)

**Decision: AlmaLinux OS, major version 9**, for both DOD editions. Rocky Linux is a one-line switch
(`el.vendor: rocky` in `editions/bases.yaml`), and so is EL 10 (`el.major: 10`). Both switches are tested
(`tests/test_build_editions.py`).

### FIPS 140-3 certificates that are active now (CMVP, checked 26 Nov 2026)

| Module | AlmaLinux 9 (TuxCare) | Rocky Linux 9 (CIQ) |
|---|---|---|
| Kernel crypto API | [#5441](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5441) (9.2, sunset 2029-08-01), [#5374](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5374) (9.6, "TuxCare Kernel Crypto API", 2031-07-06) | [#5452](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5452) (2031-07-28), [#5113](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5113) |
| OpenSSL provider | [#5482](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5482) (9.2; replaced #4823, now Historical), [#5373](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5373) (9.6) | [#5116](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5116) |
| NSS | [#5031](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5031), [#5413](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5413) (9.6) | [#5601](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5601), [#5337](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5337) (8 and 9) |
| GnuTLS | [#5049](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5049), [#5317](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5317) (9.6) | [#5496](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5496), #5350 (8 and 9) |
| libgcrypt | [#5060](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5060) | [#5117](https://csrc.nist.gov/projects/cryptographic-module-validation-program/certificate/5117) (8 and 9) |

* **Nobody has an active certificate for an EL 10 rebuild.** The CMVP "Implementation Under Test" list has
  "Rocky Linux from CIQ (RLC) 10" kernel, OpenSSL, NSS and GnuTLS modules since 2026-09-06 (CIQ's commercial
  build); nothing for AlmaLinux 10 is on the in-process lists. 140-3 queues run well over a year per module.
* **How the validated binaries are obtained.** AlmaLinux: TuxCare's community FIPS repository
  (`repo.tuxcare.com/fips/9.6/`, x86_64 and aarch64) carries the certified kernel `5.14.0-570.21.1.el9_6.tuxcare.1`
  and OpenSSL `3.2.2-6.el9_6.1.tuxcare.6` (plus the matching signed shim/GRUB) under TuxCare's Community EULA, no
  key needed ([TuxCare docs](https://docs.tuxcare.com/enterprise-support-for-almalinux/fips/),
  [almalinux.org/security/fips-certification](https://almalinux.org/security/fips-certification/)); commercial
  support and FIPS-compliant patches are TuxCare ESU (paid). TuxCare documents the same packages for Rocky Linux 9.6.
  Rocky: CIQ ships its own certified modules "exclusively to RLC Pro subscribers"
  ([CIQ docs](https://docs.ciq.com/resources/security/fips-compliance)) - nothing public to automate.
* **AlmaLinux OS 9 has its own published DISA STIG** (NIST NCP checklist 1264), and its `scap-security-guide`
  is AlmaLinux-specific (`0.1.82-2.el9_8.alma.5`): useful for S4's SCAP work.

That is why AlmaLinux: the only community EL whose certified modules a small defence contractor can install
without a subscription, and with its own STIG. Rocky stays a drop-in (same build, one line) for customers with
an RLC Pro subscription.

### "Validated" versus "FIPS mode" (be honest about it)

`el.fips_modules` in `bases.yaml` (or `QUORATE_EL_FIPS_MODULES`) picks one of two package streams:

| | `current` (default) | `validated` |
|---|---|---|
| Packages | AlmaLinux 9 latest (9.9 today: kernel 5.14.0-741, OpenSSL 3.5.9) | AlmaLinux **9.6** from vault.almalinux.org + TuxCare's certified kernel/OpenSSL/shim/GRUB |
| Crypto | FIPS mode (fips=1, FIPS policy), same code lineage, **not the certified binaries** | the binaries of certificates #5374/#5373 (NSS/GnuTLS/libgcrypt as shipped in 9.6) |
| Updates | normal security updates | none after 9.6 unless TuxCare ESU (paid) |
| Graphics (Strix Halo) | RHEL 9.8+ DRM backport from Linux 6.16 | DRM at most Linux 6.12 level (9.7 adds 6.13/6.14) |
| CMMC SC.L2-3.13.11 | "encryption employed but not FIPS-validated": POA&M-eligible at 3 points ([32 CFR 170.21(a)(2)(ii)](https://www.law.cornell.edu/cfr/text/32/170.21)), must be closed | meets the control with the certificate numbers as evidence |

The default build is `current`, because a frozen 9.6 without paid updates leaves known CVEs open (a CMMC problem
of its own, 3.14.1) and EPEL 9 (desktop, ntfs-3g) follows the newest 9.x. The `validated` stream is implemented
(repositories, pinned packages, `--excludepkgs` on the vendor repositories so the certified kernel/OpenSSL win)
and tested at the kickstart level; it has **not** been built or installed yet. **Open question for Jim**: which
stream the DOD images ship by default, and whether to buy TuxCare ESU so `validated` gets updates. Quorate must
say in the Control Center which one a machine runs (S4).

### The other criteria

| | AlmaLinux / Rocky 9 | AlmaLinux / Rocky 10 |
|---|---|---|
| Certified crypto now | yes (above) | no |
| KDE Plasma 6 | **no**: EPEL 9 has Plasma 5.27.12 only (checked the EPEL 9 tree) | yes: EPEL 10 has plasma-workspace 6.7.5 (`el10_3`) |
| Strix Halo gfx1151 | DRM backports to Linux 6.16 in 9.8+ ([CentOS Stream 9 MR 7322](https://gitlab.com/redhat/centos-stream/src/kernel/centos-stream-9/-/merge_requests/7322)); AMD's ROCm matrix lists gfx1151 **only on Ubuntu** (kernel 6.17 OEM / 7.0), no RHEL-family OS for any Ryzen APU ([ROCm compatibility](https://rocm.docs.amd.com/en/docs-7.14.0/compatibility/compatibility-matrix.html)) | kernel 6.12 + newer DRM backports (RHEL 10.3 adds drm_gpusvm etc.), same ROCm answer |
| XDNA 2 NPU (amdxdna, upstream 6.14) | not in the EL 9 kernel | not in RHEL 10.3's driver lists either; out-of-tree only |
| Cockpit | 366 in BaseOS (9.9), cockpit-files available | yes |
| Docker CE for RHEL | 29.10.1 for el9 x86_64 and aarch64 | same for el10 |
| aarch64 | AlmaLinux and Rocky 9 both build aarch64; TuxCare FIPS repo has aarch64 | yes |

Consequences: **DOD Desktop on EL 9 gets Plasma 5.27, not Plasma 6** (U3 must target 5.27 there, or Jim chooses
EL 10 for the desktop and gives up certified crypto on it). AI acceleration on Strix Halo under EL is best-effort
(Vulkan/RADV should work; ROCm is unsupported by AMD on any EL for APUs; no NPU).

### Trademarks (checked)

* AlmaLinux [trademark policy](https://almalinux.org/p/the-almalinux-os-trademark-usage-policy): the word mark
  may truthfully describe origin after a verb or preposition ("built from AlmaLinux OS packages"); no logos; you
  may not say the software *is* AlmaLinux or use the mark in your product name.
* Rocky Linux [trademark usage](https://rockylinux.org/trademark): no Foundation marks or look-alikes in product
  names; compatibility phrasing only ("compatible with", "for use with").
* So: `quorate-release` replaces `<vendor>-release`, `-repos`, `-gpg-keys`; `<vendor>-logos`, `-backgrounds`,
  `-indexhtml` are excluded; os-release, `/etc/redhat-release`, issue and the installer name say only "Quorate OS";
  the spec fails the build if a vendor name is left anywhere except the repo files and keys (where the packages
  come from), the rpm macros (`%almalinux`, needed by spec files) and the installer's base-product line. The EFI
  folder stays `EFI/almalinux` because the vendor's *signed* shim and GRUB live there (Secure Boot). The EULA says
  Quorate is not made or endorsed by the AlmaLinux OS Foundation, the RESF or Red Hat.
* No logos package without marks exists on EL: until U2's `quorate-logos` builds on EL, the build takes Fedora's
  `generic-logos` (noarch, GPL-2.0-only, no trademarks, signature checked against Fedora's keys).

## 2. Editions and fragments

`editions/<edition>.yaml`: `id, name, variant, family (consumer|dod), base (fedora|el), desktop (none|plasma),
arches, volid, fragments, defaults {hostname, domain}, security {selinux, fips, crypto_policy}`. A fragment entry
is a name or `{name, arch: [aarch64]}`. `editions/bases.yaml` holds the bases (release, vendor, mirrors, container).

Fragment schema (`editions/fragments/<area>.yaml`, blueprint 3.9 plus additions):

| Key | Type | Becomes |
|---|---|---|
| `area` | name = file name | - |
| `editions` | list | the fragment only applies to these (others skip it, noted) |
| `packages`, `exclude` | list* | `%packages` lines; `exclude` also removes those names (globs) from every fragment |
| `services_enable`, `services_disable` | list* | `services --enabled=/--disabled=` |
| `firewall_services` | list* | `firewall --service=` |
| `stacks` | list* | stacks whose images go on the offline image (filtered by stack.json `editions`, `arch`, `offline`) |
| `boot_args` | list* | installed system (`bootloader --append`) **and** the installer (mkksiso `-c`) |
| `installer_packages` | list* | extra packages in the installer image (lorax `--installpkgs`), e.g. its theme |
| `repos` | list* of `{name, baseurl\|metalink, gpgkey?, excludepkgs?}` | build repositories and `repo` lines; `{release} {major} {arch}` filled in |
| `kickstart_commands` | text* | extra top-level commands (the template's own are refused) |
| `kickstart_addons` | text* | whole `%addon ... %end` blocks, after `%packages` (e.g. `com_redhat_oscap`) |
| `kickstart_post`, `kickstart_post_nochroot` | text* | own `%post` (chroot) / `%post --nochroot` block, with `QUORATE_EDITION, QUORATE_FAMILY, QUORATE_BASE, QUORATE_BASE_RELEASE, QUORATE_ARCH, QUORATE_OFFLINE, QUORATE_VERSION, QUORATE_DOMAIN` exported |
| `description`, `owner`, `notes`, `x-*` | anything | ignored |

\* a plain value, or a mapping of **selectors** to values: `common`, `fedora`, `el`, `consumer`, `dod`,
`server`, `desktop`, `x86_64`, `aarch64`, `online`, `offline`, an edition id; `a+b` needs both. Unknown keys and
selectors are errors (typos). A missing fragment is an error unless `QUORATE_ALLOW_MISSING_FRAGMENTS=1`.

Fragment names the editions use: `base-fedora`, `base-el`, `core`, `server` (A2), `branding`, `desktop-consumer`
(U2), `desktop-dod` (U3), `network` (S1, also Tailscale/Headscale/IPsec), `identity` (S2), `ai` (S3), `files`,
`compliance` (S4), `cipher`, `apps` (S5), `gb10` (S6, aarch64 only).

## 3. Release packages

* One spec `rpms/quorate-release.spec` for both bases (`%if 0%{?rhel}`), **subpackages per edition**:
  `quorate-release` (common) + `quorate-release-<edition>` (identity: `/usr/lib/os-release.d/os-release-<edition>`,
  symlinked to `/usr/lib/os-release` by a Lua `%post`, and `/etc/quorate/edition`). Exactly one identity
  (`Provides/Conflicts: quorate-release-identity`, the Fedora pattern); `dnf swap` changes edition within a base.
* Fedora: as Quorate 1 (generic-release-common files, `Requires: fedora-repos(45)`), `VERSION_ID=45`,
  `ID_LIKE=fedora`, Anaconda profiles `quorate-<edition>` (base `fedora-server` / `fedora-kde`).
* EL: replaces `<vendor>-release`, `-repos`, `-gpg-keys` (Obsoletes/Conflicts; `almalinux-repos` requires
  `almalinux-release` exactly, so keeping it was not possible); Provides `system-release(releasever) = 9`,
  `redhat-release = 9.x`, `redhat-release-eula` (lorax's RHEL templates install it), `base-module(platform:el9)`;
  keeps the vendor's repo files, keys, presets and rpm macros (with `%dist_vendor Quorate OS`).
  `VERSION_ID="9.9"`, `ID_LIKE="rhel centos fedora"`, `PLATFORM_ID=platform:el9`. EL 9's Anaconda reads
  `product.d`, so `/etc/anaconda/product.d/quorate.conf` (product "Quorate OS", base product the vendor's,
  `efi_dir` the vendor's, no silently ignored packages). EPEL comes from the unmodified `epel-release` package
  (it requires `redhat-release >= 9`). Docker CE's repository and key are in `quorate-os` on both bases (Fedora
  or RHEL path), as in Quorate 1.
* `quorate-os`: the `quorate` Python package to `/usr/lib/quorate/python/quorate/` (whatever is in `src/quorate`;
  byte-compiled, and the build fails if it does not compile on the base's Python, 3.9 on EL 9), file list made from
  what is installed (new files in `src/files` need no spec change), Tailscale required only on Fedora.
* Per-spec sources (3.8a): the first line `# quorate-source: a,b` → `SOURCES/<spec>-src.tar` with those paths
  relative to the repo root (missing paths left out with a note); the build builds every `rpms/*.spec` on the
  edition's base. Extra inputs the build stages: `base-root.tar`, `quorate-docker-ce.gpg`; defines
  `quorate_version`, and on EL `el_vendor`, `el_vendor_version`, `el_anaconda_product`, `el_efi_dir`.

## 4. The build

* `build.sh --edition <id> --arch x86_64|aarch64 [--offline] [--dry-run] [--reuse-lorax] [--info]` picks the base's
  container (Fedora 45, or `docker.io/library/almalinux:9`; `QUORATE_BUILD_IMAGE` overrides) and runs
  `build/inside.sh`, which: installs the tools, writes the plan (`editions.py plan`), builds every spec, makes
  `out/repos/<base>-<arch>/quorate-repo`, checks that the package set resolves (and that no excluded/vendor
  branding and, on DOD, no Tailscale would be installed), [offline], runs lorax, then mkksiso with the kickstart,
  the repository and `-c fips=1` on DOD. Output `out/Quorate-2.0-<edition>-<arch>[-offline].iso` + `.sha256`;
  logs and the kickstart in `out/logs/`.
* **lorax on EL, not mkksiso on the vendor boot.iso**: EL 9 has lorax 34.9 with `--skip-branding` and
  `lorax-templates-rhel`; building our own installer is the only way to name it "Quorate OS" (the vendor boot.iso
  says "AlmaLinux" everywhere, which a remix may not redistribute as its own) and to put `quorate-release` and
  Quorate's `product.d` in the installer. Product "Quorate OS", version 2.0, volume id `Quorate-2-<Edition>-<arch>`
  (ISO volume ids are at most 32 characters).
* lorax output is cached per base/arch in `out/lorax-<base><release>-<arch>/` with a stamp; `--reuse-lorax` uses
  it (and adopts Quorate 1's `out/lorax`). A reused installer keeps its build's boot menu text.
* The build fetches over HTTPS only (vendor CDNs, Fedora metalinks with `protocol=https`).

## 5. Offline

`--offline` collects, per edition and architecture: every package of the install plus what Anaconda adds
(`INSTALLER_ADDS` in editions.py, per base/arch) into `out/offline-<edition>-<arch>/quorate-repo` with merged comps
(BaseOS + AppStream on EL), checks it resolves alone, and the app images of the edition's stacks for that
architecture (`skopeo --override-arch amd64|arm64`) into `quorate-images/`, through a per-arch archive cache
`out/image-cache-<arch>/` (hard links; Quorate 1's `out/offline/quorate-images` archives are reused).
`--offline --dry-run` builds the packages, resolves the whole offline package set and prints the image list
without downloading. A dry run for the other architecture needs no emulation (`dnf --forcearch`). Not built yet: EL offline (comps merge is new) and any aarch64 image.

## 6. aarch64

`--arch aarch64` selects Fedora 45 / AlmaLinux 9 aarch64 repositories, `INSTALLER_ADDS` for aarch64 (grub2-efi-aa64,
shim-aa64), `arm64` images, and runs the build in an emulated `linux/arm64` container. On this build host
emulation works after `mount -t binfmt_misc binfmt_misc /proc/sys/fs/binfmt_misc` and
`docker run --privileged --rm tonistiigi/binfmt --install arm64` (an `almalinux:9` arm64 container ran `uname -m`
→ aarch64); a full emulated lorax run is slow and was not attempted. S6: the GB10 kernel and firmware go in a
`gb10` fragment (`{name: gb10, arch: [aarch64]}` is already in every edition) and anything it needs to build in
`build/aarch64/`; `boot_args`, `repos`, `installer_packages`, `kickstart_post` cover kernel, repo and installer.

## 7. What was built and checked (26 Nov 2026, this build host: 2 CPUs, no KVM)

| Build | Result |
|---|---|
| `consumer-server` x86_64 online | `Quorate-2.0-consumer-server-x86_64.iso`, 1.35 GB; 700 packages resolve (580 MiB). Reused Quorate 1's lorax installer (`--reuse-lorax`), so its boot menu still says "Quorate OS 45"; that cache was then deleted for disk space (the next consumer build makes a fresh installer). |
| `dod-server` x86_64 online | `Quorate-2.0-dod-server-x86_64.iso`, 1.57 GB; 679 packages resolve (1.3 GB), lorax on AlmaLinux 9.9 with product "Quorate OS 2.0", dracut `fips` module in the installer, `fips=1` on every boot entry (mkksiso). |
| `dod-server` x86_64 `--offline --dry-run` | 692 packages with the installer's additions (1.3 GB), 9 app images (core, monitoring) |
| `dod-server` aarch64 `--offline --dry-run` | 671 packages (1.2 GB), same 9 images for arm64 (resolved with `dnf --forcearch`, no emulation) |

Screenshots of both installers booting in QEMU (TCG): `/opt/quorate-dev/shots/quorate2/build/`. EL 9 needs an
x86-64-v2 CPU: QEMU's default TCG model (qemu64) makes the EL installer's init exit (status 127, kernel panic);
test VMs need `-cpu max` (TCG) or `-cpu host` (KVM). The target machines are all far above v2.

Installer screens: `consumer-server-installer.png` (Fedora 45 web installer: "Welcome. Let's install Quorate OS
now.", hostname and language from the kickstart; "Quorate OS 45 (a Fedora Remix)" because of the reused installer)
and `dod-server-installer.png` (EL 9 installer: "QUORATE OS 2.0 INSTALLATION", root disabled, an administrator
required, the OSCAP "Security Profile" spoke ready for S4; the sidebar still shows Fedora generic-logos' mascot
until U2's quorate-logos; "Installation Source" errors only because the test VM had no network). Boot menus:
`*-bootmenu.png` (EL: "Install Quorate OS 2.0", every entry with fips=1).

## 8. Open questions / gaps

* Default FIPS stream (`current` vs `validated`) and TuxCare ESU - Jim.
* DOD Desktop: Plasma 5.27 on EL 9, or EL 10 with Plasma 6 and no certified crypto - Jim / U3.
* `validated` stream, EL offline, aarch64 and the desktop editions are planned and unit-tested, not yet built
  (offline and aarch64 package sets resolve: dry runs above).
* Whether every app image has an arm64 variant is not checked (skopeo fails the offline build if one is missing).
* Kdump is on by default in the EL installer (vendor default); a server fragment could turn it off.
* `quorate-os.spec` lists Quorate 1's units in `%systemd_post`; new units from A1 need adding there (presets in
  `src/release/80-quorate.preset` enable them on install anyway).

## 9. Wave 3 (I2): what changed in the build

* **One installer per edition**: `out/lorax-<base><release>-<arch>-<edition>/` (it carries `quorate-release-<edition>`:
  the installer's name "<PRETTY_NAME> installation", its Anaconda profile, and the edition's logos package).
  `--reuse-lorax` reuses only that edition's; then only the Quorate packages and the kickstart on the image change.
* **Build dependencies**: `dnf builddep` per spec from the edition's repositories (EPEL/CRB on EL) before rpmbuild.
* **rpmlint** on every RPM of every build; errors fail it. `build/rpmlint.toml` filters only dictionary words and the
  logos packages' intended duplicate pictures (EL 10's rpmlint calls that an error, Fedora's does not).
* **os-release**: `LOGO=quorate` (icon from quorate-logos), `PRETTY_NAME="Quorate <Variant> 2.0"` (Fedora: with
  "(a Fedora Remix)"). **Anaconda**: EL 10 reads `profile.d` (EL 9 `product.d`), so quorate-release ships
  `/etc/anaconda/profile.d/quorate-<edition>.conf` on both bases, matched on `os_id=quorate` + `variant_id`, with
  `custom_stylesheet = /usr/share/anaconda/pixmaps/quorate.css` (the GTK installer); the web installer reads
  quorate-logos' `webui.css` through Cockpit's branding.
* **Offline extras** (`--offline`): the AI driver pack (`build/driver-pack.sh --here` in the build container, profiles
  and NVIDIA per `x-driver-pack` in S7's fragment; NVIDIA's driver unmodified with `LICENSES/NVIDIA-LICENSE.txt`
  taken from NVIDIA's own package, also `rpms/NVIDIA-LICENSE.txt` and the text in the pack manifest; `--no-nvidia`
  leaves it out), on DOD the Bouncy Castle FIPS jars (`quorate-bcfips/`, the identity module's pinned SHA-256s),
  `$OUT/quorate-ai-pack/` when present, and `$OUT/gb10/<base>-aarch64/gb10-repo` on aarch64 when present. CIPHER's
  images: `build/cipher-images.sh` writes them into the image cache first, the offline build takes them from there.
  Files over 4 GiB: mkksiso (lorax 40) switches xorriso to ISO level 3 by itself (`CheckBigFiles`). None of the
  offline builds was run in wave 3 (disk: ~15 GB free); `--offline --dry-run` and the unit tests cover the plan.

* **What goes into an image's Quorate repository** (review R1-012): every build keeps everything it made in
  `$OUT/repos/<base><release>-<arch>/all-rpms/` (never put on an image as it is; the Master and `tests/live/run.sh`
  choose from it), and the image's `quorate-repo/` gets only the Quorate packages its edition names (the kickstart's
  `%packages` and the installer's own packages) plus the Quorate packages those require (`build/editions.py
  repo-select`; a requirement already met by a chosen package adds nothing, so only the edition's own
  `quorate-release-<edition>`). So: no other edition's identity or desktop, no debuginfo, `quorate-cipher` only on
  the DOD editions (or with `--with-cipher`); CIPHER pulled in by anything else is an error. The list is in
  `$OUT/logs/quorate-repo-<edition>-<arch>.txt`; `editions.py repo-list EDITION` prints it from the specs (rpmspec)
  without a build, and `tests/test_build_editions.py::test_each_image_repository` checks it for every edition, arch
  and online/offline. A consumer build stops while `src/cipher/kit/*.zip` exists, unless `--allow-cipher-kit`
  (CIPHER still stays off the image) or `--with-cipher` (SEVA's own images only).
