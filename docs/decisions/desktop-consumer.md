# Quorate Desktop look, boot and installer branding (U2)

Owner: U2. Areas: `src/desktop/consumer/`, `src/boot/`, `rpms/quorate-desktop-consumer.spec`,
`rpms/quorate-logos.spec` (+ the generated `rpms/quorate-logos-dod.spec`), `editions/fragments/desktop-consumer.yaml`,
`editions/fragments/branding.yaml`, `tests/test_desktop_consumer.py`.

Previews (not in the repo): `/opt/quorate-dev/shots/quorate2/desktop-consumer/` - see "What was verified" for which
are real Qt renders and which are mocks.

## 1. What a person sees

| Surface | What | Where it lives |
|---|---|---|
| Desktop | Global themes **Quorate Night** (`org.quorate.desktop`, default) and **Quorate Day** (`org.quorate.desktop.light`) | `plasma/look-and-feel/` |
| Colours | `QuorateNight.colors`, `QuorateDay.colors`, generated from `src/brand/tokens.json`; every text colour ≥ 4.5:1 (tested) | `color-schemes/` |
| Plasma style | `quorate`: rounded glass panels/popups/tooltips/widget backgrounds, hairline edge, soft shadows, blur masks; follows the colour scheme (no `colors` file), contrast effect on | `plasma/desktoptheme/quorate/` |
| Panel | **Floating centred dock** (fit-to-content, translucent): Quorate launcher, pinned Control Center / Home / Files / Browser / Konsole / Settings, the Quorate status icon, tray, clock with date. Optional **status strip** (top bar: app menu, clock, status, tray) under *Add Panel* | `plasma/layout-templates/org.quorate.{dock,statusstrip}` |
| Desktop widgets | **Quorate status** (health, apps, updates, AI, "Open Control Center") and **Quorate apps** (grid of every app; icon from the icon theme or a gradient monogram) at the top right; status is also the dock icon with a coloured dot | `plasma/plasmoids/org.quorate.{status,apps}` |
| Wallpapers | **Quorate** (Day/Night follow the colour scheme), **Quorate Night**, **Quorate Day**: concentric "quorum rings" of violet/cyan light; inner ring = the mark's four arcs; seven members on an orbit, four lit (a quorum). 3840×2160, 2560×1600, 1920×1080 | `wallpapers/` (SVG source, PNG made at build) |
| Icons | **Quorate** / **Quorate Light**: Papirus Dark / Papirus with violet folders (symlinks into Papirus), launcher icons for Control Center and Home | `icons/` |
| Fonts | Inter (UI), JetBrains Mono (fixed) via kdeglobals and a fontconfig preference | `xdg/kdeglobals`, `fontconfig/` |
| Windows | Breeze decoration (centred titles, very large soft shadows, outline) in Quorate colours | `xdg/kwinrc`, `xdg/breezerc` |
| Sign-in | SDDM theme **quorate** (Qt 6): wallpaper, glass card with mark, clock, server status line, people, password with show/hide, Caps Lock warning, session picker, sleep/restart/shut down. Plain QtQuick/Controls: works without GPU | `sddm/quorate/`, `/etc/sddm.conf.d/10-quorate.conf` |
| Splash | KSplash: the mark inside the wallpaper's rings, an orbit turning, a progress line | `look-and-feel/org.quorate.desktop/contents/splash/` |
| Lock screen | Plasma's (Breeze) lock screen with the Quorate wallpaper, Plasma style and colours | `xdg/kscreenlockerrc` |
| Konsole | Profile **Quorate** (JetBrains Mono 11, margins) + **Quorate Night** colours, 90 % opacity with blur | `konsole/` |
| Firefox | `/etc/firefox/policies/policies.json`: a **Quorate** bookmarks folder (Control Center, Home, every app by its gateway name), Home as start page; telemetry, studies, Pocket/sponsored content, first-run pages off. Kept in step with the server by `quorate-desktop-sync.path` | `firefox/`, `libexec/quorate-desktop-sync`, `systemd/` |
| Launchers | "Quorate Control Center", "Quorate Home" (`quorate-open` resolves the addresses from the summary) | `applications/`, `libexec/quorate-open` |
| Files | Dolphin places "Server media" (`/mnt/media`) and "Shared folders" (`smb://localhost/`), added once per person at sign-in | `libexec/quorate-desktop-session`, `autostart/` |
| Boot | Plymouth **quorate** (two-step): mark + turning orbit on Night, matching disk-unlock prompt, plain-words update titles; **quorate-dod** for DOD | `src/boot/plymouth/`, `src/boot/art/` |
| Installer | `quorate-logos` installs Anaconda's pictures (GTK sidebar/top bar/splash, boot splash) and `webui.css` + `webui-header-logo.png` for the web installer | `src/boot/templates/`, `src/boot/art/` |
| GRUB | Opt-in theme (`quorate-grub2-theme`, `quorate-grub-theme enable|disable`) | `src/boot/grub/` |

Everything new users get comes from `/etc/xdg` and the look-and-feel layout; nobody is locked in (System Settings
changes win: KDE reads `~/.config` first).

## 2. Decisions

1. **SDDM, not Plasma Login Manager.** Fedora 44 made Plasma Login Manager the KDE default and Fedora 45's
   `@kde-desktop` group has it as mandatory. PLM cannot load custom themes (it is fixed to Breeze), so a Quorate sign-in
   needs SDDM, which Fedora still ships (`sddm`, `sddm-kcm`, `sddm-wayland-plasma`, Qt 6 greeter). The fragment
   excludes `plasma-login-manager`, `kcm-plasmalogin`, `kde-settings-plasmalogin` and enables `sddm`. Source:
   https://fedoraproject.org/wiki/Changes/PlasmaLoginManager.
2. **Defaults in `/etc/xdg`.** Fedora's `kde-settings` puts its defaults in
   `/usr/share/kde-settings/kde-profile/default/xdg`, *after* `/etc/xdg` in `XDG_CONFIG_DIRS`
   (`/etc/xdg/plasma-workspace/env/env.sh`), so our files win key by key and Fedora's other keys still apply.
   kdeglobals carries the full Night colour groups (a scheme *name* alone does not colour applications). No
   `AccentColor`: it would override the AA-checked selection colours.
3. **One Plasma style for Night and Day**: the SVGs use `ColorScheme-*` classes, so the glass takes the scheme's window
   colour. `translucent/` (66-84 % opaque) is real glass when KWin's blur is on; `widgets/` (94-97 %) without blur;
   `solid/` for "opaque panel"; `opaque/` square without shadows when there is no compositor. Breeze provides every
   SVG we do not (buttons, task indicators...), drawn in our colours.
4. **Window decoration**: Breeze (Aurorae/Klassy are not in Fedora 45 as a better option; Breeze follows the colour
   scheme's Header colours, so title bars blend into tool bars). Shadows very large, outline on, centred titles.
5. **Icons**: Papirus (`papirus-icon-theme`, `-dark`, Fedora 45) with violet folders. `papirus-folders` is not packaged,
   so the Quorate icon themes are tiny themes that inherit Papirus and symlink the 406 `folder-violet*`/`user-violet*`
   icons per theme under their plain names (`icons/papirus-violet-links.txt`, generated from the Fedora 45 file list).
6. **Fonts**: `rsms-inter-fonts` 4.1 and `jetbrains-mono-fonts` 2.304 are in Fedora 45 (not in EL base: DOD uses
   Noto). The wordmark in boot art is outlined from Inter Display SemiBold with fontTools (cached in
   `src/boot/art/wordmark-path.txt`), so builds need no fonts, matching U1's brand wordmark (Inter Display 650,
   -0.018 em).
7. **Wallpapers are drawn as SVG and rendered at RPM build time** with `rsvg-convert` (librsvg2-tools: Fedora and
   EL 9/10 AppStream). Only ~70 KB of SVG is in git instead of ~30 MB of PNG. Chrome and rsvg renders were compared and
   match; every blur uses a user-space filter region covering the whole picture (no clipped glows in any renderer).
   The default wallpaper package `Quorate` symlinks `images/` to Day and `images_dark/` to Night, so it follows the
   colour scheme.
8. **Widgets read `/run/quorate/summary.json` with Plasma's executable data engine** (`cat` of that one fixed path,
   every 15 s; `plasma5support` provides the engine). QML's `XMLHttpRequest` cannot read files in Qt 6 without an
   environment variable plasmashell does not set. No root, no network; only http(s) addresses from the summary are
   opened. Missing or broken file: the widgets say so in plain words.
9. **Dock**: Plasma 6 floating panel, `lengthMode = "fit"`, centred, translucent, height 2·⌈3.1 gridUnit/2⌉ (56 px at
   the default font). The layout is a layout template (`org.quorate.dock`), loaded by the global theme's layout and
   addable again from *Add Panel*; the optional top strip is the template `org.quorate.statusstrip`.
10. **Firefox policies are written by a root oneshot** (`quorate-desktop-sync.service`, sandboxed: read-only system
    except `/etc/firefox`, no network) triggered by a path unit on the summary file, so bookmarks follow the domain
    and the apps the person chose. The packaged default is exactly what the tool writes with no summary (tested).
11. **Dolphin places** cannot be preset system-wide (KDE writes `user-places.xbel` with absolute home paths, and a
    pre-filled file stops KDE adding its own defaults), so a per-person autostart script adds the two Quorate places
    once, after KDE has made the file; a person who removes them keeps them removed.
12. **Plymouth: two-step**, not a script theme: it handles HiDPI, the disk-unlock dialog, keyboard layout and update
    progress natively. Watermark (mark + wordmark) and throbber (36 frames of an orbit) are centred on the same point,
    so the orbit rings the mark. `keymap-render.png` is linked from the spinner theme (generated by Plymouth's build).
    The theme package sets itself as the default only over distribution defaults (bgrt, spinner, ...); Anaconda
    rebuilds the initramfs after installing packages, so the splash is there from the first boot (no `%post` dracut).
13. **GRUB theme is opt-in.** Fedora and EL boot from BLS entries with a hidden menu; a theme only shows when the menu
    does, needs `gfxterm` and a `.pf2` font made with `grub2-mkfont`, and touching `/etc/default/grub` + `grub2-mkconfig`
    on every install is risk for little gain. `quorate-grub-theme enable|disable` does it on request (backs up
    `/etc/default/grub`).
14. **quorate-logos replaces generic-logos/fedora-logos (Fedora) and almalinux-logos/rocky-logos (EL)**: same paths,
    `Provides: system-logos, redhat-logos, system-logos-icewm` at the distribution's version level (45.0 / 90.0 /
    100.0), `Conflicts` with all of them, `Obsoletes: generic-logos < 100` (Quorate 1 systems upgrade cleanly). The
    `-httpd` subpackage provides `system-logos-httpd` and `system-logos(httpd-logo-ng)` (nginx requires it).
15. **DOD variant = a second spec**, `rpms/quorate-logos-dod.spec`, generated from `quorate-logos.spec` by
    `gen_boot.py` (only the `%global variant` line differs; a test checks it). Two subpackages of one spec cannot own
    the same paths with different content, and a runtime switch would need ~60 alternatives links. DOD builds
    `quorate-logos-dod`, `-httpd` and `plymouth-theme-quorate-dod` (flat steel mark, olive core, Quorate Field colours,
    no insignia).
16. **The web installer** (anaconda-webui 90 in Fedora 45) loads Cockpit's `static/branding.css` only. Cockpit serves
    static files from the first branding folder that has them: `branding/<ID>-<VARIANT_ID>`, `<ID>`, each
    `ID_LIKE`, `default`. cockpit-ws already links `branding/{fedora,default}/anaconda-branding.css` →
    `/usr/share/anaconda/pixmaps/webui.css` and `webui-header-logo.png` → `/usr/share/anaconda/pixmaps/…`, and no
    Fedora 45 package provides those targets: `quorate-logos` does. `webui.css` sets only PatternFly 6 brand tokens,
    the header logo (dark lettering; drawn white in dark mode), the font and a 3 px gradient line. The header text is
    "<PRETTY_NAME> installation" from the installer's os-release (A2).

## 3. Packages

**quorate-desktop-consumer** (noarch, Fedora; builds on EL too): Requires plasma-workspace ≥ 6, plasma-breeze,
plasma5support, kf6-kirigami, sddm ≥ 0.21, breeze-cursor-theme, papirus-icon-theme(-dark), quorate-logos, python3,
xdg-utils, rsms-inter-fonts + jetbrains-mono-fonts (Fedora) / Noto (EL); Recommends sddm-wayland-plasma, sddm-kcm,
konsole, firefox. BuildRequires librsvg2-tools. 28 MB (the wallpapers).

**quorate-logos / quorate-logos-dod** (+ `-httpd`, `plymouth-theme-quorate(-dod)`, `quorate-grub2-theme`): noarch,
BuildRequires librsvg2-tools; build on Fedora 45 and EL 9/10 (`%{?fedora}`/`%{?rhel}` only for the provided version).

**Fragment `desktop-consumer`** (consumer-desktop): `@base-graphical @kde-desktop @fonts @hardware-support @multimedia
@desktop-accessibility @input-methods @networkmanager-submodules @printing @firefox`, sddm (+wayland-plasma, kcm,
breeze), quorate-desktop-consumer, papirus, Inter, JetBrains Mono, kde-gtk-config, xdg-desktop-portal-kde, konsole,
dolphin, kate, ark, okular, gwenview, kcalc, spectacle, elisa-player, dragon, krdc, filelight, plasma-systemmonitor,
ffmpeg-free, gstreamer1-plugins-good/-bad-free, gstreamer1-plugin-libav, mesa-va-drivers, mesa-vulkan-drivers.
Excludes: plasma-login-manager, kcm-plasmalogin, kde-settings-plasmalogin, plasma-setup (the installer makes the
account), plasma-welcome (one welcome: the Control Center), fedora-release-kde-desktop, abrt-desktop,
fedora-workstation-repositories. Enables sddm and quorate-desktop-sync.path; `xconfig --startxonboot` + graphical
target. Resolved in a Fedora 45 container (with the local RPMs): 1692 packages, ~2 GiB download, ~6 GiB installed
(that is Fedora KDE's footprint; `@fonts`, `@printing`, `@input-methods` are the easiest to trim if the offline image
must shrink).

**Fragment `branding`** (all four editions): consumer → quorate-logos, -httpd, plymouth-theme-quorate; dod →
quorate-logos-dod, -httpd, plymouth-theme-quorate-dod; common → plymouth-plugin-two-step, plymouth-theme-spinner;
fedora → rsms-inter-fonts. Excludes generic-logos(-httpd), fedora-logos(-httpd), almalinux-logos(-httpd),
rocky-logos(-httpd). `installer_packages`: the logos package (+ Inter on Fedora). `boot_args`: `rhgb quiet`.
Checked with A2's `build/editions.py show/kickstart` (in progress in A2's worktree): both fragments are accepted.

## 4. What Fedora 45 / EL provide (researched in containers, 26 Nov 2026)

* Fedora 45: plasma-workspace 6.8.3, sddm 0.21.0 (Qt 6 greeter `sddm-greeter-qt6`), plasma-login-manager 6.8.3,
  papirus-icon-theme 20250501, rsms-inter-fonts 4.1, jetbrains-mono-fonts 2.304, plymouth 26.134 (two-step, script),
  anaconda-webui 90, cockpit-ws 372, kvantum 1.1.6 (not used), no klassy/lightly.
* `generic-logos` 18.0.0 (F45) provides `generic-logos, redhat-logos, system-logos, system-logos-icewm`; conflicts
  `fedora-logos, redhat-logos, anaconda-images <= 10, redhat-artwork <= 5.0.5`. `fedora-logos` 42.0.1 provides
  `fedora-logos, gnome-logos, redhat-logos, system-logos`. `*-httpd`: `system-logos-httpd,
  system-logos(httpd-logo-ng)`; required by nginx and caddy.
* **EL logos** (Provides): Rocky 9 `rocky-logos` 90.17 and Rocky 10 100.5: `redhat-logos, rocky-logos, system-logos,
  config(rocky-logos)`, conflicts `almalinux-logos, centos-logos, oracle-logos, anaconda-images <= 10, redhat-artwork
  <= 5.0.5`; AlmaLinux 9 `almalinux-logos` 90.7 and AlmaLinux 10 100.4: `almalinux-logos, redhat-logos,
  system-logos, config(almalinux-logos)`. All have `-ipa` and `-httpd` subpackages. Files: `/etc/favicon.png`,
  `/usr/share/anaconda/pixmaps/{redhat.css,sidebar-bg,sidebar-logo,topbar-bg}.png`, `/usr/share/anaconda/boot/
  {splash.lss,syslinux-splash.png}`, `/usr/share/pixmaps/{fedora-logo*,fedora-gdm-logo,system-logo-white}.png`,
  `pixmaps/bootloader/bootlogo_{128,256}.png` (10), plymouth `charge/` and `spinner/watermark.png`, hicolor
  `fedora-logo-icon`/`start-here`. librsvg2-tools, plymouth-plugin-two-step and -script are in AppStream on 9 and 10.
  `quorate-logos` does not ship `-ipa` (FreeIPA's web UI images): if S2 installs FreeIPA on EL, the vendor's
  `-ipa` package still works alongside.

## 5. Licences

* All Quorate artwork, themes, QML and scripts here: MIT (`rpms/LICENSE`), original work.
* Inter and Inter Display (SIL OFL 1.1) and JetBrains Mono (SIL OFL 1.1): used as Fedora packages; the boot wordmark
  is an outline of Inter Display glyphs (OFL permits embedding as artwork).
* Papirus (GPL-3.0): a dependency; the Quorate icon themes contain only `index.theme` and symlinks into it.
* Breeze (decoration, cursors, Plasma style fall-back; LGPL/GPL): dependencies, not copied. Fedora's Splash.qml and
  Breeze's SDDM theme were read for the API only.

## 6. What was verified, and how

* **Real Qt 6.11 / Plasma 6.8 renders** (offscreen, software renderer, in a `fedora:45` container with libplasma,
  Kirigami, plasma5support, plasma-integration and the *packaged* files from the built RPMs): the desktop composition
  (`desktop-night.png`, `desktop-day.png`, `desktop-status-popup.png`: real Plasma style frames via KSvg, real colour
  schemes via the KDE platform theme, real Papirus/Quorate icons, the real widget views with the sample summary),
  the SDDM theme (`sddm-login.png`, Main.qml with a mocked `sddm`/`userModel`/`sessionModel`/`keyboard`), the KSplash
  (`ksplash.png`). KWin's blur is emulated (a blurred copy of the wallpaper under each glass surface); the Dolphin
  window and dock contents are drawn by the harness, not by KWin/plasmashell.
* **Summary reader**: `Summary.qml` run with Plasma's real executable engine against a present, missing and broken
  `/run/quorate/summary.json` (parsed / "not reported yet" / "could not be read").
* `qmllint` (Qt 6.11): 0 errors in every QML file; the one real bug it found (a `data` property shadowing
  `Item.data`) is fixed. Layout scripts pass `node --check`.
* **RPMs** built with rpmbuild in `fedora:45` the way A2's build tars sources; `rpmlint`: only naming/spelling and
  no-URL warnings, plus dangling-symlink warnings for the Papirus links (targets are in required packages). Installed
  in the container: quorate-logos replaces fedora-logos, the Plymouth theme becomes the default, switching to the DOD
  variant works; the desktop package's dependencies resolve.
* **Mocks only**: Plymouth screens (`plymouth-boot.png`, `plymouth-luks.png`, `plymouth-boot-dod.png`: the packaged
  PNGs composited at the theme's alignments; the passphrase prompt's wording comes from systemd/cryptsetup, not us),
  the installer (`installer-webui-mock.png`: PatternFly-like page with our tokens and header logo).
* How the renders were made: `src/desktop/consumer/tools/preview/` (harness QML + `render.sh`).
* `tests/test_desktop_consumer.py` (19 tests): generated files in sync with the tokens, WCAG AA of both schemes,
  Plasma style parts, render lists, JSON/desktop files, layout scripts, QML imports, the widgets' logic (Node), the
  Firefox sync, `quorate-open`, the Dolphin places, specs and fragments.

## 7. Gaps

* Not run on hardware or under a real plasmashell/KWin/SDDM/Plymouth: first-login layout (widget positions, dock
  size at other scales), real blur, the Breeze lock screen, Konsole, GRUB theme, the web installer. U6/I1: real
  screenshots on the 395/495.
* The global theme's `defaults` are applied by System Settings; first-login defaults come from `/etc/xdg` (both set).
* `GreeterEnvironment` in `10-quorate.conf` repeats Fedora's `QT_WAYLAND_SHELL_INTEGRATION=layer-shell` (SDDM has one
  key); if Fedora changes its value, update ours.
* Specs were built on Fedora 45 only; on EL the logos specs use only AppStream build dependencies (checked), but were
  not built there.
* No custom lock screen QML (Plasma's own, in Quorate colours): a later polish item.

## 8. Requests for other areas

* **A1 (Quorate Heal)** - `/run/quorate/summary.json` (0644) as in `src/desktop/consumer/summary.sample.json`:
  `version`, `generated`, `edition`, `edition_name`, `hostname`, `domain`, `control_center` (URL), `home` (URL of the
  Homepage dashboard), `health` (`ok|warning|error|starting|unknown`), `health_text` (plain words), `services[]`
  (`id`, `name`, `group`, `health` `ok|warning|error|starting`, `url` = gateway https URL, `icon` = icon-theme name,
  optional `icon_path` = absolute SVG/PNG, `about`), `updates` (`pending`, `security`, `reboot_required`,
  `checked`), `ai` (`state` `ready|loading|off|error`, `model`, `detail`, `text`), `classification` (DOD). Write it
  atomically (rename) so readers never see half a file. Every field is optional for the widgets.
* **A2** - lorax `--installpkgs quorate-logos` (and `rsms-inter-fonts`) instead of `generic-logos` (the fragment's
  `installer_packages`); in os-release `LOGO=quorate` (icon from quorate-logos) and a `PRETTY_NAME` per edition
  (the web installer shows "<PRETTY_NAME> installation"); in `/etc/anaconda/profile.d/quorate.conf`
  `custom_stylesheet = /usr/share/anaconda/pixmaps/quorate.css`; build every spec with `librsvg2-tools` available
  (it is a BuildRequires); `generic_logos_from_fedora` can go once quorate-logos(-dod) builds on EL.
* **U1** - put `@import url("anaconda-branding.css");` at the top of `branding/quorate*/branding.css` (it resolves to
  quorate-logos' `webui.css` in the installer and is inert elsewhere), and add the Cockpit branding package to the
  installer image if it should style the installer's login page too. The marks here are the blueprint's; the boot
  wordmark is Inter Display SemiBold, -0.018 em, as yours.
* **U3** - `quorate-logos-dod` and `plymouth-theme-quorate-dod` exist for the DOD editions (branding fragment);
  reuse `Summary.qml`/`Logic.js` from `src/desktop/consumer/plasma/plasmoids/common/` if useful.
* **S1-S5** - give each service in `stack.json` a `route` and `icon` (Papirus has plex, jellyfin, nextcloud,
  bitwarden...; others get a monogram), so the Apps widget and Firefox bookmarks are complete.
