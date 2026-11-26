# Core engine (A1): how to build on it

The setup engine is the Python package `quorate` (`src/quorate/`, installed to `/usr/lib/quorate/python/quorate/`).
The executables in `src/libexec/` (`quorate-setup`, `-heal`, `-fans`, `-images`) only put that folder (or the
checkout's `src/`) on `sys.path` and call `quorate.cli`, `quorate.heal`, `quorate.fans`, `quorate.images`.
Standard library only, Python ≥ 3.9 (`from __future__ import annotations`, no `match`; `vermin -t=3.9-` passes).

## 1. Writing a module

One file per module in `src/quorate/modules/`. The file name is the id with `-` written `_`
(`remote_access.py` holds `id = "remote-access"`); one `Module` subclass per file. Discovery imports every file,
keeps the modules whose `editions` contain this edition and orders them by `requires`, then `order`, then id. A
file that fails to import shows up under `"broken"` in `status`; the others keep working.

```python
from quorate.module import Module, SetupError
from quorate.platform import CONSUMER            # ALL_EDITIONS (default), CONSUMER, DOD
from quorate.schema import field, option, info, warning

class Wiki(Module):
    id = "wiki"; title = "Wiki"; summary = "A wiki for the family."; group = "Apps"
    order = 72; editions = CONSUMER; requires = ("stacks",)
    optional = True; default_enabled = False

    def schema(self, ctx):
        return {"fields": [field("name", "text", "Wiki name", default="Our wiki", required=True),
                           field("admin_pw", "password", "Admin password", min_length=12)]}

    def status(self, ctx):                       # cheap, read-only, JSON-safe, never secrets
        return {"running": ctx.unit_active("docker")}

    def apply(self, ctx, choices):               # choices are checked, converted and defaulted already
        ctx.stacks.install("wiki", env={"WIKI_NAME": choices["name"]})
        if ctx.stacks.up("wiki") != 0:
            raise SetupError("The wiki did not start; its log is in Dozzle.")
        ctx.say(f"Wiki: https://{ctx.fqdn('wiki')}")

    def disable(self, ctx):                      # an optional module that was on is switched off
        ctx.stacks.down("wiki")

    def health(self, ctx):                       # Quorate Heal, every 2 minutes, as root; seconds, no network
        return {"ok": True, "detail": "", "services": [{"name": "Wiki", "ok": True}], "public": {"pages": 3}}

    def maintain(self, ctx): ...                 # once a day from Heal (renewals); raise SetupError on a problem
    def actions(self): return {"reindex": self.reindex}      # quorate-setup action wiki reindex < payload
    def reindex(self, ctx, payload): return {"ok": True}
    def providers(self, ctx): return {}          # e.g. {"identity": provider} while enabled (section 5)
```

Order numbers (blueprint 3.2) plus the core ones: system 10, gpu 15, storage 20, share 22, stacks 25, gateway 30,
network 35, firewall 36, identity 40, vault 45, logins 46, remote-access 50, files 55, ai 60, cipher 65, apps 70,
compliance 80, fans 85, updates 90.

Rules: apply is idempotent (Apply is pressed after every change); every file change goes through ctx (backups,
dry run); never format a disk; secrets only on stdin (`ctx.run(cmd, input=...)`) and in `ctx.secrets`; say outcomes
in plain words.

## 2. What the engine does with a module

* **schema** — the module's dict is completed with `id, title, summary, group, optional, default_enabled, order,
  requires`; `quorate-setup schema` adds `enabled` (current state) and `values` (saved choices). A schema may set
  `default_enabled` per edition (remote-access is off by default in DOD).
* **apply** — input `{"user", "modules": {id: choices}}`. Saved choices are merged under the given ones, then
  `quorate.schema.validate` checks every input field (types, `required` when its `when` holds, select options,
  `pattern`, `min`/`max`, `min_length`) and fills defaults; problems stop that module with
  `! <Title>: <Label>: <problem>`. The reserved key `enabled` switches an optional module on/off (absent: it keeps
  its state; first time: `default_enabled`); a module switched off gets `disable()`.
* Without `--only` every enabled module is applied (with its saved choices when none are sent). `--only a,b`
  applies those, plus requirements that were never set up. A failed module skips the modules that require it; the
  rest go on. Unexpected exceptions become one `!` line; the traceback goes to `/var/log/quorate/setup.log`.
* After a successful apply the choices are saved in `/etc/quorate/setup.json` under `modules.<id>` **without**
  `password` / `secret_reveal` fields and fields marked `save: false`; `state.<id>` keeps
  `enabled, ok, error, applied_at`. During apply `ctx.config` holds the (sanitised) choices — add derived non-secret
  values to it — and `ctx.previous` the ones saved before.
* At the end of every apply: `ctx.gateway.commit()` (routes, certificates, nginx), `ctx.firewall.commit()` when the
  firewall provider has one (S1's zones follow stacks installed after the firewall applied) and
  `ctx.identity.commit()` (OIDC clients to the provider), then `DONE` or `FAILED`. One apply at a time
  (`/run/quorate/setup.lock`). `--only` also marks the first setup done once every enabled module is applied and OK.
* **Providers**: registered at engine start for every enabled module and when an optional module is switched on;
  a module switched off takes its providers with it. `ctx.current_module` names the module whose apply, switch-off,
  action or upkeep runs (shared by every view).
* **Detached apply** (`quorate/detach.py`): `quorate-setup apply --detach [--only a,b] < request` starts the apply as
  the unit `quorate-setup-apply-<time>` (systemd-run, request in a 0600 file the unit reads and deletes) and follows
  it; `quorate-setup apply --follow [--offset N]` prints its lines from line N until `DONE`/`FAILED` (a page reload,
  another browser); `status.apply` = `{unit, started_at, only, user, state: running|done|failed}`.

`when` (engine and Control Center alike): `{key, equals|in|truthy}`, a list (all hold), `{"any": [...]}`, `{"not":
...}`; for a list value `equals` means contains. Schema keys beyond blueprint 3.3 (U1 may use them): `pattern`/`error`, `min`/`max`, `min_length`/`max_length`,
`save: false`, `locked: true` (shown, fixed to its default), `strict: false` (a select value outside the options is
passed to the module), `stack: true` (a stack toggle), action fields with `"command": ["nvidia-install"],
"streamed": true` (run that streamed command instead of `action`).

## 3. The context (`ctx`)

| | |
|---|---|
| `ctx.edition, base, arch, is_dod, is_desktop, platform, hardware` | blueprint 3.1 / 3.6 |
| `ctx.user` | the administrator who pressed Apply (`request["user"]`, else the saved one) |
| `ctx.say(t)` / `warn(t)` / `detail(t)` | `» t` / `! t` / `· t` (a line that already has a marker is kept) |
| `ctx.run(cmd, check=True, input=None, timeout=600)` | `.returncode/.stdout/.stderr`; raises `SetupError` (last lines) |
| `ctx.stream(cmd, prefix="· ")` | output passed on as it comes; exit code. `prefix=None` keeps `» ` lines of scripts |
| `ctx.which(name)`, `ctx.systemctl(*a)`, `ctx.unit_active(u)`, `ctx.unit_enabled(u)` | |
| `ctx.path("/etc/x")` | the path under `ctx.root` (always use it for files) |
| `ctx.read_file / read_json / exists` | |
| `ctx.write_file(path, text, mode=0o644, backup=True, owner=None)` | atomic, mode set from the start, `<file>.quorate-<time>.bak` of a replaced file; `True` if changed |
| `ctx.write_json(path, data, mode)`, `ctx.mkdir(path, mode, owner)`, `ctx.chown`, `ctx.remove(path, backup=False)` | |
| `ctx.secrets.get_or_create(name, nbytes=24, kind="hex"\|"urlsafe")`, `.get`, `.set`, `.delete` | `/etc/quorate/secrets/<name>` 0600 in a 0700 folder; names `[a-z0-9._-]` |
| `ctx.config`, `ctx.previous`, `ctx.module_config(id)`, `ctx.module_enabled(id)` | this module's choices; another's (read only) |
| `ctx.users.user(name)` → `{name, uid, gid, home}`, `ctx.users.gid(group)` | |
| `ctx.fqdn("jellyfin")`, `ctx.domain`, `ctx.hostname()` | `jellyfin.quorate.home.arpa` (DOD `quorate.internal`) |
| `ctx.stacks`, `ctx.gateway`, `ctx.firewall`, `ctx.identity` | sections 4–5 |
| `ctx.provide(kind, obj)`, `ctx.provider(kind)` | the plug-in point |

`ctx.firewall.allow("https" | 8443 | "2456-2457/udp", zone=None)`, `.remove(...)`, `.add_interface(i, zone)`,
`.masquerade(zone, on)` — firewalld, permanent and runtime; S1 can replace it with `ctx.provide("firewall", obj)`.

## 4. Stacks and the gateway

`src/stacks/<id>/compose.yaml` + `stack.json`:

| key | |
|---|---|
| `id` (= folder), `title`, `about`, `group` | |
| `editions` | where it exists |
| `default` | `true`, `false` or a list of editions where it starts on |
| `required` | always on (core) |
| `arch` | `["x86_64", "aarch64"]` |
| `gpu` | `none` \| `optional` \| `required` (`#gpu ` / `#dri ` marker lines are switched on when the driver / `/dev/dri` is there) |
| `order` | start order (core 10) |
| `module` | the module that installs it (default `stacks`; S5 can set `apps`) |
| `offline` | images go on the offline image (default true; game-servers false) |
| `network` | joins the shared Docker network `quorate` via a generated `compose.override.yaml` (default true) |
| `dns` | answers DNS on :53 (systemd-resolved's stub listener steps aside) |
| `secrets` | `{"ENV": 24}` or `{"ENV": {"bytes": 9, "kind": "urlsafe"}}`: made once; an existing `.env` value is kept and copied to `ctx.secrets` (`stacks.<id>.<env>`) |
| `env` | defaults written to `.env` when missing |
| `settings` | schema fields (shown by the stacks module as `<id>.<key>`) with `env`, and for text `path_prefixes`, `make_dirs`; toggles `true_value`/`false_value`; passwords `generate` |
| `folders` | extra folders made owned by PUID:PGID (`"/srv/downloads"` or `{"path", "mode"}`) |
| `firewall` | services/ports opened when installed |
| `services[]` | `name, container, port, scheme, path, about, icon, route` (→ `https://<route>.<domain>`, upstream `scheme://127.0.0.1:port` unless `upstream`), `homepage: false`, `max_body`, `websocket`, `oidc: {client, redirect: [paths], public, env: {secret, issuer, client_id, enabled}}` |

`.env` (0600) is built from: the existing values, `PUID PGID TZ QUORATE_BIND QUORATE_DOMAIN` (bind `0.0.0.0` consumer,
`127.0.0.1` DOD — put `"${QUORATE_BIND:-0.0.0.0}:PORT:PORT"` in new compose files), `env`, `secrets`, `settings`,
OIDC values, then the caller's `env=`. Values may hold anything but `'` and line breaks (with spaces, `$` or `#`
they are written single-quoted, which compose takes literally). `ctx.stacks.install(id, settings=, env=)`, `.up(id)` / `.down(id)` (exit code,
output streamed; offline images are loaded first), `.update_env(id, values)`, `.states()`, `.all()`, `.get(id)`.

Gateway: `ctx.gateway.add_route("chat", "http://127.0.0.1:8001", title="Chat", max_body="100m", websocket=True)`.
Host nginx cannot resolve container names, so upstreams are loopback ports. A module's routes are replaced each time
it applies and dropped when it is switched off. Output: `/etc/quorate/routes.json`
(`{domain, domains, enabled, ca_url, routes: [{host, name, upstream, module, title, ...}]}`, 0644) and
`/etc/nginx/conf.d/quorate.conf` (checked with `nginx -t`; the old file comes back if it fails).

## 5. Identity hook (for S2) and providers

`client = ctx.identity.oidc_client("jellyfin", ["/sso/cb"], name="Jellyfin", route="jellyfin", public=False)` records
the request in `/etc/quorate/oidc-clients.json` (0600, no secrets), makes the secret now (`ctx.secrets`
`oidc.<client>`, `client.secret()`) so the app can be configured at once, and returns `client.issuer` (None without a
provider) and `client.ready`. S2's identity module registers the real thing while it is enabled:

```python
class IdentityProvider:
    def issuer(self, ctx) -> str: ...
    def provision(self, ctx, clients) -> None: ...   # every client, at the end of each apply; idempotent
    def remove(self, ctx, client_id) -> None: ...    # optional
class Identity(Module):
    def providers(self, ctx): return {"identity": IdentityProvider()}
```

`quorate.identity.groups(is_dod)` lists the groups of blueprint 3.8.

## 6. Heal and the public summary

`quorate-heal` (every 2 min) keeps Quorate 1's checks (Docker, containers, tailscaled, gateway ping, mounts, disk
space; containers labelled `com.quorate.heal=<module>` are that module's: never restarted by Heal, not counted
under Apps), runs each enabled module's `health()`, restarts failed services that name a systemd `unit` (3 per hour),
runs `maintain()` once a day (skipped while an apply runs) and writes `/run/quorate/summary.json` (0644):
`schema, quorate, generated_at, edition, edition_name, is_dod, hostname, domain, setup_done, health`
(`ok|degraded|failing`), `services[{name, ok, detail, module}]`, `modules{id: {ok, detail}}`, `updates` and `ai`
(the `public` of those modules), `classification` (from `/etc/quorate/classification`: `UNCLASSIFIED`|`CUI`, else
null), `urls` (every module's `public.urls` in one map), `public{id: {...}}`. `quorate-heal --summary-only` writes it without healing (first boot, `quorate-summary.service`).

## 7. Testing with the dry run

```python
from coretools import server, request          # tests/coretools.py: a small home server, fake LAN and drives
from quorate.context import Context
from quorate.engine import Engine

def test_wiki(tmp_path):
    ctx = server(tmp_path, "consumer-server")  # or Context.dry(tmp_path, edition=..., base="el", arch=...)
    ctx.runner.on("systemctl", "is-active", stdout="active\n")   # FakeRunner: newest matching rule answers
    assert Engine(ctx).apply(request(wiki={"enabled": True, "name": "Ours"}))
    assert ctx.runner.ran("docker", "compose") and (tmp_path / "srv/stacks/wiki/.env").exists()
    assert "» Wiki: https://wiki.quorate.home.arpa" in ctx.lines
```

`Context.dry()` uses a temporary root with `etc/passwd` (administrator `admin`, uid 1000) and a FakeRunner that
records every command (`.commands`, `.ran()`, `.find()`), answers `on(*prefix, stdout=, rc=, reply=callable)`,
says every program exists unless listed in `.missing`, and runs the programs in `real=("openssl",)`. Nothing on the
real machine is read or changed. UI work without root: `src/libexec/quorate-setup --dry-run --root /tmp/q
[--edition dod-server] status|schema|apply`.

## 8. Decisions

* **Compatibility.** `status` keeps Quorate 1's keys (`disks, gpus, tailscale, stacks, stack_states, config, ...`)
  and `apply` still takes the Quorate 1 page's flat request, so the old page keeps working until U1 replaces it; a
  Quorate 1 `setup.json` is read as module choices. `tests/page_test.js` still passes.
* **Gateway.** Host nginx (system OpenSSL, FIPS in DOD). CA: ECDSA P-384 root, 10 years, `pathlen:0`, critical
  `nameConstraints` permitting only the gateway domains (a leaked key cannot sign other sites; a new domain outside
  them makes a new root and says devices need it again); P-256 wildcard leaf, 397 days, renewed 30 days ahead (on
  Apply and by Heal's daily upkeep). Key in `/etc/quorate/ca` (0700), public cert and leaves in `/etc/pki/quorate`
  (`cert_t` under SELinux). `setsebool -P httpd_can_network_connect 1` (nginx → loopback app ports). DOD: TLS 1.2/1.3,
  ECDHE-(ECDSA|RSA)-AES-GCM, TLS 1.3 AES-GCM suites, curves P-384/P-256 only. `http2 on;` only for nginx ≥ 1.25.1;
  IPv6 listeners only when the kernel has IPv6. No HSTS (it can lock devices out if the CA is removed). Consumer
  stacks keep their LAN ports; DOD core/monitoring bind 127.0.0.1 (Docker-published ports bypass firewalld).
* **Updates.** Fedora `dnf5-plugin-automatic` / `dnf5-automatic.timer`, EL `dnf-automatic` / `dnf-automatic.timer`,
  `/etc/dnf/automatic.conf`, security-only by default, 03:30 drop-in. Watchtower: consumer `auto` (4 AM), DOD
  `notify` (monitor only; app changes go through change control), `off` = label-enable with no labels.
* **Images pinned** (verified on the registries 2026-11-26): homepage `v2`, dozzle `v11`, watchtower `1`,
  scrutiny `v0.10-omnibus`, filebrowser `v2`, duplicati `2.4.1`; dockge `1`, uptime-kuma `2`, portainer `lts` were
  already tags. Left on `latest` (owners S5/S1): plex, jellyfin, seerr, tdarr, the *arr apps, romm, crafty,
  game servers, adguardhome (test_offline asserts `plex:latest`).
* **Storage.** DOD mounts add `nodev,nosuid`; media drives and the RAM transcode folder are consumer-only. The
  `/srv/downloads` folders moved to the arr stack's `folders`. Bind folders in inline compose lists are now made
  as PUID:PGID too.
* **GPU.** Fedora: RPM Fusion akmod as Quorate 1. EL: NVIDIA's CUDA repository + EPEL DKMS `nvidia-open`
  (from NVIDIA's driver installation guide) — **not yet run on a real EL machine**. GB10 / DGX OS: nothing to
  install. AMD: readiness only (amdgpu, `/dev/kfd`, render nodes, gfx target, ROCm, NPU `amdxdna`).
* **Hardware IDs.** From pci.ids 2026.11.25: Strix Halo GPU `1002:1586`, XDNA 2 NPU `1022:17f0`, GB10 `10de:2e12`.
  Guesses (marked in tests): the GB10's PCI class and DMI names, all Gorgon Halo IDs (it is found by the CPU name
  `Ryzen AI Max… 4xx` and gfx1151; its NPU needs Linux 7.4).
* **Hostnames** may not contain `_` any more (they end up in DNS and certificates).

* **Integration (wave 3, I1)**: the AI runtime rule (drivers report what is possible, the ai module chooses),
  `quorate.controls` (S4's controls rows), stacks status `items`, `updates` actions `check`/`install`, share keeps the
  file services' includes: docs/decisions/integration.md.

### F1 (wave 4) changes to the engine and stacks

* `ctx.applying` is true during `Engine.apply`; at its end the engine calls `_safechange.arm_waiting()` (R1-004) and
  commits the compliance module's `claims` provider after the gateway/firewall/identity commits (R1-005).
* stack.json may name optional parts, `"profiles": {name: {"title", "help", "editions"}}`, and a service its
  `"profile"`: `.env` gets `COMPOSE_PROFILES` for the parts that are on (stacks module toggles
  `<stack>.profile.<name>`, default from `editions`), and `ctx.stacks.all()` leaves out the services of parts that
  are off (no route, link or port). Used by core (`docker-tools`) and monitoring (`file-tools`): off on DOD (R1-013).
* core: Portainer's administrator from `--admin-password-file` (compose secret from `PORTAINER_ADMIN_PASSWORD`);
  Dockge on `${DOCKGE_BIND:-127.0.0.1}` until Quorate made its administrator (`quorate/firstadmin.py`), R1-011.
* system: on DOD the administrator is not put in `docker`, and members are taken out (R1-010).

## 9. Open questions / known gaps

* Nothing here has run on real hardware or a real Fedora/EL install (by the rules); the dry-run tests and
  `nginx -t`/openssl in a container are all the proof so far.
* `firewall`: with S1's firewall module on (the default) the Quorate 1 `quorate` service is not used; switched off,
  Quorate 1's behaviour comes back.
* Network stack (AdGuard, host networking) still serves its UI on :3080 on the LAN, also in DOD if chosen.
* `remote-access` is a straight port; S1 owns it (heal keeps the tailscaled check).
* Homepage links use the gateway names when the gateway is on (U4); they need S1's DNS (or the person's own).
