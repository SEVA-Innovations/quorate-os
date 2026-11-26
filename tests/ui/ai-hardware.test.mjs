// pages/ai-hardware.js (S7): what was found, the components and their states, installing (streamed apply --only
// ai-drivers), the unified-memory setting, and "Add an AI device" (join code once, QR, setup download, removal).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, importPage, mod, until, tick, text, clickButton, typeInto, HERE } from "./helpers.mjs";

setupDom();
const { html, render, ToastProvider } = await mod("ui/index.js");
const page = await importPage("ai-hardware.js");

function fixture(kind) {
    return JSON.parse(readFileSync(join(HERE, "fixtures", `ai-hardware-${kind}.json`), "utf8"));
}

function makeCtx(kind, over = {}) {
    const f = fixture(kind);
    const calls = [];
    const results = over.results || {};
    const api = {
        action: async (m, name, payload) => {
            calls.push(["action", m, name, payload]);
            await tick(1);
            if (results[name]) return typeof results[name] === "function" ? results[name](payload) : results[name];
            return { ok: true, message: `${m}/${name}` };
        },
        apply: (choices, opts) => {
            calls.push(["apply", choices, opts.only]);
            const promise = (async () => {
                for (const l of ["» AI drivers: installing rocm compute (hip)", "· dnf -y install rocm-hip", "» Restart the server to finish the driver install, then come back here", "DONE"]) {
                    await tick(1);
                    opts.onLine(l);
                }
                return "DONE";
            })();
            return { promise, cancel() {} };
        },
    };
    const toasts = [];
    const ctx = {
        api, status: { edition: kind === "dod" ? "dod-server" : "consumer-server", domain: "quorate.home.arpa",
                       hardware: {}, modules: f.modules, state: f.state, ...over.status },
        isDod: kind === "dod", edition: kind === "dod" ? "dod-server" : "consumer-server", user: { name: "jim" },
        refresh: async () => { calls.push(["refresh"]); }, toast: (t) => toasts.push(t), navigate() {},
    };
    return { ctx, calls, toasts };
}

function mount(ctx) {
    document.body.innerHTML = '<div id="app"></div>';
    render(html`<${ToastProvider}><${page.Page} ctx=${ctx}/></${ToastProvider}>`, document.getElementById("app"));
}

test("page contract", () => {
    assert.equal(page.id, "ai-hardware");
    assert.equal(page.group, "AI");
    assert.equal(page.editions, "*");
    assert.equal(typeof page.Page, "function");
});

test("shows what was found and every component with its state", async () => {
    const { ctx } = makeCtx("consumer");
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-comp"), "components");
    const tiles = text(".q-aihw-tiles");
    assert.match(tiles, /Radeon 8060S/);
    assert.match(tiles, /XDNA 2/);
    assert.match(tiles, /128\s*GB unified/);
    assert.match(tiles, /GPU may use 112 GB/);
    assert.match(tiles, /AI runs onLemonade/);
    const comps = [...document.querySelectorAll(".q-aihw-comp")];
    assert.equal(comps.length, 8);
    const rocm = comps.find((c) => c.textContent.includes("ROCm compute"));
    assert.ok(rocm.classList.contains("is-missing"));
    assert.match(rocm.textContent, /To install/);
    assert.match(rocm.textContent, /Community build/);
    assert.match(rocm.textContent, /Fedora/);
    // details: notes and packages
    clickButton("Details", rocm);
    await until(() => rocm.querySelector(".q-aihw-comp__notes"), "notes");
    assert.match(rocm.textContent, /Ubuntu and Windows/);
    assert.match(rocm.textContent, /rocm-hip/);
    assert.match(text(".q-aihw-comps .q-card__subtitle"), /4 of 8 ready/);
});

test("install streams apply --only ai-drivers with the chosen source", async () => {
    const { ctx, calls } = makeCtx("consumer");
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-install"), "install card");
    assert.match(text(".q-aihw-install"), /QDRIVERS|fedora45-x86_64-test/);
    const seg = document.querySelector(".q-aihw-install .q-seg");
    [...seg.querySelectorAll("button")].find((b) => b.textContent.includes("Driver pack")).click();
    await tick(5);
    clickButton("Install 4 parts");
    await until(() => calls.some((c) => c[0] === "apply"), "apply");
    const call = calls.find((c) => c[0] === "apply");
    assert.deepEqual(call[2], ["ai-drivers"]);
    assert.deepEqual(call[1].modules["ai-drivers"], { install: "offline" });
    await until(() => /Restart the server to finish/.test(document.body.textContent), "restart note");
    await until(() => calls.some((c) => c[0] === "refresh"), "refresh after the install");
});

test("a USB driver pack can be checked and imported", async () => {
    const { ctx, calls, toasts } = makeCtx("consumer", { results: { import_pack: { ok: true, message: "Driver pack is on this server" } } });
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-pack"), "pack");
    clickButton("Import", document.querySelector(".q-aihw-pack"));
    await until(() => toasts.length, "toast");
    const call = calls.find((c) => c[2] === "import_pack");
    assert.equal(call[3].path, "/run/media/jim/QDRIVERS/quorate-driver-pack");
    assert.equal(toasts[0].tone, "success");
});

test("unified memory: presets move the bar and apply the choice", async () => {
    const { ctx, calls } = makeCtx("consumer");
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-membar"), "memory card");
    assert.equal(page.memoryTarget("ai", 125), 112);
    assert.equal(page.memoryTarget("balanced", 125), 93);
    assert.equal(page.memoryTarget("ai", 187, "Gorgon Halo"), 160);
    const card = document.querySelector(".q-aihw-membar").closest(".q-card");
    [...card.querySelectorAll(".q-seg button")].find((b) => b.textContent.includes("Balanced")).click();
    await tick(5);
    assert.match(card.textContent, /GPU up to 93 GB/);
    clickButton("Use 93 GB", card);
    await until(() => calls.some((c) => c[0] === "apply"), "apply");
    assert.deepEqual(calls.find((c) => c[0] === "apply")[1].modules["ai-drivers"], { unified_memory: "balanced", install: "auto" });
});

test("AI devices: the list, add a device (code shown once, QR, download) and remove", async () => {
    const add = { ok: true, secret: "QJ-H7KQ2M-ABCD-EFGH-JKMN-PQRS", secret_label: "Join code (works once, for 60 minutes)",
                  url: "https://ai-join.quorate.home.arpa/v1/setup/linux", qr: "https://ai-join.quorate.home.arpa/v1/setup/linux",
                  qr_label: "Open on the device",
                  values: { name: "DGX Spark", os: "linux", expires_at: "2026-11-26 11:10", filename: "quorate-ai-worker.sh",
                            ca_fingerprint: "5F:0C:9A", command: "curl -fsSo quorate-ca.crt http://192.168.1.10/quorate-ca.crt && sudo bash quorate-ai-worker.sh" } };
    const file = { ok: true, values: { filename: "quorate-ai-worker.sh", content_b64: Buffer.from("#!/bin/bash\n").toString("base64") } };
    const { ctx, calls } = makeCtx("consumer", { results: { add_worker: add, setup_file: file, remove_worker: { ok: true, message: "gone" } } });
    let clicked = null;
    window.URL.createObjectURL = () => "blob:quorate/1";
    window.URL.revokeObjectURL = () => {};
    window.HTMLAnchorElement.prototype.click = function () { clicked = this.download; };
    mount(ctx);
    await until(() => document.querySelectorAll(".q-aihw-worker").length === 2, "workers");
    const w = [...document.querySelectorAll(".q-aihw-worker")];
    assert.match(w[0].textContent, /Halo two/);
    assert.match(w[0].textContent, /qwen3-32b-GGUF/);
    assert.match(text(".q-aihw-devices .q-section__desc"), /of 2 online/);
    assert.match(text(".q-aihw-pending"), /DGX Spark/);
    clickButton("Add an AI device", document.querySelector(".q-aihw-devices .q-section__head"));
    await until(() => document.querySelector("#q-aihw-name"), "the form");
    const make = [...document.querySelectorAll(".q-modal button")].find((b) => b.textContent.includes("Make a join code"));
    assert.ok(make.disabled, "a name is needed first");
    typeInto(document.querySelector("#q-aihw-name"), "DGX Spark");
    await tick(5);
    clickButton("Make a join code", document.querySelector(".q-modal"));
    await until(() => document.querySelector(".q-aihw-bigcode"), "the code");
    assert.equal(text(".q-aihw-bigcode"), "QJ-H7KQ2M-ABCD-EFGH-JKMN-PQRS");
    const addCall = calls.find((c) => c[2] === "add_worker");
    assert.deepEqual(addCall[3], { name: "DGX Spark", os: "linux" });
    assert.ok(document.querySelector(".q-modal .q-qr svg"), "QR code");
    assert.match(text(".q-modal .q-aihw-copy"), /sudo bash quorate-ai-worker.sh/);
    clickButton("Download quorate-ai-worker.sh", document.querySelector(".q-modal"));
    await until(() => clicked, "download");
    assert.equal(clicked, "quorate-ai-worker.sh");
    clickButton("Done", document.querySelector(".q-modal"));
    await tick(5);
    // remove the offline one
    clickButton("Remove", w[1]);
    await until(() => [...document.querySelectorAll(".q-modal")].some((m) => /Remove Gaming PC/.test(m.textContent)), "confirm");
    clickButton("Remove", [...document.querySelectorAll(".q-modal")].pop().querySelector(".q-modal__foot"));
    await until(() => calls.some((c) => c[2] === "remove_worker"), "remove");
    assert.deepEqual(calls.find((c) => c[2] === "remove_worker")[3], { id: "wp7rv4c8nde" });
});

test("AI devices off: Add an AI device turns them on first", async () => {
    const { ctx, calls } = makeCtx("consumer", { status: { state: { "ai-devices": { enabled: false } } } });
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-devices"), "devices");
    clickButton("Add an AI device", document.querySelector(".q-aihw-devices .q-section__head"));
    await until(() => [...document.querySelectorAll(".q-modal button")].some((b) => b.textContent.includes("Turn on AI devices")), "turn on");
    clickButton("Turn on AI devices", document.querySelector(".q-modal"));
    await until(() => calls.some((c) => c[0] === "apply"), "apply");
    const call = calls.find((c) => c[0] === "apply");
    assert.deepEqual(call[2], ["ai-devices"]);
    assert.deepEqual(call[1].modules["ai-devices"], { enabled: true });
    await until(() => document.querySelector("#q-aihw-name"), "then the form");
});

test("DOD: offline only, Windows off, FIPS noted, Secure Boot shown", async () => {
    const { ctx } = makeCtx("dod");
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-install"), "install");
    const opts = [...document.querySelectorAll(".q-aihw-install .q-seg button")];
    assert.ok(opts.find((b) => b.textContent.includes("Internet")).disabled);
    assert.ok(opts.find((b) => b.textContent.includes("Automatic")).disabled);
    assert.equal(opts.find((b) => b.getAttribute("aria-checked") === "true").textContent.trim(), "Driver pack");
    assert.match(text(".q-aihw-install"), /DOD: internet installs are off/);
    assert.match(text(".q-aihw-flag"), /Secure Boot is on · FIPS mode is on/);
    const npu = [...document.querySelectorAll(".q-aihw-comp")].find((c) => c.textContent.includes("NPU driver"));
    assert.match(npu.textContent, /Driver pack/);
    clickButton("Add an AI device", document.querySelector(".q-aihw-devices .q-section__head"));
    await until(() => document.querySelector(".q-aihw-os"), "os choice");
    const win = [...document.querySelectorAll(".q-aihw-os")].find((b) => b.textContent.includes("Windows"));
    assert.ok(win.disabled && /Off on this Quorate/.test(win.textContent));
    assert.match(text(".q-modal"), /FIPS mode/);
});

test("a machine with no GPU says so plainly", async () => {
    const f = fixture("consumer");
    f.modules["ai-drivers"].plan = { components: [], todo: [], blocked: [], runtime: { engines: ["llama.cpp"], backend: "cpu",
        why: "No GPU for AI: llama.cpp on the processor." } };
    f.modules["ai-drivers"].facts = { hardware: { profile: "cpu", machine: "Intel N100", memory_gb: 16 }, gpus: [], packs: [] };
    const { ctx } = makeCtx("consumer", { status: { modules: f.modules } });
    mount(ctx);
    await until(() => document.querySelector(".q-aihw-comps"), "card");
    assert.match(text(".q-aihw-comps"), /No GPU or NPU for AI/);
    assert.equal(document.querySelector(".q-aihw-install"), null);
    assert.match(text(".q-aihw-tiles"), /AI runs on the processor/);
});
