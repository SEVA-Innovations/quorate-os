// The Apps page (S5): the app catalogue (install/remove through apply --only apps), open and settings links, and the
// CIPHER card (setup code shown once, update in the background, capture-station logins). Data: the real modules'
// status in a dry run (tests/ui/apps_fixture.py writes tests/ui/fixtures/apps-<edition>.json).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, makeCockpit, mod, importPage, until, tick, clickButton, typeInto, text, HERE, TOOL } from "./helpers.mjs";

setupDom();
const { html, render, ToastProvider } = await mod("ui/index.js");
const { createApi } = await mod("api.js");
const page = await importPage("apps.js");

const CODE = "Wx7k-Pq2M-Hn4R-Zt8B";
const statusFor = (edition) => {
    const base = JSON.parse(readFileSync(join(HERE, "fixtures", `status-${edition}.json`), "utf8"));
    const apps = JSON.parse(readFileSync(join(HERE, "fixtures", `apps-${edition}.json`), "utf8"));
    const modules = { ...base.modules };
    delete modules.apps;
    return { ...base, modules: { ...modules, ...apps.modules }, state: { ...(base.state || {}), ...apps.state } };
};

function mount(edition, actions = {}, patch = null) {
    setupDom("#/apps");
    const fc = makeCockpit({ edition, actions, apply: { lines: ["» Media and games", "· Starting arr", "DONE"] } });
    const api = createApi(fc.cockpit);
    const refreshed = [];
    const status = statusFor(edition);
    if (patch) patch(status);
    const ctx = { api, status, summary: null, edition, isDod: edition.startsWith("dod"),
                  user: { name: "jim" }, route: { page: "apps", rest: [], query: {} }, navigate: (h) => refreshed.push(h),
                  refresh: () => refreshed.push("refresh"), toast: () => {}, pages: [], theme: "dark" };
    render(html`<${ToastProvider}><${page.Page} ctx=${ctx}/></${ToastProvider}>`, document.getElementById("app"));
    return { fc, refreshed };
}
const calls = (fc, cmd) => fc.calls.filter((c) => c.args[0] === TOOL && c.args[1] === cmd);

test("the page contract", () => {
    assert.equal(page.id, "apps");
    assert.equal(page.group, "Overview");
    assert.equal(page.order, 10);
    assert.equal(page.editions, "*");
    assert.ok(document.getElementById("q-apps-css"), "its stylesheet is linked (Cockpit's CSP allows 'self')");
});

test("consumer: the catalogue groups the stacks and links every running app", async () => {
    mount("consumer-server");
    await until(() => document.querySelector(".qa-catalogue"), "catalogue");
    const order = [...document.querySelectorAll("[data-stack]")].map((c) => c.dataset.stack);
    assert.deepEqual(order, ["media", "arr", "games", "game-servers"]);          // Media, Library, Games
    assert.equal(text('[data-stack="arr"] .qa-stack__group'), "Library");       // the group, when not the title
    assert.ok(!document.querySelector('[data-stack="media"] .qa-stack__group'));
    const media = document.querySelector('[data-stack="media"]');
    assert.match(media.textContent, /Running/);
    const open = [...media.querySelectorAll("a")].find((a) => a.getAttribute("aria-label") === "Open Plex");
    assert.equal(open.getAttribute("href"), "https://plex.quorate.home.arpa/web");
    assert.equal(open.getAttribute("target"), "_blank");
    const settings = media.querySelector('a[aria-label="Jellyfin settings"]');
    assert.equal(settings.getAttribute("href"), "https://jellyfin.quorate.home.arpa/web/#/dashboard");
    assert.match(media.textContent, /Sign-in/);                         // Jellyfin: single sign-on
    assert.match(media.textContent, /GPU transcoding/);                 // the Halo machine: VA-API
    assert.match(document.querySelector('[data-stack="arr"]').textContent, /turn it on/);
    assert.match(text(".q-stats"), /VA-API/);
    render(null, document.getElementById("app"));
});

test("consumer: turning a stack on asks first, then applies only the apps module and streams the log", async () => {
    const { fc, refreshed } = mount("consumer-server");
    await until(() => document.querySelector('[data-stack="arr"]'), "arr card");
    document.querySelector('[data-stack="arr"] [role="switch"]').click();
    await until(() => document.querySelector(".q-modal"), "confirmation");
    assert.match(text(".q-modal"), /Set up Library automation and downloads\?/);
    clickButton("Set it up");
    await until(() => document.querySelector(".q-plog"), "progress");
    const apply = calls(fc, "apply")[0];
    assert.deepEqual(apply.args.slice(1), ["apply", "--only", "apps"]);
    await until(() => apply.input, "the apply input");
    assert.deepEqual(JSON.parse(apply.input), { user: "jim", modules: { apps: { arr: true } } });
    await until(() => /Finished/.test(text(".q-plog")), "done");
    assert.ok(refreshed.includes("refresh"));
    render(null, document.getElementById("app"));
});

test("consumer: CIPHER is an add-on that applies the cipher module", async () => {
    const { fc } = mount("consumer-server");
    await until(() => document.querySelector(".qa-cipher--add"), "the add-on card");
    clickButton("Add CIPHER");
    const apply = await until(() => calls(fc, "apply")[0], "apply");
    assert.deepEqual(apply.args.slice(1), ["apply", "--only", "cipher"]);
    await until(() => apply.input, "the apply input");
    assert.deepEqual(JSON.parse(apply.input).modules, { cipher: { enabled: true } });
    render(null, document.getElementById("app"));
});

test("DOD: the CIPHER card, and the setup code only after asking", async () => {
    const { fc } = mount("dod-server", { show_sign_in: { secret: CODE, secret_label: "CIPHER setup code", message: "Open CIPHER" } });
    await until(() => document.querySelector(".qa-cipher"), "CIPHER card");
    assert.ok(!document.querySelector(".qa-catalogue"), "no media apps on DOD");
    const card = document.querySelector(".qa-cipher");
    assert.match(card.textContent, /cipher\.quorate\.internal/);
    assert.match(card.textContent, /0\.21\.0 ready/);
    assert.equal([...card.querySelectorAll("a")].find((a) => /Open CIPHER/.test(a.textContent)).getAttribute("href"),
                 "https://cipher.quorate.internal");
    assert.ok(!document.body.textContent.includes(CODE), "never before asking");
    assert.equal(calls(fc, "action").length, 0);
    clickButton("Show the setup code");
    await until(() => document.body.textContent.includes(CODE), "the code");
    const act = calls(fc, "action")[0];
    assert.deepEqual(act.args.slice(1), ["action", "cipher", "show_sign_in"]);
    clickButton("I saved it");
    await until(() => !document.body.textContent.includes(CODE), "gone again");
    assert.match(document.querySelector(".qa-capture").textContent, /capture-room-1/);
    render(null, document.getElementById("app"));
});

test("DOD: an update starts in the background and its log is followed", async () => {
    const { fc } = mount("dod-server", {
        update: { message: "Updating CIPHER 0.20.1 to 0.21.0.", values: { update: { running: true, lines: [], next: 0 } } },
        update_status: { values: { update: { running: false, state: "done", version: "0.21.0",
                                             lines: ["10:00:01 » Updating CIPHER 0.20.1 to 0.21.0", "10:20:00 · CIPHER is up."], next: 2 } } },
    });
    await until(() => document.querySelector(".qa-cipher"), "CIPHER card");
    clickButton("Update to 0.21.0");
    await until(() => document.getElementById("qa-kit")?.value, "the update form, with the packaged kit");
    assert.equal(document.getElementById("qa-kit").value, "/usr/share/quorate/cipher/CIPHER-0.21.0.zip");
    clickButton("Update to 0.21.0", document.querySelector(".q-modal"));
    await until(() => calls(fc, "action").some((c) => c.args[3] === "update_status"), "polling");
    const upd = calls(fc, "action").find((c) => c.args[3] === "update");
    await until(() => upd.input, "update input");
    assert.deepEqual(JSON.parse(upd.input), { kit_path: "/usr/share/quorate/cipher/CIPHER-0.21.0.zip", when_idle: true });
    await until(() => /Finished/.test(text(".q-modal .q-plog")), "finished log");
    assert.match(text(".q-modal .q-plog"), /Updating CIPHER 0\.20\.1 to 0\.21\.0/);
    render(null, document.getElementById("app"));
});

test("DOD: a capture station gets its password once", async () => {
    const { fc } = mount("dod-server", {
        add_capture_account: { message: "CIPHER account capture-room-2 is made for Room 2.", secret: "Abcd-2345-Efgh-6789",
                               secret_label: "Password for capture-room-2", values: { account: { username: "capture-room-2" } } },
    });
    await until(() => document.querySelector(".qa-capture"), "capture list");
    clickButton("Add", document.querySelector(".qa-capture"));
    await until(() => document.getElementById("qa-cap"), "the name field");
    typeInto(document.getElementById("qa-cap"), "Room 2");
    await until(() => [...document.querySelectorAll(".q-modal button")].find((b) => /Make the login/.test(b.textContent) && !b.disabled), "enabled");
    clickButton("Make the login");
    await until(() => /capture-room-2 is made/.test(text(".q-modal")), "made");
    const act = calls(fc, "action").find((c) => c.args[3] === "add_capture_account");
    assert.deepEqual(JSON.parse(act.input), { name: "Room 2" });
    assert.ok(!text(".q-modal").includes("Abcd-2345"), "veiled until shown");
    clickButton("Show it once", document.querySelector(".q-modal"));
    await until(() => text(".q-modal").includes("Abcd-2345-Efgh-6789"), "shown");
    render(null, document.getElementById("app"));
});

test("DOD without CIPHER's images (online install, the Master): the card says the first start needs the internet", async () => {
    const online = { disk: "about 20 GB", time: "30 to 90 minutes", hosts: ["registry-1.docker.io", "pypi.org"],
                     sources: [{ what: "Docker Hub", hosts: ["registry-1.docker.io", "auth.docker.io"] },
                               { what: "Python packages", hosts: ["pypi.org"] }] };
    mount("dod-server", {}, (st) => {
        st.modules.cipher = { ...st.modules.cipher, installed: false, version: null, url: null, update_available: false,
                              kit_version: "0.20.1", images: { ready: false, online } };
    });
    await until(() => document.querySelector(".qa-cipher"), "CIPHER card");
    const card = document.querySelector(".qa-cipher");
    assert.match(card.textContent, /CIPHER's first start needs the internet/);
    assert.match(card.textContent, /registry-1\.docker\.io, auth\.docker\.io/);
    assert.match(card.textContent, /egress allow-list/);
    assert.match(card.textContent, /CIPHER 0\.20\.1 is ready to set up/);
    assert.doesNotMatch(card.textContent, /waits for its kit/);
    assert.match(card.textContent, /Not set up yet/);
    render(null, document.getElementById("app"));
});
