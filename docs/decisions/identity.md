# Identity, device vault, logins for things (S2)

Owner: S2, wave 2. Covers modules `identity`, `vault`, `logins` (`src/quorate/modules/`, helpers `_keycloak.py`,
`_bitwarden.py`, `_sealed.py`, `_onvif.py`, `_idhelpers.py`), stacks `identity` and `vault`, pages `people`, `vault`,
`logins` (+ `pages/_identity.js`, `pages/identity.css`), `editions/fragments/identity.yaml`,
`src/files/usr/share/quorate/identity/` (kiosk session), tests `tests/test_identity_*.py`, `tests/s2tools.py`,
`tests/ui/identity.test.mjs`, `tests/ui/identity-fake.js`, `tests/ui/screenshots_identity.py`. Research date 26 Nov 2026.

Jim's requirement: one login per person across all services; devices join (S1); a vault of unique admin passwords for
routers, cameras, switches and printers; dedicated logins for TVs, kiosks, CIPHER capture stations and services.

## 1. Decisions

| Question | Decision | Why |
|---|---|---|
| Identity provider | **Keycloak 26.8.1** (`quay.io/keycloak/keycloak:26.8.1`, Apache-2.0) + Postgres 17, every edition, realm `quorate` at `https://auth.<domain>` | OIDC and SAML, groups claim, admin REST API (everything is automated), brute-force protection, password policies, TOTP, X.509 (smart card) sign-in, LDAP/Kerberos federation for later, and the only mainstream open IdP with a documented **FIPS 140 mode** (BC-FIPS). ~265 MB compressed image, ~600 MB RAM. |
| Apps without single sign-on | **oauth2-proxy 7.15.4** behind host nginx `auth_request`, sessions in **Valkey 8.1** (BSD-3, memory only) | One gateway sign-in in front of Homepage, Dockge, the *arr apps ... Per-host cookies (no cookie shared across apps), admin tools limited to `quorate-admins` (`allowed_groups`), phone-app API paths left to the apps' own keys. Valkey because the Keycloak session made the cookie > 4 KB, which nginx refused (seen in the end-to-end run). |
| FreeIPA for DOD | **Not now.** Keycloak keeps the people; DOD desktops get local accounts that U3's SSSD proxy domain (`quorate-local`) serves, so `quorate-smartcard map` works. | FreeIPA wants httpd on 443 (the gateway's port), its own CA (Dogtag), DNS and a dedicated host name; in a container it is unsupported for production. Its value (one directory for many workstations, central certmap/HBAC/sudo) matters when there are several desktops; then the right move is joining the organisation's existing IdM/AD (`realm join`, config in `/etc/sssd/conf.d/60-*.conf`) and Keycloak LDAP federation. Recorded as a follow-up. |
| Vault, consumer | **Vaultwarden 1.37.4** (`vault.<domain>`), SSO through Keycloak (Vaultwarden ≥ 1.35 has OIDC SSO); Quorate is a member that owns the organisation "Quorate" and its **Devices** collection | People keep their own passwords; device passwords go to the collection, shared with administrators automatically (Quorate invites them and confirms them with the organisation key once they made their vault). |
| Vault, DOD | **No Vaultwarden.** A sealed store kept by the system OpenSSL: CMS AuthEnvelopedData, **AES-256-GCM**, key wrapped with **RSA-OAEP-SHA-256** (RSA 3072), recovery copy of the key (PKCS#8 PBES2, AES-256, 600 000 PBKDF2-SHA-256) behind a one-time recovery key | Vaultwarden/Bitwarden cryptography runs in Rust/JS libraries that are not FIPS-validated. The sealed store uses only the OpenSSL FIPS provider (validated certs #5482/#5373 with A2's `validated` stream; "FIPS mode, not validated binaries" with `current`). Look again = an administrator's explicit action, written to `/var/log/quorate/vault.log` and the journal. |
| Bitwarden crypto on the server | Done by Quorate in Python with **python3-cryptography** (Fedora 45: 50.0, EL 10: 49.0, both checked with repoquery) | Bitwarden is end-to-end encrypted: putting an item in a collection needs the client-side scheme (PBKDF2/HKDF, AES-CBC+HMAC EncStrings, RSA-OAEP for organisation keys). Stdlib has no AES. Imported lazily, consumer editions only. |
| One-time passwords | `Kx7m-Qp4t-Wn9h-Rc3v`: 16 characters from 56 that cannot be mixed up, ~92 bits, meets the DOD policy | Read out or typed from the screen; Keycloak marks it temporary (UPDATE_PASSWORD). |
| Invites | One-time password + QR of the sign-in page by default; **email invitation** (Keycloak execute-actions-email, 3 days) when a mail server is set | Keycloak has no API that returns an invitation link without sending mail. |
| People without email | `<user>@<domain>`, marked made-up (not shown) | Vaultwarden and oauth2-proxy need an email claim. |
| Groups | Blueprint 3.8 exactly; `quorate-users` for every person; `quorate-admins` also get Keycloak's `realm-admin` for the realm console | |
| Admin access to Keycloak | First start: `KC_BOOTSTRAP_ADMIN_CLIENT_*` (secret in `.env`, 0600); Quorate then makes its own master-realm service client `quorate-setup` (role `admin`, secret `identity.admin-client`) and deletes the bootstrap client | No human admin in the master realm; no default credentials. |
| Logins for things | tv = Jellyfin viewer (Plex Home needs plex.tv: told); kiosk = local user + `cage` + Firefox kiosk (consumer may autologin via SDDM; DOD never); capture = cipher `add_capture_account` via the engine (absent → `ok: false`, plain words); service = Keycloak client-credentials client `svc-*` | Least privilege per thing; removable without touching a person. |

### Realm settings

| | Consumer | DOD |
|---|---|---|
| Password policy | length 10, not user name/email | length 15, upper/lower/digit/special, history 5, **pbkdf2-sha512 210 000** (argon2 is not FIPS) |
| Lockout | 10 failures | **3 failures, 15 min** (NIST SP 800-171 3.1.8) |
| Session idle / max | 7 days / 30 days | **15 min / 10 h** (3.1.11) ; oauth2-proxy cookie 10 h, refreshed every 5 min |
| Second step (TOTP) | off (choice) | administrators by default (3.5.3); a smart card counts |
| Access token | 10 min (Vaultwarden needs ≥ 10) | same |

## 2. FIPS: what is true

* **Keycloak**: `KC_FEATURES=fips`, `KC_FIPS_MODE=strict` (in `/srv/stacks/identity/keycloak.env`; Keycloak refuses an
  empty value for either, so they are absent on consumer editions) with the Bouncy Castle FIPS jars in
  `/srv/appdata/keycloak/providers/`: bc-fips 2.1.3, bctls-fips 2.1.25, bcpkix-fips 2.1.13, bcutil-fips 2.1.8 (the
  versions in Keycloak's FIPS guide <https://www.keycloak.org/server/fips>; SHA-256 pinned in `identity.py`, checked
  against Maven Central's own `.sha256` files after downloading them here). **CMVP #4943** (BC-FJA, FIPS 140-3, active,
  sunset 2030-01-16) lists **2.1.1**: whether 2.1.3 is covered must be checked on the certificate before claiming
  "validated" (POA&M otherwise). The host must be in FIPS mode; Keycloak's container inherits it. Jars come from the
  offline image (`quorate-bcfips/`, copied by the fragment's `%post --nochroot`) or Maven Central when online; without
  them Keycloak runs **without FIPS mode** and the setup, health and Accounts page say so.
* **oauth2-proxy**: `GODEBUG=fips140=on` (binary built with Go 1.26.7: Go's FIPS 140-3 mode, only approved
  algorithms). The validated **Go Cryptographic Module (CMVP #5581, 13 Nov 2026)** applies only to binaries built with
  `GOFIPS140=v1.0.0`; the upstream image is not → POA&M item (or build our own image later).
* **Postgres, Valkey**: hold password hashes (made by Keycloak's BC-FIPS) and session tickets; no TLS on the internal
  Docker network; data at rest relies on disk encryption (S4).
* **Gateway**: TLS is A1's FIPS nginx config. **Sealed vault**: system OpenSSL only. **ONVIF**: WS-Security digest is
  SHA-1 by the ONVIF standard (authentication to the camera, not protection of CUI); DOD refuses `http://` cameras.

## 3. OIDC coverage (every stack, today)

| Route | App (stack, owner) | Its own sign-in | What Quorate does | Request to the owner |
|---|---|---|---|---|
| auth | Keycloak (identity, S2) | — | the provider | — |
| vault | Vaultwarden (vault, S2) | **OIDC SSO** | wired via stack.json `oidc` (`VW_SSO_*`) | — |
| homepage | Homepage (core) | none | gateway sign-in, everyone | — |
| dockge, portainer, duplicati, crafty, tdarr | (core/monitoring/games/media) | own / none (Portainer CE: OAuth custom in its settings) | gateway sign-in, **admins only** | Portainer OAuth could be scripted after its first admin exists |
| dozzle | Dozzle (core) | forward-proxy header | gateway, admins; `Remote-User` passed | `DOZZLE_AUTH_PROVIDER=forward-proxy` only with `127.0.0.1` binding |
| uptime, scrutiny, adguard | (monitoring/network) | own / none / own | gateway, admins (`/api/push/`, `/api/badge/`, `/dns-query` stay open) | S1: AdGuard's :3080 is also on the LAN |
| filebrowser | Filebrowser (monitoring) | proxy header | gateway, everyone; `X-Forwarded-User` passed | `--auth.method=proxy --auth.header=X-Forwarded-User` |
| sonarr, radarr, prowlarr, bazarr | arr (S5) | "External" auth | gateway, admins; `/api/` (API keys) open | S5: `AuthenticationMethod=External` |
| qbittorrent, sabnzbd | arr (S5) | own | gateway, admins; API path open (still needs their own key/cookie) | — |
| seerr | media (S5) | own (OIDC in testing upstream) | gateway, everyone | wire `oidc` once Seerr releases it |
| plex | media (S5) | plex.tv | **not gated** (TV/phone apps) | — |
| jellyfin | media (S5) | SSO plugin (jellyfin-plugin-sso) | **not gated**; TVs use Jellyfin accounts (Logins > TV) | S5: plugin + `"oidc": {"client": "jellyfin", "redirect": ["/sso/OID/redirect/quorate"]}` |
| romm | games (S5) | **native OIDC** | not gated | S5: `"oidc": {"client": "romm", "redirect": ["/api/oauth/openid"], "env": {"client_id": "OIDC_CLIENT_ID", "secret": "OIDC_CLIENT_SECRET", "enabled": "OIDC_ENABLED"}}` + `OIDC_PROVIDER`, `OIDC_REDIRECT_URI`, `OIDC_SERVER_APPLICATION_URL` |
| cipher | CIPHER (S5) | own JWT accounts | not gated (API clients, capture stations) | S5: OIDC later; `add_capture_account` / `remove_capture_account` |
| (wave 2) | Open WebUI (S3), Headscale (S1), files (S4) | native OIDC (Open WebUI, Headscale) | — | use stack.json `oidc`; see 4 |

The gateway's choice is the multiselect "Ask for the sign-in in front of these apps" (defaults from the table in
`identity.py` `APPS`); apps added later follow their default.

## 4. For other areas: how an app gets SSO

`"oidc": {"client": "<id>", "redirect": ["/path"], "env": {"secret": "...", "issuer": "...", "client_id": "...",
"enabled": "..."}}` in a service of stack.json (A1's registry makes the secret, S2's provider makes the client in
Keycloak at the end of the apply). Issuer: `https://auth.<domain>/realms/quorate`; scopes `openid profile email
groups`; claim `groups` holds the group names. A container that talks to Keycloak itself needs
`extra_hosts: ["auth.${QUORATE_DOMAIN}:host-gateway"]` and the bundle `/etc/pki/quorate/ca-bundle.crt` (system CAs +
Quorate's CA, written by identity/vault) mounted and named in `SSL_CERT_FILE` (see `src/stacks/vault/compose.yaml`).
Back-channel only (no browser): `http://keycloak:8080/realms/quorate/...` on the `quorate` network works too
(`KC_HOSTNAME_BACKCHANNEL_DYNAMIC=true`; the issuer in tokens stays the https one).

## 5. Gateway hook (the one change outside my files)

`src/quorate/gateway.py`: `render_nginx(..., auth=None)` adds `auth.server_lines(route)` before `location /` and
`auth.location_lines(route)` inside it; `Gateway.commit` passes `ctx.provider("gateway-auth")` (11 lines). The
identity module registers that provider; it adds lines only while Accounts is on **and its last apply succeeded**, so
a broken sign-in never locks every app. Also adapted (exact sets that wave 2 necessarily grows):
`tests/test_core_stacks.py`, `tests/test_core_dryrun.py`, `tests/test_build_editions.py` (`==` → `<=` on stack sets),
`tests/test_quorate.py` (loopback-bound ports need no firewall opening).

## 6. Verified, mocked, not verified

**Verified against the real containers** (scratch, cleaned up): Keycloak 26.8.1 + Postgres 17 + oauth2-proxy 7.15.4 +
Valkey 8.1 + Vaultwarden 1.37.4 + nginx 1.28 with the generated config (`nginx -t` passes):
* the identity module's apply (bootstrap → own admin client, realm, profile, groups, scope, clients), the people actions;
* the full browser flow: `https://dockge.<domain>` → Keycloak → one-time password → forced new password → back to
  the app with `X-Forwarded-User: admin`, `groups: quorate-admins,quorate-users`; a Family member gets **403** at the
  admin-only app; Plex stays open;
* Vaultwarden: Quorate's account (invite + `register/finish`), organisation, Devices collection, a device item through
  `add_device_credential`, rotate, invite/auto-accept/confirm of an administrator, who then decrypts the item with
  their own keys; the Argon2id `ADMIN_TOKEN` made by python3-cryptography; Vaultwarden fetches Keycloak's discovery
  through `host-gateway` with the bundle (200). Smart-card flow: the X.509 execution placement was checked on 26.8.1.

**Mocked in the tests** (`MemoryKeycloak`, `MemoryVaultwarden` in the package, also used by `--dry-run`): 47 Python
tests + 10 jsdom tests. Real `openssl` in the sealed-vault tests (CMS AES-256-GCM/RSA-OAEP-SHA-256 checked with
`openssl cms -cmsout -print`).

**Not verified**: FIPS strict mode on a FIPS host; a real CAC/PIV through nginx `ssl_verify_client optional_no_ca` and
Keycloak's X.509 authenticator; Jellyfin's API (fake only); a real ONVIF camera; the kiosk session (cage/Firefox)
and SDDM autologin; SDDM's handling of an expired password (DOD `chage --lastday 0`); Vaultwarden's SSO login in the
web vault; email invitations against a real mail server.

### The system-use notice on the sign-in page (F1, R1-009)

The realm's `displayNameHtml` is the chosen notice (`/etc/quorate/notice.txt`, escaped, in paragraphs; the plain
title "Quorate" when none is chosen): every sign-in page of the realm (password, smart card, reset) shows it above
the form, in both Keycloak login themes, with no theme of our own. It is set with the realm settings and again by
the provider at the end of every apply (the compliance module writes the notice after Accounts in the first setup),
and its hash is recorded for the compliance check. Not verified against a running Keycloak here (the long text in
the header; the realm attribute is a CLOB in current Keycloak).

Every Linux password Quorate sets (computer accounts here, kiosk screens in logins) goes through
`_idhelpers.set_system_password`: `chpasswd --crypt-method SHA512 --sha-rounds 100000`, stdin only, 60 s limit
(I2's live AlmaLinux 10 finding: without `-c`, chpasswd went through PAM and took minutes).

## 7. Gaps and follow-ups

* Desktop computer accounts have their **own** password (set to the same one-time password at first); no sync with
  Keycloak without a directory (FreeIPA/AD join: follow-up).
* oauth2-proxy and Go module: POA&M until a `GOFIPS140=v1.0.0` build; BC-FIPS version vs certificate (2.1.3 vs 2.1.1).
* DOD sealed-store key sits on the same disk (root 0600; protection = disk encryption + root separation); TPM sealing later.
* Kiosk accounts are shared: displays only on DOD (said in the UI).
* oauth2-proxy warns that `--trusted-proxy-ip` is unset (only nginx reaches its loopback port; containers on the
  `quorate` network could reach it directly).
* `cage` 0.2.0 on EPEL 10 vs 0.3.1 on Fedora: `-s` flag checked in docs only.
