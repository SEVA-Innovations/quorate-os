# Directory: FreeIPA / IdM, Active Directory, FreeIPA on the Quorate machine (S8)

Owner: S8, wave 3 (Jim's decision of 26 Nov: "add FreeIPA"). Area: `src/quorate/modules/directory.py` and its helpers
`_directory_conf.py` (pure renderers; also the httpd drop-in's script), `_directory_run.py` (passwords on stdin for
FreeIPA's installers), `_directory_kc.py` (Keycloak federation), `_ipa.py` (FreeIPA JSON-RPC + `MemoryIPA`);
`src/cockpit/quorate/pages/directory.{js,css}`; `editions/fragments/directory.yaml`; `tests/test_directory_*.py`,
`tests/dirtools.py`, `tests/ui/directory.test.mjs`, `tests/ui/directory_fixtures.py`, `tests/ui/directory/`,
`tests/ui/directory_shots.py`. Research date 26 Nov 2026. Quorate *helps* meet NIST SP 800-171 requirements; it does
not make anyone compliant.

## 1. What it does

Module `directory` (optional, off by default, order 42, every edition; not on the DGX OS layer). Three modes:

| Mode | How | Who manages people |
|---|---|---|
| `join-ipa` | `ipa-client-install --unattended` (administrator's password, or a one-time enrolment password) | Quorate, through its own role and keytab (admin join), or the IdM admins (one-time password) |
| `join-ad` | `realm join --client-software=sssd --membership-software=adcli\|samba` (password on stdin) | AD's own tools (read only in Quorate) |
| `host-ipa` | `ipa-server-install --unattended` from the base OS's RPMs, its httpd on loopback ports, the gateway's SNI front on 443 | Quorate (People page), FreeIPA's console |

While a directory is on: SSSD serves its accounts on this machine (sudo rules, home folders through oddjob),
`/etc/sssd/conf.d/60-quorate-directory.conf` adds Quorate's settings, Keycloak federates it read-only (web sign-in
with directory accounts; blueprint 3.8 groups map by name), the identity module's people actions write to FreeIPA,
Files can make Samba a domain member (FIPS-compatible SMB), smart cards sign in directory accounts, and DOD editions
report 800-171 controls. Everything is undone when it is switched off (a hosted directory only by an explicit
"Remove the directory", which names the domain).

## 2. Decisions

| Question | Decision | Why |
|---|---|---|
| **FreeIPA on the Quorate machine: how to avoid the 443 clash** | **The RPMs on the host (not a container), FreeIPA's httpd moved to `127.0.0.1:8980/8981`, and the gateway's nginx owning 443 as an SNI router** (`stream` + `ssl_preread`): FreeIPA's names (`<host>.<domain>`, `ipa-ca.<domain>`) pass through untouched to its httpd (TLS end to end), every other name goes to the gateway's HTTPS servers on `127.0.0.1:8982` with the PROXY protocol. Port 80: a server block for FreeIPA's names proxies to `127.0.0.1:8980` (CA certificate, OCSP, CRL). | See 2.1. Robust to address changes (one IP, no second LAN address), keeps FreeIPA exactly as Red Hat supports it (FIPS, SELinux, STIG scans, fapolicyd trust all apply to RPM files), and FreeIPA's own TLS session is never terminated by nginx, so Kerberos (SPNEGO), client certificates (RA agent `/ca/agent`, smart-card web login) and its Referer/CSRF checks behave as on any IdM server. |
| FreeIPA's DNS | **No BIND** (`--no-host-dns`, no `--setup-dns`). Quorate writes the records an IdM server without DNS needs (what `ipa dns-update-system-records --dry-run` lists: Kerberos/kpasswd/LDAP SRV, the realm TXT, `ipa-ca` A) to `/etc/unbound/conf.d/quorate-directory.conf` (DOD, S1's unbound) or AdGuard Home `$dnsrewrite` rules between markers (consumer); with Quorate's DNS off the page lists them to add to the site's DNS. | BIND would want port 53 that unbound/AdGuard hold, and S1 already runs the site's resolver; unbound uses the system OpenSSL (FIPS). Checked in AlmaLinux 10.3: `unbound-checkconf` passes next to S1's static zone and `dig` answers the SRV, TXT and A records. |
| FreeIPA's CA vs Quorate's CA | **Separate roots.** FreeIPA keeps its integrated Dogtag CA (its own root, RSA 3072); the gateway keeps Quorate's ECDSA P-384 root and its certificates. The IdM CA goes into Keycloak's trust store (LDAPS) and is shown on the page (subject, end date). | Quorate's root is `pathlen:0` and name-constrained (core.md): it cannot and should not sign a subordinate CA, and chaining Quorate's under IdM would change every device's trust. Phones and laptops only need Quorate's CA (apps go through the gateway); enrolled Linux clients get IdM's CA automatically. CA-less IdM (certificates from Quorate's CA) was rejected: manual renewals with the Directory Manager password, no OCSP/CRL, no PKINIT, less tested with ECDSA in FIPS mode. |
| Passwords for FreeIPA's installers | `python3 -I _directory_run.py ipa-client-install … < {"options": {"--password": …}}`: the password is added to that process's own `sys.argv` and the installed tool runs in the same process (`runpy`); `/proc/<pid>/cmdline` keeps the original words. `kinit` gets passwords on stdin, `ldapmodify` gets LDIF on stdin, curl gets JSON-RPC bodies on stdin. | FreeIPA's installers take passwords only as options. One FreeIPA path stays: with a **one-time enrolment password**, `ipa-client-install` itself runs `ipa-join -w <otp>` (and ipa-join runs `ipa-getkeytab -w`), read in `ipaclient/install/client.py` and `client/ipa-join.c` (FreeIPA master, the same in 4.13.4). That password is single-use and spent by the call; the administrator-password path never reaches a command line (client.py `kinit_password` → stdin). Said in the form's help and here. |
| Quorate's rights in a directory | A service principal `quorate/<fqdn>` with the role "Quorate people managers" (privileges User Administrators, Group Administrators, Modify Group membership, Certificate Identity Mapping Administrators) and a keytab `/etc/quorate/directory/quorate.keytab` (0600). Routine work: `kinit -k` into a private ccache under `/run/quorate/directory` (0700), destroyed after. | No administrator password is kept for a joined domain. Hosting keeps the Directory Manager and admin passwords root-only in `/etc/quorate/secrets/` (recovery, replicas, removal); the admin one is shown on request (audited). |
| Keycloak federation | LDAP user storage `quorate-directory`, **READ_ONLY**, vendor `rhds` (389 DS) or `ad`, `ldaps://<server>` with the trust-store SPI, users filtered to `memberOf=quorate-users`, group mapper for the blueprint 3.8 groups only (`groupOfNames`/`member`, READ_ONLY, LOAD_GROUPS_BY_MEMBER_ATTRIBUTE), binding as `uid=quorate-sso,cn=sysaccounts,cn=etc,<base>` (password made here, LDIF over GSSAPI). AD/one-time joins: the admin gives a bind account. The keycloak container resolves the server through `extra_hosts` (`QUORATE_DIRECTORY_HOST/ADDRESS` in the identity stack's `.env`; `host-gateway` when hosting). | Writable LDAP from Keycloak would create entries without FreeIPA's Kerberos principals and policies; READ_ONLY keeps the directory the one source. Existing Keycloak people (and the administrator, who may be called `admin` like FreeIPA's own) stay local, shown as "local" on the People page. |
| People actions | `identity` delegates `add_person` (when the directory is writable) and `reset_person` / `set_groups` / `remove_person` (when the person is in it) to the directory provider: `user_add` with a one-time password (FreeIPA expires an administrator-set password, so it must be changed at the first sign-in: 3.5.9), group membership, `passwd` + unlock, `user_del`; last-administrator and self-removal checks as S2's. `list_people` merges directory people first. | One place for people once a directory exists; same result shape (blueprint 3.9a), so S2's page needs no change. |
| Active Directory in FIPS mode | **Refused on DOD editions** (the option is shown disabled with the reason; apply refuses). Offered on consumer editions. | AD's Kerberos keys are AES-SHA1 (RFC 3962); the RHEL 9/10 FIPS policy permits only `aes256-cts-hmac-sha384-192` and `aes128-cts-hmac-sha256-128`, and "a FIPS 140-3 compliant application cannot interoperate with Active Directory" (A. Bokovoy, sambaXP 2023). Re-enabling SHA-1 (`AD-SUPPORT` subpolicies exist on EL 10: `/usr/share/crypto-policies/policies/modules/AD-SUPPORT*.pmod`) leaves FIPS 140-3 and would fight S4's FIPS-policy check. Red Hat's AD integration guide says the same for IdM–AD trusts ("If IdM is in FIPS mode, the IdM-AD integration does not work…"). |
| SSSD and PAM | `60-quorate-directory.conf` only adds to the domain section (`cache_credentials`, `krb5_store_password_if_offline`; AD: `use_fully_qualified_names`, `fallback_homedir`, `ad_gpo_map_interactive = +kde, +kde-smartcard, +kscreensaver`, and the smart-card `certmap` rule with `altSecurityIdentities`). Never `[pam]`, `[sssd]` or `quorate-local` (U3's rules). Owned root:sssd 0640 when the group exists. | `ipa-client-install` runs `authselect select sssd with-mkhomedir with-sudo --force` (ipaplatform/redhat/authconfig.py), dropping U3's `with-smartcard` and S4's `with-faillock`/`with-pwhistory`: Quorate records the features before and enables the missing ones after. `sssctl config-check` passes with U3's 40/50 snippets and both of ours (AlmaLinux 10.3, sssd 2.13.1). |
| Smart cards | IdM: certificate mapping rule `quorate-smartcard` (`<KU>digitalSignature`, maprule `ipacertmapdata` issuer+subject or the full certificate); per person `user_add_certmapdata` from a PEM (action `map_card`). Hosting: `trust_card_cas` puts U3's imported card authorities into IdM (`ipa-cacert-manage install`, `ipa-certupdate`). AD: the SSSD certmap above. | SSSD's IPA provider downloads IdM's certmap rules; U3's `pam_cert_auth` / `pam_p11_allowed_services` and CA file stay as they are, so CAC sign-in works for directory accounts on the DOD Desktop. |
| Samba as a domain member (S4's SMB in FIPS mode) | IdM: `ipa-client-samba --unattended` when Files turns SMB on (it writes the member `smb.conf`: dedicated keytab, `idmap … backend = sss`); AD: join with `--membership-software=samba`. **Not on the directory's own server**: `ipa-client-samba` refuses on an IdM server ("Cannot configure Samba as a domain member on a domain controller", read in ipa_client_samba.py 4.13.4), said in plain words. | Red Hat: in FIPS mode Samba works only as a domain member with Kerberos AES (files.md §3). IdM needs a trust controller first (`ipa-adtrust-install` on one IdM server; ipa_client_samba.py checks `trustconfig_show`): the message says so. |
| sudo / HBAC (hosting) | sudo rule `quorate-admins-sudo` (all commands for `quorate-admins`); optional HBAC rule `quorate-people` (`quorate-users` + `admins`) with `allow_all` disabled (default on DOD). Joined domains' rules are the organisation's. | 3.1.1, 3.1.5. |
| Password policy (hosting) | DOD: 15 characters, 4 classes, history 5, max life 60 days, min life 24 h, 3 failures → 15 min lockout (`ipa pwpolicy-mod`). Consumer: 10 characters, 10 failures. | Matches S2/S4 (3.5.7, 3.5.8, 3.1.8). |
| The host name | `ctx.hostname()` returns the first label (A1's context): `ipa-server-install --hostname` and client enrolment set the system name to the full name, and Quorate's names are `<hostname>.<domain>` (the system module would otherwise "rename" the machine back on every Apply). | Read in ipaserver/install/server/install.py (`tasks.set_hostname`). |
| Ports | 8980–8983 (identity block): FreeIPA http/https, gateway internal, PROXY-stripping hop; SELinux `http_port_t` for each (`semanage port -a`, else `-m`). Dogtag keeps 8080/8443 (all addresses): hosting refuses on consumer machines where qBittorrent/Crafty use them. Firewall: kerberos, kpasswd, ldap, ldaps. | |
| Packages | Fragment `directory.yaml`: every edition gets the client side (sssd-ipa/ad, realmd, adcli, oddjob-mkhomedir, krb5-workstation, openldap-clients, nginx-mod-stream, samba-common-tools, sssd-winbind-idmap, ipa-client(-samba) / freeipa-client(-samba)); DOD also `ipa-server`, `ipa-healthcheck` (air gap; inert until chosen). Consumer downloads the server packages when hosting is chosen. | Versions checked with `dnf repoquery` (26 Nov): AlmaLinux 10.3 ipa 4.13.4, sssd 2.13.1, realmd 0.17.1, adcli 0.9.3.1, samba 4.24.5, nginx(-mod-stream) 1.26.3, 389-ds-base 3.3.0, ipa-healthcheck 0.19; Fedora 45 freeipa 4.13.4, nginx-mod-stream 1.30.7, sssd 2.13.2. |

### 2.1 The 443 options compared

| Option | Verdict |
|---|---|
| **A. RPMs on the host + SNI front (chosen)** | One address; FreeIPA unmodified except two `Listen`/`VirtualHost` lines that `ipa-server-install` keeps (it sets directives by name and only adds its `Include` before `</VirtualHost>`, httpinstance.py); an `ExecStartPre` drop-in and Heal's daily upkeep put them back if an update rewrites them. Cost: when hosting, the gateway's HTTPS servers listen on loopback behind the router (client addresses kept with the PROXY protocol; FreeIPA's web clients appear as 127.0.0.1 in its httpd log, the SNI log `/var/log/nginx/quorate-sni.log` keeps the client address and name). nginx restarts (not reloads) when 443 moves between its http and stream parts. |
| B. Official container (`quay.io/freeipa/freeipa-server:almalinux-10`) with its own address (macvlan/ipvlan) | No gateway change, but: a second LAN address to plan, macvlan does not work on Wi-Fi and the host cannot reach its own macvlan child without a shim interface, systemd inside a container, upgrades by image replacement ("Establish an upgrade plan before putting the FreeIPA containers to production", the project's README), not a Red Hat-supported deployment (Red Hat's containerised IdM was a RHEL 7 technology preview), and FIPS/STIG evidence would cover the host, not the container. The almalinux-10 image also needs an x86-64-v3 CPU. |
| C. A second IP address on the host, nginx bound to the first | nginx would have to list every address it must keep (LAN, loopback, Docker bridges, IPv6) and follow DHCP changes; fragile. |
| D. nginx terminating TLS and proxying `ipa.<domain>` to httpd | Breaks FreeIPA's client-certificate paths (the RA agent's `/ca/agent`, smart-card web login) unless nginx presents a certificate itself — which would hand the RA's rights to anyone reaching nginx; Referer/cookie rewriting is fragile. Rejected. |

**Checked for real** (AlmaLinux 10.3 container, nginx 1.26.3 with `nginx-mod-stream`, httpd 2.4 + mod_ssl with
Quorate's `httpd_ports()` applied): `nginx -t` passes with the gateway config rendered `front=` and without it;
through port 443, `quorate.quorate.internal` is answered by Apache with its own certificate (verified by curl against
that CA), `files.quorate.internal` by nginx with Quorate's wildcard certificate and the app sees the client's real
address in `X-Real-IP` (PROXY protocol); port 80 for `ipa-ca.<domain>` reaches Apache, other names get the 301.

## 3. NIST SP 800-171 (Rev. 2) claims

`status()["controls"]` (S4's contract, `quorate.controls.control`), DOD editions, only while a directory is on:
3.5.1, 3.5.2, 3.5.4, 3.5.10 met; 3.5.9 met (partial for AD); 3.5.7 / 3.5.8 / 3.1.8 from the directory's actual
password policy (`pwpolicy_show`: met when ≥ 15 characters / 4 classes, history ≥ 5, ≤ 3 failures; a joined IdM's
weaker policy is reported partial); hosting: 3.1.1 (met with the HBAC rule, partial with `allow_all`), 3.1.5
partial (sudo only for quorate-admins); 3.1.2 partial; 3.5.3 partial with smart cards (desktop sign-in; network MFA
also needs Accounts' second step).

## 4. Verified, mocked, not verified

* **Verified with real tools** (scratch containers, removed): package availability (above); `sssctl config-check`
  with sssd.conf as `ipa-client-install`/`realm join` write it + U3's snippets + ours (0 issues from our files);
  `testparm` accepts both Samba member blocks (`ROLE_DOMAIN_MEMBER`; for AD the `kerberos method` line was dropped after
  testparm suggested the 4.21+ replacement); `unbound-checkconf` + `dig` (a TXT quoting bug was found this way and
  fixed); the SNI front end to end (2.1); `ipa-client-install --help` / `ipa-client-samba` / authselect handling
  read in the installed 4.13.4 code.
* **Dry-run tests** (`tests/test_directory_*.py`, 39 tests; `MemoryIPA`, S2's `MemoryKeycloak` with
  `FederationMemory`): command construction (no password in any argv; stdin carries them), SSSD placement and U3's
  files untouched, authselect features restored, rollback after a failed join, idempotence, IdM ↔ AD switching,
  switch-off, hosting (httpd ports, drop-in, SELinux ports, stream config, nginx.conf include order, gateway on
  127.0.0.1:8982 with PROXY protocol, port-80 block, `/etc/hosts`, password policy, groups, sudo, HBAC, certmap, DNS
  records, firewall), upkeep restoring httpd ports, removal giving 443 back, federation payload and removal, people
  actions through FreeIPA (also through the real curl transport: Referer header, body on stdin, keytab kinit,
  kdestroy), Samba member for Files (and its refusals), controls, health, the fragment. jsdom: 8 tests.
* **Not verified** (by the rules: no real machine, no privileged systemd container within budget): a real
  `ipa-server-install` (FreeIPA's full stack in FIPS mode), a real enrolment against an IdM or AD, `ipa-server-upgrade`
  keeping the loopback ports (the drop-in and upkeep are the safety net), Keycloak against a real 389 DS (federation
  sync, group mapping by name onto existing groups), `ipa-client-samba` and `ipa-adtrust-install` in FIPS mode,
  SELinux enforcing with nginx/httpd on 8980–8983, a CAC through IdM's certmap on the DOD Desktop.

## 5. Edits to other areas' files (small, for the coordinator)

| File (owner) | Change |
|---|---|
| `src/quorate/gateway.py` (A1) | `render_nginx(..., front=None)`: with a front, HTTPS servers listen on `front["internal"]` with `proxy_protocol` + `real_ip_header`, no IPv6 listener, and a port-80 server for `front["http_names"]`; `Gateway.commit` asks `ctx.provider("gateway-front")` for the plan and lets it write the stream file before `nginx -t` (removed again if the test fails). 25 lines; no change without the provider. |
| `src/quorate/context.py` (A1) | `hostname()` returns the first label. |
| `src/quorate/modules/identity.py` (S2) | `_directory()` + delegation at the top of `add_person`/`reset_person`/`set_groups`/`remove_person`; `list_people` merges and adds `values.directory`. 27 lines. |
| `src/quorate/modules/files.py` (S4) | `joined()` asks the directory provider first; `apply_smb` calls `prepare_samba()` on DOD before its check. 9 lines. |
| `src/stacks/identity/compose.yaml` (S2) | keycloak `extra_hosts` from `QUORATE_DIRECTORY_HOST/ADDRESS` (default `directory.invalid:127.0.0.1`). |
| `editions/*.yaml` (A2) | `- directory` after `identity` in the four editions. |

## 6. Gaps and requests

* **A2**: a repo-only package key would let DOD images carry `ipa-server` without installing it (today it is
  installed, inert). The offline consumer image does not carry the server packages.
* **S2 / U5**: the People page could show `source: directory|local` (the rows have it) and say where people live.
  Keycloak people made before the directory stay local; a "move to the directory" action is not built.
* **S4**: `ensure_unix_groups` (I1) makes local groups with the blueprint names; on a machine in a directory these
  shadow the directory's groups of the same name for local NSS lookups (files first). Files' group folders then follow
  the local group; a later step should skip local groups (or add ACLs for the directory's GIDs) when a directory is on.
  The STIG wants `GSSAPIAuthentication no`; Quorate passes `--no-sshd` on DOD so sshd stays S4's.
* **S1**: the AdGuard `$dnsrewrite` block uses S1's `curl_config` and secret name; a provider method would be cleaner.
* **U1**: the password field's strength meter is hidden on this page by CSS (a join password is not chosen here); a
  `strength: false` field key would be better.
* Replicas: the page lists the servers `server_find` reports; adding a replica from Quorate (`ipa-replica-install`,
  the runner already allows it) is not built. Time sync is left to the site (`--no-ntp`); Kerberos needs ≤ 5 minutes.

## 7. Sources

* FreeIPA source (master and the installed 4.13.4): `ipaserver/install/httpinstance.py`, `ipaserver/install/server/install.py`,
  `ipaclient/install/client.py`, `client/ipa-join.c`, `ipaclient/install/ipa_client_samba.py`,
  `ipaplatform/redhat/authconfig.py` — <https://github.com/freeipa/freeipa>.
* freeipa-container README — <https://github.com/freeipa/freeipa-container>; Red Hat, "Are Containerized Identity
  Management Services suitable for production use?" — <https://access.redhat.com/node/3393111> (answer behind login);
  RHEL 7 "Using Containerized Identity Management Services".
* A. Bokovoy, "FIPS 140-3" (sambaXP 2023) — <https://sambaXP.org/fileadmin/user_upload/sambaxp2023-Slides/Bokovoy_sXP23_FIPS_140_3.pdf>.
* Red Hat, *Integrating RHEL systems directly with Windows Active Directory* (RHEL 10) —
  <https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/10/html-single/integrating_rhel_systems_directly_with_windows_active_directory/integrating_rhel_systems_directly_with_windows_active_directory>;
  *Ensuring support for common encryption types in AD and RHEL*; *Setting up Samba on an IdM domain member* /
  *Preparing the IdM domain for installing Samba on domain members* (RHEL 9/10); *Installing Identity Management*
  (RHEL 10, FIPS compliance).
* nginx `ngx_stream_ssl_preread_module`, `proxy_protocol`, `ngx_http_realip_module` (nginx.org documentation);
  `nginx -V` of AlmaLinux 10.3's build lists `--with-stream=dynamic --with-stream_ssl_preread_module --with-http_realip_module`.
* Keycloak Server Administration Guide, "LDAP and Active Directory" (READ_ONLY edit mode, vendors, group mapper).
* realm(8) (realmd 0.17.1): `--membership-software`, `--client-software`, `--computer-ou`, password prompt on stdin.
