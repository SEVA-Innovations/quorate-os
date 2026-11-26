// Field renderers, `when` conditions and validation (blueprint 3.3).
import { test } from "node:test";
import assert from "node:assert/strict";
import { setupDom, fixture, mod, tick, until, typeInto, clickButton } from "./helpers.mjs";

setupDom();
const ui = await mod("ui/index.js");
const { html, render } = ui;

test("validators", () => {
    for (const ok of ["192.168.1.20", "10.0.0.1", "0.0.0.0"]) assert.ok(ui.isIP(ok), ok);
    for (const bad of ["192.168.1.256", "1.2.3", "01.2.3.4", "a.b.c.d", ""]) assert.ok(!ui.isIP(bad), bad);
    assert.ok(ui.isIPv6("fd7a:115c:a1e0::1") && ui.isIP("::1") && !ui.isIP("::1", 4) && !ui.isIPv6("1.2.3.4"));
    assert.ok(ui.isCIDR("192.168.68.0/22") && ui.isCIDR("fd00::/8") && !ui.isCIDR("192.168.68.0/33") && !ui.isCIDR("192.168.1.1"));
    assert.ok(ui.isHostname("quorate") && ui.isHostname("nas.home.arpa") && !ui.isHostname("-bad") && !ui.isHostname("a_b"));
    assert.ok(!ui.isHostname("nas.home", true) && ui.isHostname("nas", true));
    assert.ok(ui.isEmail("jim@example.com") && !ui.isEmail("jim@") && !ui.isEmail("jim example.com"));
});

test("when: equals, in, truthy, lists, arrays, not, other modules", () => {
    const v = { mode: "static", stacks: ["media", "arr"], router: false, n: 0 };
    assert.ok(ui.evalWhen({ key: "mode", equals: "static" }, v));
    assert.ok(!ui.evalWhen({ key: "mode", equals: "dhcp" }, v));
    assert.ok(ui.evalWhen({ key: "mode", in: ["static", "x"] }, v));
    assert.ok(ui.evalWhen({ key: "stacks", equals: "media" }, v), "equals on a list means contains");
    assert.ok(!ui.evalWhen({ key: "stacks", equals: "games" }, v));
    assert.ok(ui.evalWhen({ key: "stacks", in: ["games", "arr"] }, v));
    assert.ok(!ui.evalWhen({ key: "router", truthy: true }, v));
    assert.ok(ui.evalWhen({ key: "router", truthy: false }, v));
    assert.ok(ui.evalWhen([{ key: "mode", equals: "static" }, { key: "stacks", truthy: true }], v));
    assert.ok(ui.evalWhen({ not: { key: "mode", equals: "dhcp" } }, v));
    assert.ok(ui.evalWhen({ module: "network", key: "mode", equals: "static" }, {}, { network: v }));
});

test("validation in plain words", () => {
    const f = (o) => ui.validateField({ key: "k", ...o }, o.v, o.vals || {});
    assert.equal(f({ type: "text", required: true, v: "" }), "Fill this in.");
    assert.match(f({ type: "ip", v: "300.1.1.1" }), /address like/);
    assert.match(f({ type: "cidr", v: "10.0.0.1" }), /network size/);
    assert.match(f({ type: "hostname", v: "bad name" }), /letters, digits/);
    assert.match(f({ type: "email", v: "x@" }), /email address/);
    assert.equal(f({ type: "text", pattern: "claim-[a-z]+", pattern_message: "Starts with claim-.", v: "nope" }), "Starts with claim-.");
    assert.equal(f({ type: "number", min: 1, max: 10, v: "11" }), "Use a number from 1 to 10.");
    assert.equal(f({ type: "password", min_length: 8, v: "short" }), "Use 8 or more characters.");
    assert.equal(f({ type: "password", required: true, has_value: true, v: "" }), null, "a saved password may stay empty");
    assert.match(f({ type: "password", confirm: true, v: "longenough1", vals: { k__confirm: "other" } }), /not the same/);
    assert.match(f({ type: "list", item_type: "ip", v: ["1.1.1.1", "nope"] }), /nope/);
    assert.match(f({ type: "table", columns: [{ key: "email", label: "Email", type: "email" }], v: [{ email: "bad" }] }), /Row 1, Email/);
    assert.equal(f({ type: "multiselect", required: true, v: [] }), "Choose at least one.");
    assert.equal(f({ type: "toggle", required: true, required_message: "Accept it.", v: false }), "Accept it.");
});

test("collectValues sends visible inputs only and keeps saved passwords", () => {
    const fields = [
        { key: "mode", type: "select" }, { key: "address", type: "cidr", when: { key: "mode", equals: "static" } },
        { key: "pw", type: "password" }, { key: "n", type: "number" }, { key: "dns", type: "list" },
        { key: "note", type: "info", text: "x" }, { key: "go", type: "action" },
    ];
    const out = ui.collectValues(fields, { mode: "dhcp", address: "1.2.3.4/24", pw: "", n: "42", dns: [" 1.1.1.1 ", ""] });
    assert.deepEqual(out, { mode: "dhcp", n: 42, dns: ["1.1.1.1"] });
});

test("every field type in the fixtures renders", async () => {
    const schema = fixture("schema", "consumer-server");
    const all = Object.fromEntries(schema.modules.map((m) => [m.id, ui.initialValues(m.fields)]));
    const root = document.getElementById("app");
    const seen = new Set();
    for (const m of schema.modules) {
        // turn on every `when` so hidden fields render too
        const values = { ...all[m.id], mode: "static", router: true, stacks: ["media", "games", "game-servers"],
                         auth_url: "https://login.tailscale.com/a/x", agents: true };
        render(html`<${ui.FieldList} fields=${m.fields} values=${values} all=${all}
            ctx=${{ runAction: async () => ({ ok: true }) }} onChange=${() => {}} idPrefix=${`f-${m.id}`}/>`, root);
        await tick();
        for (const el of root.querySelectorAll("[data-type]")) seen.add(el.dataset.type);
    }
    render(null, root);
    for (const t of ui.FIELD_TYPES) assert.ok(seen.has(t), `field type ${t} rendered`);
});

test("password field: show, generate, confirm; select styles; table rows; list add", async () => {
    const root = document.getElementById("app");
    const values = {};
    const onChange = (k, v) => { values[k] = v; draw(); };
    const fields = [
        { key: "pw", type: "password", label: "Password", generate: true, confirm: true, min_length: 8 },
        { key: "mode", type: "select", label: "Mode", options: [{ value: "a", label: "A" }, { value: "b", label: "B" }] },
        { key: "big", type: "select", label: "Big", options: [{ value: "x", label: "X", help: "about x" }, { value: "y", label: "Y", help: "about y" }] },
        { key: "people", type: "table", label: "People", columns: [{ key: "name", label: "Name", type: "text" }] },
        { key: "dns", type: "list", label: "DNS", item_type: "ip" },
    ];
    function draw() {
        render(html`<${ui.FieldList} fields=${fields} values=${values} onChange=${onChange} ctx=${{}}/>`, root);
    }
    draw();
    await tick();
    assert.ok(root.querySelector(".q-seg [type=radio]"), "two short options: a segmented control");
    assert.ok(root.querySelector(".q-choices .q-choice"), "options with help: choice cards");
    clickButton("Generate", root);
    await tick();
    assert.ok(values.pw.length >= 20 && values.pw === values.pw__confirm, "generated and confirmed");
    assert.equal(root.querySelector("#f-pw").type, "text", "generated passwords are shown");
    clickButton("Add a row", root);
    await tick();
    assert.equal(values.people.length, 1);
    clickButton("Add another", root);
    await tick();
    assert.equal(values.dns.length, 2);
    render(null, root);
});

test("action and secret_reveal fields", async () => {
    const root = document.getElementById("app");
    let values = { ssh: true };
    const calls = [];
    const ctx = { runAction: async (name, payload) => { calls.push([name, payload]); return name === "recovery_key" ? { secret: "ABCD-EFGH" } : { ok: true, message: "Signed in link ready", values: { auth_url: "https://login.example/a/1" } }; } };
    const fields = [
        { key: "login", type: "action", action: "login", label: "Connect", payload_keys: ["ssh"] },
        { key: "qr", type: "qr", label: "Scan", value_from: "auth_url", when: { key: "auth_url", truthy: true } },
        { key: "recovery", type: "secret_reveal", action: "recovery_key", label: "Recovery key" },
    ];
    const draw = () => render(html`<${ui.FieldList} fields=${fields} values=${values} ctx=${ctx}
        onValues=${(p) => { values = { ...values, ...p }; draw(); }} onChange=${() => {}}/>`, root);
    draw();
    await tick();
    assert.ok(!root.querySelector(".q-qr"));
    clickButton("Connect", root);
    await until(() => root.querySelector(".q-qr"), "QR after the action");
    assert.deepEqual(calls[0], ["login", { ssh: true }]);
    assert.match(root.textContent, /Signed in link ready/);
    clickButton("Show it once", root);
    await until(() => root.querySelector(".q-secret__value"), "secret shown");
    assert.equal(root.querySelector(".q-secret__value").textContent, "ABCD-EFGH");
    clickButton("I saved it", root);
    await tick();
    assert.ok(!root.textContent.includes("ABCD-EFGH"), "gone once saved");
    render(null, root);
});
