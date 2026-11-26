// S1's pages: Network and Devices, rendered with the samples made from the real modules
// (tests/ui/network-samples.json, python3 tests/ui/network_samples.py) and a fake api.
import { test, afterEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, mod, importPage, tick, until, clickButton, text, typeInto, HERE } from "./helpers.mjs";

setupDom();
const ui = await mod("ui/index.js");
const { html, render } = ui;
const SAMPLES = JSON.parse(readFileSync(join(HERE, "network-samples.json"), "utf8"));
const network = await importPage("network.js");
const devices = await importPage("devices.js");

function makeCtx(family, { pending = false, actions = {}, fail = {} } = {}) {
    const s = SAMPLES[family];
    const status = { edition: family === "dod" ? "dod-server" : "consumer-server", hostname: family === "dod" ? "q-field-01" : "quorate",
                     domain: s.status.network.domain, modules: { ...s.status }, state: s.status.state };
    status.modules.network = { ...s.status.network };
    if (pending) {
        const p = { module: "network", reason: "Network: router mode", seconds_left: 170, deadline: 1, action: "confirm", reach: [] };
        status.modules.network.pending = p;
        status.modules.network.pendings = [p];
    } else {
        status.modules.network.pending = null;
        status.modules.network.pendings = [];
    }
    const calls = [];
    const results = {
        "remote-access/list_devices": { ok: true, values: { devices: s.devices, methods: s.methods } },
        "remote-access/enroll_device": s.enroll,
        "remote-access/remove_device": { ok: true, message: "Removed." },
        "identity/list_people": { ok: true, values: { people: s.people } },
        "network/confirm": { ok: true, message: "Kept." },
        "network/import_vpn": { ok: true, message: "Imported." },
        ...actions,
    };
    const toasts = [];
    const api = {
        async action(module, name, payload) {
            calls.push([module, name, payload]);
            await tick(1);
            const key = `${module}/${name}`;
            if (fail[key]) throw new Error(fail[key]);
            return results[key] || { ok: false, message: `no ${key}` };
        },
    };
    let refreshed = 0;
    return { ctx: { api, status, summary: null, edition: status.edition, isDod: family === "dod", user: { name: "jim" },
                    toast: (t) => toasts.push(t), refresh: () => { refreshed += 1; }, navigate() {} },
             calls, toasts, refreshed: () => refreshed };
}

let mounted = null;
afterEach(() => {                        // unmount: the pages' timers (countdown, polling) stop
    if (mounted) render(null, mounted);
    mounted = null;
});

function mount(Page, ctx) {
    document.body.innerHTML = '<div id="app"></div>';
    const root = document.getElementById("app");
    mounted = root;
    render(html`<${ui.ToastProvider}><${Page} ctx=${ctx}/></${ui.ToastProvider}>`, root);
    return root;
}

test("both pages follow the page contract", () => {
    for (const [page, id, order, group] of [[network, "network", 50, "Network & security"], [devices, "devices", 22, "People"]]) {
        assert.equal(page.id, id);
        assert.equal(page.order, order);
        assert.equal(page.group, group);
        assert.equal(page.editions, "*");
        assert.equal(typeof page.Page, "function");
    }
});

test("network: consumer shows the address, the app names and the firewall zones", async () => {
    const { ctx } = makeCtx("consumer");
    const root = mount(network.Page, ctx);
    await until(() => root.querySelector(".q-net-names"), "names");
    assert.match(text(".q-pagehead"), /quorate at 192\.168\.1\.10 on 192\.168\.1\.0\/24/);
    const tiles = [...root.querySelectorAll(".q-stat")].map((t) => t.textContent.replace(/\s+/g, " "));
    assert.ok(tiles.some((t) => t.includes("App names") && /\d+\s*names/.test(t)));
    assert.ok(tiles.some((t) => t.includes("Firewall") && t.includes("Home")));
    assert.ok(tiles.some((t) => t.includes("Internet") && t.includes("Direct")));
    assert.equal(root.querySelectorAll(".q-net-names tbody tr").length, 8, "eight names, then Show all");
    clickButton("Show all");
    await tick(5);
    assert.equal(root.querySelectorAll(".q-net-names tbody tr").length, SAMPLES.consumer.status.network.dns.records.length);
    root.querySelector("#tab-firewall").click();
    await tick(5);
    const zones = [...root.querySelectorAll(".q-net-zone__name")].map((z) => z.textContent);
    assert.deepEqual(zones, SAMPLES.consumer.status.firewall.zones.map((z) => z.name));
    assert.match(text(".q-net-foot"), /app ports .* answer only through their https:\/\/ names/);
    assert.ok(!root.querySelector("#tab-controls"), "no NIST tab in consumer editions");
});

test("network: DOD shows the NIST SP 800-171 evidence and says it does not certify", async () => {
    const { ctx } = makeCtx("dod");
    const root = mount(network.Page, ctx);
    await until(() => root.querySelector("#tab-controls"), "controls tab");
    root.querySelector("#tab-controls").click();
    await tick(5);
    const rows = [...root.querySelectorAll(".q-net-controls tbody tr")];
    const ids = rows.map((r) => r.querySelector(".q-net-ctl").textContent);
    assert.ok(ids.includes("3.13.7") && ids.includes("3.13.1") && ids.includes("3.1.20"));
    assert.deepEqual(ids, [...ids].sort((a, b) => a.split(".").map(Number).reduce((x, n, i) => x || n - b.split(".").map(Number)[i], 0)));
    assert.match(text(".q-net-controls__lead"), /does not make anyone CMMC certified/);
    assert.match(root.textContent, /not accredited for classified/);
    assert.ok(!root.querySelector(".q-net-side").textContent.includes("VPN service"), "no VPN egress in DOD");
});

test("network: a pending change counts down and Keep confirms it", async () => {
    const { ctx, calls, refreshed } = makeCtx("consumer", { pending: true });
    const root = mount(network.Page, ctx);
    await until(() => root.querySelector(".q-net-pending"), "pending banner");
    assert.match(text(".q-net-pending"), /Keep these settings\?.*Network: router mode/);
    assert.match(text(".q-net-pending__ring"), /^2:50$/);
    clickButton("Keep", root.querySelector(".q-net-pending"));
    await until(() => calls.some((c) => c[0] === "network" && c[1] === "confirm"), "confirm call");
    await until(() => refreshed() > 0, "refresh");
});

test("network: importing a VPN file sends it once, on the action's stdin payload", async () => {
    const { ctx, calls } = makeCtx("consumer");
    const root = mount(network.Page, ctx);
    await until(() => root.querySelector(".q-net-side"), "side");
    clickButton("Replace", root.querySelector(".q-net-side"));
    await until(() => document.querySelector("#net-wg"), "textarea");
    typeInto(document.querySelector("#net-wg"), "[Interface]\nPrivateKey = x\n");
    await tick(5);
    clickButton("Import", document.querySelector(".q-modal"));
    await until(() => calls.some((c) => c[1] === "import_vpn"), "import call");
    const call = calls.find((c) => c[1] === "import_vpn");
    assert.deepEqual(call[2], { config: "[Interface]\nPrivateKey = x\n" });
});

test("devices: grouped per person, online first, with state and connection", async () => {
    const { ctx } = makeCtx("consumer");
    const root = mount(devices.Page, ctx);
    await until(() => root.querySelector(".q-net-person"), "people");
    const people = [...root.querySelectorAll(".q-net-person__name")].map((n) => n.textContent);
    assert.deepEqual(people, ["Aroha", "Jim", "Mia"]);
    const jim = [...root.querySelectorAll(".q-net-person")][1];
    const names = [...jim.querySelectorAll(".q-net-device__name")].map((n) => n.textContent);
    assert.deepEqual(names, ["Jim's iPhone", "Work laptop"]);
    assert.match(jim.textContent, /Online/);
    assert.match(root.textContent, /Waiting to join/);
    const lan = root.querySelector('[data-id="lan:aa:bb:cc:00:00:01"]');
    assert.ok(lan && !lan.querySelector(".q-btn--icon-only"), "home-network devices are not removed here");
    assert.deepEqual(devices.byOwner([{ owner: "", name: "x", online: false }, { owner: "b", name: "y", online: true }])
        .map(([o]) => o), ["b", ""]);
});

test("devices: Add a device makes a code, shows the secret once and lists the profiles", async () => {
    const { ctx, calls } = makeCtx("dod");
    const root = mount(devices.Page, ctx);
    await until(() => root.querySelector(".q-net-person"), "people");
    clickButton("Add a device");
    await until(() => document.querySelector("#dev-name"), "sheet");
    await tick(5);
    clickButton("Make the code", document.querySelector(".q-sheet"));
    await until(() => document.querySelector(".q-sheet .q-field__error"), "name is needed");
    typeInto(document.querySelector("#dev-name"), "Field tablet");
    await tick(5);
    clickButton("Make the code", document.querySelector(".q-sheet"));
    await tick(30);
    await until(() => document.querySelector(".q-net-enrol"), "result");
    const call = calls.find((c) => c[1] === "enroll_device");
    assert.deepEqual(call[2], { owner: "j.rivera", name: "Field tablet", kind: "phone", via: "ipsec" });
    assert.ok(document.querySelector(".q-net-enrol .q-qr svg"), "the QR code");
    assert.match(text(".q-net-enrol"), /Profile password/);
    assert.ok(!document.querySelector(".q-net-enrol").textContent.includes("kR3-v9Qm-7TzP"), "hidden until asked");
    const files = [...document.querySelectorAll(".q-net-files .q-btn")].map((b) => b.textContent.trim());
    assert.deepEqual(files, ["field-tablet.p12", "field-tablet.sswan", "field-tablet.mobileconfig"]);
    assert.match(text(".q-net-expiry"), /The profile works until/);
});

test("devices: removing asks first and says what happens", async () => {
    const { ctx, calls } = makeCtx("dod");
    const root = mount(devices.Page, ctx);
    await until(() => root.querySelector(".q-net-device .q-btn--icon-only"), "remove button");
    root.querySelector(".q-net-device .q-btn--icon-only").click();
    await until(() => document.querySelector(".q-modal"), "confirm");
    assert.match(text(".q-modal"), /certificate is revoked/);
    clickButton("Remove", document.querySelector(".q-modal"));
    await until(() => calls.some((c) => c[1] === "remove_device"), "remove call");
    assert.deepEqual(calls.find((c) => c[1] === "remove_device")[2], { id: "ipsec-j-rivera-field-laptop-0a1b" });
});

test("devices: remote access off shows the way to turn it on", async () => {
    const { ctx } = makeCtx("consumer", { actions: { "remote-access/list_devices": { ok: true, values: { devices: [], methods: [] } } } });
    ctx.status.state = { ...ctx.status.state, "remote-access": { enabled: false } };
    const root = mount(devices.Page, ctx);
    await until(() => root.querySelector(".q-empty"), "empty");
    assert.match(text(".q-empty"), /Remote access is off/);
    assert.ok(root.querySelector('a[href="#/wizard/remote-access"]'));
});

test("network: controls are merged across modules, one row per control", () => {
    const rows = network.controlsOf({ modules: { firewall: { controls: [{ id: "3.13.1", state: "met", evidence: "a" }] },
                                               "remote-access": { controls: [{ id: "3.13.1", state: "not_met", evidence: "b" },
                                                                             { id: "3.1.13", state: "met", evidence: "c" }] } } });
    assert.deepEqual(rows.map((r) => [r.id, r.evidence]), [["3.1.13", "c"], ["3.13.1", "a"]]);
});
