// The AI page (pages/ai.js, owner S3) against what the ai / ai-models modules really say
// (tests/ui/ai/fixtures.json, made by tests/ui/ai/make-fixtures.py from the modules in the dry run).
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, makeCockpit, mod, importPage, until, tick, text, clickButton, typeInto, fixture, HERE } from "./helpers.mjs";

setupDom();
const { html, render } = await mod("ui/index.js");
const { createApi } = await mod("api.js");
const page = await importPage("ai.js");
const AI = JSON.parse(readFileSync(join(HERE, "ai/fixtures.json"), "utf8"));

function boot(edition = "consumer-server", { enabled = true, actions: extra = {} } = {}) {
    setupDom("#/ai");
    const fx = AI[edition];
    const status = fixture("status", edition);
    status.modules = { ...status.modules, ...(enabled ? fx.modules : {}) };
    status.state = { ...(status.state || {}), ...fx.state };
    if (!enabled) status.state.ai = { enabled: false };
    status.hardware = { ...status.hardware, machine: "Ryzen AI Max+ 395", codename: "Strix Halo", gfx: "gfx1151", memory_gb: 123.4,
                        unified_memory: true, npu: true, gpus: [{ name: "Radeon 8060S", vendor: "amd" }] };
    const fc = makeCockpit({ edition, actions: { ...fx.actions, ...extra } });
    const toasts = [];
    const ctx = { api: createApi(fc.cockpit), status, summary: null, edition, isDod: edition.startsWith("dod"),
                  user: { name: "jim" }, route: { page: "ai", rest: [] }, navigate() {}, toast: (t) => toasts.push(t),
                  refresh() {} };
    render(html`<${page.Page} ctx=${ctx}/>`, document.getElementById("app"));
    const actions = () => fc.calls.filter((c) => c.args[1] === "action").map((c) => ({ module: c.args[2], name: c.args[3],
        input: c.p && c.p._input ? JSON.parse(c.p._input) : null }));
    return { fc, ctx, toasts, actions };
}

test("the page contract", () => {
    assert.equal(page.id, "ai");
    assert.equal(page.group, "AI");
    assert.equal(page.editions, "*");
    assert.ok(document.querySelector("link[data-q-page='ai']"), "the page loads its stylesheet");
});

test("runtimes, models with their memory, keys and the running download", async () => { try {
    boot();
    await until(() => document.querySelector(".ai-runtime"), "the runtimes");
    assert.match(text(".ai-runtime"), /Lemonade Server/);
    assert.match(text(".ai-runtime"), /Running/);
    assert.match(text(".ai-hero"), /https:\/\/ai\.quorate\.home\.arpa\/v1/);
    const rows = [...document.querySelectorAll(".q-table tbody tr")];
    assert.equal(rows.length, 3);
    assert.match(rows[0].textContent, /gpt-oss 120B/);
    assert.match(rows[0].textContent, /MXFP4/);
    assert.match(rows[0].textContent, /Default/);
    const meters = [...document.querySelectorAll(".ai-fit")];
    assert.equal(meters.length, 3);
    assert.ok(meters.every((m) => !m.classList.contains("is-over")));
    assert.equal(meters[0].getAttribute("aria-valuenow"), "71");          // 63.4 GB needs about 70.5 GB
    assert.match(text(".ai-keys"), /jim · Laptop/);
    assert.match(text(".ai-keys"), /cipher/);
    assert.ok(!/open-webui/.test(text(".ai-keys")), "Open WebUI's own key is not listed");
    assert.match(text(".ai-side"), /Download Qwen3.8 27B/);
    assert.match(text(".ai-side"), /8\.3 GB of 19\.4 GB/);
    assert.match(text(".q-notice"), /AI pack on a USB drive/);
    assert.equal(document.querySelectorAll(".ai-agent").length, 2);
} finally { render(null, document.getElementById("app")); } });

test("Add a model: the catalogue, then the USB pack", async () => { try {
    const { actions } = boot();
    await until(() => document.querySelector(".ai-runtime"), "the page");
    clickButton("Add a model");
    await until(() => document.querySelector(".ai-cat"), "the catalogue");
    assert.ok(actions().some((a) => a.name === "catalogue"));
    assert.match(text(".ai-cat"), /For this machine/);
    clickButton("USB drive");
    await until(() => document.querySelector(".ai-pack"), "the pack");
    assert.match(text(".ai-pack"), /Field kit/);
    assert.match(text(".ai-pack"), /Not signed/);
    clickButton("Check it");
    await until(() => /fits/.test(text(".ai-pack")), "the check");
    clickButton("Import");
    await until(() => actions().some((a) => a.name === "import_pack"), "the import");
    const imp = actions().find((a) => a.name === "import_pack");
    assert.equal(imp.module, "ai-models");
    assert.equal(imp.input.path, "/run/media/jim/FIELDKIT/quorate-ai-pack.json");
} finally { render(null, document.getElementById("app")); } });

test("an unsigned pack is imported only after the administrator says yes (R1-001)", async () => { try {
    const refused = { ok: false, message: "This pack is not signed by a publisher this server trusts.",
                      values: { needs_confirm: true, signature: { state: "unsigned" }, policy: "checked" } };
    const { actions } = boot("consumer-server", { actions: { import_pack: refused } });
    await until(() => document.querySelector(".ai-runtime"), "the page");
    clickButton("Add a model");
    await until(() => document.querySelector(".q-sheet .q-tab"), "the sheet");
    clickButton("USB drive");
    await until(() => document.querySelector(".ai-pack"), "the pack");
    clickButton("Import");
    await until(() => /not signed by a publisher you trust/.test(text(".ai-pack")), "the question");
    assert.equal(actions().filter((a) => a.name === "import_pack").length, 1);
    assert.ok(!actions().find((a) => a.name === "import_pack").input.confirm_unsigned, "the first try never says yes by itself");
    clickButton("Import this unsigned pack");
    await until(() => actions().filter((a) => a.name === "import_pack").length === 2, "the confirmed import");
    assert.equal(actions().filter((a) => a.name === "import_pack")[1].input.confirm_unsigned, true);
} finally { render(null, document.getElementById("app")); } });

test("a Hugging Face link: check, pick the quantisation, download", async () => { try {
    const { actions } = boot();
    await until(() => document.querySelector(".ai-runtime"), "the page");
    clickButton("Add a model");
    await until(() => document.querySelector(".q-sheet .q-tab"), "the sheet");
    clickButton("Hugging Face");
    const input = await until(() => document.getElementById("ai-hf-url"), "the link box");
    typeInto(input, "https://huggingface.co/ggml-org/Qwen3.8-27B-GGUF");
    await tick(5);
    clickButton("Check");
    await until(() => document.querySelector(".ai-plan"), "the plan");
    assert.match(text(".ai-plan"), /Fits/);
    assert.match(text(".ai-plan"), /Lemonade Server/);
    assert.equal(document.querySelectorAll(".ai-plan .q-chip").length, 3);
    const plan = actions().find((a) => a.name === "hf_plan");
    assert.equal(plan.input.url, "https://huggingface.co/ggml-org/Qwen3.8-27B-GGUF");
    clickButton("Download and start");
    await until(() => actions().some((a) => a.name === "add_from_hf"), "the download");
    const add = actions().find((a) => a.name === "add_from_hf");
    assert.equal(add.input.quant, "Q4_K_M");
    assert.equal(add.input.remember_token, false);
} finally { render(null, document.getElementById("app")); } });

test("a new API key is shown once", async () => { try {
    const { actions } = boot();
    await until(() => document.querySelector(".ai-keys"), "the keys");
    clickButton("New key");
    const label = await until(() => document.getElementById("ai-key-label"), "the form");
    typeInto(label, "Phone");
    await tick(5);
    clickButton("Make the key");
    await until(() => document.querySelector(".q-secret"), "the secret");
    assert.ok(!/qai-9c1F2kS8xQ/.test(document.body.textContent), "hidden until asked");
    clickButton("Show the key");
    await until(() => /qai-9c1F2kS8xQ/.test(document.body.textContent), "the key");
    const made = actions().find((a) => a.name === "create_key");
    assert.deepEqual(made.input, { owner: "jim", label: "Phone" });
    assert.match(text(".ai-snippet"), /Authorization: Bearer/);
} finally { render(null, document.getElementById("app")); } });

test("DOD: no Hugging Face links, the provenance record is on the page", async () => { try {
    boot("dod-server");
    await until(() => document.querySelector(".ai-runtime"), "the page");
    assert.match(text(".ai-side"), /Where models came from/);
    assert.match(text(".ai-side"), /import gpt-oss-20b/);
    clickButton("Add a model");
    await until(() => document.querySelector(".ai-pack, .q-empty"), "the USB tab first on DOD");
    clickButton("Hugging Face");
    await until(() => /links are off/i.test(text(".q-sheet")), "the air gap notice");
    assert.match(text(".q-sheet"), /air-gapped DOD server/);
    assert.ok(!document.getElementById("ai-hf-url"));
} finally { render(null, document.getElementById("app")); } });

test("not set up yet", async () => { try {
    boot("consumer-server", { enabled: false });
    await until(() => document.querySelector(".q-empty"), "the empty state");
    assert.match(text(".q-empty"), /AI is not set up yet/);
} finally { render(null, document.getElementById("app")); } });
