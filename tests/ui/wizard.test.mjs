// The wizard engine: steps from schema groups, `when`, validation, optional modules, review, streamed apply.
import { test } from "node:test";
import assert from "node:assert/strict";
import { setupDom, makeCockpit, fixture, mod, until, tick, clickButton, typeInto, text } from "./helpers.mjs";

setupDom();
const ui = await mod("ui/index.js");
const { html, render, Wizard, buildSteps, buildPayload, GROUP_ORDER } = ui;
const { createApi } = await mod("api.js");

const stepTitle = () => text(".q-step__title");
const field = (moduleId, key) => document.querySelector(`[data-module="${moduleId}"] [data-key="${key}"]`);
const input = (moduleId, key) => document.getElementById(`f-${moduleId}-${key}`);

function mount(opts = {}) {
    setupDom();
    const edition = opts.edition || "consumer-server";
    const fc = makeCockpit({ edition, done: false, ...opts.cockpit });
    const api = createApi(fc.cockpit);
    const status = fixture("status", edition);
    status.done = !!opts.done;
    for (const m of Object.values(status.modules)) delete m.enabled;
    const finished = [];
    render(html`<${ui.ToastProvider}><${Wizard} schema=${fixture("schema", edition)} status=${status} edition=${edition}
        api=${api} user=${{ name: "jim" }} only=${opts.only} onFinished=${() => finished.push(1)}
        navigate=${() => {}}/></${ui.ToastProvider}>`, document.getElementById("app"));
    return { fc, finished };
}

async function next(expectTitle) {
    await tick(20);           // let typing re-render first, as it does between a person's key presses and clicks
    const btn = document.querySelector(".q-wizard__footer .q-btn--primary");
    btn.click();
    if (expectTitle) await until(() => stepTitle() === expectTitle, `step "${expectTitle}" (now "${stepTitle()}")`);
    else await tick(20);
}

test("steps follow the blueprint's group order; required modules first", () => {
    const steps = buildSteps(fixture("schema", "dod-server").modules, "dod-server");
    const groups = steps.map((s) => s.group);
    assert.deepEqual(groups, GROUP_ORDER.filter((g) => groups.includes(g)));
    const connect = steps.find((s) => s.group === "Connect").modules.map((m) => m.id);
    assert.deepEqual(connect, ["gateway", "network", "remote-access"]);
    const unknown = buildSteps([{ id: "x", group: "Zebra", fields: [] }, { id: "y", group: "Advanced", fields: [] }, { id: "z", group: "Basics", fields: [] }]);
    assert.deepEqual(unknown.map((s) => s.group), ["Basics", "Zebra", "Advanced"], "unknown groups go before Advanced");
});

test("payload: optional modules carry enabled, off modules send only that", () => {
    const mods = [{ id: "a", fields: [{ key: "x", type: "text" }] }, { id: "b", optional: true, fields: [{ key: "y", type: "toggle" }] },
                  { id: "c", optional: true, fields: [{ key: "z", type: "text" }] }];
    const p = buildPayload(mods, { a: true, b: true, c: false }, { a: { x: " hi " }, b: { y: true }, c: { z: "q" } }, "jim");
    assert.deepEqual(p, { user: "jim", modules: { a: { x: "hi" }, b: { enabled: true, y: true }, c: { enabled: false } } });
});

test("a first run, start to finish", async () => {
    const { fc, finished } = mount({ cockpit: { apply: { delay: 15, lines: [
        "» Checking this server", "· Quorate 2.0.0", "» Mounting drives", "· /mnt/media/movies",
        "» Connecting remote access", "! Tailscale is not signed in yet", "» Starting apps", "· media: plex", "DONE"] } } });
    await until(() => document.querySelector(".q-intro"), "intro");
    assert.match(document.body.textContent, /Let’s set up your private server/);
    assert.match(document.body.textContent, /Ryzen AI Max\+ 395/);
    clickButton("Get started");
    await until(() => stepTitle() === "Basics", "Basics");

    // validation blocks Continue and says why
    typeInto(input("system", "hostname"), "not valid!");
    await next();
    assert.equal(stepTitle(), "Basics");
    assert.match(field("system", "hostname").textContent, /letters, digits and hyphens only/);
    assert.match(document.body.textContent, /One thing needs your attention/);
    typeInto(input("system", "hostname"), "nas");
    await next("Storage");

    // optional module switched on shows its fields; a required password must be filled
    const share = document.querySelector('[data-module="share"]');
    assert.ok(!share.querySelector("[data-key=password]"), "fields hidden while off");
    share.querySelector('[role="switch"]').click();
    await until(() => field("share", "password"), "share fields");
    await next();
    assert.equal(stepTitle(), "Storage");
    typeInto(input("share", "password"), "correct-horse-1");
    await tick();
    typeInto(document.querySelector('[data-module="share"] .q-password__confirm'), "correct-horse-1");
    await next("Connect");

    // `when`: the fixed address appears only for the static mode, and is required
    document.querySelector('[data-module="network"] [role="switch"]').click();
    await until(() => field("network", "mode"), "network fields");
    assert.ok(!field("network", "address"));
    const staticRadio = [...field("network", "mode").querySelectorAll("input[type=radio]")].find((r) => r.value === "static");
    staticRadio.click();
    await until(() => field("network", "address"), "address field");
    await next();
    assert.equal(stepTitle(), "Connect");
    assert.match(field("network", "address").textContent, /Fill this in/);
    typeInto(input("network", "address"), "192.168.68.10/22");
    typeInto(input("network", "gateway"), "192.168.68.1");
    await next("People");
    await next("Apps");
    await next("AI");
    await next("Security");
    await next("Advanced");
    await next("Review");

    // review: plain values, secrets hidden, drafts never keep passwords
    assert.match(document.body.textContent, /Set \(hidden\)/);
    assert.match(document.body.textContent, /movies, backup/, "only the ticked drives");
    assert.ok(!sessionStorage.getItem("quorate.wizard.consumer-server").includes("correct-horse"), "no password in the draft");

    clickButton("Set up this server");
    await until(() => document.querySelectorAll(".q-plog__step").length >= 2, "streamed steps");
    assert.ok(document.querySelector(".q-plog__step.is-active"), "a step in progress");
    await until(() => document.querySelector(".q-result--ok"), "success screen");
    assert.match(text(".q-result__title"), /Your server is ready/);
    assert.match(document.body.textContent, /Tailscale is not signed in yet/, "warnings stay visible");
    assert.equal(finished.length, 1);

    const sent = JSON.parse(fc.calls.find((c) => c.args[1] === "apply").input);
    assert.equal(sent.user, "jim");
    assert.equal(sent.modules.system.hostname, "nas");
    assert.equal(sent.modules.share.enabled, true);
    assert.equal(sent.modules.share.password, "correct-horse-1");
    assert.equal(sent.modules.network.address, "192.168.68.10/22");
    assert.deepEqual(sent.modules.logins, { enabled: false });
    assert.ok(!("plex_claim" in sent.modules.stacks) || sent.modules.stacks.plex_claim === "", "empty optional text");
    assert.ok(!("rom_library" in sent.modules.stacks), "hidden by `when`, not sent");
    assert.ok(!("password__confirm" in sent.modules.share), "confirmation stays in the browser");
    assert.ok(!("login" in sent.modules["remote-access"]), "actions are not choices");
    render(null, document.getElementById("app"));
});

test("a failed apply says what went wrong and keeps the choices", async () => {
    mount({ only: ["system"], done: true, cockpit: { apply: { lines: ["» Setting the name", "! hostnamectl failed: busy", "FAILED"] } } });
    await until(() => stepTitle() === "Basics", "the one step");
    await next("Review");
    clickButton("Apply changes");
    await until(() => document.querySelector(".q-result--failed"), "failure screen");
    assert.match(document.body.textContent, /hostnamectl failed: busy/);
    clickButton("Back to review");
    await until(() => stepTitle() === "Review", "review again");
    render(null, document.getElementById("app"));
});

test("changing one module applies with --only", async () => {
    const { fc } = mount({ only: ["network"], done: true });
    await until(() => document.querySelector('[data-module="network"]'), "network module");
    assert.equal(document.querySelectorAll(".q-module").length, 1);
    await next("Review");
    clickButton("Apply changes");
    await until(() => document.querySelector(".q-result--ok"), "done");
    assert.match(text(".q-result__title"), /Changes applied/);
    const call = fc.calls.find((c) => c.args[1] === "apply");
    assert.deepEqual(call.args.slice(1), ["apply", "--only", "network"]);
    assert.deepEqual(Object.keys(JSON.parse(call.input).modules), ["network"]);
    render(null, document.getElementById("app"));
});

test("actions in the wizard call quorate-setup action <module> <name>", async () => {
    const { fc } = mount({ cockpit: { actions: { login: { ok: true, message: "Scan the code.", values: { auth_url: "https://login.tailscale.com/a/9" } } } } });
    await until(() => document.querySelector(".q-intro"), "intro");
    clickButton("Get started");
    await until(() => stepTitle() === "Basics", "Basics");
    await next("Storage");
    await next("Connect");
    clickButton("Connect to Tailscale");
    await until(() => document.querySelector('[data-module="remote-access"] .q-qr'), "QR code");
    const call = fc.calls.find((c) => c.args[1] === "action");
    assert.deepEqual(call.args.slice(1), ["action", "remote-access", "login"]);
    assert.deepEqual(JSON.parse(call.input), { ssh: false });
    render(null, document.getElementById("app"));
});

test("DOD intro and classification step", async () => {
    mount({ edition: "dod-server" });
    await until(() => document.querySelector(".q-intro"), "intro");
    assert.match(document.body.textContent, /not accredited for classified information/);
    assert.match(document.body.textContent, /hardened server for CUI work/);
    const schema = fixture("schema", "dod-server");
    const levels = schema.modules.find((m) => m.id === "compliance").fields.find((f) => f.key === "classification").options.map((o) => o.value);
    assert.deepEqual(levels, ui.CLASSIFICATION_LEVELS);
    assert.equal(ui.classificationLevel("SECRET"), "CUI", "only the levels Quorate offers; unknown is over-marked");
    assert.equal(ui.classificationLevel(undefined), "CUI");
    assert.equal(ui.classificationLevel("unclassified"), "UNCLASSIFIED");
    assert.equal(ui.classificationLevel("cui"), "CUI");
    render(null, document.getElementById("app"));
});
