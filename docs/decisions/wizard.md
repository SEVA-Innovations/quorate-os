# First-run wizard (U5)

Owner: U5, wave 2. Files: `src/cockpit/quorate/pages/wizard.js`, `src/cockpit/quorate/ui/firstrun*.js`,
`ui/firstrun.css`, `tests/ui/firstrun.test.mjs`, `tests/ui/firstrun-helpers.mjs`, `tests/ui/firstrun_screenshots.py`,
`tests/ui/harness/firstrun-cockpit.js`, `tests/ui/tools/make-firstrun-fixtures.py`, `tests/ui/fixtures/firstrun/`,
`tests/test_ui_firstrun.py`.

## Run it

| What | Command |
|---|---|
| jsdom tests (with U1's) | `tests/ui/run.sh` (also run by `python3 -m pytest tests/`) |
| Screenshots of every screen, 3 themes x 2 sizes | `python3 tests/ui/firstrun_screenshots.py [--only dod-dark] [--viewport mobile] [--flows main,failure,resume]` -> `/opt/quorate-dev/shots/quorate2/wizard/` |
| Try it in a browser | `python3 tests/ui/firstrun_screenshots.py --serve 8766`, then `...index.html?edition=dod-server&reset=1#/wizard` (params: `set=core`, `fail=<module>`, `hold=<module>`, `stop=<module>`, `actionfail=<action>`, `delay`) |
| Fixtures | `python3 tests/ui/tools/make-firstrun-fixtures.py [--check]`: A1's real engine (dry run, coretools' server) for the core modules + the wave-2 modules as coded against below; `*-core-*` = A1 only |

## The flow

`#/wizard` while `status.done` is false (or while a first run's finish screen still has codes to hand out) shows
`FirstRun`; `#/wizard/<id>` and `#/wizard/all` keep U1's engine for later changes.

Welcome (consumer warm, with the person's first name; DOD professional: FIPS, CUI and air gap in one line each, "not
accredited") -> **Purpose** (presets) -> **This machine** (hardware discovery + the Basics modules) -> **Compliance**
(DOD) -> Storage -> Connect -> **People** -> **Devices** -> Apps -> **AI** -> Security -> Advanced -> **Review** (grouped
by outcome) -> **Apply** (row per module) -> **Finish** (invites, codes, trust QR, next steps, apps).

* Steps are planned from the schema (`planSteps`): a custom step appears only when its module is there (people:
  `identity`; devices: `remote-access` or `vault`; AI: `ai`; compliance: DOD + `compliance`); every other module lands
  in its group's step as U1's `ModuleBlock`, so new modules appear without wizard changes. With A1's modules only, the
  wizard runs end to end (tested).
* **Presets** (consumer: Media & family hub, AI box, Home lab, Custom; DOD: CIPHER capture & analysis, AI
  workstation, File & identity server, Custom) set optional modules on/off, stack toggles (A1's `stack: true` toggles
  or a `stacks` multiselect) and an AI level (`max | assistant | speech | off`, mapped onto the ai module's own
  hardware-aware options). Switching presets resets what any preset touches to the defaults first, so nothing piles
  up; keys no preset touches keep the person's edits. Each card lists what it actually changes here. "AI box" shows
  "Great on this machine" on Halo/GB10 or a 16 GB+ GPU.
* **Nothing changes before Set up.** People, logins, devices, equipment passwords and extra models are queued in the
  browser and run as the 3.9a actions right after a successful apply (only for modules that ended on and OK).
  Unfinished-but-complete forms are added on Continue rather than lost.
* **Apply**: one row per module from the engine's own lines (`» <Title>`, `! <Title>: ...`, `! Skipped <Title>: ...`),
  then `status.state` is the truth. A failed module: **Retry** (`apply --only` with it and the modules skipped
  because of it), **Change** (back to its step, footer becomes "Retry <module>"), or **Carry on without it** (the
  finish screen keeps a Retry). The invites wait until the parts they need are in.
* **Finish**: per person an invite QR + link (or the one-time password behind "Show it once"), per device its
  enrollment QR with expiry, the "trust this server" CA QR with per-platform steps, logins and equipment passwords,
  next steps (Tailscale sign-in action, AI chat link, DOD evidence report), app tiles. A code lost to a reload can be
  made again (`reset_person`, `enroll_device`).
* **Resumable**: the draft is in `localStorage["quorate.firstrun.<edition>"]` (survives closing the browser): step,
  preset, module choices without passwords, and the queues without codes, links or secrets. Back: "Welcome back"
  card. Closed while applying (Cockpit stops the process): an "interrupted" screen lists what finished
  (`status.state`) and finishes the rest (apply is idempotent). Cleared when the person presses "I'm done".

## Contracts the wizard codes against (the wave-2 modules are not merged yet)

* 3.9a actions exactly, payload keys only as documented (`tests/test_ui_firstrun.py` checks the table).
* `identity`, `logins`, `vault`: no `people` / `logins` / `credentials` **table** fields: those collections are made
  with the actions (if a schema still has such a table, the first run hides it). Groups from an identity field
  `groups` (options), else `status.modules.identity.groups`, else blueprint 3.8. Roles shown as simple choices
  (Family / Guest / Administrator; DOD Analyst / Operator / CUI user / Auditor / Administrator).
* `ai` schema: `models` multiselect whose options may carry `kind` (chat|code|speech|embed|vision), `size_gb`,
  `device`, `fits`, `recommended`, `badge`; `agents` multiselect (or toggle); optional `runtime` select and
  `gpu_memory_gb`; `offline` toggle. Status `modules.ai.runtime` = `{name, reason}` (shown on This machine).
* `ai-models`: actions `import_pack` (payload `{}`: look for Quorate AI packs on plugged-in drives) and `add_from_hf`
  (`{url}`), field `allow_links` (off on DOD). `ai-drivers`: `status.modules["ai-drivers"].drivers: [{name, state:
  ready|installed|will_install|missing|unavailable, detail, version, source: online|pack|usb}]`.
* `compliance` (DOD): `classification` select (UNCLASSIFIED, CUI), `notice` select (`dod`, `cui`; option `file` =
  template name in `/usr/share/quorate/notices/`, read with `cockpit.file` for the preview), `status.modules.compliance.fips`.
* `firewall`: a `profile` option marked `nist: true` (or value nist/cmmc/strict) is "the NIST SP 800-171 network
  profile" toggle on the Compliance step.
* Optional modules start on per the schema's `enabled` first (the engine's record), then `status.state`.

## Changes to U1's files

* `ui/wizard.js`: `export` on `Stepper`, `ModuleBlock`, `Hardware`, `isEnabledInitially`, `draftValues` (no behaviour
  change); `ui/index.js` re-exports them. Nothing else of U1's changed (fixtures, harness, CSS untouched).
* The wizard's CSS is its own file, `ui/firstrun.css`, added by `ensureStyles()` as a `<link>` from 'self' (allowed by
  Cockpit's CSP); packaged with the rest of `src/cockpit/quorate/`.

## Known gaps

* Nothing ran against the real S1/S2/S3/S4/S7 modules (not merged); everything above is coded to the contracts and
  the fake. Recovery after the browser closes re-applies; a truly detached apply needs A1 (below).
* "Trust this server" step-by-step texts per platform are generic; no per-OS profile download yet.

## Requests for other areas

* **A1**: (1) `apply --only` should also write `setup-done` when every enabled module is then OK (a first run fixed
  by retrying one module never becomes "done" today). (2) A detached apply (`apply --detach` in a transient unit +
  `apply --follow`) so closing the browser does not stop setup. (3) `status.modules.gateway.enabled` means "routes
  live", unlike every other module's `enabled`; consider renaming.
* **U1**: `isEnabledInitially` prefers `status.modules[id].enabled` over the schema's `enabled` -> the gateway shows Off
  on a fresh A1 server in `#/wizard/all`. Use the schema's `enabled` first (as `firstrun-plan.initialEnabled`). An
  `api.readText(path)` would let pages read public files (notices) through api.js.
* **S2**: implement 3.9a as listed; `add_person` returns `url`+`qr` (consumer invite) or `secret` (DOD one-time
  password) and `values.expires_at`; no people/logins tables in the schema; expose groups.
* **S1**: `enroll_device` returns `qr`, `url`, `values.expires_at`; serve `status.modules.gateway.ca_url` or keep the
  gateway's `qr` field; a NIST firewall option marked `nist: true`.
* **S3/S7**: the model option metadata and `ai-models` actions above; `ai-drivers` status list.
* **S4**: `compliance.notice` (`dod`|`cui`, option `file`), `classification` default CUI, status `fips`; ship the
  notice templates on DOD Server too (today only the DOD Desktop RPM installs `/usr/share/quorate/notices/`).
