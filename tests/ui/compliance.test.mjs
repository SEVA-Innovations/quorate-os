// S4: the Compliance page (DOD editions): score, filters, actions, and that it never claims certification.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, makeCockpit, mod, importPage, until, tick, text, clickButton, typeInto, HERE } from "./helpers.mjs";

setupDom();
const { html, render } = await mod("ui/index.js");
const { createApi } = await mod("api.js");
const page = await importPage("compliance.js");

const S4 = (name) => JSON.parse(readFileSync(join(HERE, "s4", name), "utf8"));
const MATRIX = S4("matrix-dod-server.json");
const STATUS = S4("status-dod-server.json");
// affirmative certification claims (the same idea as _compliance_matrix.FORBIDDEN)
const CLAIMS = [/(?<!not )(?<!never )\b(is|are|now|becomes?|makes? (you|your organi[sz]ation|it))\s+(fully\s+)?(CMMC[- ])?(certified|compliant)\b/i,
                /\bcertification (is )?(achieved|granted)\b/i, /(?<!not )\baccredited for classified\b/i,
                // R1-003: "uses only FIPS 140-validated cryptography" and the like
                /\b(uses?|only|with|its)\s+(only\s+)?FIPS[- ]?(140(-[23])?[- ])?validated\b/i, /\bvalidated\s+(system\s+)?OpenSSL\b/i];

function boot(actions = {}, status = STATUS) {
    setupDom("#/compliance");
    const fc = makeCockpit({ edition: "dod-server", actions: {
        matrix: { ok: true, values: { matrix: MATRIX } },
        notice_templates: { ok: true, values: { templates: { cui: { title: "CUI", text: "Authorized use only." },
                                                              dod: { title: "DoD", text: "You are accessing a U.S. Government (USG) Information System" } } } },
        ...actions } });
    const toasts = [];
    const ctx = { api: createApi(fc.cockpit), status, edition: "dod-server", isDod: true, toast: (t) => toasts.push(t),
                  refresh() {}, route: { page: "compliance", rest: [], query: new URLSearchParams() }, navigate() {} };
    render(html`<${page.Page} ctx=${ctx}/>`, document.getElementById("app"));
    return { fc, toasts, inputs: (name) => fc.calls.filter((c) => c.args[3] === name && c.input).map((c) => JSON.parse(c.input)) };
}

test("page contract", () => {
    assert.equal(page.id, "compliance");
    assert.equal(page.group, "Network & security");
    assert.deepEqual(page.editions, ["dod-server", "dod-desktop"]);
});

test("filterRows by state, family and words", () => {
    const rows = MATRIX.rows;
    assert.equal(page.filterRows(rows).length, 110);
    assert.equal(page.filterRows(rows, { state: "org" }).length, MATRIX.summary.org);
    assert.ok(page.filterRows(rows, { family: "PE" }).every((r) => r.id.startsWith("3.10.")));
    assert.deepEqual(page.filterRows(rows, { q: "FIPS-validated" }).map((r) => r.id), ["3.13.11"]);
});

test("score, honesty and the not-accredited notice", async () => {
    boot();
    await until(() => document.querySelector(".q-cmp__ring"), "score ring");
    await until(() => document.querySelector(".q-table"), "matrix table");
    const body = text("body");
    assert.match(text(".q-cmp__ring"), new RegExp(`${MATRIX.summary.met}\\s*of 110`));
    // R1-005: the same sentence Home prints (both come from the compliance module's one count)
    assert.match(body, new RegExp(`${MATRIX.summary.met} of 110 requirements met by Quorate \\(${MATRIX.summary.org} are your organisation's\\)`));
    assert.match(body, /does not make your organisation CMMC certified/);
    assert.match(body, /not accredited for classified information/);
    assert.match(body, /3\.13\.11/);
    for (const re of CLAIMS) assert.doesNotMatch(body, re);
    render(null, document.getElementById("app"));
});

test("choosing a state in the legend filters the matrix", async () => {
    boot();
    await until(() => document.querySelector(".q-table tbody tr"), "rows");
    assert.equal(document.querySelectorAll(".q-table tbody tr").length, 20);           // first 20, then "Show all"
    [...document.querySelectorAll(".q-cmp__key")].find((b) => b.textContent.includes("Not met")).click();
    await until(() => document.querySelectorAll(".q-table tbody tr").length === MATRIX.summary.not_met, "not met rows");
    assert.match(text(".q-cmp__count"), new RegExp(`^${MATRIX.summary.not_met} of 110`));
    assert.match(text(".q-table"), /POA&M allowed/);
    const search = document.querySelector(".q-cmp__search");
    clickButton("All");
    typeInto(search, "removable media");
    await until(() => document.querySelectorAll(".q-table tbody tr").length === 1, "search result");
    assert.match(text(".q-table"), /3\.8\.7/);
    render(null, document.getElementById("app"));
});

test("export report offers the HTML and the CSV", async () => {
    const { inputs } = boot({ export_report: { ok: true, message: "Report written: evidence, not a certification.",
                                               values: { report: { html: "/var/lib/quorate/compliance/reports/x/report.html" },
                                                         html: "<html></html>", csv: "Requirement\n" } } });
    await until(() => document.querySelector(".q-cmp__ring"), "page");
    clickButton("Export report");
    await until(() => /Download CSV/.test(document.body.textContent), "download buttons");
    assert.equal(inputs("export_report").length, 1);
    assert.match(text("body"), /reports\/x\/report\.html/);
    render(null, document.getElementById("app"));
});

test("classification and notice are saved through their actions", async () => {
    const { inputs } = boot({ set_classification: { ok: true, message: "Marked." }, set_notice: { ok: true, message: "Shown." } });
    await until(() => document.querySelector(".q-cmp__level-opt"), "classification card");
    [...document.querySelectorAll(".q-cmp__level-opt")].find((b) => b.textContent.includes("UNCLASSIFIED")).click();
    await tick(10);
    clickButton("Save the marking");
    await until(() => inputs("set_classification").length === 1, "set_classification");
    assert.equal(inputs("set_classification")[0].level, "UNCLASSIFIED");
    clickButton("Your own text");
    const area = await until(() => document.querySelector(".q-cmp__textarea"), "textarea");
    typeInto(area, "ACME: authorized use only.");
    await tick(10);
    clickButton("Use this notice");
    await until(() => inputs("set_notice").length === 1, "set_notice");
    assert.deepEqual(inputs("set_notice")[0], { kind: "custom", text: "ACME: authorized use only." });
    render(null, document.getElementById("app"));
});

test("USB devices: list and allow a blocked one", async () => {
    const devices = [{ id: 3, target: "block", usb_id: "0781:5583", name: "Ultra Fit", interfaces: "08:06:50", smart_card: false },
                     { id: 2, target: "allow", usb_id: "076b:3031", name: "Card reader", interfaces: "0b:00:00", smart_card: true }];
    const { inputs } = boot({ usb_devices: { ok: true, values: { devices } }, usb_allow: { ok: true, message: "Allowed." } });
    await until(() => document.querySelector(".q-cmp__state"), "state cards");
    clickButton("USB devices");
    await until(() => document.querySelector(".q-cmp__device"), "device list");
    assert.match(text(".q-cmp__devices"), /Card reader/);
    clickButton("Allow");
    await until(() => inputs("usb_allow").length === 1, "usb_allow");
    assert.deepEqual(inputs("usb_allow")[0], { id: 3, label: "Ultra Fit" });
    render(null, document.getElementById("app"));
});

test("works with U1's minimal status before the matrix loads", async () => {
    setupDom("#/compliance");
    const fc = makeCockpit({ edition: "dod-server", actions: { matrix: { ok: false, message: "no" } } });
    const minimal = JSON.parse(readFileSync(join(HERE, "fixtures", "status-dod-server.json"), "utf8"));
    render(html`<${page.Page} ctx=${{ api: createApi(fc.cockpit), status: minimal, edition: "dod-server", isDod: true, toast() {} }}/>`,
           document.getElementById("app"));
    await until(() => document.querySelector(".q-cmp__ring"), "score from status");
    assert.match(text(".q-cmp__ring"), /98\s*of 110/);
    render(null, document.getElementById("app"));
});

test("fapolicyd in enforce: blocked programs are listed with one-click Allow, and only when the module says (U6)", async () => {
    const withBlocked = JSON.parse(JSON.stringify(STATUS));
    withBlocked.modules.compliance = { ...(withBlocked.modules.compliance || {}), fapolicyd: { mode: "enforce" },
        // the engine's rows (S4/I1: _compliance_fapolicyd.public) and a bare path
        blocked: [{ path: "/home/jdoe/bin/export-tool", exe: "/usr/bin/bash", user: "jdoe", count: 3, last: "2026-11-26T09:12:00Z", action: "allow" },
                  "/opt/vendor/agent"] };
    const { inputs, toasts } = boot({ allow: { ok: true, message: "export-tool may run now." } }, withBlocked);
    await until(() => document.querySelector(".q-cmp__blocked"), "blocked card");
    assert.match(text(".q-cmp__blocked"), /export-tool/);
    assert.match(text(".q-cmp__blocked"), /run by jdoe · started by \/usr\/bin\/bash · 3 times/);
    assert.equal(document.querySelectorAll(".q-cmp__bitem").length, 2);
    document.querySelector(".q-cmp__bitem .q-btn").click();
    await until(() => inputs("allow").length === 1, "allow called");
    assert.deepEqual(inputs("allow")[0], { path: "/home/jdoe/bin/export-tool" });
    await until(() => toasts.some((t) => t.title === "Allowed"), "toast");
    // no `blocked` key from the module (an older engine): no card at all
    const older = JSON.parse(JSON.stringify(STATUS));
    if (older.modules.compliance) { delete older.modules.compliance.blocked; delete older.modules.compliance.fapolicyd; }
    boot({}, older);
    await tick(30);
    assert.ok(!document.querySelector(".q-cmp__blocked"));
    // Home's notification center gets one problem with a way there
    const data = await mod("ui/dash-data.js");
    const probs = data.problemsOf(withBlocked, null);
    const p = probs.find((x) => x.id.startsWith("fapolicyd:"));
    assert.equal(p.title, "2 programs were blocked");
    assert.equal(p.fix.hash, "#/compliance/blocked");
    assert.ok(!data.problemsOf(STATUS, null).some((x) => x.id.startsWith("fapolicyd:")), "nothing blocked, nothing to say");
});

test("fapolicyd: one click to watch when something is blocked (I2: enforce with Docker is unverified)", async () => {
    const { inputs } = boot({ fapolicyd_mode: { ok: true, message: "fapolicyd now only logs what it would block (watch)." } });
    await until(() => [...document.querySelectorAll("button")].some((b) => /Switch to watch/.test(b.textContent)), "the watch button");
    clickButton("Switch to watch");
    await until(() => inputs("fapolicyd_mode").length === 1, "fapolicyd_mode");
    assert.equal(inputs("fapolicyd_mode")[0].mode, "watch");
    render(null, document.getElementById("app"));
});
