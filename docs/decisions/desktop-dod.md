# Quorate DOD Desktop (U3): decisions, research, packages, controls

Owner: U3. Area: `src/desktop/dod/`, `rpms/quorate-desktop-dod.spec`, `editions/fragments/desktop-dod.yaml`,
`tests/test_desktop_dod_*.py`. Status: wave 1. Quorate is **not accredited for classified information**; it helps
meet NIST SP 800-171 / CMMC Level 2 requirements and does not make anyone compliant by itself.

## 1. What is built

| Piece | Files | Installed as |
|---|---|---|
| Classification banner (`quorate-marking`, Qt 6 C++ + QML) | `marking/` | `/usr/libexec/quorate/quorate-marking`, user unit `quorate-marking.service`, `/etc/xdg/autostart/org.quorate.marking.desktop` (second way in), `/usr/share/applications/org.quorate.marking.desktop` (grants the lock-screen protocol) |
| Banner level: `quorate-classification show/set` | `lib/quorate_dod_desktop/marking.py` | `/etc/quorate/classification.json` (admin), `/run/quorate/marking.json` (generated) |
| Notices: DoD Notice and Consent Banner, organisation CUI notice, `quorate-notice` | `notices/`, `notice.py` | `/usr/share/quorate/notices/*.txt` (templates), `/etc/quorate/notice.txt` (active) |
| Sign-in screen "Quorate Field" (SDDM 0.21, Qt 6) with consent gate | `sddm/quorate-field/` | `/usr/share/sddm/themes/quorate-field/`, `/etc/sddm.conf.d/10-quorate-dod.conf` |
| Smart card sign-in helper `quorate-smartcard` | `smartcard.py` | `/usr/sbin/quorate-smartcard` → `/usr/libexec/quorate/` |
| Sync of admin files to every surface | `sync.py` | `quorate-dod-desktop-sync.service` + `.path` |
| Plasma look: `org.quorate.dod` / `org.quorate.dod.light`, Plasma style `quorate-field`, color schemes, wallpapers, splash | `plasma/` | `/usr/share/plasma/...`, `/usr/share/color-schemes/`, `/usr/share/wallpapers/QuorateField/` |
| Session controls and kiosk | `config/xdg/` | `/etc/xdg/{kdeglobals,kscreenlockerrc,klipperrc,PlasmaUserFeedback}` |
| DOD work set: launchers, Firefox policies, Dolphin places | `applications/`, `icons/`, `sync.py`, `places.py`, `launch.py` | `org.quorate.{cipher,controlcenter,files}.desktop`, `/etc/firefox/policies/policies.json` (generated), `quorate-dod-places` (session autostart) |
| Dev tools (not shipped) | `tools/gen_colors.py`, `tools/make_wallpapers.py`, `tools/qmlshot/` | — |

Nothing is preset: no CA, no card mapping, no notice choice and no classification are written by the package.
Until an administrator chooses, every surface shows **CUI** (over-marking is the safe failure) and the CUI
system-use notice, and smart card sign-in is off.

## 2. EL 9 or EL 10: Plasma 6 needs EL 10

Checked with `dnf repoquery` in `rockylinux/rockylinux:9` (9.9) and `:10` (10.3) with EPEL and CRB, 26 Nov 2026:

| | EL 9 + EPEL 9 | EL 10 + EPEL 10 |
|---|---|---|
| Plasma (`plasma-workspace`) | **5.27.12** | **6.7.5** |
| SDDM | 0.20.0 (Qt 5 greeter) | 0.21.0 (`sddm-greeter-qt6`) |
| `layer-shell-qt` | 5.27 (Qt 5) | 6.7.5 (Qt 6, QML module) |
| sssd | 2.9.9 (files provider deprecated) | 2.13.1 (files provider removed) |
| authselect | 1.2.7 (profiles `minimal`, `sssd`, `winbind`) | 1.5.3 (`local`, `sssd`, `winbind`) |
| opensc / pcsc-lite | 0.23 / 1.9.4 | 0.27.1 / 2.2.3 |
| LibreOffice | 7.1.8 (AppStream) | **none** (removed from RHEL 10; not in EPEL 10) |
| KDE display manager in the comps group | SDDM | **plasma-login-manager** (mandatory in `@kde-desktop`) |

Decision: the DOD Desktop look, banner and sign-in theme target **Plasma 6 on EL 10**. The RPM also builds on EL 9
(noarch, without the banner program) so the smart card helper, notices and sync work there, but a Plasma 5.27
desktop has none of the Plasma 6 pieces. A2's default EL major is 9 (FIPS 140-3 certificates): see *Requests*.
Sources: repoquery output above; Fedora KDE SIG EPEL page <https://www.fedoraproject.org/wiki/SIGs/KDE/EPEL>.

## 3. Classification banner

**Requirement**: persistent, non-removable, full width, every screen (new monitors too), top (bottom optional),
level from `/etc/quorate/classification.json`, also on SDDM and the lock screen; only UNCLASSIFIED and CUI.

**Decision: a small Wayland client (`quorate-marking`), not a Plasma panel.** Reasons:

* Plasma panels are per screen and are not created for new monitors; users in edit mode can remove them; and when
  the screen locks KWin hides every normal window and panel.
* `quorate-marking` makes one wlr-layer-shell surface per `QScreen` (LayerShellQt 6.7: `setLayer(LayerOverlay)`,
  anchors top|left|right, `setExclusiveZone(24)` so maximized and full-screen windows sit below it, keyboard
  interactivity none, `WindowTransparentForInput`), and re-creates them on `screenAdded`/`screenRemoved`.
* **Lock screen**: in Plasma 6.7 the lock screen QML lives in the *shell* package (`org.kde.plasma.desktop/contents/
  lockscreen/`), not in look-and-feel packages, and has no fallback for partial custom shells (checked in
  kscreenlocker v6.7.5 `greeterapp.cpp`/`shell_integration.cpp` and libplasma's `plasma_shell` package structure). A
  wallpaper-plugin banner would be blurred by the lock screen's `WallpaperFader`. KWin 6.7 has the privileged
  protocol `kde_lockscreen_overlay_v1`: a surface allowed with it (before it is mapped) stays visible and on the
  overlay layer while the session is locked (KWin v6.7.5 `window.cpp` `belongsToLayer`, `scene/windowitem.cpp`
  visibility, `wayland_server.cpp`). KWin grants it only to executables whose desktop file lists it in
  `X-KDE-Wayland-Interfaces` (`utils/serviceutils.h`); plasmashell itself requests it. We ship
  `org.quorate.marking.desktop` with `Exec=/usr/libexec/quorate/quorate-marking` and that key. The protocol XML calls
  itself "a desktop environment implementation detail"; Quorate is the desktop integrator here, but every Plasma
  update must be checked (I1). If the global is missing the banner still runs on the desktop and logs it.
* SDDM: the theme draws the same strip (it is the only thing on screen before sign-in), on every screen.
* Started by a user unit (`Restart=always`, `WantedBy=plasma-core.target`, enabled globally by preset) and by an XDG
  autostart entry as a second path; a lock file in `$XDG_RUNTIME_DIR` keeps one instance.
* Parser: `quorate_dod_desktop.marking` (Python, tested) normalizes the admin file to `/run/quorate/marking.json`;
  the banner re-reads it on change (live: switching the bottom banner off closes those windows, colors update).
  The C++ fallback, if the runtime file is missing, is CUI `#502B85`/`#FFFFFF`.
* Levels/colors are tokens' `classification` (UNCLASSIFIED `#007A33`, CUI `#502B85`). Classified words (TOP SECRET,
  SECRET, CONFIDENTIAL, RESTRICTED DATA, `TS//`, `S//`, `C//`, SCI) are refused by `quorate-classification set` with
  "Quorate is not accredited for classified information…", and shown as CUI with a problem if written by hand.
  An optional override line must start with the level (`CUI//SP-PRVCY`, `CUI//NOFORN`, `UNCLASSIFIED // lab`), so
  words and color agree.

Honest limits: the banner is a marking aid (32 CFR 2002.20, DoDI 5200.48 marking of systems is the organisation's
policy), not a security boundary. A user with a shell can stop their own user service (`systemctl --user mask`);
see *Requests* (Heal/S4 tamper check).

## 4. Notice and consent before sign-in

* `dod-notice-and-consent.txt`: the Standard Mandatory DoD Notice and Consent Banner, word for word from the DISA
  Red Hat Enterprise Linux 9 STIG, rule **RHEL-09-211020** (V-257779, SV-257779r958390), *check text* (the text
  scanners compare; it has "interests--not"; the fix text has "interests -- not"). Source:
  <https://www.stigviewer.com/stigs/red_hat_enterprise_linux_9/2026-05-20/finding/V-257779>. The text originates in the
  DoD CIO memorandum "Policy on Use of DoD Information Systems – Standard Consent Banner and User Agreement"
  (9 May 2008). A test pins its SHA-256. It is a U.S. Government work (no copyright, 17 U.S.C. 105).
* `cui-system-use.txt`: the default for contractors' own systems: NIST SP 800-171 Rev. 2 **3.1.9** ("Provide privacy
  and security notices consistent with applicable CUI rules") / Rev. 3 03.01.09 (from SP 800-53 AC-8): authorized
  use, monitoring/recording/audit, no expectation of privacy, disclosure to authorized officials, penalties,
  consent by signing in, how to report. Neutral wording, no placeholders, so it works unedited; organisations
  should have counsel review an edited copy.
* Active notice `/etc/quorate/notice.txt` (plain UTF-8, LF). `quorate-notice show | use dod|cui | use-file F`.
  The sync passes it to SDDM through `theme.conf.user` (a symlink in the theme to
  `/run/quorate/desktop-dod/sddm-theme.conf`, QSettings-escaped) so the greeter needs no file-reading hacks.
* SDDM theme: phase "notice" → explicit "I understand and consent" → form. The form is reachable only through that
  action; after 2 idle minutes it returns to the notice for the next person. No user list, no remembered user, no
  power buttons (equivalents of the RHEL 9 STIG GNOME rules "disable the user list", "display the DoD banner before
  graphical logon", "not allow automatic logon", "disable restart from the login screen"). Only `QtQuick`,
  `QtQuick.Controls.Basic`, `QtQuick.Layouts` are imported (no Plasma libraries in the greeter).
* S4 (wave 2) reuses the same two templates and `/etc/quorate/notice.txt` for `/etc/issue`, sshd `Banner` and the
  Cockpit login (README in the notices folder).

## 5. Smart card (CAC/PIV) sign-in

Research and choices:

* **pam_pkcs11 is not an option**: absent from EL 9, EL 10 and both EPELs (repoquery). The supported path is SSSD
  (`p11_child` + OpenSC via p11-kit) with authselect.
* **Local accounts in SSSD**: the files provider is deprecated in SSSD 2.9 (EL 9) and removed in 2.10+ (EL 10). The
  replacement is a proxy domain over `/etc/passwd` (sssd.conf(5) `local_auth_policy` example; sssd.io
  <https://sssd.io/docs/files-provider-deprecation.html>; Red Hat bug 2260445). We use, on both EL 9 and EL 10:
  `[domain/quorate-local] enabled=true, id_provider=proxy, proxy_lib_name=files, auth_provider=none,
  local_auth_policy=only` — passwords stay with `pam_unix`; SSSD only does the certificate. `enabled = true`
  (sssd.conf(5), both versions) means we never touch `[sssd] domains`, which S2 may own.
* **Mapping**: `[certmap/quorate-local/<user>] matchrule=&&<SUBJECT>^…$<ISSUER>^…$`; for the proxy provider the rule
  name *is* the account (sssd.conf(5) `maprule`, EL 9 and EL 10). Subject/issuer come from the system OpenSSL in
  RFC 4514 order (as sss-certmap(5) matches) and are regex-escaped. `--subject-only` survives re-issue by another
  trusted CA (DoD IDs keep the EDIPI in the CN).
* **PAM**: authselect profile `sssd` + `with-smartcard` (+ `with-smartcard-required` on request); existing
  sssd-compatible features (faillock, mkhomedir, pwhistory…) are kept; `--backup` is used when switching profiles.
  The authselect `password-auth` stack has no card step, and SDDM uses it, so the helper points SDDM's `auth
  substack` at `system-auth` (card or password) or `smartcard-auth` (card only), keeping a backup; `disable` restores
  it. The lock screen already runs `kde` (password-auth) and `kde-smartcard` (smartcard-auth) in parallel
  (kscreenlocker 6.7 `PamAuthenticators`; PAM files shipped by EPEL 10's plasma-workspace).
* **`pam_p11_allowed_services`**: SSSD 2.13's default list has `plasmalogin` but not `sddm`, `kde`, `kde-smartcard`
  (sssd.conf(5) EL 10); we add `+sddm, +kde, +kde-smartcard, +kscreensaver`. Without this no card would work.
* **Revocation**: air-gapped first, so `pam_cert_verification = no_ocsp` by default; `--ocsp soft|on` for connected
  sites; `import-crl` adds `crl_file=… , soft_crl` (offline CRLs from DISA must be refreshed by the organisation).
* **Trust**: `/etc/sssd/pki/sssd_auth_ca_db.pem`. `import-ca --dod-bundle ZIP` follows the DoD bundle's README: it
  checks the CMS signature on `*.sha256` with `DoD_PKE_CA_chain.pem`, the SHA-256 of the PKCS#7 file, and refuses to
  continue until the administrator passes the signing root's fingerprint after comparing it with
  <https://crl.disa.mil>; it then imports only CA certificates (deduplicated). `--pem` for an organisation's PIV-I/ECA
  CAs, `--system-trust` to also trust them for TLS. **DoD roots are not bundled**: the DoD Cyber Exchange publishes
  them ("PKI CA Certificate Bundles: PKCS#7 for DoD PKI Only",
  <https://dl.dod.cyber.mil/wp-content/uploads/pki-pke/zip/unclass-certificates_pkcs7_DoD.zip>, v5.14 on 26 Nov
  2026) without redistribution terms, so the administrator downloads and verifies them. Tested against that real
  bundle in a scratch folder: signature and checksums verified, 49 CA certificates imported (not committed).
* **Lock-out safety**: `enable --required` refuses unless a member of `wheel` has a mapped card; the result says
  how to recover (emergency mode uses `sulogin`, not PAM). `test` never asks for or tries the PIN (PIN retry counters).
* `quorate-smartcard`: `status | enable [--required] [--ocsp off|soft|on] [--crl F] | disable | map USER
  (--from-card [--label L] | --cert F) [--subject-only] | unmap | list | test [--cert F] | import-ca | import-crl`,
  global `--dry-run`, `--json`. Files: `/etc/sssd/conf.d/50-quorate-smartcard.conf`, `51-quorate-certmap.conf`
  (root:sssd 0640 when the `sssd` group exists, as EL 10 ships `sssd.conf`; else 0600),
  `/etc/quorate/smartcard/{state.json,mappings.json (0600)}`.

## 6. Session controls (NIST SP 800-171 mapping)

| Setting | Where | Supports | Notes |
|---|---|---|---|
| Lock after 15 min, on resume, no grace, password required; immutable `[Daemon][$i]` | `/etc/xdg/kscreenlockerrc` | 3.1.10 (session lock, pattern-hiding) | 15 min = DISA STIG value; 800-171 leaves the period to the organisation. Banner stays visible above the lock screen. |
| No "Switch User"/new session (`action/start_new_session`, `action/switch_user` false) | `/etc/xdg/kdeglobals` | 3.1.1, 3.1.10, 3.3.2 | one person per seat session; each session attributable |
| Classification cannot be changed by users (root-owned file, no UI in the session) | `/etc/quorate/classification.json` 0644 | marking (32 CFR 2002.20) | "no user switching of classification" |
| No automatic sign-in; no user list; no remembered user | `10-quorate-dod.conf`; sync reports any `[Autologin] User=` | 3.5.1, 3.5.2 | |
| Notice must be acknowledged | SDDM theme | 3.1.9 | DoD text for USG systems |
| Smart card (optionally required) | `quorate-smartcard` | 3.5.2, 3.5.3 (MFA with `--required`) | optional mode alone is not MFA |
| No KDE Store downloads (`ghns=false`), no Discover, Firefox add-ons blocked | kdeglobals, fragment, Firefox policy | 3.4.8, 3.4.9 | |
| Clipboard history not written to disk (`KeepClipboardContents=false`) | klipperrc | 3.13.4 | |
| No telemetry (Plasma `FeedbackLevel=0`, Firefox telemetry/studies/Pocket/accounts/DoH off) | PlasmaUserFeedback, policies.json | 3.1.20, 3.13.1 | also air-gap |
| Login-screen and feedback KCMs hidden | kdeglobals | 3.4.1, 3.4.2 (baseline kept) | |
| Least functionality: no KDE Connect, krfb, krdp, user SMB shares, online accounts, Plasma Vault, geolocation | fragment `exclude` | 3.4.6, 3.4.7, 3.1.3 | |
| FIPS: system FIPS mode puts NSS (Firefox, Okular signatures) in FIPS mode; KeePassXC and Plasma Vault excluded | fragment, spec | 3.13.11 | |

Kiosk (`[$i]`) settings are user-interface restrictions, not a security boundary. Not covered here: 3.1.11 session
termination, audit (3.3.x), USBGuard, AIDE, SCAP evidence — S4.

## 7. DOD work set (EL 10 + EPEL 10, verified by repoquery)

| App | Package | Notes |
|---|---|---|
| Firefox | `firefox` (AppStream) | `/etc/firefox/policies/policies.json` from the sync: telemetry, studies, Pocket, Firefox Accounts, DoH, suggestions off; password manager off; add-ons blocked; TLS ≥ 1.2; smart card module `/usr/lib64/opensc-pkcs11.so` (`SecurityDevices`); client certificate "ask every time"; bookmarks *Quorate ▸ Control Center / CIPHER / Files* to gateway names. NSS follows system FIPS mode; the internal CA comes from the system trust (p11-kit). |
| Dolphin | `dolphin` | Places "Quorate Files" (`webdavs://files.<domain>/`) and "Quorate Shares" (`smb://…` if offered) added per user, keeping user changes |
| Okular | `okular` | PDF; signatures with the card through NSS (same module) |
| Remmina | `remmina`, `remmina-plugins-rdp` | In FIPS mode RDP NLA's NTLM (MD4/RC4) is refused: use Kerberos/TLS-only RDP to FIPS-mode Windows hosts |
| Konsole, Kate, KWrite, Ark, Gwenview, Spectacle, KCalc | EPEL 10 | `konsole` on EL 10 / `konsole5` on EL 9 (weak deps) |
| LibreOffice | none on EL 10 | Red Hat removed it from RHEL 10 ("How will I get LibreOffice in RHEL 10?", <https://access.redhat.com/node/7021561>); EPEL 10 has none. Use Flathub `org.libreoffice.LibreOffice` (MPL-2.0) through `flatpak` — needs an offline bundle (request to A2). On EL 9 the AppStream RPMs are weak deps. |
| KeePassXC | **excluded** | Its cryptography is Botan (all crypto libraries replaced by Botan, upstream commit 80809ace), not a FIPS 140-validated module, and it does not follow the system crypto policy. Not for CUI secrets. |
| CIPHER / Control Center / Files launchers | this package | `quorate-open` reads `/run/quorate/desktop-dod/urls.json` (gateway names from `summary.json`/`routes.json`, default domain `quorate.internal`) |

Fonts: Inter (tokens' first choice) is not packaged for EL; **Noto Sans** (`google-noto-sans-fonts`, AppStream,
OFL) is the UI font as the tokens' fallback, **JetBrains Mono** (`jetbrains-mono-fonts`, EPEL 10, OFL) for clocks
and terminals, Noto Sans Mono on EL 9.

## 8. Packages and fragment

`editions/fragments/desktop-dod.yaml` lists only names present in both EL 9 and EL 10 (the merger has no EL-major
selector); version-specific names are weak deps in the spec. It adds the Plasma 6 Wayland set, SDDM +
`sddm-wayland-plasma`, the work set, smart card packages (`opensc pcsc-lite pcsc-lite-ccid p11-kit p11-kit-trust
sssd sssd-proxy sssd-tools authselect gnutls-utils nss-tools pcsc-tools`), `plasma-nm-openswan` +
`NetworkManager-libreswan` (IPsec for CUI remote access), and excludes plasma-login-manager, Discover, Welcome,
DrKonqi, KDE Connect, krfb, krdp, user shares, online accounts, Plasma Vault, geolocation, connectivity checks,
KeePassXC. Services: `sddm`, `quorate-dod-desktop-sync(.path)`, `pcscd.socket`; `%post` sets `graphical.target` and
enables the banner user unit globally. Merged without errors by A2's `build/editions.py show dod-desktop`.

`rpms/quorate-desktop-dod.spec` (first line `# quorate-source: src/desktop/dod,src/brand,rpms/LICENSE`): builds
the banner with `%cmake` on EL ≥ 10/Fedora (BuildRequires `qt6-qtbase-private-devel` is in **CRB**,
`layer-shell-qt-devel`/`plasma-wayland-protocols-devel` in EPEL), pins `qt6-qtbase = %{_qt6_version}` (private
QPA header), `%check` renders the banner offscreen and validates desktop files. On EL 9 it is noarch without the
banner. Dependency resolution checked with `dnf install --assumeno`: EL 10 479 packages, EL 9 66 packages.

## 9. Verified, mocked, not verified

Verified (containers, no root on a real machine):
* RPM build: Rocky 10.3 + EPEL 10 x86_64 (with `quorate-marking`, `-Wall -Wextra` clean) and Rocky 9.9 + EPEL 9
  noarch; installs resolve.
* `quorate-marking` with Qt 6.10.1: renders (offscreen), creates top/bottom windows on two virtual screens, reacts
  to `/run/quorate/marking.json` changes.
* SDDM theme and splash rendered with the real Qt 6.10 QML engine (`tools/qmlshot`, mock SDDM context);
  `qmllint` clean apart from SDDM's context properties (`config`, `sddm`, `sessionModel`, `keyboard`,
  `primaryScreen`) and the banner's `marking`.
* pytest: `tests/test_desktop_dod_marking.py`, `_smartcard.py` (real OpenSSL certificates, a DoD-style signed
  bundle, dry-run), `_assets.py`.
* DoD bundle import against the real v5.14 bundle (scratch).
* **Smart card sign-in end to end on Rocky 10.3** (container, real `sssd` 2.13.1, `authselect` 1.5.3, EPEL 10's
  `kde`/`kde-smartcard` PAM files, `pamtester`), with a SoftHSM token standing in for the card (test-only settings:
  `slots.removable = true` in softhsm2.conf and `p11_uri` in a throw-away snippet): `quorate-smartcard import-ca`,
  `map alice --from-card` and `enable` give a configuration `sssctl config-check` accepts; SSSD loads the certmap
  rule as account `alice`; `sddm` and `kde-smartcard` prompt "PIN for …" and accept the right PIN, refuse a wrong
  one; password accounts keep working. With `enable --required` passwords are refused at `sddm` and `kde` and the
  card still works; `disable` restores `password-auth` and the authselect features.

Mocked: the full desktop and the lock screen (`/opt/quorate-dev/shots/quorate2/desktop-dod/desktop-*.png`,
`lockscreen-cui.png`) are HTML mocks with the same wallpaper, mark, icons (Breeze), fonts and colors. The SDDM,
splash and banner images are real Qt renders.

Not verified (needs a Plasma 6 Wayland session / hardware, I1): layer-shell exclusive zone and
`kde_lockscreen_overlay_v1` on a real KWin lock screen; the SDDM greeter process itself answering the PIN prompt;
a physical CAC/PIV through `pcscd` + OpenSC (removable slot, no `p11_uri`); FIPS mode; SELinux access of the greeter (`xdm_t`) to `/run/quorate/desktop-dod/`;
Firefox applying the policies; kiosk effect in System Settings.

## 10. Gaps and follow-ups

* Lock on card removal: authselect's `with-smartcard-lock-on-removal` only configures GNOME (dconf). KDE needs a
  small session service watching PC/SC events — not done.
* EL 9: no Plasma 6, so no banner/sign-in theme there.
* `kde_lockscreen_overlay_v1` is KDE-internal: re-test on each Plasma update.
* Banner tamper: a user can mask their own unit; detection belongs to Heal/S4.
* LibreOffice on EL 10 depends on a Flatpak bundle on the offline image.
* Plasma 6.7's lock screen shows no system-use notice (not required by 800-171/STIG; SDDM does).
* USBGuard (S4) must allow CCID smart card readers (interface class `0b:*:*`) or cards stop working.

## 11. Licences

All Quorate files here: MIT (`rpms/LICENSE`). `quorate-marking` contains code generated at build time from
`kde-lockscreen-overlay-v1.xml` (plasma-wayland-protocols, LGPL-2.1-or-later): spec `License: MIT AND
LGPL-2.1-or-later`. Wallpapers and icons are original (generated by `tools/`), no third-party artwork, no
official DoD/service insignia. Fonts, Breeze icons and Qt/KDE libraries are used from the distribution, not bundled
(Breeze icons appear only in the HTML mocks outside the repository). The DoD notice is a U.S. Government work.
