# UI design system and Control Center (U1)

Owner: U1, wave 1. Covers `src/brand/`, `src/cockpit/quorate/` (shell, `ui/`, `vendor/`, `pages/home.js`,
`pages/wizard.js`), `src/cockpit/branding/`, `rpms/quorate-cockpit-branding.spec`, `tests/ui/`,
`tests/test_ui_design_system.py`.

## Run it

| What | Command |
|---|---|
| All tests (Python + the jsdom suite when Node/jsdom are present) | `python3 -m pytest tests/` |
| jsdom suite alone (Node 22; installs jsdom into `$QUORATE_UI_NODE`, default `/opt/quorate-dev/ui-node`) | `tests/ui/run.sh` |
| Screenshots (Playwright + `/usr/bin/google-chrome`; fails on console errors or CSP violations) | `python3 tests/ui/screenshots.py` (`--only consumer-dark`, `--quick`, `--out DIR`; default `/opt/quorate-dev/shots/quorate2/ui/`) |
| Try it in a browser with a fake `cockpit` and Cockpit's CSP | `python3 tests/ui/harness/serve.py` then `http://127.0.0.1:8765/cockpit/quorate/index.html?edition=dod-server&first=1#/wizard` (params: `edition`, `theme=auto\|light\|dark`, `first=1`, `admin=0`, `apply=ok\|fail\|hold`, `delay`, `consent=1`) |
| Regenerate tokens.css / tokens.js / branding copies | `python3 src/brand/build-tokens.py` (`--check` in tests) |
| Check WCAG AA contrast of every token pair | `python3 src/brand/check-contrast.py` |
| Re-make icons (Chrome) / outline the wordmark (fontTools+brotli) | `src/brand/tools/render-icons.py`, `src/brand/tools/outline-wordmark.py <Inter .woff2>` |
| Refresh vendored libraries / icon subset / fixtures | `tests/ui/tools/vendor.sh`, `node tests/ui/tools/make-icons.mjs`, `python3 tests/ui/tools/make-fixtures.py` |

## Tokens (`src/brand/tokens.json`)

Baseline colors, radii, spacing, motion, classification and editions are unchanged. Added (all checked by
`check-contrast.py`; every pair passes AA):

| Token | Why |
|---|---|
| `font.size.{xs..4xl}`, `font.line.{tight,base}` | one type scale for every surface |
| `layout.{sidebar,sidebar_collapsed,topbar,content_max,banner,mobile}` | shell geometry; `banner` = classification strip height (24 px) |
| per theme `scheme` | `color-scheme` (dark/light) |
| per theme `accent_text` | accent used as text: `#7C5CFF` on `#141924` is only 4.05:1 |
| per theme `accent_strong` | fill behind white text (primary buttons, switches): white on `#7C5CFF` is 4.35:1, on DOD `#5B8DEF` 3.23:1 |
| per theme `success_text`, `warning_text`, `danger_text`, `info_text` | status text that passes 4.5:1 on surfaces and on 14 % soft backgrounds (light themes needed darker values) |
| per theme `border_strong` | form-control boundaries at >= 3:1 (WCAG 1.4.11); `border` stays for dividers |
| per theme `focus`, `overlay`, `shadow_sm` | focus ring (>= 3:1), modal backdrop, card shadow |

CSS variables are `--q-<name>` with `_` -> `-` (`--q-surface-2`, `--q-radius-lg`, `--q-text-xl`), one
`[data-theme="<id>"]` block per theme; `consumer-dark` is also `:root`. `<html data-theme data-family>` is set by
`ui/theme.js`: the edition's theme (tokens `editions`) by default, or the light/dark variant the person picks
(saved in `localStorage["quorate.theme"]`). `[data-family="dod"]` turns off glass, glows and gradients
(Quorate Field is flat).

## Brand assets

`quorate-mark*.svg` (baseline geometry untouched), `quorate-wordmark.svg` / `-ink.svg` ("Quorate", Inter Display
650, outlined: no font needed), `quorate-lockup*.svg`, `icons/` (mark 16-512 px transparent, `-app-` on a rounded
tile, `.ico` with 16/32/48, lockup PNGs for the login page). U2/U3/U4 should take these rather than re-drawing.

## Vendored (offline, no build step) - `src/cockpit/quorate/vendor/`

| Package | Licence | Notes |
|---|---|---|
| preact 11.2.0 (+ hooks) | MIT | `hooks.js` imports `./preact.js` (no import map: an inline `<script type=importmap>` would break the CSP) |
| htm 3.1.1 | Apache-2.0 | (the blueprint said MIT; it is Apache-2.0, fine to ship) |
| uqr 0.1.3 | MIT | QR encoder; we draw the SVG ourselves |
| Inter 4 (variable, latin + latin-ext), JetBrains Mono (variable) via @fontsource-variable 5.3.0 | OFL-1.1 | 48+85 KB and 40+15 KB woff2 |
| lucide-static 1.80.0 | ISC | 136-icon subset as data in `ui/icons-data.js` |

Licences in `vendor/licenses/`, versions in `vendor/VERSIONS.txt`. Total ~290 KB.

## Cockpit's Content-Security-Policy

Cockpit (>= 300) serves package pages with `default-src 'self'; connect-src 'self' ws: wss:; form-action 'self';
base-uri 'self'; object-src 'none'; font-src 'self' data:; img-src 'self' data:; block-all-mixed-content`
(`cockpit_web_response_security_policy`; a manifest `content-security-policy` only adds what it leaves out). So: no
inline `<script>`/`<style>`, no `eval`/`new Function` (htm and Preact use neither), no `style=""` attributes
(styles are set through CSSOM in refs, which CSP allows), module scripts and dynamic `import()` from 'self' are
fine. **The manifest sets no `content-security-policy`**: nothing needs it. The harness serves the plugin with this
exact header and the screenshot run fails on any violation. (Playwright's `wait_for_function` needs `unsafe-eval`
and is therefore not used.)

## Page contract (for page authors)

`src/cockpit/quorate/pages/<id>.js`, discovered at runtime (`ls` of `/usr/share/cockpit/quorate/pages/`, no
administrative access) and `import()`ed; a page that fails to load is skipped, one that throws while rendering
shows an error card. Named exports (or one default object with the same keys):

```js
import { html, useState, useEffect, PageHeader, Card, Button, StatTile, Table, Notice, FieldList } from "../ui/index.js";
export const id = "network";            // = file name, route #/network/<rest...>
export const title = "Network";
export const icon = "network";          // a name from ui/icons-data.js (add more with tests/ui/tools/make-icons.mjs)
export const order = 30;                // sidebar order; groups are ordered by their first page
export const group = "People";          // sidebar group: Overview, People, Files & storage, AI, Network & security, System
export const editions = ["consumer-server", "consumer-desktop"];   // or "*"
export function Page({ ctx }) { return html`<div class="q-page">...</div>`; }
```

`ctx`: `api` (below), `status` (latest `quorate-setup status`), `summary` (`/run/quorate/summary.json` or null),
`edition`, `isDod`, `user` ({name, full_name}), `route` ({page, rest: [...], query}), `navigate("#/x")`,
`refresh()` (re-reads status), `toast({title, body, tone})`, `pages`, `theme`.
Wrap the page in `<div class="q-page">` (or `q-page q-page--narrow`). Groups and orders (wave 3, U6; a jsdom test
pins them): Overview 0-19 (home 0, apps 10), People 20-29 (people 20, devices 22, logins 24, vault 26), Files & storage
30-39 (files 30, storage 34), AI 40-49 (ai 40, ai-hardware 42), Network & security 50-69 (network 50, compliance 60),
System 80+ (system 80, wizard/Setup 900). The page header's eyebrow is the group with the page's nav icon.

`api` (`api.js`, the only code that talks to the server): `status()`, `schema()`, `action(module, name, payload)`
-> object, `apply(choices, {only, onLine})` -> `{promise: "DONE"|"FAILED", cancel()}`, `legacy(args, input)`
(Quorate 1 commands), `edition()`, `summary()`, `user()`, `listPages()`, `onSuperuserChange(cb)`, `jump(path)`.
Wave 3 (U6): `readText(path)` / `readFile(path)`, `readJson(path)`, `df()`, `power("restart"|"shutdown", message)`.
`KeepSettings` / `pendingChanges` (ui/pending.js) show S1's self-reverting changes; `notify()` is in ui/events.js.
Errors from missing administrative access become `AdminNeeded`; the shell explains it and carries on by itself
when the person turns administrative access on (Cockpit's `cockpit.Superuser` D-Bus object).

Components (`ui/index.js`): `Button` (variant primary/secondary/ghost/danger, size sm/md/lg, `icon`, `iconRight`,
`loading`, `href`), `IconButton`, `Badge`, `Pill` (`pulse`), `Card` (`title`, `subtitle`, `icon`, `actions`,
`footer`, `flush`, `interactive`, `href`), `StatTile` (`label`, `value`, `unit`, `icon`, `tone`, `hint`,
`progress` 0..1), `Toggle`, `Tabs`/`TabPanel`, `Table` (`columns: [{key,label,align,render}]`, stacks into cards on
phones), `KeyValue`, `EmptyState`, `Skeleton`, `Spinner`, `Notice` (tone info/success/warning/danger/accent),
`Progress`, `Avatar`, `PageHeader`, `Section`, `Modal`, `Sheet`, `useToast`, `ProgressLog` (`lines`, `state`),
`QR` (`value`, `label`, `caption`), `SecretReveal` (`value` or `load()`), `Field`/`FieldList` (schema fields),
`AppTile`/`AppIcon`, `ClassificationBanner`, `ConsentGate`, `ThemeSwitch`, `Mark`/`Wordmark`/`Logo`, `Icon`,
`Wizard`, and helpers `appsOf`, `healthOf`, `hostnameOf`, `classificationOf`, `formatBytes`, `cx`. Tones everywhere:
neutral, accent, success, warning, danger, info. Respect `prefers-reduced-motion` (CSS does it globally).

## Schema rendering (blueprint 3.3) - what the wizard understands

Module keys: `id`, `title`, `summary`, `group`, `optional`, `default_enabled`, `fields`, plus optional `order`
(sort within a step; required modules always come first), `icon` (Lucide name; defaults per id), `badge`,
`recommended`, `enabled` (current state; else `status.modules[id].enabled`, else `default_enabled`).

Field keys for every type: `key`, `type`, `label`, `help`, `default`, `value` (current; never for passwords),
`required`, `required_message`, `when`, `placeholder`, `readonly`, `disabled`, `width` ("half"/"full"; short
inputs sit two to a row), `badge`.

| Type | Extra keys |
|---|---|
| `text` | `pattern` (whole-value regex), `pattern_message`, `min_length`, `max_length`, `monospace`, `prefix`, `suffix`, `autocomplete` |
| `password` | `min_length`, `confirm` (second box), `generate` (button), `has_value` (a saved one exists: empty = keep) |
| `number` | `min`, `max`, `step`, `unit` |
| `select` | `options: [{value, label, help, icon, badge, disabled}]`, `style` dropdown/cards/segmented (auto: cards when options have help, segmented for <= 3 short ones) |
| `multiselect` | `options`, `min`, `max`, `style` "chips" (auto when > 8 options; else cards) |
| `ip` / `cidr` | `version` 4 or 6 (default either) |
| `hostname` | `single_label` (no dots) |
| `email` | - |
| `list` | `item_type` (text/ip/cidr/hostname/email, validated), `max_items`, `add_label` |
| `table` | `columns` (sub-fields: text, number, password, select, toggle, ip, cidr, hostname, email, `info` = read-only), `fixed_rows` (rows given by the module, no add/remove), `min_rows`, `max_rows`, `add_label`, `empty`. With a toggle column the review lists only rows that are on. |
| `info` | `text`, `icon` |
| `warning` | `text`, `level` warning/danger/info |
| `qr` | `value`, or `value_from` (a key, or `module.key`, e.g. filled by an action), `size` |
| `action` | `action` (name, default `key`), `payload_keys` (fields sent as the payload), `confirm` (text; asks first), `icon`, `variant`, `button`, `title` |
| `secret_reveal` | `value`, or `action` (called on "Show it once"; result `secret`) |

`when`: `{key, equals}`, `{key, in: [...]}`, `{key, truthy: true|false}`, an array (all), `{not: ...}`,
`{any: [...]}`, and `{module, key, ...}` or `key: "module.key"` for another module. For list values `equals` means
contains and `in` means contains any.

Apply payload (stdin of `quorate-setup apply`): `{"user": <cockpit user>, "modules": {id: choices}}` for every
module shown. Choices hold only visible input fields (hidden by `when` = not sent; display types never), trimmed
text, numbers as numbers, empty passwords left out (= keep), confirmations never. Optional modules carry
`"enabled": true|false`; an optional module that is off is sent as `{"enabled": false}` only. Editing one module
(`#/wizard/<id>`) runs `apply --only <id>` with just that module.

Action results (`quorate-setup action`): one JSON object, all keys optional: `ok` (false = error), `message`,
`url` + `url_label`, `qr` + `qr_label`, `secret` + `secret_label`, `values` (merged into the module's form values,
e.g. `{"auth_url": ...}` for a `qr` field with `value_from`). A failed action may also exit non-zero with a message.

Apply output: `» step`, `! problem`, `· detail` (other lines count as detail), last line `DONE` or `FAILED`; a
non-zero exit without `FAILED` is shown as FAILED with its message.

## What the shell and Home read from `status`

`edition`, `version`, `base`, `arch`, `done`, `hostname` (else `modules.system.hostname`), `hardware`
(blueprint 3.6), `health` (`"ok"|"degraded"|"bad"` or `{state, issues: [...], detail}`), `classification`
(else `modules.compliance.classification`), `heal_log` (else `modules.system.heal_log`; strings
`"YYYY-MM-DD HH:MM text"`), `modules.<id>.enabled`, `modules.stacks.stacks: [{id, title, state, services:
[{name, url, about, state, icon}]}]` (also `modules.<id>.links: [{name, url, about}]` from any module),
`modules.storage.disks: [{size, used}]`, `modules["remote-access"].tailscale.{state, ips}`,
`modules.ai.{state, model}`, `modules.compliance.{controls: {met, total}, consent_text}`. The fixtures in
`tests/ui/fixtures/` show all of it; everything is optional and missing parts simply show less.

## DOD

Classification strips (top and bottom, fixed, 24 px, token colors; only UNCLASSIFIED and CUI; while the level is
unknown - no administrative access yet, nothing set, or an unknown value - they show CUI: over-marking is the safe
side) and a notice-and-consent gate (standard DoD notice text, or `consent_text` from status/
summary) once per browser session before the Control Center shows anything; the strips stay visible on the gate.
The wizard intro and the consent gate say Quorate is not accredited for classified information. Tailscale in DOD is
shown with the "not FIPS-approved, not for CUI" warning (fixtures).

## Cockpit login branding (`src/cockpit/branding/`)

Cockpit (src/ws/cockpitbranding.c) looks for each file in: `/etc/cockpit/branding/`, then
`/usr/share/cockpit/branding/<ID>-<VARIANT_ID>/`, `<ID>-<VERSION_ID>/`, `<ID>/`, each `ID_LIKE`, `default/`,
`static/`; `.css` files are templates with `${NAME}`, `${VARIANT}` ... from os-release. So `quorate/` holds
everything (Quorate Night, logo, favicon, Inter, generated tokens), and `quorate-dod-server/` and
`quorate-dod-desktop/` only add `branding.css` (Quorate Field, classification strips, a wide card for the
`/etc/issue.cockpit` notice) and DOD favicons. Consumer editions need no variant folder. The login page shows
"${NAME} <b>${VARIANT}</b>", i.e. "Quorate Server" / "Quorate DOD Server" (needs `VARIANT=` in os-release).
The strips' level comes from `quorate-classification.css` (default CUI, the safe side, until it is set); the compliance module should copy
`quorate-classification-CUI.css` (or `-UNCLASSIFIED`) to `/etc/cockpit/branding/quorate-classification.css`.
Packaged by `rpms/quorate-cockpit-branding.spec`.

## Old page -> new places

Hostname, time zone -> `system`; apps disk and media drives -> `storage`; stacks and their extras (Plex claim, ROM
folder, Minecraft EULA, game server passwords) -> `stacks`; SMB share -> `share`; Tailscale options and "Connect to
Tailscale" -> `remote-access` (action `login`); NVIDIA driver -> `gpu` (action `install_nvidia`); quiet fans ->
`fans`; progress -> wizard apply log; app links and Quorate Heal log -> Home. The fixtures model these modules so
A1 can match them; the wizard renders whatever `schema` returns.

## Open questions / requests

* A1: `status` keys above (`hostname`, `health`, `heal_log`, `classification`, `modules.stacks.stacks[].services[].url`);
  accept `enabled` in optional modules' choices; `apply --only a,b`; action result keys; give module `order` in schema.
* S4: write `/etc/cockpit/branding/quorate-classification.css` and expose `compliance.classification`,
  `compliance.controls` and optionally `consent_text` in status.
* A2: install `rpms/quorate-cockpit-branding.spec` on every edition; os-release needs `VARIANT="Server"` etc.
  (`${VARIANT}` on the login page). The README still mentions `tests/page_test.js` (removed with the old page; the
  jsdom suite in `tests/ui/` replaces it).
