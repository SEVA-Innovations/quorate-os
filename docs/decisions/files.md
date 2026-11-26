# File services (S4): decisions and research

Owner: S4 (wave 2). Area: `src/quorate/modules/files.py`, `src/stacks/files/`, `src/cockpit/quorate/pages/files.{js,css}`,
`editions/fragments/files.yaml`, `tests/test_files_services.py`, `tests/ui/files.test.mjs`. Research date 26 Nov 2026.

## 1. What it is

A folder for each chosen group (`/srv/files/groups/<group>`, setgid, ACLs) and each person (`/srv/files/home/<user>`),
reached three ways:

| Way | How | Editions |
|---|---|---|
| Browser | `https://files.<domain>/` — SFTPGo's web client behind the gateway (host nginx, system OpenSSL, FIPS TLS on DOD) | all |
| WebDAV | `webdavs://files.<domain>/dav/` (also `/`: a WebDAV request to the root is sent to `/dav/`, so U3's Dolphin place `webdavs://files.<domain>/` works as it is) | all |
| SMB | one share per group folder | consumer: on; DOD: domain members only |

Groups come from blueprint 3.8 (`ctx.identity.groups()`); people from S2's `identity` `list_people` action when the
identity module exists, else from the Unix groups' members, plus the administrator. Defaults: DOD `cui-users`,
consumer `family`. "media" is not offered on consumer editions: its files are the media drives, shared already.

## 2. Web/sync service: SFTPGo, not Nextcloud

| | Nextcloud | Plain WebDAV (httpd mod_dav / dufs / rclone) | OpenCloud (oCIS) | **SFTPGo** |
|---|---|---|---|---|
| Size | image > 1 GB + database + Redis | small | ~150 MB | **28 MB** (`v2.7-alpine`) + 8 MB router |
| Web UI | yes | none / basic | yes | yes (upload, folders, preview) |
| WebDAV | `/remote.php/dav/files/<user>/` | yes | app tokens | yes, under a prefix |
| OIDC | app from the app store (offline problem) | no (proxy needed) | needs its own or an external IdP with specific clients | **built in** (`httpd.bindings[].oidc`) |
| Group folders | groupfolders app (store) | path rules | spaces | **groups with virtual folders** |
| File audit | admin_audit app | access log | audit service | **JSON log per transfer: user, real client IP, path, protocol** |
| Config as code | occ commands | files | init + env | **`SFTPGO_LOADDATA_FROM` JSON at start** |
| Licence | AGPL | Apache/MIT | Apache | AGPL-3.0 (used unmodified as a container) |

SFTPGo fits FIPS and audit best of the container options: TLS is terminated by the host nginx (the system
OpenSSL, in FIPS mode on DOD), the containers listen on loopback only, file passwords are stored as **PBKDF2-HMAC-SHA512**
hashes made by the host's OpenSSL through Python's hashlib (SP 800-132), every transfer is logged with the person and
the address from `X-Forwarded-For`, and on DOD `GODEBUG=fips140=on` puts Go's crypto in its FIPS 140-3 mode (Go
Cryptographic Module — a best-effort setting, not claimed as validated; nothing CUI-protecting depends on it).
SFTPGo's own admin pages, REST API, SFTP and public share links are off (users cannot change passwords there;
Quorate owns them).

Checked for real (scratch Docker, `drakkan/sftpgo:v2.7-alpine` = 2.7.6 and
`nginxinc/nginx-unprivileged:1.30-alpine-slim`, host networking): the provisioning JSON (version 17) loads at start;
PBKDF2-SHA512 hashes in `$pbkdf2-sha512$<iter>$<salt>$<b64>` form authenticate; `PROPFIND /` → 207 with
`/dav/` hrefs; `PUT /dav/<group>/x` → 201; the transfer log line carries `"username":"alice"` and
`"remote_addr":"10.9.8.7"` (the forwarded client); wrong password → 401. (The first try found `HTTPShare` is not a
valid denied protocol; fixed.)

Stack layout: `files-sftpgo` (web client 127.0.0.1:8751, WebDAV 127.0.0.1:8752 with prefix `/dav`) and
`files-router` (nginx, 127.0.0.1:8750), both `network_mode: host` and loopback only (no published ports, so A1's
firewall-service test and blueprint 3.5 hold); the gateway route `files` → `http://127.0.0.1:8750`; OIDC client
`files` (redirect `/web/oidc/redirect`, `preferred_username`) through stack.json `oidc`, so S2 wires it with every
other app. Without an identity provider people sign in with a file password. The router exists only because a
gateway route has one upstream (request to A1: path locations).

## 3. SMB and FIPS

Red Hat, "Running Samba on a server with FIPS mode enabled" (RHEL 10 *Configuring and using network file services*
§1.17): in FIPS mode NTLM is blocked (RC4), so **a stand-alone Samba server does not work**; SMB1 does not work;
password changes against Samba do not work; Samba works as an AD or IdM **domain member with Kerberos AES**.
EL 10 ships Samba 4.24.5 (`testparm` accepts the settings below; `full_audit` is in the `samba` package; its op
names `openat create_file renameat unlinkat mkdirat fchmod fchown fsetxattr` were read from the module).

* **DOD**: SMB is off by default. Turning it on refuses (in plain words) unless the server is joined (keytab and
  `realm list`) and `testparm` shows `security = ADS`; join with Cockpit's Domain (realmd) using
  `--membership-software=samba`, or `ipa-client-samba` for IdM (packages in the fragment). Quorate adds, through two
  include lines, `server min protocol = SMB3_11`, `server smb encrypt = required`, `server signing = mandatory`,
  `server smb3 encryption algorithms = AES-256-GCM, AES-128-GCM, AES-256-CCM, AES-128-CCM`, signing AES-GMAC/CMAC,
  `ntlm auth = disabled`, `kerberos encryption types = strong`, no NetBIOS, and per share `full_audit` (success and
  failure, facility LOCAL5 → `/var/log/quorate/files/smb-audit.log`) plus `smb encrypt = required`.
* **Consumer**: shares per group with NTLMv2 (smbpasswd; the file password action sets it on stdin), SMB2.10+,
  encryption "desired", macOS `fruit`.
* **The split with A1's `share` module**: it keeps writing `smb.conf` with `[media]` (the media drives, its own
  password) and Filebrowser keeps the media drives in the browser. The files module never replaces that file's
  content: it inserts `include = /etc/samba/quorate-files-global.conf` at the end of `[global]` and
  `include = /etc/samba/quorate-files-shares.conf` at the end (idempotent). If only the share module is applied
  later, its rewrite drops the includes until Files is applied again — request to A1: put the two include lines in
  `share.smb_conf()`.
* SELinux: `/srv/files` is `public_content_rw_t` with `smbd_anon_write` (Samba and the container both write there;
  Docker CE here runs without its SELinux option, so containers are not given container_t); ACLs give the file service's uid and the group rwx, inherited.

## 4. Audit (DOD)

SFTPGo transfer log (`/var/log/quorate/files/`, 20 × 50 MB, 400 days), Samba `full_audit`, and auditd
`-w /srv/files/ -p rwa -k quorate-files` (reads too by default, a choice) plus a watch on the file logs. The module
reports 3.1.2, 3.1.3, 3.3.1, 3.5.10, 3.8.2 and 3.13.8 to the compliance matrix.

## 5. Gaps and requests

* Desktop sync clients: SFTPGo has none (WebDAV clients and the web client only). Nextcloud/OpenCloud-style sync
  would be a later choice.
* People and group membership are S2's: SMB on DOD needs the AD/IdM accounts; the web service needs S2's
  `list_people` (or Unix group members) to know who exists. File passwords are per person (action `file_password`,
  shown once).
* Consumer offline images do not carry the files images yet (A2's test pins the consumer stack list): files.yaml
  puts them on DOD offline images only. Request to A2.
* `summary.urls` (A1) for U3's places: the module's `health()` returns `public.urls` with `files`, `files_webdav`,
  `files_smb`.
