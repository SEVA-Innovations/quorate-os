# The consumer app stacks and the Apps page (S5)

Owner: S5, wave 2. Files: `src/quorate/modules/apps.py`, `src/stacks/{media,arr,games,game-servers}/`,
`editions/fragments/apps.yaml` (and the line taken out of `server.yaml`), `src/cockpit/quorate/pages/apps.js` +
`apps.css`, `tests/test_apps_module.py`, `tests/ui/apps.test.mjs`, `tests/ui/apps_fixture.py`, `tests/ui/apps_shots.py`.

## 1. The apps module

* Consumer editions only, order 70, not optional (it holds the per-stack toggles, like the stacks module): media,
  arr, games, game-servers (`"module": "apps"` in their stack.json). It installs/starts/stops them with A1's stack
  engine (`ctx.stacks`), exactly as the stacks module did, and adds the Homepage entries (it rewrites Homepage's
  `services.yaml` only while it is what Quorate made; an edited file is left alone).
* **Moving from the stacks module.** Choices still sent under `stacks` (Quorate 1's page and setup.json, A1's tests)
  are taken over: keys of these stacks are taken out of the stacks module's choices before they are saved (so a Plex
  claim or a game password never lands in setup.json), used when they are new in this request (compared with the
  setup.json on disk), and the final toggles are mirrored back under `stacks` so Quorate 1's status view stays right.
  Requests sent to `apps` win from then on.
* Transcoding (choice `auto`/`off`): NVENC when the NVIDIA driver is loaded, VA-API when there is a `/dev/dri` GPU (the
  Radeon 8060S/8065S of the Halo machines, Intel). The compose files' `#dri`/`#gpu` lines are switched on by the stack
  engine; the module also writes Jellyfin's `encoding.xml` (VA-API `/dev/dri/renderD128` or NVENC, transcodes to the
  RAM folder) before Jellyfin's first start - never over Jellyfin's own. Plex needs Plex Pass for hardware
  transcoding and decides AMD support itself; Tdarr gets the devices.
* Actions: `status`, `restart {stack}`. Install/remove from the page is `apply --only apps` with `{<stack>: true|false}`.

## 2. Pinned images (checked on the registries, 26 Nov 2026)

Docker Hub API (`/v2/repositories/<repo>/tags`, digest of `latest` matched to a version tag), ghcr.io manifests for
the linuxserver images and Tdarr, GitLab's registry API for Crafty. Moving version tags were preferred where the
project has them, so Watchtower still gets that version's rebuilds; version upgrades come with Quorate (or an edit).

| Image | Tag | Note |
|---|---|---|
| lscr.io/linuxserver/plex | `1.43.5` | latest = 1.43.5.11079-ls334 |
| lscr.io/linuxserver/jellyfin | `version-12.4ubu2604` | linuxserver has no shorter Jellyfin tag |
| seerr/seerr | `v3.5.2` | |
| ghcr.io/haveagitgat/tdarr | `3.10.00` | |
| lscr.io/linuxserver/sonarr, radarr, prowlarr, bazarr | `4.0.20`, `7.0.3`, `3.1.0`, `1.6.2` | latest, not the develop tags |
| lscr.io/linuxserver/qbittorrent, sabnzbd | `5.3.1`, `5.1.3` | |
| rommapp/romm, mariadb | `5.4.1`, `11.8` | mariadb 11.8 LTS (latest is 13) |
| registry.gitlab.com/crafty-controller/crafty-4 | `4.11.1` | amd64 + arm64 |
| lloesche/valheim-server | `sha-0ab6cdcc16dd` | the project publishes no version tags; amd64 only (stack is x86_64) |
| thijsvanloef/palworld-server-docker | `v2.8.1` | |
| itzg/minecraft-server | `2026.11.1` | Java 25 image (Fabric) |

## 3. Routes, ports, icons, single sign-on

* Every web app has a gateway route and an icon (`https://<route>.<domain>`); the game servers have no web page, so
  only icons. Web UI ports now bind `${QUORATE_BIND:-0.0.0.0}` (unchanged on consumer: LAN as in Quorate 1);
  protocol ports (Plex host network, 7359/udp, torrent 6881, game ports) stay on the LAN. stack.json services also
  give `settings_path` (Plex, Jellyfin, Seerr, *arr, SABnzbd) for the page's settings links.
* OIDC through stack.json `oidc` (blueprint 3.8): **RomM** (built in: `OIDC_*` env from the client, roles from the
  `groups` claim: `quorate-admins` admin, `quorate-users`/`family`/`media` users; on only once S2's provider is
  there) and **Jellyfin** (client registered, redirect `/sso/OID/redirect/quorate`; needs the 9p4 SSO plugin, which
  is not installed automatically). Not offered: Seerr (OIDC only in a preview image), Plex (Plex accounts), the *arr
  apps, qBittorrent, SABnzbd, Tdarr, Crafty (no OIDC) - those want the gateway's forward-auth (S2/A1 request).

## 4. The Apps page

`pages/apps.js` (Overview, order 10, every edition): stat tiles (running, transcoding, sign-in, CIPHER), one grid of
stack cards (toggle with a confirmation, state pill, containers, GPU badge, each app with Open / settings links and a
sign-in badge), CIPHER as the first card on DOD and an add-on on consumer editions (setup code via SecretReveal and
`show_sign_in`, update dialog that follows the background update's log, capture-station logins). Its stylesheet is
`pages/apps.css`, linked from the page (Cockpit's CSP allows 'self'; no inline styles). Screenshots:
`/opt/quorate-dev/shots/quorate2/apps/` (consumer-dark and dod-dark, desktop and phone; `tests/ui/apps_shots.py`).

## 5. Open

* U4/A1: Home's `appsOf` reads the stacks module's `stacks` (names only), so the media apps show on Home only through
  their routes; the apps module's status has the full list (`modules.apps.stacks[].services[]` with urls).
* S1: the app names need its DNS; until then the LAN links (`lan_url`) still work.
