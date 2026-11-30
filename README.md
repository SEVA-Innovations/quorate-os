# Quorate OS 45 (a Fedora Remix)

An install image that turns a fresh machine into a Quorate server: Fedora 45 Server-style base, Docker CE (not
Podman), Cockpit with a **Quorate** setup page, the self-hosted app stacks, Tailscale, NVIDIA support when there is a
card, quiet fans, and recovery by itself after hangs. Quorate OS is a Fedora Remix: it is not made or supported by
the Fedora Project.

## Build it

Quorate 2.0 has four editions on two bases (`editions/*.yaml`):

| Edition (`--edition`) | Name | Base | Image |
|---|---|---|---|
| `consumer-server` (default) | Quorate Server | Fedora 45 | `out/Quorate-2.0-consumer-server-<arch>.iso` |
| `consumer-desktop` | Quorate Desktop | Fedora 45 + KDE Plasma 6 | `out/Quorate-2.0-consumer-desktop-<arch>.iso` |
| `dod-server` | Quorate DOD Server | AlmaLinux OS 10, FIPS mode | `out/Quorate-2.0-dod-server-<arch>.iso` |
| `dod-desktop` | Quorate DOD Desktop | AlmaLinux OS 10, FIPS mode + KDE Plasma | `out/Quorate-2.0-dod-desktop-<arch>.iso` |

```sh
./build.sh                                        # consumer-server for this machine's architecture
./build.sh --edition dod-server                   # the DOD server (AlmaLinux 9 container)
./build.sh --edition consumer-server --arch aarch64 --offline
./build.sh --edition dod-desktop --offline --dry-run   # what the offline image would carry, without making it
./build.sh --edition dod-server --info            # base, build container, image name
```

| Where | Command | Notes |
|---|---|---|
| A machine of the edition's base (Fedora 45, or AlmaLinux 9 for DOD) | `sudo ./build.sh --edition …` | installs lorax, xorriso, rpm-build, createrepo_c and builds natively |
| Any Linux with Docker | `./build.sh --edition …` | builds in the base's container (`fedora:45` or `almalinux:9`, `--privileged`) |
| Any Linux with Podman | `sudo ./build.sh --edition …` | same, with Podman |

Options: `--arch x86_64|aarch64` (another architecture builds in an emulated container: qemu-user through
binfmt_misc, slow), `--offline` (below), `--dry-run` (build the Quorate packages and check that the edition's
package set resolves, but make no image), `--reuse-lorax` (keep the installer image of an earlier build of the
same base and architecture, `out/lorax-<base>-<arch>/`). Environment: `QUORATE_OUT` (default `out/`),
`QUORATE_BUILD_IMAGE`, `QUORATE_CA` (a proxy's CA certificate), `QUORATE_DOCKERHUB_MIRROR=mirror.gcr.io`,
`QUORATE_ALLOW_MISSING_FRAGMENTS=1` (build while some areas' fragments do not exist yet), `QUORATE_EL_FIPS_MODULES=validated`
(DOD: AlmaLinux 9.6 with TuxCare's FIPS 140-3 certified kernel and OpenSSL instead of the newest 9.x in FIPS mode;
see `docs/decisions/build.md`). Switching the DOD base to Rocky Linux is one line in `editions/bases.yaml`
(`el.vendor`), and so is EL 10 (`el.major`).

What goes into an edition is `editions/<edition>.yaml` plus its fragments (`editions/fragments/<area>.yaml`, one
per area); `build/editions.py` merges them into the installer kickstart (`kickstart/quorate.ks.in`;
`kickstart/quorate.ks` is a made copy of the consumer-server one to read): `python3 build/editions.py show
dod-server` prints the merged plan, `… kickstart dod-server` the kickstart. Every `rpms/*.spec` is built for the
edition's base from the paths on its first line (`# quorate-source: …`). DOD images install in FIPS mode
(`fips=1` on the installer's and the system's kernel command line, FIPS crypto policy), SELinux enforcing, without
Tailscale or the media and games apps.

About 15–25 minutes and 10 GB of free disk for an online image; it needs the internet (the base's mirrors,
download.docker.com, EPEL for DOD). The result is `out/Quorate-2.0-<edition>-<arch>.iso` (≈1.3 GB) with a
`.sha256` next to it; logs and the kickstart are in `out/logs/`. Write it to a USB stick with Fedora Media Writer,
balenaEtcher, or `sudo dd if=out/Quorate-2.0-consumer-server-x86_64.iso of=/dev/sdX bs=4M oflag=sync`.

`python3 -m pytest tests/` checks the setup, heal, fan and image-loading logic, the stack files, the editions,
kickstarts and specs without building anything;
`npm install jsdom && node tests/page_test.js` renders the Quorate page with a sample server and presses *Set up*.

### The offline installer (`--offline`)

`./build.sh --edition <id> --offline` (or with `sudo` on the base itself / with Podman) builds
`out/Quorate-2.0-<edition>-<arch>-offline.iso`: one image that installs with **no internet at all** (Quorate 1's
`QuorateOS-45-x86_64-offline.iso` was ≈7.3 GB). The numbers below are Quorate 1's consumer image; a DOD image
carries no media or games images. It carries

* every package the install puts on the server (751 RPMs, 1.1 GB: Fedora 45 with the updates of the build day,
  Docker CE, Tailscale, Cockpit, the Quorate packages) in one repository on the image, with Fedora's package groups,
  and the installer is pointed at it alone (`url --url=file:///run/install/repo/quorate-repo`);
* the app images of every stack except the game servers (23 images, 4.8 GB as zstd `docker save` archives).

The build itself needs the internet and about 30 GB of free disk; it checks that the image's repository resolves
the whole install by itself (`out/offline-resolve.log`). Docker Hub limits anonymous downloads; with
`QUORATE_DOCKERHUB_MIRROR=mirror.gcr.io` Docker Hub's images come from Google's mirror (same images, same names).
Image archives are kept per architecture in `out/image-cache-<arch>/` and shared by the editions (Quorate 1's
`out/offline/quorate-images` counts for x86_64); `QUORATE_REFRESH_IMAGES=1` fetches them again. Each image is
fetched for the target architecture, and a stack's `stack.json` can keep it off the image (`offline: false`) or
limit it to some editions or architectures. The image is over 4 GB: write it with Fedora Media Writer, balenaEtcher, Rufus (DD mode) or `dd` to a
16 GB or larger stick; copying the file onto a FAT32 stick does not work.

The offline image carries third-party software under its own licences (Plex Media Server is proprietary): it is
for installing your own servers. Do not publish it or its parts.

**Downloaded in parts.** The offline image may come as `QuorateOS-45-x86_64-offline.iso.part001`, `.part002`, …
(each at most 350 MB) with a `SHA256SUMS` file. Join them in order and check the result:

```powershell
# Windows PowerShell, in the folder with the parts
$parts = Get-ChildItem QuorateOS-45-x86_64-offline.iso.part* | Sort-Object Name
$out = [IO.File]::Create("$PWD\QuorateOS-45-x86_64-offline.iso")
foreach ($p in $parts) { $in = [IO.File]::OpenRead($p.FullName); $in.CopyTo($out); $in.Close() }
$out.Close()
(Get-FileHash .\QuorateOS-45-x86_64-offline.iso -Algorithm SHA256).Hash   # compare with SHA256SUMS
```

```sh
cat QuorateOS-45-x86_64-offline.iso.part* > QuorateOS-45-x86_64-offline.iso && sha256sum -c SHA256SUMS
```

## What the installer asks

Both images boot into Fedora 45's web-based installer (Anaconda), which greets you with "Welcome. Let's install
Quorate OS now." The **standard image** is a network install: it installs the newest Fedora 45 packages from the
mirrors plus Docker CE from Docker's repository, so the server needs a network connection during the install (wired,
or Wi-Fi in the *Network* step). The **offline image** installs everything from the USB stick and never uses the
network, cable or not; its packages are those of its build day, and the first update (Cockpit → Software updates)
brings them up to date once the server is online. The kickstart on the image presets the language (English, US), the host name (`quorate`), the
software and everything after the install. The installer asks for:

1. **Date and time**: the time zone.
2. **Installation method**: the system disk, used whole (XFS on LVM, the whole disk for the system: Docker keeps its
   images there). Do not pick the media or apps drives: they are set up later in Quorate Setup and never formatted.
3. **Storage configuration**: disk encryption — leave it off unless someone can type the passphrase at every boot.
4. **Create account**: the administrator. This account signs in to Cockpit and ssh, owns the apps' files and can use
   sudo. Root stays locked.
5. **Review and install** (about 10–20 minutes), then restart and remove the USB stick.

*Software selection* can be left as it is: the Quorate packages come from the kickstart.

## What the first start does (by itself)

* Loads the board's hardware watchdog (AMD `sp5100_tco`, Intel `iTCO_wdt`, else `softdog`), opens Cockpit, ssh and
  mDNS in the firewall, starts Docker, Cockpit, Tailscale's service, smartd and Quorate Heal.
* The console then shows: **open `https://<server address>:9090`, sign in as the administrator, choose Quorate.**
* Offline image only: the installer copied the app images to `/var/lib/quorate/images`, and **Quorate Images**
  (`quorate-images.service`) loads them into Docker in the background, one after another at low priority (a few
  minutes; `journalctl -u quorate-images` shows it). Loaded, they take about 15 GB of the system disk. Each archive is checked against its SHA-256 and deleted once
  Docker has the image, which gives the space back. *Set up* does not wait for it: before it starts a stack it loads
  that stack's images that are still waiting, and Docker then starts them without downloading anything. A damaged
  archive is dropped, and Docker downloads that image instead once the server has internet.

## Quorate Setup (Cockpit → Quorate)

Turn on *administrative access* (top right of Cockpit), then on the Quorate page:

1. **This server** – network name, time zone.
2. **Drives** – choose an apps disk for `/srv` (Linux filesystem; format it first in Cockpit → Storage) or keep apps
   on the system disk, and tick the media drives and name them. Drives are never formatted; NTFS drives from Windows
   mount as they are (`ntfs3`). They appear as `/mnt/media/<name>` and as `/data/<name>` in every app. Every mount is
   `nofail`, so an unplugged drive never stops the server starting.
3. **Apps** – Front door (Homepage, Dockge, Portainer, Dozzle, Watchtower at 4 AM) is always on; Media (Plex,
   Jellyfin, Seerr, Tdarr), Library and downloads (Sonarr, Radarr, Prowlarr, Bazarr, qBittorrent, SABnzbd),
   Monitoring (Uptime Kuma, Scrutiny, Filebrowser, Duplicati), Games (RomM, Crafty), Private DNS (AdGuard Home on
   port 53, its page on :3080) and Game servers (Valheim, Palworld, Minecraft; off by default) can be ticked.
   An optional Plex claim code links Plex to the Plex account at once.
4. **File share** – SMB share `\\<server>\media` for Windows and Mac, with its own password.
5. **Tailscale** – *Connect to Tailscale* shows a sign-in link; options to share the home network (subnet route),
   be an exit node, and Tailscale SSH.
6. **Graphics** – with an NVIDIA card, *Install the NVIDIA driver* (RPM Fusion akmod + NVIDIA's container toolkit),
   then a restart. Intel/AMD graphics are given to Plex, Jellyfin and Tdarr as `/dev/dri` automatically.
7. **Quiet fans** – a temperature curve on the motherboard fan headers (30 % until 45 °C, full speed at 75 °C, disks
   over 50 °C force full speed). Off unless ticked; stopping it hands the fans back to the BIOS.

*Set up this server* does it all and shows the progress; press it again after any change. Installed from the
offline image, *Set up* needs no internet for the apps (their images are on the server) with these exceptions,
which need the server online: the **Plex claim code** (Plex checks it with plex.tv; leave it empty offline and sign
in to Plex later), **Connect to Tailscale** (the sign-in link is Tailscale's), **Install the NVIDIA driver**
(RPM Fusion and NVIDIA's repository; the driver cannot be shipped on the image), and the **Game servers** stack
(its images are not on the image: Valheim, Palworld and Minecraft are large and off by default). Watchtower's 4 AM
updates also simply wait for the internet. It keeps a `.bak` copy of
every system file it changes, and writes only its own block in `/etc/fstab`. Files belong to the administrator and
the group `media` (gid 13000), and every app runs as that pair. App secrets (Duplicati key, RomM keys and database
passwords) are made on the server and kept in `/srv/stacks/<stack>/.env` (mode 600). The stacks live in
`/srv/stacks`, so Dockge edits them; the page links every app, and Homepage (`http://<server>:3000`) is the dashboard.

## Recovery by itself

* **Quorate Heal** (every 2 minutes): restarts Docker if it stops answering, a container unhealthy for 4 minutes or
  crashed (at most 3 times an hour each, then it leaves it and says so), tailscaled if it hangs, NetworkManager if
  the gateway is gone for 10 minutes, and remounts a drive that came back. Log: `/var/log/quorate/heal.log`, also
  on the Quorate page.
* **Hangs**: systemd pats the hardware watchdog; no answer for 60 s and the board resets. A kernel panic or oops
  restarts the server after 10 s. Every app has `restart: unless-stopped`, Docker keeps containers running across
  its own restarts (`live-restore`).

## What is left to Jim

* **Tailscale admin console**: approve the subnet route / exit node, set the machine's key expiry, DNS (point the
  tailnet's DNS at the server if AdGuard should filter for it too) and ACLs.
* **Router**: give the server a fixed address (DHCP reservation); to use AdGuard for the house, set the router's DNS
  to the server.
* **Inside the apps** (all first-run web pages): Plex libraries (if no claim code was given, sign in at
  `http://<server>:32400/web` from the same network), Jellyfin's wizard, AdGuard Home's wizard on :3080, indexers in
  Prowlarr, download clients in Sonarr/Radarr, Seerr's link to Plex, Portainer's admin password (within 5 minutes of
  its first start, or restart it), Uptime Kuma, Duplicati's backup target, Crafty's first login (its password is in
  `/srv/appdata/crafty/config/default-creds.txt`).
* **Secure Boot with NVIDIA**: enrol the driver key once on the server's own screen (*Enroll MOK*), or turn Secure
  Boot off.
* **OS updates**: Cockpit → Software updates (turn on automatic updates there if wanted). Containers update
  themselves at 4 AM (Watchtower).
* **Moving an existing server**: copy its `/srv/appdata` onto the new apps disk before pressing *Set up*, so every
  app keeps its settings.

## What is in the image and what is fetched

| Part | Standard image | Offline image | Fetched later |
|---|---|---|---|
| Fedora 45 packages, Anaconda, generic-logos | installer runtime only (the system comes from Fedora mirrors) | all of them (`/quorate-repo`) | updates, from Fedora |
| quorate-release, quorate-os (this kit, MIT) | yes (`/quorate-repo`) | yes | – |
| Docker CE (Apache-2.0) | – (download.docker.com during the install) | yes | updates, from Docker |
| Tailscale (BSD-3, packaged by Fedora) | – (Fedora, during the install) | yes | sign-in at *Set up* |
| NVIDIA driver (proprietary, RPM Fusion nonfree) | **no** | **no** | on request, built for the server's kernel |
| App container images (Plex is proprietary) | **no** (pulled on *Set up*) | yes, except the game servers (`/quorate-images`) | game servers on *Set up*; Watchtower updates |

No accounts, passwords, auth keys or personal paths are on the image: the administrator is made in the installer,
everything else is entered on the Quorate page or generated on the server.

## Layout of this kit

```
build.sh               build entry: --edition, --arch, --offline, --dry-run (natively on the base, or in its container)
build/inside.sh        the build: plan -> every rpms/*.spec -> local repo -> dependency check -> [offline: full repo
                       + app images] -> lorax boot.iso -> mkksiso
build/editions.py      merges editions/<edition>.yaml and its fragments: kickstart, repositories, package set, stacks
build/offline-ks.py    the offline kickstart: the network sources replaced by the image's own repository
build/offline-images.py  the app images that go on an edition's offline image, per architecture
build/repos/           Fedora 45 repo file for the build tools (the edition's repositories are made by editions.py)
build/lorax-mtools.py  container-only workaround: FAT EFI image via mtools (hosts without vfat loop mounts)
editions/              the four editions, bases.yaml (Fedora 45, the EL vendor and version), fragments/ per area
kickstart/quorate.ks.in  the installer kickstart template; quorate.ks is a made copy (consumer-server) to read
docs/decisions/build.md  why AlmaLinux 9, FIPS "validated" versus "FIPS mode", the fragment schema
rpms/                  quorate-release.spec (identity per edition, presets, installer settings), quorate-os.spec
src/release/           os-release templates, presets, Anaconda profile (Fedora) and product (EL) settings
src/libexec/           quorate-setup, quorate-heal, quorate-fans, quorate-firstboot, quorate-images
src/cockpit/quorate/   the Quorate page in Cockpit
src/stacks/            the Docker Compose stacks (copied to /srv/stacks on Set up)
src/files/             systemd units, watchdog/panic, firewall service, Docker daemon.json, repo file
tests/                 pytest for the setup/heal/fan decisions and the stacks; page_test.js for the page
```

Branding follows Fedora's Remix rules: `fedora-release`, `fedora-logos` and the release notes are replaced by
`quorate-release` (built from Fedora's generic-release files) and `generic-logos`; the name is always
"Quorate OS (a Fedora Remix)". On the EL base, `quorate-release` replaces the vendor's release, repos and gpg-keys
packages and the vendor's logos are left out (AlmaLinux and Rocky Linux trademark policies); the system calls
itself "Quorate OS" only.
