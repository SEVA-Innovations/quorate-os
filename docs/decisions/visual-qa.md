# UI integration and visual QA (U6, wave 3)

Owner: U6. The last pass over how Quorate looks: the UI suites against the real engine, the UI requests from wave 2,
one screenshot run over every page, fixes for what did not match.

## Run it

| What | Command |
|---|---|
| UI suites | `tests/ui/run.sh`, `python3 -m pytest tests/test_ui_*.py tests/test_dashboard_homepage.py` |
| First-run fixtures from the real engine | `python3 tests/ui/tools/make-firstrun-fixtures.py [--check]` |
| A realistic dry-run machine (detected hardware, drivers, FIPS on DOD) | `tests/ui/real_machine.py` (`machine(tmp, edition, kind, drivers_ready=)`) |
| The QA world (a lived-in machine per edition, real engine + the areas' samples) | `python3 tests/ui/final_world.py --out DIR` |
| Every page and dialog, 4 themes x 2 sizes, contact sheets, problem report | `python3 tests/ui/final_shots.py [--only dod-dark] [--pages ai] [--viewports desktop]` -> `/opt/quorate-dev/shots/quorate2/final/` |
| Token contrast | `python3 src/brand/check-contrast.py` (all pairs AA); `final_shots.py` also checks painted text contrast per page |

## Decisions

1. **Fixtures come from the engine, not from contracts.** `make-firstrun-fixtures.py` now runs `quorate-setup schema`
   and `status` of a fresh install on hardware detected from S7's sample /proc, /sys and lspci text (Strix Halo for
   Server, an RTX PC for Desktop, Gorgon Halo for DOD Server); `*-core-*` keeps A1's nine modules only. The AI page's
   fixtures use a set-up Halo (drivers installed, "AI first" unified memory), so S3's runtime choice is what such a
   machine really gets (Lemonade on the GPU, 106 GB for models).
2. **The wizard adapts to the real modules**: S4's classification key is `level` (CUI first in the schema; the
   wizard shows UNCLASSIFIED first), notice texts come from `compliance notice_templates`, banner text/bottom sit with
   the level; S3 has no model list (the module picks starter models), so the AI step shows S3's plan (runtimes,
   memory budget, notes) and presets only turn AI, the NPU and the starter models on or off; S7's driver plan
   (`plan.components`, states ready/missing/update/blocked/manual) replaces the contract's `drivers` list; app stacks
   are S5's `apps` toggles; a USB pack is `scan_usb` then `import_pack {path}` per pack.
3. **"Keep these settings?"** (`ui/pending.js`): S1's self-reverting changes (`status.modules.<id>.pending` with a
   deadline) get one card above every page (the Network page keeps its own) and a first-run step right after apply,
   before invites run. Keep = `action <id> confirm` (network first), Undo = `revert`.
4. **Navigation**: six groups in one order - Overview (Home, Apps), People (People, Devices, Logins for things,
   Device vault), Files & storage (Files, Storage), AI (AI, AI hardware), Network & security (Network, Compliance),
   System (System, Setup). Orders 0-10, 20-26, 30-34, 40-42, 50-60, 80-900; a jsdom test pins it. Every page header
   names its group with the page's nav icon; titles match the nav.
5. **Names as sold**: lspci's "Strix Halo [Radeon Graphics / ... / Radeon 8060S Graphics]" shows as "Radeon 8060S"
   (the CPU's "w/ ..." picks it; Gorgon's unnamed "Device" too), integrated Intel graphics next to a real GPU are not
   listed, and 125 GB seen by the kernel is a "128 GB" machine (`gpuName`, `nominalGb` in `ui/util.js`).
6. **api.js** reads public files (`readText`, `readJson`), `df` and `power` itself; `ui/host.js` keeps the live hooks
   and uses them. `notify()` moved to `ui/events.js` (dash-ui re-exports it); the first run announces its end.
7. **DOD login**: the card's footer no longer runs under the bottom classification strip (the page grows instead of
   Cockpit's fixed 100 % height). Branding imports `anaconda-branding.css` for the web installer (U2's request).

8. **Wave 3 keys from I1, wired**: compliance `blocked` / `fapolicyd.blocked` rows (`path, exe, count, last`) on the
   Compliance page with one-click **Allow** (`action compliance allow {path}`; a refused path shows the module's
   message) and **Check the log now** (`fapolicyd_blocked`), plus a Home/notification problem linking to
   `#/compliance/blocked`; nothing is shown when the keys are absent. Stacks `items` feed the launcher directly;
   `summary.urls` fills an app's address when status has none; updates `installing` shows on System (the
   `check`/`install` buttons were already there); `apply --detach` for every wizard apply and `apply --follow` when
   `status.apply.state` is `running` after a reload ("Setup is still running - Follow it"); identity `controls`
   (3.5.3 and others not met) as notices on People in the DOD editions.
9. **`quorate-notices`** (noarch, `rpms/quorate-notices.spec`, source `src/desktop/dod/notices`): the two notice
   templates in `/usr/share/quorate/notices/` for DOD Server and DOD Desktop; `quorate-desktop-dod` requires it and no
   longer ships them. The DOD Server fragment should require `quorate-notices`.
10. **S8's directory page** gets a place without waiting for it: `NAV_LAYOUT` in `app.js` puts `directory` in People
   (order 28; accounts come from the directory) and pins every known page's group and order.

## Not checked here (needs a real system)

Plasma itself (U2/U3 renders are mocks: the Apps widget still draws letter monograms where the Control Center uses
Lucide icons), SDDM with a real smart card, Plymouth/GRUB on hardware, Cockpit's real login page and superuser flow,
the Keep card against a real network change (only the harness), live `/proc` gauges on a loaded machine.

## Results (26 Nov)

`final_shots.py`: 4 themes x 2 sizes, 24-29 screens each (every page, its main dialog, the login page, the DOD
consent gate, the Keep card), no console errors, CSP violations, missing controls, phone overflow or painted-text
contrast failures. First-run flows (U5's `firstrun_screenshots.py`, real-engine fixtures) in `final/wizard/`.

## Requests for the backend (I1 and the module owners)

* **S3 (ai)**: expose the starter models the first setup brings (`status.modules.ai.plan.starter: [{id, title, kind,
  need_gb, runtime}]`) so the wizard can list them; the DOD plan says "Lemonade Server" while S7's runtime says
  Lemonade is not packaged for EL (one of them is wrong for EL 10).
* **S7 (ai-drivers)**: the `found` info label repeats lspci ("Strix Halo [Radeon Graphics / ... ]", "125.0 GB"); use
  the marketing GPU name and the installed memory, as the UI now does.
* **S4 / I1 (compliance)**: `blocked: [{path, user, count, last, id}]` (or `fapolicyd.blocked`) plus
  `fapolicyd.mode`, and `action compliance allow {path[, id]}` returning `{ok, message}`; the page and Home already
  read this shape. Keep `controls` in status equal to the matrix summary (Home showed 19/71 while the page showed 37/110
  in a dry run).
* **S2 (identity)**: `list_people` results should carry per-person device counts from remote-access (People showed 0).
* **S5 (cipher)**: if the GB10 layer takes CIPHER over, put that in `status.modules.cipher` (e.g. `layer: {adopted,
  backup, rollback}`) and the CIPHER card will show it.
* **A1 (stacks)**: the apps module lists stacks that are off; the launcher now skips `enabled: false, installed:
  false` stacks - keep those keys.
