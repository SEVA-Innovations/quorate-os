// The first-run wizard (U5): presets, the step plan and graceful skipping, the people/device/login/vault flows that
// become blueprint 3.9a actions after apply, per-module progress and retry, drafts and resuming, the DOD step.
import { test } from "node:test";
import assert from "node:assert/strict";
import { setupDom, fixture, mod, until, tick, clickButton, typeInto, text } from "./helpers.mjs";
import { frFixture, fakeApi } from "./firstrun-helpers.mjs";

setupDom();
const ui = await mod("ui/index.js");
const plan = await mod("ui/firstrun-plan.js");
const { FirstRun, startPhase } = await mod("ui/firstrun.js");
const { html, render } = ui;

const steps = (edition, set = "") => {
    const schema = frFixture("schema", edition, set);
    return plan.planSteps(plan.prepareModules(schema.modules), edition, frFixture("status", edition, set));
};
const stepIds = (edition, set) => steps(edition, set).map((s) => s.id);
const stepNow = () => document.querySelector(".q-step")?.dataset.step;
const app = () => document.getElementById("app");

function mount(opts = {}) {
    setupDom();
    localStorage.clear();
    const edition = opts.edition || "consumer-server";
    const set = opts.set || "";
    const api = opts.api || fakeApi({ edition, set, ...opts.fake });
    const status = opts.status || frFixture("status", edition, set);
    const user = opts.user || { name: "jim", full_name: "Jim" };
    const nav = [];
    const draw = () => render(html`<${ui.ToastProvider}><${FirstRun} schema=${frFixture("schema", edition, set)} status=${status}
        edition=${edition} api=${api} user=${user} navigate=${(h) => nav.push(h)} refresh=${() => api.status()}
        readFile=${() => Promise.resolve(null)}/></${ui.ToastProvider}>`, app());
    if (!opts.keepStorage) localStorage.clear();
    draw();
    return { api, nav, remount: () => { render(null, app()); draw(); } };
}

async function cont(expect) {
    await tick(15);
    document.querySelector(".q-wizard__footer .q-btn--primary").click();
    if (expect) await until(() => stepNow() === expect, `step ${expect} (now ${stepNow()})`);
    else await tick(15);
}

async function start(preset = "family") {
    await until(() => document.querySelector(".q-fr-welcome"), "welcome");
    clickButton(document.querySelector(".q-fr-welcome").classList.contains("is-dod") ? "Begin setup" : "Let’s go");
    await until(() => stepNow() === "purpose", "purpose");
    if (preset) document.querySelector(`[data-preset="${preset}"] input`).click();
    await tick(10);
}

async function addPerson(name, role) {
    typeInto(document.getElementById("q-fr-p-name"), name);
    await tick(10);
    if (role) [...document.querySelectorAll(".q-fr-role")].find((r) => r.textContent.includes(role)).querySelector("input").click();
    await tick(10);
    clickButton("Add ");
    await until(() => [...document.querySelectorAll(".q-fr-person__name")].some((n) => n.textContent === name), `${name} listed`);
}

/* ------------------------------------------------------------------------------------------------ logic */

test("steps: every wave-2 step when its module is there, and only then", () => {
    assert.deepEqual(stepIds("consumer-server"), ["purpose", "machine", "storage", "connect", "people", "devices", "apps", "ai", "security", "advanced"]);
    assert.deepEqual(stepIds("dod-server"), ["purpose", "machine", "dod", "storage", "connect", "people", "devices", "apps", "ai", "advanced"]);
    // A1's modules only (the real engine today): no people, AI or compliance steps; devices stays for remote access
    assert.deepEqual(stepIds("consumer-server", "core-"), ["purpose", "machine", "storage", "connect", "devices", "apps", "security", "advanced"]);
    assert.deepEqual(stepIds("dod-server", "core-"), ["purpose", "machine", "storage", "connect", "devices", "apps", "security", "advanced"]);
    // U1's fixtures (people as a schema table): the table is left out, people come through actions
    const u1 = plan.prepareModules(fixture("schema", "consumer-server").modules);
    assert.ok(!u1.find((m) => m.id === "identity").fields.some((f) => f.key === "people"));
    // every module lands in exactly one step
    for (const ed of ["consumer-server", "dod-server", "consumer-desktop", "dod-desktop"]) {
        const ids = steps(ed).flatMap((s) => s.modules.map((m) => m.id)).sort();
        assert.deepEqual(ids, frFixture("schema", ed).modules.map((m) => m.id).sort(), ed);
    }
});

test("presets fill in modules, apps and AI, and switching never piles up", () => {
    const modules = plan.prepareModules(frFixture("schema", "consumer-server").modules);
    const status = frFixture("status", "consumer-server");
    const base = { enabled: Object.fromEntries(modules.map((m) => [m.id, plan.initialEnabled(m, status)])), values: plan.startValues(modules) };
    assert.equal(base.enabled.gateway, true, "the schema's own `enabled` wins over status.modules.gateway.enabled");
    const fam = plan.applyPreset("family", { modules, edition: "consumer-server", base, ...base });
    assert.equal(fam.enabled.share, true);
    assert.equal(fam.enabled.logins, true);
    assert.equal(fam.enabled.cipher, false);
    // S5's apps module carries the app stacks as `stack: true` toggles; S3's ai module picks the models itself
    assert.equal(fam.values.apps.media, true);
    assert.equal(fam.values.apps.games, false);
    assert.equal(fam.enabled.ai, true);
    assert.equal(fam.values.ai.npu, true, "the NPU stays on (it only helps)");
    const ai = plan.applyPreset("ai", { modules, edition: "consumer-server", base, ...fam });
    assert.equal(ai.values.apps.media, false);
    assert.equal(ai.enabled.share, false);
    assert.equal(ai.enabled.ai, true);
    const back = plan.applyPreset("custom", { modules, edition: "consumer-server", base, ...ai });
    assert.deepEqual(back.enabled, base.enabled, "Custom = the defaults again");
    assert.deepEqual(back.values.apps, base.values.apps);
    // a level of "off" turns AI off and brings no starter models
    const dodModules = plan.prepareModules(frFixture("schema", "dod-server").modules);
    const dbase = { enabled: Object.fromEntries(dodModules.map((m) => [m.id, plan.initialEnabled(m, frFixture("status", "dod-server"))])),
                    values: plan.startValues(dodModules) };
    const files = plan.applyPreset("files", { modules: dodModules, edition: "dod-server", base: dbase, ...dbase });
    assert.equal(files.enabled.ai, false);
    assert.equal(files.values.ai.starter, false);
    // U1's schema shape: stacks as one multiselect
    const u1 = fixture("schema", "consumer-server").modules;
    const p = plan.presetPatch(plan.presetsFor("consumer-server")[0], u1);
    assert.deepEqual(p.values.stacks.stacks.sort(), ["arr", "media", "monitoring", "network"]);
    // DOD: CIPHER preset; effect in words
    const dodMods = frFixture("schema", "dod-server").modules;
    const eff = plan.presetEffect(plan.presetsFor("dod-server")[0], dodMods);
    assert.ok(!eff.off.includes("CIPHER"));
    assert.equal(plan.presetsFor("dod-server").map((x) => x.title).join("|"),
        "CIPHER capture & analysis|AI workstation|File & identity server|Custom");
});

test("hardware words, user names, links, drafts without secrets", () => {
    const hw = frFixture("status", "consumer-server").hardware;
    // the real detection: lspci's "Strix Halo [Radeon Graphics / ... / Radeon 8060S Graphics]", 125 GB seen of 128 GB
    assert.equal(plan.hardwareLine(hw), "Ryzen AI Max+ 395 · Radeon 8060S · NPU · 128 GB unified memory");
    assert.deepEqual(plan.hardwareFacts(hw).map((f) => f.id), ["cpu", "gpu", "npu", "memory"]);
    assert.equal(plan.hardwareFacts(hw)[0].value, "Ryzen AI Max+ 395");
    assert.equal(plan.hardwareFacts(hw)[2].value, "XDNA 2 NPU");
    const pc = frFixture("status", "consumer-desktop").hardware;
    assert.equal(plan.hardwareLine(pc).split(" · ")[1], "GeForce RTX 4070");
    const mp = plan.machinePlan(hw, frFixture("status", "consumer-server"), frFixture("schema", "consumer-server").modules, {});
    assert.equal(mp.runtime.name, "Lemonade Server", "S3's plan for this machine");
    assert.ok(mp.gpuMemory > 50, "S3's memory budget for models");
    assert.ok(mp.drivers.some((d) => d.id === "amdgpu" && d.state === "ready"), "S7's driver plan");
    assert.ok(mp.drivers.some((d) => d.id === "rocm"));
    assert.equal(plan.machinePlan(hw, {}, [], {}).runtime, null, "no ai module, no runtime promise");
    assert.equal(plan.usernameFrom("Aroha Ngata"), "aroha");
    assert.equal(plan.usernameFrom("Aroha Ngata", ["aroha"]), "aroha.n");
    assert.equal(plan.usernameFrom("A. Chen"), "achen");
    assert.equal(plan.usernameFrom("Zoë"), "zoe");
    assert.equal(plan.normalizeHfLink("Qwen/Qwen3-8B"), "https://huggingface.co/Qwen/Qwen3-8B");
    assert.equal(plan.normalizeHfLink("https://huggingface.co/org/m/tree/main"), "https://huggingface.co/org/m");
    assert.equal(plan.normalizeHfLink("https://evil.example/org/m"), null);
    const q = plan.queueForDraft({ people: [{ id: "p1", name: "A", username: "a", groups: [], state: "done", secret: "s3cret", url: "https://invite" }] });
    assert.ok(!JSON.stringify(q).includes("s3cret") && !JSON.stringify(q).includes("invite"), "no codes or links in the draft");
});

test("per-module progress from the engine's lines, and a retry on top", () => {
    const p = [{ id: "system", title: "This server" }, { id: "storage", title: "Drives" }, { id: "stacks", title: "Apps" },
               { id: "gateway", title: "Names and certificates" }];
    // the real engine's words (dry run of quorate-setup apply)
    const lines = ["» This server", "! This server: There is no account 'jim' on this server.", "! Skipped Drives: This server did not finish",
                   "! Skipped Apps: This server, Drives did not finish", "» Names and certificates",
                   "» Apps get names under quorate.home.arpa", "FAILED"];
    const r = plan.moduleProgress(lines, p);
    assert.deepEqual(r.rows.map((x) => x.state), ["failed", "skipped", "skipped", "done"]);
    assert.match(r.rows[0].error, /no account/);
    assert.equal(r.rows[3].detail, "Apps get names under quorate.home.arpa");
    const mods = [{ id: "system" }, { id: "storage", requires: ["system"] }, { id: "stacks", requires: ["system", "storage"] }, { id: "gateway" }];
    assert.deepEqual(plan.retrySet(r.rows, mods, ["system"]), ["system", "storage", "stacks"]);
    const merged = plan.mergeRuns([{ lines, plan: p }, { only: ["system", "storage", "stacks"], plan: p.slice(0, 3),
        lines: ["» This server", "» Drives", "» Apps", "DONE"] }], p);
    assert.equal(merged.final, "done");
    assert.deepEqual(merged.rows.map((x) => x.state), ["done", "done", "done", "done"]);
});

/* ------------------------------------------------------------------------------------------------ flows */

test("a consumer first run: people, devices, logins and gear become 3.9a actions after apply", async () => {
    const { api, nav } = mount();
    await start();
    // the purpose step needs a choice
    document.querySelector(`[data-preset="family"] input`).click();
    await cont("machine");
    assert.match(text(".q-fr-hw"), /Ryzen AI Max\+ 395/);
    assert.match(text(".q-fr-plan"), /Lemonade/);
    await cont("storage");
    await cont("connect");
    await cont("people");
    assert.ok(!api.calls.some((c) => c.type === "action"), "nothing runs before apply");
    await addPerson("Aroha Ngata", "Family");
    await addPerson("Tama", "Guest");
    typeInto(document.getElementById("q-fr-l-name"), "Living room TV");
    await tick(10);
    // typed but not added: Continue adds it (complete forms are not thrown away)
    await cont("devices");
    clickButton("Add device");
    await tick(10);
    typeInto(document.getElementById("q-fr-c-addr"), "192.168.1.1");
    await tick(10);
    document.querySelector('[data-module="vault"] .q-fr-composer__foot .q-btn').click();
    await until(() => document.querySelectorAll('[data-module="vault"] .q-fr-person').length === 1, "router queued");
    await cont("apps");
    await cont("ai");
    typeInto(document.querySelector(".q-fr-hf .q-input"), "Qwen/Qwen3-8B");
    await cont("security");
    await cont("advanced");
    await cont("review");
    assert.match(text(".q-fr-review"), /Aroha Ngata/);
    assert.match(text(".q-fr-review"), /Jim’s phone/);
    assert.match(text(".q-fr-review"), /Living room TV/);
    clickButton("Set up this server");
    await until(() => document.querySelector(".q-fr-finish"), "finish", 6000);
    await until(() => !document.querySelector(".q-fr-hand__wait"), "codes made");

    const apply = api.calls.find((c) => c.type === "apply");
    assert.equal(apply.payload.user, "jim");
    assert.equal(apply.payload.modules.logins.enabled, true);
    assert.equal(apply.payload.modules.apps.media, true);
    const acts = api.calls.filter((c) => c.type === "action").map((c) => `${c.module}/${c.name}`);
    assert.deepEqual(acts, ["identity/add_person", "identity/add_person", "logins/add_login", "remote-access/enroll_device",
                            "vault/add_device_credential", "ai-models/add_from_hf"]);
    const aroha = api.calls.find((c) => c.name === "add_person").payload;
    assert.deepEqual(aroha, { username: "aroha", name: "Aroha Ngata", email: "", groups: ["quorate-users", "family", "media"] });
    assert.deepEqual(api.calls.find((c) => c.name === "enroll_device").payload, { owner: "jim", name: "Jim’s phone", kind: "phone" });
    assert.deepEqual(api.calls.find((c) => c.name === "add_device_credential").payload, { name: "Router", kind: "router", address: "192.168.1.1", username: "admin" });
    assert.equal(api.calls.find((c) => c.name === "add_from_hf").payload.url, "https://huggingface.co/Qwen/Qwen3-8B");
    // the finish screen: QR codes per person and device, the trust code, a secret behind "Show it once"
    assert.equal(document.querySelectorAll('[data-hand="people"] .q-qr').length, 2);
    assert.equal(document.querySelectorAll('[data-hand="devices"] .q-qr').length, 1);
    assert.match(text(".q-fr-trustcard"), /quorate-ca\.crt/);
    assert.ok(!document.body.textContent.includes("Zq8-strong"), "secrets wait for Show it once");
    const draft = localStorage.getItem("quorate.firstrun.consumer-server");
    assert.ok(draft && !draft.includes("invite") && !draft.includes("Zq8"), "no codes in the draft");
    clickButton("go to Home");
    assert.deepEqual(nav, ["#/home"]);
    assert.equal(localStorage.getItem("quorate.firstrun.consumer-server"), null, "draft gone when done");
    render(null, app());
});

test("only A1's modules: the wave-2 steps are skipped and setup still finishes", async () => {
    const { api } = mount({ set: "core-" });
    await start("lab");
    const rail = text(".q-stepper");
    assert.ok(!/People|Compliance|AI\b/.test(rail), rail);
    for (let i = 0; i < 12 && stepNow() !== "review"; i++) await cont();
    assert.equal(stepNow(), "review");
    clickButton("Set up this server");
    await until(() => document.querySelector(".q-fr-finish"), "finish", 6000);
    assert.ok(!api.calls.some((c) => c.type === "action"), "no 3.9a modules, no actions");
    render(null, app());
});

test("a module that fails: retry just that module with --only, then the invites", async () => {
    const { api } = mount({ fake: { fail: ["ai"] } });
    await start("family");
    for (let i = 0; i < 6 && stepNow() !== "people"; i++) await cont();
    assert.equal(stepNow(), "people");
    await addPerson("Aroha Ngata", "Family");
    for (let i = 0; i < 8 && stepNow() !== "review"; i++) await cont();
    clickButton("Set up this server");
    await until(() => document.querySelector('[data-row="ai"].is-failed') && document.querySelector(".q-fr-apply__actions"), "ai failed", 6000);
    assert.match(text('[data-row="ai"]'), /it did not start/);
    assert.ok(document.querySelector('[data-row="identity"].is-done'));
    assert.ok(!api.calls.some((c) => c.type === "action"), "invites wait while a part is stopped");
    [...document.querySelectorAll('[data-row="ai"] button')].find((b) => /Retry/.test(b.textContent)).click();
    await until(() => document.querySelector(".q-fr-finish"), "finish after retry", 6000);
    const applies = api.calls.filter((c) => c.type === "apply");
    assert.equal(applies.length, 2);
    assert.deepEqual(applies[1].only, ["ai", "ai-models"], "ai-models needs ai, so it was skipped and is retried too");
    assert.deepEqual(Object.keys(applies[1].payload.modules).sort(), ["ai", "ai-models"]);
    await until(() => api.calls.some((c) => c.name === "add_person"), "invite after the retry");
    render(null, app());
});

test("carry on without a failed part; a failed invite can be tried again", async () => {
    const { api } = mount({ fake: { fail: ["ai"], actionFail: ["add_person"] } });
    await start("family");
    for (let i = 0; i < 6 && stepNow() !== "people"; i++) await cont();
    await addPerson("Aroha Ngata", "Family");
    for (let i = 0; i < 8 && stepNow() !== "review"; i++) await cont();
    clickButton("Set up this server");
    await until(() => document.querySelector(".q-fr-apply__actions"), "stopped", 6000);
    clickButton("Carry on without them");
    await until(() => document.querySelector(".q-fr-finish"), "finish", 6000);
    assert.match(text(".q-fr-finish"), /Two parts are not set up yet|2 parts are not set up yet/);
    await until(() => document.querySelector('[data-hand="people"].is-failed'), "failed invite");
    clickButton("Try again");
    await until(() => document.querySelector('[data-hand="people"] .q-qr'), "invite made on the second try");
    assert.equal(api.calls.filter((c) => c.name === "add_person").length, 2);
    render(null, app());
});

test("resume: close the browser mid-way and pick up again, without passwords", async () => {
    const m = mount();
    await start("family");
    await cont("machine");
    await cont("storage");
    const share = document.querySelector('[data-module="share"] input[type=password]');
    if (share) { typeInto(share, "correct-horse-battery"); await tick(10); }
    await cont("connect");
    await cont("people");
    await addPerson("Aroha Ngata", "Family");
    await tick(20);
    const draft = localStorage.getItem("quorate.firstrun.consumer-server");
    assert.ok(draft.includes("Aroha Ngata"));
    assert.ok(!draft.includes("correct-horse"), "passwords never go to storage");
    m.remount();
    await until(() => document.querySelector(".q-fr-resume"), "welcome back");
    assert.match(text(".q-fr-resume"), /“People”/);
    assert.match(text(".q-fr-resume"), /media & family hub/);
    clickButton("Continue");
    await until(() => stepNow() === "people", "back on People");
    assert.match(text(".q-fr-people"), /Aroha Ngata/);
    // the interrupted apply: draft says it was running, the server says it is not done
    assert.equal(startPhase({ phase: "apply" }, { done: false }), "interrupted");
    assert.equal(startPhase({ phase: "apply" }, { done: true }), "finish");
    assert.equal(startPhase({ phase: "step" }, { done: false }), "welcome");
    render(null, app());
});

test("an interrupted setup shows what finished and finishes the rest", async () => {
    setupDom();
    localStorage.clear();
    localStorage.setItem("quorate.firstrun.consumer-server", JSON.stringify({ v: 1, phase: "apply", stepId: "review", preset: "family",
        enabled: { share: true }, values: {}, queue: { people: [{ id: "p1", name: "Aroha", username: "aroha", groups: ["family"], state: "pending" }] } }));
    const api = fakeApi();
    api.statusObj.state.system = { enabled: true, ok: true, applied_at: "2026-11-26 10:00:00" };
    render(html`<${FirstRun} schema=${frFixture("schema", "consumer-server")} status=${api.statusObj} edition="consumer-server"
        api=${api} user=${{ name: "jim" }} navigate=${() => {}} refresh=${() => api.status()}/>`, app());
    await until(() => document.querySelector(".q-fr-interrupted"), "interrupted screen");
    assert.match(text(".q-fr-interrupted"), /1 of \d+ parts finished/);
    clickButton("Finish setting up");
    await until(() => document.querySelector(".q-fr-finish"), "finished", 6000);
    assert.ok(api.calls.some((c) => c.name === "add_person" && c.payload.username === "aroha"), "the queued invite survives the reload");
    render(null, app());
});

test("DOD: classification (UNCLASSIFIED or CUI only), the notice, FIPS and the NIST profile", async () => {
    const { api } = mount({ edition: "dod-server", user: { name: "jmorgan", full_name: "J. Morgan" } });
    await until(() => document.querySelector(".q-fr-welcome"), "welcome");
    assert.match(text(".q-fr-welcome"), /not accredited for classified information/i);
    assert.match(text(".q-fr-terms"), /FIPS.*CUI.*Air gap/);
    assert.doesNotMatch(text(".q-fr-terms"), /\b(uses?|only|with|its)\s+(only\s+)?FIPS[- ]?(140(-[23])?[- ])?validated\b/i);
    await start("cipher");
    await cont("machine");
    await cont("dod");
    const levels = [...document.querySelectorAll(".q-fr-level input")].map((i) => i.value);
    assert.deepEqual(levels, ["UNCLASSIFIED", "CUI"]);
    assert.match(text('[data-key="classification"]'), /Not accredited for classified information/);
    assert.match(text(".q-fr-fips"), /On/);
    // R1-003: FIPS mode and FIPS-approved algorithms, never "validated" (AlmaLinux 10's modules are not, yet)
    assert.match(text(".q-fr-fips"), /FIPS-approved algorithms/);
    assert.match(text(".q-fr-fips"), /not FIPS 140-3 validated yet/);
    assert.doesNotMatch(text(".q-fr-fips"), /\b(uses?|only|with|its)\s+(only\s+)?FIPS[- ]?(140(-[23])?[- ])?validated\b/i);
    await until(() => api.calls.some((c) => c.module === "compliance" && c.name === "notice_templates"), "the notice texts come from the module");
    document.querySelector('.q-fr-notice input[value="dod"]').click();
    await tick(10);
    document.querySelector('[data-module="firewall"] [role="switch"]').click();
    await tick(10);
    for (let i = 0; i < 10 && stepNow() !== "people"; i++) await cont();
    await addPerson("A. Chen", "Analyst");
    assert.match(text(".q-fr-people"), /@achen/);
    for (let i = 0; i < 10 && stepNow() !== "ai"; i++) await cont();
    assert.match(text(".q-fr-ai"), /air-gapped|never downloads/);
    assert.ok(!document.querySelector(".q-fr-hf"), "no Hugging Face box on DOD");
    for (let i = 0; i < 10 && stepNow() !== "review"; i++) await cont();
    assert.match(text(".q-fr-review"), /CUI/);
    clickButton("Set up this system");
    await until(() => document.querySelector(".q-fr-finish"), "finish", 6000);
    const p = api.calls.find((c) => c.type === "apply").payload.modules;
    assert.equal(p.compliance.notice, "dod");
    assert.equal(p.compliance.level, "CUI");
    assert.deepEqual(p.firewall, { enabled: false });
    assert.equal(p["remote-access"].enabled, false, "no WireGuard for CUI by default");
    assert.deepEqual(api.calls.find((c) => c.name === "add_person").payload.groups, ["quorate-users", "cui-users", "cipher-analysts"]);
    render(null, app());
});

test("a change that undoes itself: Keep these settings? before the invites, then the finish (U6)", async () => {
    const api = fakeApi({
        actions: {
            confirm: (payload, module) => { delete api.statusObj.modules[module].pending; return { ok: true, message: "Kept." }; },
        },
    });
    const apply = api.apply;
    api.apply = (payload, opts) => {
        const r = apply(payload, opts);
        return { ...r, promise: r.promise.then((res) => {
            api.statusObj.modules.network.pending = { reason: "This server now uses 192.168.1.20", deadline: 1, seconds_left: 120,
                                                      action: "confirm", revert_action: "revert", module: "network", reach: [] };
            return res;
        }) };
    };
    const { nav } = mount({ api });
    await start("family");
    for (let i = 0; i < 6 && stepNow() !== "people"; i++) await cont();
    await addPerson("Aroha Ngata", "Family");
    for (let i = 0; i < 8 && stepNow() !== "review"; i++) await cont();
    clickButton("Set up this server");
    await until(() => document.querySelector(".q-keep"), "keep these settings", 6000);
    assert.match(text(".q-keep"), /Keep these settings\?/);
    assert.match(text(".q-keep"), /192\.168\.1\.20/);
    assert.ok(!api.calls.some((c) => c.name === "add_person"), "invites wait until the network change is kept");
    clickButton("Keep");
    await until(() => document.querySelector(".q-fr-finish"), "finish", 6000);
    assert.ok(api.calls.some((c) => c.module === "network" && c.name === "confirm"));
    await until(() => api.calls.some((c) => c.name === "add_person"), "the invite after Keep");
    assert.equal(nav.length, 0);
    render(null, app());
});

test("the setup end is announced to the notification center (U6)", async () => {
    const seen = [];
    const { api } = mount();
    window.addEventListener("quorate:notify", (e) => seen.push(e.detail));
    await start("family");
    for (let i = 0; i < 14 && stepNow() !== "review"; i++) await cont();
    clickButton("Set up this server");
    await until(() => document.querySelector(".q-fr-finish"), "finish", 6000);
    assert.ok(seen.some((d) => d.tone === "success" && /ready/.test(d.title)), JSON.stringify(seen));
    assert.ok(api.calls.some((c) => c.type === "apply"));
    render(null, app());
});
