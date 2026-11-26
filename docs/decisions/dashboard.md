# Dashboard: Home, System, Storage, notifications, Homepage theme (U4)

Owner: U4, wave 2. Covers `src/cockpit/quorate/pages/{home,system,storage}.js`, the new `ui/` files
`dash-data.js`, `dash-ui.js`, `host.js`, `notify.js`, `icons-dash.js`, `dashboard.css`, and
`src/stacks/core/homepage-theme/`. Tests: `tests/ui/dashboard.test.mjs`, `tests/test_dashboard_homepage.py`.

## Run it

| What | Command |
|---|---|
| Everything (Python + jsdom) | `python3 -m pytest tests/` (`tests/ui/run.sh` for the jsdom suite alone) |
| Screenshots (Control Center pages + Homepage) | `python3 tests/ui/dashboard_shots.py [--only consumer-dark] [--pages home,system,storage] [--no-homepage] [--homepage-only]` -> `/opt/quorate-dev/shots/quorate2/dashboard/` |
| Try it by hand | the shots script's server = U1's harness + `tests/ui/harness/dashboard-host.js` (/proc, df, summary.json, stack.json, list actions, `stack up`, `apply --only`) and the dashboard fixtures |
| Homepage theme files | `python3 tests/ui/tools/make-homepage-theme.py` (`--check` in the tests) |
| Extra icons | `node tests/ui/tools/make-dash-icons.mjs` (writes `ui/icons-dash.js`; adds to U1's `<Icon/>` set at import) |

Fixtures: `tests/ui/fixtures/dashboard-<edition>.json` is deep-merged over U1's `status-<edition>.json`;
`dashboard-summary-<edition>.json` is a Heal summary. `"@-90m"`, `"@-3h"`, `"@-1mZ"` are times relative to now
(`dashboard_fixtures.py`, `dashtools.mjs`). The consumer overlay uses the engine's real stacks shape; DOD keeps U1's.

## Pages

* **Home**: greeting, health band (Heal's last check, apps running, problems with one-click fixes), AI-pack callout
  (module `ai-models`), four tiles (consumer: storage, AI, people and devices, updates; DOD: compliance, storage, AI,
  updates), the app launcher by stack with live state and a search box past 8 apps, This machine (live CPU/memory
  rings + sparkline from /proc), quick actions, recent Heal activity. DOD: classification strip (level, "not
  accredited for classified information", FIPS), CIPHER card, compliance card (score ring, checks, the honest line).
  Many small stacks switch the launcher to side-by-side columns.
* **System** (`#/system/updates|health|heal|fans|graphics|power|cockpit` scroll and flash): machine hero (profile,
  CPU, GPU, NPU, unified memory and the GPU share, OS/kernel, address, live gauges, uptime, CPU heat), updates,
  services and health (+ setup parts, failed ones get "Try again"), Quorate Heal history by day, quiet fans (toggle
  = `apply --only fans {enabled}`), graphics/NPU driver checklists (+ "Install the NVIDIA driver" = `nvidia-install`),
  restart / shut down (confirmation, then `shutdown --reboot|--poweroff now` with administrative access, as Cockpit's
  Overview does), Cockpit links (`cockpit.jump`).
* **Storage** (`#/storage/add` opens the flow): space summary (segmented bar per drive, same hues as the cards),
  drive cards (role, model, usage from `df`, filesystem, USB, mount), folders (media `/mnt/media/<n>` = `/data/<n>`
  in apps, app settings, stacks, backups, RAM transcoding), file share (copy the address, Windows/Mac how-to,
  on/off = `apply --only share`), DOD file services (module `files`). **Add a drive** lists only drives that already
  have a filesystem (the storage module's own list), asks for a name, says what will and will not happen, then runs
  `apply --only storage` with the existing media plus the new one. Nothing formats; an empty drive is sent to Cockpit ›
  Storage. Not offered in DOD (no media drives there).

## One-click fixes (`useFixes` in `dash-ui.js`)

`problemsOf()` turns the status and summary into problems with a `fix`: `stack` (`quorate-setup stack up <id>`),
`apply` (`apply --only <module>` with a progress dialog), `action` (`quorate-setup action`; url/qr/secret shown in a
dialog), `legacy` (e.g. `nvidia-install`), `jump` (a Cockpit page), `navigate`. Sources: Heal's summary services
(Docker, Apps -> the stack, Tailscale -> `remote-access/login`, Network, Drives -> `apply storage`, Disk space),
stacks partly running or stopped, `status.health.issues`, failed setup parts (`state.<id>.ok === false`), Tailscale
waiting for sign-in, an NVIDIA card without its driver, drives over 90 %, AI not answering.

## Notification center (`ui/notify.js`)

A bell in the top bar (unread count in the worst tone) with a panel (popover; full width under the bar on phones):
*Needs a look* (the problems, with their fixes), *Updates and new things* (updates waiting, restart needed, USB AI
packs), *Recent activity* (finished setups from `state.*.applied_at`, events, Heal's own work in the last 24 h: shown
but never counted). Read state in `localStorage["quorate.notify.read"]`; items that appear while the page is open
become toasts (not during the first 8 s). The summary is re-read every 60 s.
**Any page can announce something**: `notify({id, tone, title, body, href})` from `ui/dash-ui.js` (a `quorate:notify`
window event, kept in `localStorage["quorate.notify.events"]` for a week). U5: call it when the wizard's apply ends.

## Data, live state, reading the machine

* `dash-data.js` reads both stacks shapes: the fixtures' list with service objects, and the engine's
  `{id: {services: [names], routes, links}}` + `stack_states`. Names get their route, about, icon and container from
  the world-readable `/usr/share/quorate/stacks/<id>/stack.json` (`useStackMeta`), else by matching route labels, else
  `http://<lan>:<port>` from `links`. Only installed stacks show (`stack_states.made` or containers). A service Heal
  names as "not well" turns red; the rest of a partly running stack counts as running.
* Live: `useLive` re-reads `/run/quorate/summary.json` every 30 s and the full status every 90 s (pages only, while
  visible); `/proc/{stat,meminfo,loadavg,uptime}` every 3–4 s (fast at first so the sparkline has a line); `df` every
  minute. None of these need administrative access.
* `ui/host.js` is a shim next to U1's `api.js` for what does not go through `quorate-setup`: file reads, `df`, power,
  `cockpit.jump`. It uses `api.file`/`api.cockpit` when api.js offers them, else `window.cockpit`.
* Heal's log is parsed in either order (the engine gives newest first with seconds; the fixtures oldest first).
* Optional module keys read (all forgiving, the first match wins): `ai {state, model, models[], runtime|backend,
  endpoint, agents}`; `ai-models {packs[]|usb_packs[]|found[]|usb[].packs: {id, name, source, state: available|
  installed, models, size, drive, verified}}`; `identity {people (n or list), groups, sso}` else action `list_people`;
  `remote-access {devices (n or list), tailscale}` else action `list_devices`; `compliance {controls: {met, total,
  organization|organisation}, score, fips, selinux ("enforcing"), audit, usbguard, aide, profile, last_scan,
  evidence_url}`; `cipher {state, enabled, url|route, sources, recording, recordings_today, queue, retention_days,
  marking}`; `files {shares: [{name, protocol, path, access, state}]}`; `updates {pending, checked_at, os, stacks,
  timer, time, reboot_needed, actions: ["install", "check"]}`.

## Homepage (gethomepage) theme

* `quorate.stacks.homepage_config(stacks, host, domain=None, theme=None)`: links are `https://<route>.<domain><path>`
  when a domain is given and the service has a route (else `ip:port` as before; A1's test unchanged); every service
  gets `id: q-<name>` so the theme can draw its icon. Cockpit stays `https://<server>:9090`.
* `homepage_theme(core, dod, mode, level)`: `settings.yaml` (or `settings-dod.yaml`) + `custom.css` =
  `quorate.css`/`quorate-dod.css` + `icons.css`. All generated from `tokens.json`, the brand mark and the Lucide data by
  `tests/ui/tools/make-homepage-theme.py`: Quorate Night and Day (Homepage's own light/dark), Field for DOD (flat,
  classification strips at the level from `/etc/quorate/classification.json`, CUI unless UNCLASSIFIED), the
  Quorate mark and name in the header, cards and app tiles with the **same icon and hue as the Control Center**
  (`appHue` is ported), only `data:` URIs (works offline), no update check, no internet search.
* `modules/stacks.py` (A1's; minimal change in `homepage()`): uses the gateway names unless the gateway was switched
  off before this apply (on a first setup the gateway applies after the apps, so "not set yet" counts as on);
  `custom.css` is renewed on every Apply while its first line is `/* quorate-theme`, kept once the person removes
  that line. Other Homepage files keep A1's rule (written only when missing), so existing installs keep their links.
* Screenshots run the real `ghcr.io/gethomepage/homepage:v2` (376 MB) with the generated files; the container status
  lines are left out there because the test container has no Docker socket.

## Files outside U4's area (minimal, please keep)

* `src/cockpit/quorate/app.js`: imports `NotificationCenter` and passes it as `tools` to `AppShell` (2 lines).
* `src/cockpit/quorate/ui/shell.js`: `AppShell` takes a `tools` prop rendered in the top bar before the user (2 lines).
* `src/quorate/stacks.py`: `homepage_config` (domain, ids, theme), `homepage_id`, `homepage_theme`, `THEME_MARK`,
  `LEVEL_COLORS`. `src/quorate/modules/stacks.py`: `homepage()` as above.
* Home keeps the class `q-home` (U1's shell test waits for it).

## Gaps and requests

* **A1**: put each service's `{name, about, icon, route, url, container}` in the stacks status (today names and routes
  are separate lists, so the UI reads stack.json itself); add `updates` actions `install` and `check` (System shows
  them when `status.modules.updates.actions` lists them; until then "Install in Cockpit" opens Software updates);
  per-mount usage in the storage status would spare the `df`.
* **U1**: fold `host.js` (file read, df, power) into `api.js` as `api.file()` / `api.spawn()`; nav badges from pages
  (updates waiting on System).
* **S3/S7**: confirm the `ai` / `ai-models` keys above, the "available" state for packs found on USB.
* **S4**: `compliance` keys above; Homepage's CUI/UNCLASSIFIED strips follow `/etc/quorate/classification.json` only
  when the stacks module applies; re-apply `stacks` (or call `homepage_theme`) when the level changes.
* **S1**: gateway names in Homepage need clients to resolve `*.<domain>` (S1's DNS); otherwise switch the gateway off.
* **U5**: call `notify()` when an apply ends; the wizard can deep-link to `#/storage/add`.
* Not done: no real Cockpit run (harness only); power uses `shutdown` directly, not Cockpit's own dialog.
