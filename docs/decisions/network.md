# Network, firewall, remote access and devices (S1)

Owner: S1, wave 2. Covers `src/quorate/modules/{network,firewall,remote_access}.py` and their helpers
`_netlib.py` (pure: plans, renderers, parsers) and `_safechange.py` (confirm-or-undo), the stacks `network`
(AdGuard Home) and `headscale`, `editions/fragments/network.yaml` (Tailscale moved out of `core.yaml`, as A2 asked),
the pages `pages/network.js`, `pages/devices.js`, `pages/_netui.js`, `pages/network.css`, and the tests
`tests/test_network_*.py`, `tests/netcommon.py`, `tests/ui/network*.{mjs,js,py,json}`. Research date 26 Nov 2026.

## Run it

| What | Command |
|---|---|
| Unit and dry-run tests | `python3 -m pytest tests/test_network_*.py` |
| The generated files checked by the real tools (firewalld, nft, unbound, dnsmasq, libreswan, headscale) in throw-away containers | `QUORATE_NET_VALIDATE=1 python3 -m pytest tests/test_network_tools.py` (images `s1-validate:fedora45` / `s1-validate:el10`: `fedora:45` / `almalinux:10` + `dnf install firewalld unbound dnsmasq nftables libreswan NetworkManager`; `headscale/headscale:0.29.7`) |
| Page tests (jsdom) | `tests/ui/run.sh` (includes `tests/ui/network.test.mjs`) |
| UI samples from the real modules | `python3 tests/ui/network_samples.py` (a test fails when they go stale) |
| Screenshots | `python3 tests/ui/network_screenshots.py` → `/opt/quorate-dev/shots/quorate2/network/` (consumer-dark, dod-dark; desktop and phone; fails on console errors or CSP violations) |

Validation result (26 Nov 2026): every firewall profile (consumer home; consumer router + VPN egress + kill switches;
DOD NIST with admin networks, enclave, egress allow list, IPsec pool) passes `firewall-offline-cmd --check-config` on
**Fedora 45 (firewalld 2.5.2)** and **AlmaLinux 10 (firewalld 2.4.3)**; the guard passes `nft -c`; unbound 1.26,
dnsmasq 2.90, libreswan 5.4 (`ipsec addconn --checkconfig`) and `headscale configtest` (0.29.7) accept their files.
The real run found one bug the unit tests had not (a catch-all `log` rich rule is invalid in firewalld): fixed.
The IPsec test makes real certificates with openssl from A1's CA and checks chain, name constraints, PKCS#12 and CRL.

## Decisions

### Firewall (module `firewall`, order 36, optional, on by default in every edition)

* **Zones written as files**, not `firewall-cmd --permanent` calls: `/etc/firewalld/{zones,policies,ipsets}/quorate-*.xml`
  plus `DefaultZone`, `LogDenied`, `StrictForwardPorts` in `firewalld.conf`; `firewall-cmd --check-config` must pass
  or the previous files come back; then `--reload`. NetworkManager connections carry their zone
  (`connection.zone`, firewalld's own advice for NM-managed interfaces); stale Quorate zones are cleared.
* **Per-module rules instead of Quorate 1's `quorate` service.** The plan is built from what is enabled (gateway →
  http/https, share → samba, network → dns/dhcp, host-network stacks → `plex`/`dns`, IPsec → `ipsec`, Headscale's relay
  → `stun`) plus every `ctx.firewall.allow()` request, recorded per module in `/etc/quorate/firewall-requests.json`
  by `FirewallProvider` (`ctx.provide("firewall")`). A module that is switched off loses its ports. `allow("quorate")`
  is ignored while the module is on; switching the module off restores Quorate 1 behaviour (public zone + the
  `quorate` service).
* **App pages only through the gateway.** AdGuard Home now listens on `127.0.0.1:3080` (its page: `https://adguard.<domain>`).
  Docker-published ports bypass firewalld's zones, so the consumer option *Open apps only by their names*
  (default on when Quorate's DNS names are on) loads a small nftables table `inet quorate_guard` (unit
  `quorate-firewall-guard.service`) that rejects forwarded, DNAT'd TCP to the published ports of apps that have a
  gateway route, except the ones the person keeps (default Jellyfin, for TV apps). Traffic from the host and the
  container bridges passes. DOD: `StrictForwardPorts=yes` (firewalld ≥ 2.3: published container ports are refused
  unless firewalld forwards them; AlmaLinux 10's file says `no`, so Quorate sets it) and on firewalld < 2.3 (EL 9) the
  guard drops every DNAT'd forward instead. DOD stacks bind 127.0.0.1 anyway (A1).
* **Consumer "home" profile**: zone `quorate-lan` (target default = reject) with the needed services + SSH, Cockpit,
  mDNS; `quorate-remote` (tailscale0) gets the same apps (Quorate 1 put tailscale0 in `trusted`). "Strict" keeps only
  the gateway, DNS/DHCP and the Control Center.
* **DOD "NIST SP 800-171" profile**: default zone `drop`; `quorate-cui` (target DROP) holds the allow list; denied
  packets logged (`LogDenied=unicast`); optional `quorate-admin` (sources = administrator networks) is the only place
  Cockpit/SSH answer; optional **outgoing allow list**: policy `quorate-egress` (HOST → ANY, REJECT) accepting the
  update hosts (resolved into ipsets, re-resolved daily by `maintain()`), the site networks, DNS servers, DHCP;
  optional **CUI enclave VLAN** (NetworkManager `vlan` connection `quorate-cui`, zone `quorate-cui`; the untagged
  network becomes `quorate-lan` with no CUI services); the Tailscale/Headscale zone is administration-only (Cockpit,
  SSH). IPsec clients come from a source pool → zone `quorate-vpn`, policies `quorate-vpn-cui` (ACCEPT to the CUI
  zone) and `quorate-vpn-out` (REJECT to ANY): **no split tunnelling** on the server side.
* **Nobody is locked out silently.** Before writing, the module lists the live Cockpit (9090) and SSH (22) sessions
  (`ss`), finds each one's zone (`ip route get`) and **refuses** a plan that would cut one off, naming the address.
  Changes that narrow management (admin networks, a new VLAN, or DOD's default-drop when no session could be checked)
  are armed with the undo timer below.

### Confirm or undo (`_safechange.py`)

Like a display-mode change: before a risky change the module copies the files it will touch (and notes the ones that
will appear), asks NetworkManager for a **checkpoint** (`CheckpointCreate`, flags delete-new-connections |
disconnect-new-devices | allow-overlapping; NetworkManager rolls back by itself 60 s after Quorate's own timer, even if
Quorate cannot run) and starts a transient timer: `systemd-run --on-active=180s quorate-setup action <module> revert`.
`action network confirm` (the **Keep** button; it also keeps a pending firewall change) stops the timer and destroys
the checkpoint; `revert` restores the files, removes the ones made meanwhile, rolls NetworkManager back, reloads
firewalld and restarts/stops the units involved. A failure during the change reverts at once. Status:
`modules.network.pending` / `pendings` and `modules.firewall.pending`: `{module, reason, deadline, seconds_left,
action: "confirm", revert_action: "revert", reach: [url on the new address]}`. Armed: a new address, router mode on/off
or changed, the VPN for the server itself, narrowed management. Not armed: anything that does not change reachability.

### Network (module `network`, order 35, optional; on by default for consumer editions, off for DOD)

* **Address**: `keep` (default: what the installer or Cockpit set), DHCP or fixed (nmcli on the port's connection).
* **DNS names**: a record for every route in `/etc/quorate/routes.json` plus the domain, `<hostname>.<domain>` and the
  person's own names. Consumer: **AdGuard Home** (the `network` stack, now installed by this module, image pinned
  `adguard/adguardhome:v1.0.0`, checked on Docker Hub: amd64 + arm64). Its first-run set-up goes through its own API
  (`/control/install/configure`) with an admin password made on the server (`ctx.secrets`, shown once with
  `secret_reveal`); AdGuard stores only a bcrypt hash. Rewrites via `/control/rewrite/*`; curl reads URL, user and body
  from stdin (`curl -K -`), never the command line. Quorate removes only its own rewrites (under the domain, pointing at
  this server). DOD: **unbound** (decision: unbound, not dnsmasq) because it uses the system OpenSSL (the FIPS
  provider) for DNSSEC and DNS-over-TLS, is in BaseOS/AppStream on EL 9 and 10, and serves a `static` local zone with
  explicit `local-data` per route; dnsmasq's DNSSEC uses nettle, outside the FIPS boundary. `unbound-checkconf` must
  pass. A path unit `quorate-dns-sync.path` (`PathChanged=/etc/quorate/routes.json`) runs `action network sync_dns`
  whenever a later module adds a route (the gateway writes routes at the end of an apply). No route-dependent state
  is kept on disk (the "second apply changes nothing" test).
* **DHCP server**: dnsmasq in DHCP-only mode (`port=0`) as `quorate-dhcp.service` with its own config
  (`/etc/quorate/dhcp/dnsmasq.conf`), one interface, reservations (`dhcp-host`), leases in
  `/var/lib/dnsmasq/quorate.leases` (they feed the device list as `via: lan`). ISC dhcpd is gone from EL 10/Fedora;
  Kea would be heavier for the same job.
* **Router mode** (two ports): WAN connection DHCP + zone `quorate-wan` (DROP, masquerade), LAN connection with a fixed
  address (default 192.168.50.1/24) + zone `quorate-lan`, policy `quorate-lan-wan`, IPv4 forwarding, DHCP and DNS on
  the LAN side. **IPv6**: `off` (default; nothing bypasses the firewall) or `pass` (NetworkManager `ipv6.method shared`
  = prefix delegation + router advertisements). Needs the firewall module (refused in plain words otherwise) and two
  ports; always armed with the undo timer (3 minutes) and a big warning in the form.
* **VPN egress** (consumer only): the page imports a WireGuard file (`action network import_vpn`, text on stdin):
  parsed and checked (one peer, keys, endpoint) without logging keys, then `nmcli connection import type wireguard`
  (connection/interface `quorate-vpn`, zone `quorate-vpnout`, keys only in NetworkManager's root-only keyfile; the
  temporary copy is deleted). Route **this server** (auto default route), **chosen devices** (routing rules
  `from <ip> table 51820` on the always-up home-side connection, plus a `blackhole` default in table 51820 there: a
  routing-level kill switch) or both. Firewall kill switches: `quorate-killhost` (HOST → internet side, REJECT except
  the VPN endpoint, the home network and DHCP) and, in router mode, `quorate-killsw` (chosen devices may not leave by
  the WAN). Devices must use this server as their router (router mode, or the DHCP server).

### Remote access (module `remote-access`, order 50) and devices

* **Tailscale** (consumer default): A1's port kept (`login` and Quorate 1's `tailscale-login` unchanged: A1's tests
  pin their output); a new `connect` action returns the Control Center's keys (`url`, `qr`, `values.auth_url`).
* **Headscale** (consumer; stack `headscale`, image pinned `headscale/headscale:0.29.7`, host networking: listens on
  127.0.0.1:8700 behind the gateway, STUN on 3478/udp for the embedded relay). Config written by the module as JSON
  (valid YAML; no YAML library on the server): `server_url`, relays `public` (Tailscale's DERP map) / `embedded` /
  `both`, MagicDNS with split DNS for the Quorate domain and `extra_records_path` (the app names at the server's
  tailnet address, kept by the DNS sync), `policy.mode: database`. **OIDC** through the stack's `oidc` key: when S2's
  identity provider is there, `oidc.issuer`/`client_id` and `client_secret_path` (a 0600 file) are written, PKCE on.
  The server joins its own Headscale with a one-hour key passed as `--auth-key=file:` (never on the command line).
  CLI per 0.29 (checked in its source): `users create/list`, `preauthkeys create --user <ID> --expiration 24h`,
  `nodes list/delete --identifier`, `-o json`. The stack is consumer-only for now (A1's test pins DOD stacks to core,
  monitoring, network); the module offers Headscale in DOD as soon as the stack lists DOD editions.
* **DOD**: off by default. **IPsec** (libreswan 5, IKEv2 only): `ike=aes256-sha2_384;dh20,aes128-sha2_256;dh19`,
  `esp=aes256_gcm16,aes128_gcm16`, ECDSA certificates (server: SAN `vpn.<domain>` + the public address; device:
  `<device>.<person>.devices.<domain>`, inside A1's CA name constraints), `leftsubnet=0.0.0.0/0` + `narrowing=no`
  (every device sends everything through the tunnel), address pool, DNS pushed. Keys in libreswan's NSS database
  (password-protected for FIPS mode, `/etc/ipsec.d/nsspassword` 0600). On the very first apply the CA is made early
  (A1's `CertificateAuthority.ensure`) so IPsec does not wait for a second Apply. Tailscale/Headscale only as
  "administration (no CUI)" with the WireGuard-is-not-FIPS warning; DOD images never carry Tailscale (A2's build
  checks it): choosing it downloads it from pkgs.tailscale.com.
* **Device actions (blueprint 3.9a)**: `list_devices` merges Tailscale peers (`tailscale status --json`), Headscale
  nodes, IPsec sessions (`ipsec trafficstatus`), DHCP reservations and leases, with names/owners/kinds from the
  registry `/etc/quorate/devices.json` (0640, no secrets). `enroll_device`: Tailscale → download link QR (no API key,
  so no auth key); Headscale → one-time 24-hour pre-auth key in `secret` + the login server as QR + per-kind steps;
  IPsec → device certificate, a PKCS#12 (AES-256-CBC, PBKDF2, SHA-256 MAC: FIPS-friendly) with a one-time password in
  `secret`, Apple `.mobileconfig` and strongSwan `.sswan` profiles in `/var/lib/quorate/devices/<id>/` (0600; the page
  downloads them through Cockpit), QR = the CA certificate to trust first. `remove_device`: Headscale node deleted /
  key expired; IPsec certificate revoked (CRL made with `openssl ca -gencrl`, imported into NSS); Tailscale devices can
  only be forgotten here (removal needs the admin console). `trust` returns the CA QR (`/quorate-ca.crt`).

### NIST SP 800-171 (rev. 2, as CMMC L2 uses) mapping

`status()["controls"] = [{"id", "state": met|partial|not_met, "evidence"}]`, DOD editions only. Each control id is
reported by one module.

| Control | Module | Met when |
|---|---|---|
| 3.13.1 boundary protection | firewall | firewalld running, default zone `drop`, NIST profile |
| 3.13.6 deny by default | firewall | every Quorate zone DROP; evidence lists the allow list and the egress state |
| 3.4.7 nonessential ports | firewall | only enabled modules' services are open |
| 3.13.3 separate management | firewall | administrator networks set (else not met) |
| 3.14.6 monitor traffic / 3.3.1 audit records | firewall | partial: denials logged; review/retention are the organisation's (S4) |
| 3.1.20 external connections | firewall | outgoing allow list on with entries (containers not covered: said) |
| 3.1.3 CUI flow | firewall | partial: CUI zone only, enclave VLAN when set |
| 3.1.12, 3.1.13, 3.1.14, 3.1.15, 3.5.2 | remote-access | IPsec only, FIPS algorithms, per-device certificates, overlay admin-only |
| 3.13.7 split tunnelling | remote-access | `leftsubnet=0.0.0.0/0` + `narrowing=no` + the vpn-out REJECT policy |
| 3.13.8, 3.13.15 | remote-access | ESP AES-GCM / TLS; certificate authentication with revocation |
| 3.13.11 FIPS-validated crypto | remote-access | partial with FIPS mode on (validated binaries depend on the EL stream: S4 says which) |

The page says plainly that Quorate helps meet these and shows evidence; it does not make anyone CMMC certified.

### Pages

`pages/network.js` (order 35): address, app names, firewall, internet/VPN (consumer) or controls (DOD) tiles; a
**Keep / Undo now** banner with a countdown for pending changes; tabs App names / Firewall (zones, what each answers,
from where; policies) / Network ports / NIST SP 800-171 (DOD); side cards for routing/DHCP, the VPN service (import
dialog: file or paste) and remote access. `pages/devices.js` (order 25): devices per person (online first, state,
connection badge, remove with a plain confirmation), **Add a device** sheet (whose, name, kind, connection when more
than one) → QR, steps, one-time key/password (`SecretReveal`), profile downloads; **Trust this server** (CA QR and
per-platform steps). Styles in `pages/network.css` (loaded by a `<link>`: allowed by Cockpit's CSP); Quorate Field
stays flat. Settings themselves are edited in Setup (`#/wizard/network|firewall|remote-access`).

### The undo timer and a running setup (F1, R1-004)

`SafeChange.begin()` during an engine apply marks the change `after_setup`: its countdown (and NetworkManager's
checkpoint, through `CheckpointAdjustRollbackTimeout`) starts in `_safechange.arm_waiting()`, which the engine calls
at the end of every apply, so the wizard's "Keep?" gets the full 3 minutes. The `revert` action (the timer and the
Undo button) takes the setup lock: while an apply runs it postpones itself a minute at a time (NetworkManager's
checkpoint a minute behind); an apply that died leaves the lock free, and the undo runs. `SafeChange.end()` records
the hashes of what the module's own change left; the undo puts back or removes only files still as that change left
them (the firewall module's zones of the same apply stay), then puts the module's saved choices back, lets the
firewall follow (router-mode zones go) and marks the part "Not kept" (`ok: false`). Tests:
`tests/review/test_r1_network_revert.py`, `test_r1_network_timing.py`.

## Not done / open

* Nothing has run on a real machine (by the rules): NetworkManager checkpoints, router mode, nmcli VPN import,
  libreswan NSS in FIPS mode and AdGuard's install API are exercised in dry runs; their *files* are checked by the real
  tools. First real test: router mode and the undo timer on a two-port test box.
* Headscale on phones needs this server's CA trusted (Android apps ignore user CAs: a public name/certificate for the
  Headscale address is the robust answer; the gateway has no ACME yet). Away-from-home Headscale needs port 443 (and
  3478/udp for the embedded relay) forwarded.
* Tailscale (SaaS) enrolment cannot hand out auth keys or remove machines without an API token; not asked for.
* The egress allow list covers this server, not containers' own outgoing traffic.
* Two firewall changes in one Apply share one pending entry per module; the Keep button on Network keeps both.

## Requests for other areas

* **U5 / U1 (wizard)**: after an apply, show `status.modules.<id>.pending` (network, firewall) as a "Keep these
  settings?" step that calls `action <module> confirm`, with `reach[0]` as the link on the new address. Without it a
  risky change made in the wizard is undone after 2–3 minutes (safe, but surprising).
* **U1**: an `api.readFile(path, {binary, superuser})` in `api.js` (the Devices page uses `cockpit.file` directly for
  profile downloads); `ctx.firewall` cannot know which module calls it, so the provider reads `ctx.gateway._owner` (A1:
  a public "current module" on ctx would be cleaner).
* **A1 / U4**: Homepage links are still `http://<ip>:<port>`; with "apps only by their names" on they should use the
  gateway names (`https://<route>.<domain>`), which now resolve on the LAN. AdGuard's link (`:3080`) only works through
  the gateway now.
* **A2**: `server.yaml` still lists `network` among Quorate 1's consumer stacks (now also in `network.yaml`; the line can
  go). I regenerated the reference `kickstart/quorate.ks` (services/packages order changed when Tailscale moved).
* **S4**: aggregate the `controls` above; 3.3.1 retention and 3.13.11 validated-binary status are yours to complete.
* **S2**: `identity list_people` is used by the Devices page for "Whose device" (falls back to typing a name).
