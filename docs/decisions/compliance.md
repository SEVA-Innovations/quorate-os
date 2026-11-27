# DOD compliance (S4): decisions, research, the control matrix

Owner: S4 (wave 2). Area: `src/quorate/modules/compliance.py` and its helpers `_compliance_catalog.py` (the 110
requirements), `_compliance_checks.py` (what is checked), `_compliance_matrix.py` (matrix and report),
`_compliance_config.py` (the files written), `_compliance_notices.py` (U3's notices, copied);
`src/cockpit/quorate/pages/compliance.{js,css}`; `editions/fragments/compliance.yaml`; `tests/test_compliance_*.py`,
`tests/compliance_fixtures.py`, `tests/data/compliance/`, `tests/ui/compliance.test.mjs`, `tests/ui/s4/`.
Research date: 26 Nov 2026. **Quorate helps meet NIST SP 800-171 / CMMC Level 2 requirements and produces
evidence; it does not make anyone certified, and it is not accredited for classified information.**

## 1. What is checked against: NIST SP 800-171 Rev. 2, not Rev. 3

* CMMC Level 2 (32 CFR 170) assesses the 110 requirements of **SP 800-171 Rev. 2**. The DoD CIO CMMC FAQs
  (rev. 2.3/2.4, July 2026, `dowcio.war.gov/Portals/0/Documents/CMMC/FAQsv6.pdf`, B-A2..B-A4) say the Department keeps
  Rev. 2 for DFARS 252.204-7012 by class deviation and "will incorporate Revision 3 with future rulemaking";
  companies may implement Rev. 3 with DoD's ODPs but must close any gap to Rev. 2.
* The DoD CIO memorandum of 13 July 2026 suspended the move to CMMC Phase 2 (third-party assessments); class
  deviation 2026-O0025 rev. 3 (3 Sep 2026) writes it into DFARS Part 240 and "does not affect the underlying
  requirements to comply with NIST SP 800-171 Revision 2" (Inside Government Contracts, 14 Sep 2026). Self-assessment
  against Rev. 2 stays the requirement.
* The matrix accepts Rev. 3 ids from other modules (`03.05.03` is read as 3.5.3) but reports Rev. 2.

Requirement texts: NIST's CSV (`csrc.nist.gov/CSRC/media/Publications/sp/800-171/rev-2/final/documents/
sp800-171r2-security-reqs.csv`, SHA-256 `0f4d5941…f138d`), footnote marks removed; a U.S. Government work. Points and
POA&M rules: 32 CFR 170.24(c)(2) (5/3/1 points; 3.5.3 and 3.13.11 partial credit; 3.12.4 no points; maximum 110,
minimum −203, checked by a test: the points add up to 313) and 170.21(a)(2) (POA&M: score ≥ 88, only 1-point
requirements, plus 3.13.11 when encryption is used but not FIPS-validated; never 3.1.20, 3.1.22, 3.10.3–3.10.5,
3.12.4; closed within 180 days).

## 2. The control matrix

Every requirement has an **owner** in `_compliance_catalog.ASSESS` (S4's assessment, written for Quorate):

| Owner | Count | Meaning |
|---|---|---|
| `system` | 38 | a technical setting Quorate makes and checks on the machine |
| `shared` | 31 | Quorate does the technical part; the organisation does the rest (said per row) |
| `org` | 41 | policy, training, people, physical security, procedures (3.2, 3.6, 3.9, 3.10 entirely) |

State on a machine, from the checks (`_compliance_checks.CHECKS`, 32 checks) and the other modules' claims:

| State | Rule |
|---|---|
| `met` ("Met by Quorate") | a `system` requirement whose signals are all met (or all "not applicable here": CMMC scores N/A as met; the row says why) |
| `partial` | a `shared` requirement whose technical part is met; any requirement with a partial signal; an `org` requirement Quorate helps with |
| `org` | an `org` requirement nothing on the machine helps with |
| `not_met` | any signal not met (the worst signal wins), or a `system` requirement with no evidence at all (`none`) |

3.5.3 uses "any": one source covering every account (the identity service, or required smart cards) is enough.
3.13.11 is `not_met` but POA&M-eligible with 3 points lost when FIPS mode and the FIPS policy are on and the modules
are not validated; with FIPS off it is 5 points and not eligible.

**Counts** (dry runs of the real module, `tests/ui/s4/make-fixtures.py`): a hardened AlmaLinux 10 DOD Server after
its first scan and AIDE check, fapolicyd enforcing: **37 met, 37 partial, 34 organisation's, 2 not met** (3.13.11;
3.5.3 until the identity service reports MFA). DOD Desktop with smart cards required: 37 / 38 / 34 / 1. A fresh
install before the first scan and AIDE baseline shows more not met (3.4.x, 3.12.x), which is true at that moment.

### The `controls` contract for other modules (S1, S2, S3, S5…)

`status()["controls"]` is a list of `{"id": "3.5.3", "state": "met"|"partial"|"not_met"|"na", "title": "short",
"detail": "plain words", "evidence": "file, command or page"}`. Ids may be `3.5.3`, `IA.L2-3.5.3` or `03.05.03`;
`{id: state}` and a list of bare ids (claimed met) are accepted too; unknown ids are listed, not used. Claim only
what your module enforces on this machine. The compliance module asks every enabled module of the edition (its
`status()`), caches the result in `/var/lib/quorate/compliance/claims.json` (on "matrix", "export_report" and the
daily `maintain()`), and `status()` uses the cache (so `quorate-setup status` stays fast). The files module already
reports 3.1.2, 3.1.3, 3.3.1, 3.5.10, 3.8.2 and 3.13.8.

### The exported report (action `export_report`)

`/var/lib/quorate/compliance/reports/<time>/report.html` (self-contained, printable, the classification strip on top
and bottom), `matrix.csv` (Requirement, CMMC practice, Family, Type, Points, Requirement text, State, Quorate
implementation, Organisation responsibility, Evidence, POA&M eligible, Points lost if not met, Assessed at: drops
into an SSP or POA&M sheet) and `matrix.json`; 0640, group `auditors` when it exists. The report says what it is
(evidence, not a certification), the classification limit, the Rev. 2/Rev. 3 position, the 3.13.11 position, the
last scan and the list of deviations from the profile. `export_report` refuses to write a report whose text matches
`_compliance_matrix.FORBIDDEN` (affirmative claims such as "is CMMC certified", "is FIPS-validated", "accredited for
classified"); tests run the same check on the module, the page and every report.

## 3. The baseline: OpenSCAP with the DISA STIG profile (EL 10 has no CUI profile)

Checked in an `almalinux:10` container (AlmaLinux 10.3): `scap-security-guide-0.1.82-2.el10_2.alma.4`,
`openscap-scanner-1.4.6`, content `/usr/share/xml/scap/ssg/content/ssg-almalinux10-ds.xml`. Profiles: `anssi_bp28_*`,
`bsi`, `cis`, `cis_server_l1`, `cis_workstation_l1/l2`, `e8`, `hipaa`, `ism_o*`, `pci-dss`, **`stig`**, **`stig_gui`**
("DISA STIG for AlmaLinux OS 10", aligned with the RHEL 10 STIG V1R2). **No `cui` profile** (EL 9's `cui` profile
was the OSPP profile under another name, and Red Hat dropped OSPP from RHEL 10: "Considerations in adopting RHEL 10",
Security chapter).

Decision: **`xccdf_org.ssgproject.content_profile_stig` on DOD Server, `…_stig_gui` on DOD Desktop**, tailored. The
STIG is DoD's baseline, and its rules carry the most 800-171 references in SSG (156 STIG rules reference 31
requirements; all rule results are mapped to requirements in the scan summary). Fallback order when content lacks
it: `cui` (EL 9, can also be chosen), `ospp`, `cis`; with none, the page and the matrix say no scan can run. A STIG
scan of the container: 64 pass, 8 fail, 401 not applicable (containers), score 91.1 — used to check the parser
(`tests/data/compliance/results-small.xml` is cut from it; SSG content is BSD-3-Clause).

**Tailoring** (`/etc/quorate/compliance/tailoring.xml`, profile `xccdf_org.quorate_profile_quorate_stig[_gui]`,
validated with `oscap info` and `oscap xccdf generate fix` on EL 10): deviations Quorate needs, listed with reasons
in every report — `sysctl_net_ipv{4,6}_conf_all_forwarding` (Docker), `kernel_module_usb-storage_disabled` (AI packs
on USB; USBGuard decides instead), `package_tuned_removed` (AI hardware power profiles),
`package_subscription-manager_installed` (Red Hat only), `wireless_disable_interfaces` (a choice), the six
`partition_for_*` rules (Quorate never repartitions; the layout is the installer's choice),
`configure_opensc_card_drivers` (CAC-only would refuse PIV/PIV-I cards); on DOD Desktop the 17 GNOME/dconf rules,
each mapped to its KDE Plasma equivalent from U3 (SDDM consent theme, kscreenlocker `[$i]` settings, no user list).
Values follow the Control Center choices (faillock, idle time, password length/history/age, inactivity, auditd
actions, the chosen notice as `login_banner_text`), so scans check what was chosen.
A second tailoring, `tailoring-fix.xml` (`…_fix`), is used for **automatic fixes** and also leaves out the fixes
that could lock someone out or belong to another area (firewall default zone, GRUB password, USBGuard policy and
service, fapolicyd, SSSD smart-card settings, faillock unlock time, AIDE database); those stay in the scans.

**Install time.** Red Hat removed `oscap-anaconda-addon` from RHEL 10 ("the RHEL 10 installer no longer provides
the Security Policy spoke and installation hardening"); AlmaLinux 10 has no such package, and Anaconda 40 leaves an
`%addon` no module claims unprocessed (checked in `pyanaconda/core/kickstart/addon.py` and the boss kickstart
manager). So the fragment has **no `%addon com_redhat_oscap`**: its `%post` runs `quorate-setup action compliance
install_baseline`, which writes Quorate's baseline with the defaults, builds the AIDE database of the pristine
system, and runs `oscap xccdf eval --remediate` with the fix tailoring — what the add-on did, in the same chroot, on
EL 9 and EL 10 alike. The fragment lists every package the STIG wants installed (postfix, s-nail, sequoia-sq,
opensc, pcsc-lite-ccid, rsyslog-gnutls…) so fixes work from the offline image.

**Scheduled scans**: `quorate-compliance-scan.timer` (daily/weekly/monthly, default Sunday 03:15) runs
`quorate-setup action compliance scan_run`; results in `/var/lib/quorate/compliance/scans/<time>/` (`arf.xml` as
evidence, `report.html`, `summary.json`; the large XCCDF results are parsed as a stream, then removed); the newest
12 kept; `last-scan.json` feeds the page and the matrix. "Apply safe fixes" runs the fix tailoring, then scans.

## 4. FIPS and 3.13.11 (AlmaLinux 10)

FIPS mode from the install (`fips=1`, A2), FIPS crypto policy. **Nobody holds a FIPS 140-3 certificate for EL 10
modules yet** (A2's CMVP check, build.md §1: CIQ's RLC 10 modules are "Implementation Under Test"; nothing for
AlmaLinux 10). Position, written in the report and the page: *encryption is employed but not FIPS-validated*;
SC.L2-3.13.11 may stay on a POA&M (3 points, 32 CFR 170.21(a)(2)(ii)) until certificates exist, or the machine is
rebuilt on A2's `validated` stream (AlmaLinux 9.6 + TuxCare #5374 kernel, #5373 OpenSSL), which the check detects
(`tuxcare-fips-release` or a `tuxcare` kernel) and then reports met. The module never turns FIPS off and never
turns it on after install (`fips-mode-setup` is gone in RHEL 10, keys made before would stay non-FIPS); with FIPS
off it warns and says "reinstall". If the kernel is in FIPS mode but the policy is not FIPS, Apply (and the page's
button) sets the FIPS policy.

## 5. What Apply writes (all through ctx: backups, dry runs)

| Area | Files | 800-171 |
|---|---|---|
| Notice | `/etc/quorate/notice.txt` (CUI or DoD template, or the organisation's text), `/etc/issue`, `/etc/issue.cockpit`; sshd `Banner /etc/issue`; Cockpit `[Session] Banner` | 3.1.9 |
| Classification | `/etc/quorate/classification.json` (U3's format; refuses classified words with the not-accredited text; override text must start with the level), copies U1's `quorate-classification-<LEVEL>.css` to `/etc/cockpit/branding/quorate-classification.css` | marking |
| Sign-in | `/etc/security/faillock.conf` (deny 3 in 15 min, unlock 15 min by default — STIG says 0 = never, offered), `pwquality.conf.d/60-quorate.conf` (15 chars, 4 classes), `pwhistory.conf` (5), `login.defs` (SHA512, min 1 / max 60 days, UMASK 077), `/etc/default/useradd` INACTIVE=35, authselect `with-faillock` + `with-pwhistory` on the current profile (kept compatible with U3's `sssd` + smart card profile), `/var/log/faillock` with `faillog_t` | 3.1.8, 3.5.6–3.5.8, 3.5.10 |
| Sessions | `/etc/profile.d/quorate-tmout.sh` (`typeset -xr TMOUT`), `sshd_config.d/10-quorate-dod.conf` (before the vendor's 50-redhat; `sshd -t`, rolled back if refused), Cockpit `IdleTimeout`, logind `StopIdleSessionSec` on servers only (a desktop locks instead, so locked work is not lost) | 3.1.10, 3.1.11, 3.13.9, 3.1.15 |
| Audit | `auditd.conf` (keys set, rest kept; "warn" or "stig" actions when storage runs low), `rules.d/10-quorate-base` (with `-c`: rules SSG's fixes also add do not stop loading), `11-…-loginuid`, `30-…-stig` and `43-…-modules` (copied from the audit package's samples in `/usr/share/audit-rules`), `31-…-privileged` (every setuid/setgid program found), `60-quorate.rules` (watches on classification, notice, secrets, CA, setup, routes, OIDC clients, compliance, smart card, USBGuard, AIDE, fapolicyd, Cockpit, sshd, crypto policy, PAM, SSSD, Quorate's own programs), `99-…-finalize` (`-e 2`, a choice); optional TLS forwarding to the organisation's log server (rsyslog gtls + audit syslog plugin) | 3.3.1–3.3.9, 3.1.7 |
| USBGuard | `usbguard-daemon.conf` (block by default, `AuditBackend=LinuxAudit`, IPC for wheel), `rules.conf` 0600 from `usbguard generate-policy` at the first setup (never from the installer, whose USB stick would be allowed), `rules.d/50-quorate-smartcard.conf` `allow with-interface equals { 0b:*:* }` (CCID readers, U3's request), optional HID rule, `60-quorate-allowed.conf` for devices allowed on the page. If the device list cannot be read USBGuard stays off. | 3.8.7, 3.8.8 |
| AIDE | `/etc/aide.d/quorate.conf` (Quorate's programs and settings, the audit tools with sha512), baseline at install / first apply, `quorate-aide.timer` daily; "Accept the changes" re-baselines | 3.4.1, 3.14.x |
| fapolicyd | **enforce (default, Jim 26 Nov)** / watch / off; `rules.d/35-quorate.rules` lets Docker's runtime start the containers' programs and the interpreters run CIPHER's kit scripts (by path); blocked programs in `status.blocked` with the action `allow` (by checksum); see `_compliance_fapolicyd.py` and integration.md | 3.4.8 |
| Wi-Fi | optional `nmcli radio wifi off` | 3.1.16/17 |
| Baseline | tailoring files, scan/fix services and timer (in `/etc/systemd/system`) | 3.4.2, 3.12.x |

### If fapolicyd blocks containers on the first real install (F1, 26 Nov)

fapolicyd in `enforce` with Docker was not run in I2's sandbox, so it is unverified on real AlmaLinux 10. The way
back is one click and keeps every other setting: **Compliance > Allowed programs (fapolicyd) > Switch to watch**
(action `fapolicyd_mode {"mode": "watch"}`: `permissive = 1`, fapolicyd restarted, saved as the module's choice so a
later Apply keeps it, a `logger` line in the audit trail). In watch nothing is stopped and **Blocked programs** lists
what *would* have been blocked; allow those (by checksum), then **Enforce again**. The Control Center itself (Cockpit,
the setup's Python) comes from RPMs, so it keeps running while containers are blocked. From a terminal:
`sudo /usr/libexec/quorate/quorate-setup action compliance fapolicyd_mode <<< '{"mode": "watch"}'`; with nothing
of Quorate's working: `sudo sed -i 's/^permissive = 0/permissive = 1/' /etc/fapolicyd/fapolicyd.conf && sudo
systemctl restart fapolicyd`. Tests: `test_compliance_fapolicyd.py::test_one_click_watch_and_back`, the page's
`fapolicyd: one click to watch` test.

### Passwords Quorate sets (I2's live finding, F1)

`chpasswd` without `-c` goes through PAM; after this module's sign-in rules on AlmaLinux 10 it burned minutes of CPU
(killed at 60–100 s), with `-c SHA512 -s 100000` it takes 0.08 s. Every Linux password Quorate sets (computer
accounts in identity, kiosk screens in logins) now goes through `_idhelpers.set_system_password`: `chpasswd
--crypt-method SHA512 --sha-rounds 100000` (SHA-512 crypt, a FIPS-approved hash; yescrypt is not; the rounds match
`SHA_CRYPT_MIN_ROUNDS` here), the password on stdin only, a 60 s limit and a plain error. These passwords are
generated by Quorate, so skipping pwquality/pwhistory (PAM) loses nothing. The PAM cause itself is not pinned down
(candidates: pam_unix taking `SHA_CRYPT_MIN_ROUNDS` as a yescrypt cost, pwquality's dictionary check); a person
changing their own password with `passwd` still goes through PAM: check that on the first real install.
`tests/review/test_i2_passwords.py`.

### Fixes after the R1 review (F1, wave 4)

* **One count** (R1-005): `matrix.build()`'s summary carries `system`, `score` (met of all 110), the sentence and
  `claims_at`; Home and this page print the same. The module provides `claims`, which the engine commits at the end
  of every apply (claims collected again), so the status and the matrix agree.
* **3.1.9** (R1-009): the notice is also on Keycloak's sign-in pages (identity module, realm `displayNameHtml`,
  recorded in `/var/lib/quorate/identity/login-notice.json`); the check names every surface still missing it: the
  apps' own pages when Accounts is off, and CIPHER's own sign-in page while CIPHER is on (its kit is never changed),
  so a DOD machine with CIPHER says *partial* for 3.1.9.
* **docker group** (R1-010): nobody is in it on DOD (the accounts check is not met otherwise); Docker's socket,
  programs and `/etc/docker` are audited (key `docker`).
* **Least functionality** (R1-013): Dockge, Portainer, Watchtower (Docker socket) and Filebrowser, Duplicati are
  stack parts that start off on DOD (Setup > Apps toggles); the check names whichever is on (3.4.6/3.4.7).
* **Crypto policy** (R1-014): only `FIPS` and tightening sub-policies count; others are partial and set back.
* **FIPS wording** (R1-003): `FIPS_CLAIMS` in `forbidden_claims` catches "uses only FIPS-validated cryptography" and
  the like, and `tests/review/test_r1_fips_wording.py` runs it over every text people read.

### USB4 / Thunderbolt and removable media (H1, wave 4)

USBGuard sees USB devices only; a USB4 NVMe drive or a dock reaches the machine through a PCIe tunnel that USBGuard
never sees. quorate-hardware authorizes those tunnels by policy (`USB4_AUTHORIZE` in `/etc/quorate/hardware.conf`;
docs/decisions/hardware.md §2): on the DOD editions only when the kernel reports DMA protection for the USB4 domain
(`protected`, Jim's brief), otherwise never by itself. The `hardware` module reports it through the `controls`
contract on DOD machines that have a USB4 controller: **3.8.7 and 3.8.8 partial** with `protected` (USB4 storage is
usable without an administrator where DMA protection is on), **met** with `manual` (Setup > Advanced > Sleep and USB
devices > *Only when an administrator allows it*; `boltctl` for each device, `USB4_ALLOW` for the start disk),
**not met** with `all`; nothing on machines without USB4. Organisation's part: decide whether USB4 storage is
allowed. 3.8.7 is a 1-point requirement (POA&M-eligible); 3.8.8 is 3 points and not POA&M-eligible, so an
organisation that must meet it with no exception chooses `manual`.

## 6. STIG GUI checks on KDE (U3's question)

The STIG's graphical rules are GNOME dconf settings. On DOD Desktop they are left out of the scan (they would report
"fail" or "not applicable" for the wrong reason) and the report lists each with its KDE equivalent, which U3's
package sets and the compliance checks read: the SDDM theme shows the notice and needs consent, no user list, no
power buttons, no automatic sign-in; `/etc/xdg/kscreenlockerrc` `[Daemon][$i]` Autolock, Timeout 15, LockGrace 0
(check `desktop_lock` for 3.1.10). Gap kept open: lock on smart card removal (U3, desktop-dod.md §10).

## 7. Tests and evidence

`tests/test_compliance_catalog.py` (110 requirements, families, texts, points 313, POA&M rules, checks exist),
`_matrix.py` (claims in every form, the state rules, 3.13.11 on EL 10 and on the EL 9 validated stream, a fake
identity module's claims aggregated), `_apply.py` (every file above, USBGuard keeps CCID readers and allows a
blocked drive, tailoring, profile fallbacks, idempotence, FIPS never turned off, classified levels refused, sshd
rollback, the kickstart's `install_baseline`, consumer editions have no compliance), `_report.py` (real scan
results parsed, scans pruned, AIDE baseline/check/accept, export report: files, CSV columns, 110 rows, wording),
`_notices.py` (U3's texts byte for byte, banner regex, every surface, own text). UI: `tests/ui/compliance.test.mjs`.
Screenshots: `/opt/quorate-dev/shots/quorate2/compliance/` (`python3 tests/ui/s4/screenshots.py`).

Not verified on a real machine (by the rules): oscap remediation in a real `%post`, USBGuard with real devices,
auditd with `-e 2`, AIDE on a full system. Verified in containers: SSG content and profiles, the tailoring
(`oscap info`, `generate fix` shows the chosen values and leaves the deviations out), the results parser.

## 8. Open questions and requests

* **A1**: `quorate.heal.summary()` could lift `public.<module>.urls` into `summary["urls"]` (U3's desktop sync reads
  `summary.urls.files_webdav/files_smb`); and `ctx.gateway.add_route` path locations would let the files stack drop
  its small nginx router.
* **A2**: an `el9`/`el10` selector would let EL 9 builds also carry `%addon com_redhat_oscap` if wanted (not needed:
  the `%post` path works on both). A2's test `test_a_missing_fragment_is_an_error_unless_allowed` now removes
  `compliance.yaml` from its copy first (one line, it assumed the fragment did not exist).
* **U3**: ship `/usr/share/quorate/notices/` in a noarch package both DOD editions install (DOD Server has no
  desktop package; the module carries identical copies meanwhile, pinned by a test).
* **U1**: `modules.compliance.controls` now has `met, partial, organisation, not_met, total, poam, generated_at`;
  `consent_text` is the active notice. Fixture values (98 of 110) are higher than a real machine shows (37).
* **S2**: report `controls` for 3.5.1–3.5.6, 3.5.9 (one-time passwords), 3.5.3 (MFA for all accounts), 3.1.1/3.1.2;
  create the Unix groups of blueprint 3.8 (the files module creates missing ones with `groupadd -r`).
* **S1**: report 3.13.1/3.13.6/3.13.7, 3.1.12–3.1.14 and IPsec FIPS; the STIG wants `unbound` removed and checks the
  firewall default zone (left to Network).
* ~~**Jim**: ship fapolicyd in "watch" or "enforce"~~ decided 26 Nov: enforce (I1 implemented it); anti-malware (3.14.2/3.14.4/3.14.5) is the
  organisation's today — ClamAV from EPEL with offline signatures could be added.
