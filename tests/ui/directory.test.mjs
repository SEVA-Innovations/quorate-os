// S8: the Directory page: the three ways in (AD refused in FIPS mode, with the reason), finding a domain, the join
// sent to quorate-setup with its password on stdin only, the joined and hosting views, removal confirmed by name.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { setupDom, makeCockpit, mod, importPage, until, text, clickButton, typeInto, tick, HERE } from "./helpers.mjs";

setupDom();
const { html, render } = await mod("ui/index.js");
const { createApi } = await mod("api.js");
const page = await importPage("directory.js");
const F = (name) => JSON.parse(readFileSync(join(HERE, "directory", `${name}.json`), "utf8"));

function boot(edition, directory, actions = {}, apply) {
    setupDom("#/directory");
    const fc = makeCockpit({ edition, apply, actions: { preview: F("preview-join"), discover: F("discover-ipa"), ...actions } });
    let refreshed = 0;
    const ctx = { api: createApi(fc.cockpit), status: { modules: { directory: directory } }, edition, user: { name: "jim" },
                  isDod: edition.startsWith("dod"), toast() {}, refresh() { refreshed += 1; } };
    render(html`<${page.Page} ctx=${ctx}/>`, document.getElementById("app"));
    return { fc, refreshed: () => refreshed,
             calls: (name) => fc.calls.filter((c) => c.args && c.args[1] === "action" && c.args[3] === name),
             applies: () => fc.calls.filter((c) => c.args && c.args[1] === "apply") };
}
const done = () => render(null, document.getElementById("app"));

test("page contract", () => {
    assert.equal(page.id, "directory");
    assert.equal(page.editions, "*");
    assert.equal(page.group, "Manage");
    assert.equal(page.icon, "contact");   // "network" belongs to the Network page; every page has its own icon
});

test("DOD: three ways in, Active Directory refused with the FIPS reason", async () => {
    boot("dod-server", F("status-dod-off"));
    await until(() => document.querySelectorAll(".q-dir__mode").length === 3, "mode cards");
    const cards = [...document.querySelectorAll(".q-dir__mode")];
    assert.equal(cards[0].getAttribute("aria-checked"), "true");
    assert.match(cards[0].textContent, /Recommended/);
    assert.ok(cards[1].disabled);
    assert.match(cards[1].textContent, /Not in FIPS mode/);
    assert.match(cards[1].textContent, /SHA-1/);
    assert.match(text("body"), /Active Directory cannot be joined in FIPS mode/);
    await until(() => /This server joins/.test(text(".q-dir__changes")), "what this changes, from the preview action");
    done();
});

test("finding the domain asks quorate-setup and shows what answered", async () => {
    const { calls } = boot("dod-server", F("status-dod-off"));
    await until(() => document.getElementById("dir-domain"), "domain field");
    typeInto(document.getElementById("dir-domain"), "corp.example.test");
    await tick(30);                                   // a person does not click within the same tick
    clickButton("Find the domain");
    await until(() => document.querySelector(".q-dir__found"), "discovered domain");
    assert.deepEqual(JSON.parse(calls("discover")[0].input), { domain: "corp.example.test" });
    assert.match(text(".q-dir__found"), /FreeIPA \/ IdM/);
    assert.match(text(".q-dir__found"), /CORP\.EXAMPLE\.TEST/);
    done();
});

test("the join goes to apply --only directory with the password on stdin, never in the arguments", async () => {
    const { applies, refreshed } = boot("dod-server", F("status-dod-off"), {},
        { lines: ["» Directory", "» Joining corp.example.test (FreeIPA / IdM) as quorate.corp.example.test", "DONE"] });
    await until(() => document.getElementById("dir-domain"), "form");
    clickButton("Join the domain");
    await until(() => document.querySelector(".q-field__error"), "the missing domain and password are said");
    assert.equal(applies().length, 0);
    typeInto(document.getElementById("dir-domain"), "corp.example.test");
    typeInto(document.getElementById("dir-password"), "Admin-Pass-1234");
    await tick(30);
    clickButton("Join the domain");
    await until(() => applies().length === 1 && applies()[0].input, "apply");
    const call = applies()[0];
    assert.deepEqual(call.args.slice(1), ["apply", "--only", "directory"]);
    assert.ok(!call.args.join(" ").includes("Admin-Pass-1234"));
    const sent = JSON.parse(call.input);
    assert.equal(sent.modules.directory.mode, "join-ipa");
    assert.equal(sent.modules.directory.password, "Admin-Pass-1234");
    assert.equal(sent.modules.directory.enabled, true);
    await until(() => document.querySelector(".q-plog.is-done"), "progress finished");
    await until(() => refreshed() === 1, "status read again");
    assert.equal(document.getElementById("dir-password").value, "");       // forgotten after the join
    done();
});

test("hosting choice says what changes and needs no password", async () => {
    const { applies } = boot("dod-server", F("status-dod-off"), { preview: F("preview-host") }, { lines: ["» Directory", "DONE"] });
    await until(() => document.querySelectorAll(".q-dir__mode").length === 3, "cards");
    document.querySelectorAll(".q-dir__mode")[2].click();
    await until(() => /Port 443 is shared/.test(text(".q-dir__changes")), "host preview");
    assert.match(text("body"), /Its own certificate authority signs its certificates; the apps keep Quorate's/);
    clickButton("Set up FreeIPA here");
    await until(() => applies().length === 1 && applies()[0].input, "apply");
    const choices = JSON.parse(applies()[0].input).modules.directory;
    assert.equal(choices.mode, "host-ipa");
    assert.ok(!("password" in choices) && !("domain" in choices));
    done();
});

test("joined: the directory, its servers and people, nothing claimed without data", async () => {
    boot("dod-server", F("status-dod-joined"), { people_summary: F("people-dod-joined") });
    await until(() => document.querySelector(".q-dir__servers"), "servers");
    const body = text("body");
    assert.match(body, /corp\.example\.test/);
    assert.match(text(".q-dir__servers"), /ipa1\.corp\.example\.test/);
    assert.match(text(".q-dir__servers"), /ipa2\.corp\.example\.test/);
    assert.doesNotMatch(text(".q-dir__servers"), /Online/);
    await until(() => /Jane Doe/.test(text("body")), "people from the action");
    assert.match(text("body"), /New password due/);
    assert.match(text("body"), /The gateway's certificates stay Quorate's own/);
    const change = [...document.querySelectorAll("a.q-btn")].find((a) => a.textContent.includes("Change"));
    assert.equal(change.getAttribute("href"), "#/wizard/directory");
    done();
});

test("hosting: DNS records to add, and removal only after typing the directory's name", async () => {
    const { calls } = boot("dod-server", F("status-dod-hosting"), {
        people_summary: F("people-dod-hosting"),
        remove_server: { ok: true, message: "The directory quorate.internal is removed from this server." } });
    await until(() => document.querySelector(".q-dir__records"), "records");
    assert.match(text(".q-dir__records"), /_kerberos\._udp\.quorate\.internal/);
    assert.match(text("body"), /Add these to your DNS/);
    clickButton("Remove the directory…");
    await until(() => document.querySelector(".q-modal, [role=dialog]"), "confirm dialog");
    const remove = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === "Remove");
    assert.ok(remove.disabled);
    typeInto(document.getElementById("dir-rm-confirm"), "quorate.internal");
    await until(() => !remove.disabled, "enabled once the name matches");
    remove.click();
    await until(() => calls("remove_server").length === 1 && calls("remove_server")[0].input, "remove action");
    assert.deepEqual(JSON.parse(calls("remove_server")[0].input), { confirm: "quorate.internal" });
    done();
});

test("consumer: Active Directory can be chosen", async () => {
    boot("consumer-server", F("status-consumer-off"), { preview: F("preview-consumer") });
    await until(() => document.querySelectorAll(".q-dir__mode").length === 3, "cards");
    const ad = document.querySelectorAll(".q-dir__mode")[1];
    assert.ok(!ad.disabled);
    ad.click();
    await until(() => document.querySelectorAll(".q-dir__mode")[1].getAttribute("aria-checked") === "true", "chosen");
    assert.match(text("body"), /Computer folder \(OU, optional\)/);
    assert.doesNotMatch(text("body"), /Made for DOD work/);
    done();
});
