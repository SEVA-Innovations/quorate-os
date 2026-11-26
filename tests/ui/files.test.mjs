// S4: the Files page: not set up yet, DOD (WebDAV, SMB needs Kerberos), consumer (media drives kept), file passwords.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, makeCockpit, mod, importPage, until, text, clickButton, HERE } from "./helpers.mjs";

setupDom();
const { html, render } = await mod("ui/index.js");
const { createApi } = await mod("api.js");
const page = await importPage("files.js");
const S4 = (name) => JSON.parse(readFileSync(join(HERE, "s4", name), "utf8"));

function boot(edition, status, actions = {}) {
    setupDom("#/files");
    const fc = makeCockpit({ edition, actions: { usage: { ok: true, values: { usage: { "cui-users": 2048 } } }, ...actions } });
    const ctx = { api: createApi(fc.cockpit), status, edition, isDod: edition.startsWith("dod"), toast() {}, refresh() {} };
    render(html`<${page.Page} ctx=${ctx}/>`, document.getElementById("app"));
    return { fc, inputs: (name) => fc.calls.filter((c) => c.args[3] === name && c.input).map((c) => JSON.parse(c.input)) };
}

test("page contract", () => {
    assert.equal(page.id, "files");
    assert.equal(page.editions, "*");
    assert.equal(page.group, "Files & storage");
});

test("not set up yet: one clear way in", async () => {
    boot("dod-server", { modules: { files: { enabled: false } } });
    await until(() => document.querySelector(".q-empty"), "empty state");
    const link = [...document.querySelectorAll("a.q-btn")].find((a) => a.textContent.includes("Set up Files"));
    assert.equal(link.getAttribute("href"), "#/wizard/files");
    render(null, document.getElementById("app"));
});

test("DOD: addresses, SMB explained, folders, audit note", async () => {
    boot("dod-server", S4("status-dod-server.json"));
    await until(() => document.querySelector(".q-files__addr"), "addresses");
    const body = text("body");
    assert.match(body, /webdavs:\/\/files\.quorate\.internal\/dav\//);
    assert.match(body, /SMB needs this server to be a domain member \(Kerberos\)/);
    assert.match(body, /Every file operation is recorded/);
    await until(() => /2 KB|2\.0 KB/.test(text(".q-table")), "usage from the action");
    assert.match(text(".q-table"), /cui-users/);
    assert.doesNotMatch(body, /Media drives/);
    render(null, document.getElementById("app"));
});

test("consumer: the media drives stay next to the group folders", async () => {
    boot("consumer-server", S4("status-consumer-server.json"));
    await until(() => document.querySelector(".q-files__addr"), "addresses");
    assert.match(text("body"), /Media drives/);
    assert.match(text("body"), /Filebrowser/);
    assert.match(text("body"), /smb:\/\/quorate\//);
    render(null, document.getElementById("app"));
});

test("a file password is made through the action and shown once", async () => {
    const { inputs } = boot("dod-server", S4("status-dod-server.json"), {
        file_password: { ok: true, message: "Use it in Dolphin.", secret: "s3cr3t-value-shown-once", secret_label: "File password" } });
    await until(() => document.querySelector(".q-files__people"), "people");
    clickButton("Make one");
    await until(() => document.querySelector(".q-secret") && inputs("file_password").length === 1, "secret reveal");
    assert.ok(inputs("file_password")[0].username);
    assert.doesNotMatch(text(".q-secret"), /s3cr3t/);              // veiled until "Show it once"
    clickButton("Show it once");
    await until(() => /s3cr3t-value-shown-once/.test(text(".q-secret")), "shown");
    render(null, document.getElementById("app"));
});
