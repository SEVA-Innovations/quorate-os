// U4: Home, System, Storage, the notification center and their data layer, with and without the optional modules.
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { setupDom, mod, until, tick, text, fixture, TOOL } from "./helpers.mjs";
import { makeDashCockpit, dashStatus, dashSummary } from "./dashtools.mjs";

setupDom();
const { html, render } = await mod("ui/index.js");
const { App } = await mod("app.js");
const { createApi } = await mod("api.js");
const D = await mod("ui/dash-data.js");
const { collectNotifications } = await mod("ui/notify.js");
const { notify } = await mod("ui/dash-ui.js");
const H = await mod("ui/host.js");

const PAGES = ["home.js", "system.js", "storage.js", "wizard.js"];

async function boot(opts = {}, hash = "#/home") {
    setupDom(hash);
    if ((opts.edition || "").startsWith("dod")) sessionStorage.setItem("quorate.consent", "true");
    const fc = makeDashCockpit({ pages: PAGES, ...opts });
    window.cockpit = fc.cockpit;
    render(html`<${App} api=${createApi(fc.cockpit)}/>`, document.getElementById("app"));
    return fc;
}
const done = () => render(null, document.getElementById("app"));
afterEach(() => done());     // a failed test must not leave timers running
const spawned = (fc, ...prefix) => fc.calls.filter((c) => prefix.every((p, i) => c.args[i] === p));
const btn = (label, root = document) => [...root.querySelectorAll("button, a.q-btn")].find((b) => b.textContent.replace(/\s+/g, " ").trim().includes(label));
const meta = { media: { services: [{ name: "Plex", route: "plex", path: "/web", about: "Primary media server", container: "plex" }] },
               arr: { services: [{ name: "qBittorrent", route: "qbittorrent", about: "Torrents", container: "qbittorrent" }] } };

/* ------------------------------------------------------------------------------------------------ data */
test("launcher: the engine's stacks shape, stack.json details, live state from Heal", () => {
    const s = dashStatus("consumer-server");
    const groups = D.launcherOf(s, dashSummary("consumer-server"), meta);
    const ids = groups.map((g) => g.id);
    assert.deepEqual(ids, ["core", "media", "arr", "monitoring", "ai"], "installed stacks only, in order");
    const plex = groups[1].apps.find((a) => a.name === "Plex");
    assert.equal(plex.url, "https://plex.quorate.home.arpa/web");
    assert.equal(plex.about, "Primary media server");
    const arr = groups.find((g) => g.id === "arr");
    assert.equal(arr.state, "partial");
    assert.equal(arr.apps.find((a) => a.name === "qBittorrent").state, "unhealthy");
    assert.equal(arr.apps.find((a) => a.name === "Sonarr").state, "running", "the parts Heal did not name are fine");
    assert.equal(groups.find((g) => g.id === "monitoring").apps.find((a) => a.name === "Uptime Kuma").url, "https://uptime.quorate.home.arpa");
    assert.equal(D.homepageUrl(groups), "https://homepage.quorate.home.arpa");
});

test("launcher: the fixtures' list shape and other modules' links", () => {
    const s = fixture("status", "consumer-server");
    s.modules.vault.links = [{ name: "Vaultwarden", url: "https://vault.quorate.home.arpa", about: "Passwords" }];
    const groups = D.launcherOf(s, null);
    assert.equal(groups[0].apps[0].url, "https://home.quorate.home.arpa");
    assert.equal(groups.find((g) => g.id === "arr").apps.find((a) => a.name === "qBittorrent").state, "starting");
    assert.equal(groups.at(-1).apps[0].name, "Vaultwarden");
    assert.deepEqual(D.launcherOf({ modules: {} }, null), []);
});

test("problems come with one-click fixes", () => {
    const s = dashStatus("consumer-server", {
        state: { share: { title: "File share", enabled: true, ok: false, error: "smb did not start" } },
        modules: { "remote-access": { tailscale: { state: "NeedsLogin", ips: [] } } },
    });
    const summary = { ...dashSummary("consumer-server"), services: [{ name: "Apps", ok: false, detail: "1 running; not well: qbittorrent" },
        { name: "Drives", ok: false, detail: "not mounted: /mnt/media/backup" }] };
    const p = D.problemsOf(s, summary, D.launcherOf(s, summary, meta));
    const by = Object.fromEntries(p.map((x) => [x.id, x]));
    assert.deepEqual(by["stack:arr"].fix, { label: "Restart", kind: "stack", stack: "arr", title: "Library and downloads" });
    assert.equal(by["svc:drives"].fix.kind, "apply");
    assert.equal(by["svc:drives"].fix.module, "storage");
    assert.equal(by["setup:share"].fix.module, "share");
    assert.match(by["setup:share"].detail, /smb did not start/);
    assert.equal(by["remote:login"].fix.name, "login");
    assert.equal(p[0].tone, "danger", "worst first");
    assert.deepEqual(D.problemsOf({ done: true, modules: {} }, null), []);
});

test("drives: roles, usage from df, totals of the drives Quorate looks after", () => {
    const s = dashStatus("consumer-server");
    const df = D.parseDf("Filesystem Mounted on Type 1B-blocks Used Avail\n/dev/sda2 /mnt/media/movies fuseblk 1000 900 100\n");
    const drives = D.drivesOf(s, df);
    assert.deepEqual(drives.map((d) => [d.name, d.role]),
        [["apps", "apps"], ["backup", "media"], ["movies", "media"], ["KINGSTON", "mounted"], ["photos", "free"]]);
    const movies = drives.find((d) => d.name === "movies");
    assert.equal(movies.used, 900);
    assert.equal(movies.pct, 0.9);
    const t = D.storageTotals(drives);
    assert.equal(t.count, 1, "only drives with usage count; the USB stick at /run/media never does");
    const old = D.drivesOf(fixture("status", "consumer-server"), null);
    assert.deepEqual(old.map((d) => d.role), ["apps", "media", "media"]);
    assert.equal(D.storageTotals(old).size, 24e12);
    assert.equal(D.mediaName(" My Photos! "), "my-photos");
});

test("heal log: newest first from either order, sentences keep container names", () => {
    const a = D.healOf(fixture("status", "consumer-server"));
    assert.match(a[0].text, /cleared 3.1 GB/);
    const b = D.healOf({ modules: { system: { heal_log: ["2026-11-26 09:00:01  restarted docker", "2026-11-25 09:00:01  x"] } } });
    assert.equal(b[0].time, "09:00");
    assert.equal(D.sentence("qbittorrent: unhealthy"), "qbittorrent: unhealthy");
    assert.equal(D.sentence("updates: 14 packages"), "Updates: 14 packages");
    assert.equal(D.sentence("/mnt/media/x was not mounted"), "/mnt/media/x was not mounted");
    assert.equal(D.parseHeal("2026-11-24 03:12 x gave up").tone, "warning");
});

test("modules: compliance, CIPHER, AI packs, people, updates, fans, drivers", () => {
    const dod = dashStatus("dod-server");
    const c = D.complianceOf(dod, null);
    // R1-005: the module's own count (the Compliance page shows the same): met of all 110, the organisation's beside it
    assert.equal(c.met, 37);
    assert.equal(c.total, 110);
    assert.equal(c.system, 76);
    assert.equal(c.score, 34);
    assert.equal(c.failing, 2);
    assert.equal(c.sentence, "37 of 110 requirements met by Quorate (34 are your organisation's)");
    assert.ok(c.checks.every(([, ok]) => ok), "selinux 'enforcing' counts as on");
    assert.equal(D.complianceOf({ modules: { compliance: { selinux: "permissive" } } }).checks[0][1], false);
    const ci = D.cipherOf(dod, null);
    assert.equal(ci.url, "https://cipher.quorate.internal");
    assert.equal(ci.sources, 6);
    const s = dashStatus("consumer-server");
    assert.equal(D.aiOf(s, null).newPacks[0].name, "Quorate Field Kit");
    assert.equal(D.peopleOf(s).devices, 7);
    assert.equal(D.updatesOf(s, null).pending, 3);
    assert.equal(D.fansOf(s).channels.length, 3);
    assert.deepEqual(D.driversOf(s).cards.map((x) => x.id), ["amd", "npu"]);
    for (const f of [D.aiOf, D.peopleOf, D.complianceOf, D.cipherOf, D.updatesOf, D.fansOf]) assert.equal(f({ modules: {} }, null).present, false);
});

test("host: /proc parsing and df", async () => {
    const st = H.parseStat("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1\ncpu1 1\n");
    assert.deepEqual([st.idle, st.total], [800, 1000]);
    assert.equal(H.parseMeminfo("MemTotal: 1000 kB\nMemAvailable: 250 kB\n").pct, 0.75);
    const host = { read: async (p) => ({ "/proc/stat": "cpu  200 0 200 1600 0 0 0 0\n", "/proc/loadavg": "1 2 3 4/5 6", "/proc/uptime": "90061.5 1" })[p] || null };
    const s1 = await H.sample(host, { stat: st });
    assert.ok(Math.abs(s1.cpu - 0.2) < 1e-9);
    assert.deepEqual(s1.load, [1, 2, 3]);
    assert.equal(D.formatUptime(s1.uptime), "1 day, 1 h");
});

test("notifications: problems, updates, USB AI packs, finished setups, page events", () => {
    const s = dashStatus("consumer-server");
    const items = collectNotifications(s, dashSummary("consumer-server"), {
        events: [{ id: "x", title: "Backup finished", tone: "success", at: Date.now(), href: "#/storage" }] });
    const ids = items.map((i) => i.id.split(":")[0]);
    for (const k of ["p", "updates", "pack", "apply", "e", "heal"]) assert.ok(ids.includes(k), k);
    assert.ok(items.find((i) => i.id.startsWith("heal:")).quiet, "Heal's own work never counts as unread");
    assert.deepEqual(collectNotifications(null, null), []);
});

/* ------------------------------------------------------------------------------------------------ pages */
test("Home: health with a working fix, the launcher, tiles, AI pack, live machine", async () => {
    const fc = await boot();
    await until(() => document.querySelector(".q-band"), "health band");
    assert.match(text(".q-band__title"), /One thing needs a look/);
    await until(() => document.querySelector('a.q-launch[href="https://plex.quorate.home.arpa/web"]'), "Plex links to its gateway name");
    assert.ok(document.querySelector('a.q-launch[href="https://sonarr.quorate.home.arpa"]'));
    assert.match(text(".q-callout"), /AI pack found on KINGSTON/);
    assert.match(text(".q-tiles"), /16\s*TB used/);
    assert.match(text(".q-tiles"), /4\s*people/);
    assert.match(text(".q-tiles"), /3\s*waiting/);
    await until(() => /\d+%/.test(text(".q-machine .q-ring")), "live CPU from /proc");
    assert.match(text(".q-feed"), /qbittorrent: unhealthy/);
    btn("Restart", document.querySelector(".q-band")).click();
    await until(() => spawned(fc, TOOL, "stack", "up", "arr").length, "stack up arr");
    await until(() => /Library and downloads started/.test(document.body.textContent), "a toast");
    done();
});

test("Home: the notification center opens, marks read and runs a fix", async () => {
    const fc = await boot();
    await until(() => document.querySelector(".q-ntf__count"), "unread count");
    assert.equal(text(".q-ntf__count"), "3");
    document.querySelector(".q-ntf__bell").click();
    await until(() => document.querySelector(".q-ntf__panel"), "panel");
    assert.match(text(".q-ntf__panel"), /qBittorrent is not well/);
    assert.match(text(".q-ntf__panel"), /3 updates ready/);
    assert.match(text(".q-ntf__panel"), /Quorate Field Kit/);
    notify({ id: "t1", tone: "success", title: "Test finished" });
    await until(() => /Test finished/.test(text(".q-ntf__panel")), "a page's notify() shows up");
    btn("Mark all read").click();
    await until(() => !document.querySelector(".q-ntf__count"), "count cleared");
    assert.ok(JSON.parse(localStorage.getItem("quorate.notify.read")).length > 3);
    const restart = [...document.querySelectorAll(".q-ntf__action")].find((b) => /Restart/.test(b.textContent));
    restart.click();
    await until(() => spawned(fc, TOOL, "stack", "up", "arr").length, "fix from the panel");
    document.dispatchEvent(new window.KeyboardEvent("keydown", { key: "Escape" }));
    await until(() => !document.querySelector(".q-ntf__panel"), "Escape closes it");
    done();
});

test("Home without the optional modules (only what wave 1 had) and with an empty status", async () => {
    const s = fixture("status", "consumer-server");
    for (const k of ["ai", "identity", "vault", "logins", "remote-access", "cipher", "compliance", "updates", "fans"]) delete s.modules[k];
    await boot({ status: s, summary: null });
    await until(() => document.querySelector(".q-home2 .q-tiles"), "home");
    assert.match(text(".q-tiles"), /Not set up/);
    assert.ok(document.querySelectorAll(".q-launch").length > 10);
    done();
    await boot({ status: { version: "2.0.0", edition: "consumer-server", done: true, modules: {} }, summary: null, df: null });
    await until(() => document.querySelector(".q-home2"), "home");
    assert.match(text(".q-band__title"), /Everything is running/);
    assert.match(document.body.textContent, /No apps yet/);
    done();
});

test("Home DOD: classification strip, compliance and CIPHER", async () => {
    await boot({ edition: "dod-server" });
    await until(() => document.querySelector(".q-dodstrip"), "classification strip");
    assert.match(text(".q-dodstrip"), /CUI.*Not accredited for classified information/);
    assert.match(text(".q-cipher"), /capture sources\s*6/);
    assert.ok(document.querySelector('.q-cipher a[href="https://cipher.quorate.internal"]'));
    assert.match(text(".q-comp"), /37 of 110 requirements met by Quorate \(34 are your organisation's\)/);
    assert.match(text(".q-comp"), /2 requirements not met/);
    assert.match(text(".q-comp"), /does not certify/);
    assert.ok(!document.querySelector(".q-callout"), "no pack waiting");
    done();
});

test("System: machine, updates, health, Heal, fans toggle, restart with confirmation", async () => {
    const fc = await boot({}, "#/system");
    await until(() => document.querySelector(".q-mhero"), "system page");
    assert.match(text(".q-mhero"), /Ryzen AI Max\+ 395/);
    assert.match(text(".q-mhero"), /128 GB unified/);
    assert.match(text(".q-mhero"), /up to 96 GB of it for graphics and AI/);
    assert.match(text("#sys-updates"), /3 updates waiting/);
    assert.match(text("#sys-health"), /Docker/);
    assert.match(text("#sys-heal"), /Today/);
    assert.match(text("#sys-graphics"), /amdgpu driver/);
    document.querySelector("#sys-fans [role=switch]").click();
    await until(() => spawned(fc, TOOL, "apply", "--only", "fans").length, "apply --only fans");
    const call = spawned(fc, TOOL, "apply", "--only", "fans")[0];
    await until(() => call.p && call.p._input, "apply input");
    assert.deepEqual(JSON.parse(call.p._input).modules, { fans: { enabled: false } });
    await until(() => /Close/.test(text(".q-modal__foot")), "apply finished");
    btn("Close", document.querySelector(".q-modal")).click();
    btn("Restart", document.getElementById("sys-power")).click();
    await until(() => document.querySelector(".q-modal"), "confirmation");
    assert.ok(!spawned(fc, "shutdown").length, "nothing happens before confirming");
    btn("Restart", document.querySelector(".q-modal__foot")).click();
    await until(() => spawned(fc, "shutdown").length, "shutdown --reboot");
    assert.deepEqual(spawned(fc, "shutdown")[0].args.slice(0, 3), ["shutdown", "--reboot", "now"]);
    assert.equal(spawned(fc, "shutdown")[0].opts.superuser, "require");
    done();
});

test("System: NVIDIA driver install and a failed setup part", async () => {
    const s = dashStatus("consumer-server", {
        state: { gpu: { title: "Graphics and AI hardware", enabled: true, ok: false, error: "no driver" } },
        modules: { gpu: { ready: { nvidia: { driver: false, container_toolkit: false, docker_runtime: false, installable: true } } } },
    });
    s.modules.gpu.ready = { nvidia: { driver: false, container_toolkit: false, docker_runtime: false, installable: true } };
    const fc = await boot({ status: s }, "#/system/graphics");
    await until(() => btn("Install the NVIDIA driver"), "install button");
    btn("Install the NVIDIA driver").click();
    await until(() => spawned(fc, TOOL, "nvidia-install").length, "nvidia-install");
    done();
});

test("System and Storage without optional modules", async () => {
    const s = { version: "2.0.0", edition: "consumer-server", done: true, hardware: {}, modules: {} };
    await boot({ status: s, summary: null, df: null }, "#/system");
    await until(() => document.querySelector("#sys-updates"), "system");
    assert.match(text("#sys-updates"), /Not set up yet/);
    assert.ok(!document.getElementById("sys-fans"));
    done();
    await boot({ status: s, summary: null, df: null }, "#/storage");
    await until(() => document.querySelector(".q-storage"), "storage");
    assert.match(document.body.textContent, /No drives in use yet/);
    done();
});

test("Storage: drives, folders, share, and adding a drive never formats", async () => {
    const fc = await boot({}, "#/storage");
    await until(() => document.querySelectorAll(".q-drive").length === 5, "five drives");
    await until(() => /used/.test(text(".q-sto-sum")), "space used, from df");
    assert.match(text(".q-folders"), /\/data\/movies/);
    assert.match(text(".q-share"), /\\\\quorate\\media/);
    btn("Use it for media").click();
    await until(() => document.querySelector(".q-pick__item.is-on"), "add flow with the drive chosen");
    assert.match(text(".q-pick__item.is-on"), /photos/);
    btn("Continue").click();
    await until(() => document.getElementById("q-add-name"), "name step");
    assert.equal(document.getElementById("q-add-name").value, "photos");
    btn("Continue").click();
    await until(() => /Nothing on it is erased/.test(text(".q-modal")), "review");
    btn("Add the drive").click();
    await until(() => spawned(fc, TOOL, "apply", "--only", "storage").length, "apply --only storage");
    const call = spawned(fc, TOOL, "apply", "--only", "storage")[0];
    await until(() => call.p && call.p._input, "input");
    const sent = JSON.parse(call.p._input).modules.storage;
    assert.equal(sent.apps_disk, "8d1c5c0e-7a3e-4c55-9f1d-2a61c0ffee01");
    assert.deepEqual(sent.media.map((m) => m.name), ["movies", "backup", "photos"]);
    assert.ok(!fc.calls.some((c) => /mkfs|wipefs|format/.test(c.args.join(" "))), "no formatting anywhere");
    done();
});

test("Storage DOD: no media drives, the file services listed", async () => {
    await boot({ edition: "dod-server" }, "#/storage");
    await until(() => document.querySelector(".q-storage .q-drive"), "storage");
    assert.ok(!btn("Add a drive"), "no media drives in DOD");
    assert.match(document.body.textContent, /cases/);
    assert.match(document.body.textContent, /auditors \(read only\)/);
    done();
});

test("the shell: the bell sits in the top bar, pages are in the sidebar", async () => {
    await boot();
    await until(() => document.querySelector(".q-topbar .q-ntf__bell"), "bell");
    const nav = () => [...document.querySelectorAll(".q-sidebar .q-nav__item")].map((a) => a.textContent.trim());
    await until(() => nav().length === 4, "the pages in the sidebar");
    assert.deepEqual(nav(), ["Home", "Storage", "System", "Setup"]);
    done();
    await tick(20);
});
