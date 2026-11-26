// The shell: pages discovered at runtime and filtered by edition, routing, the administrative-access state.
import { test } from "node:test";
import assert from "node:assert/strict";
import { setupDom, makeCockpit, mod, importPage, until, tick, text } from "./helpers.mjs";

setupDom();
const { html, render } = await mod("ui/index.js");
const { App, discoverPages, parseRoute, normalizePage } = await mod("app.js");
const { createApi } = await mod("api.js");

const fakePages = {
    "network.js": { id: "network", title: "Network", icon: "network", order: 30, group: "Manage",
                    editions: ["consumer-server", "consumer-desktop"],
                    Page: ({ ctx }) => html`<p id="net">Network page for ${ctx.edition}, rest=${ctx.route.rest.join("/")}</p>` },
    "evidence.js": { default: { id: "evidence", title: "Evidence", icon: "file-text", order: 40, group: "Security",
                                editions: ["dod-server", "dod-desktop"], Page: () => html`<p id="ev">Evidence</p>` } },
    "broken.js": null,
};
const importer = (file) => (file in fakePages
    ? (fakePages[file] ? Promise.resolve(fakePages[file]) : Promise.reject(new Error("syntax error")))
    : importPage(file));

async function boot(opts, hash = "") {
    setupDom(hash);
    const fc = makeCockpit({ pages: ["home.js", "wizard.js", "network.js", "evidence.js", "broken.js"], ...opts });
    const api = createApi(fc.cockpit);
    render(html`<${App} api=${api} importer=${importer}/>`, document.getElementById("app"));
    return fc;
}
const navLabels = () => [...document.querySelectorAll(".q-sidebar .q-nav__item")].map((a) => a.textContent.trim());

test("route parsing and page modules", () => {
    assert.deepEqual(parseRoute("#/wizard/network").rest, ["network"]);
    assert.equal(parseRoute("").page, "");
    assert.equal(normalizePage({ default: fakePages["evidence.js"].default }, "evidence.js").id, "evidence");
    assert.equal(normalizePage({ title: "no Page" }, "x.js"), null);
});

test("discoverPages lists the folder, imports each page and skips broken ones", async () => {
    const fc = makeCockpit({ pages: ["home.js", "wizard.js", "network.js", "broken.js"] });
    const pages = await discoverPages(createApi(fc.cockpit), importer);
    assert.deepEqual(pages.map((p) => p.id), ["home", "network", "wizard"]);
    assert.equal(fc.calls[0].args[0], "ls");
});

test("consumer edition: nav filtered by edition, home by default once set up", async () => {
    await boot({ edition: "consumer-server" });
    await until(() => document.querySelector(".q-home"), "home page");
    assert.deepEqual(navLabels(), ["Home", "Network", "Setup"]);
    await until(() => window.location.hash === "#/home", "the address to become #/home");
    assert.equal(document.documentElement.dataset.theme, "consumer-dark");
    assert.match(text(".q-topbar"), /quorate/);
    assert.match(text(".q-topbar"), /Server/);
    assert.ok(!document.querySelector(".q-classbar"), "no classification banner outside DOD");
    window.location.hash = "#/network/a/b";
    await until(() => document.getElementById("net"), "network page");
    assert.match(text("#net"), /consumer-server, rest=a\/b/);
    window.location.hash = "#/evidence";
    await until(() => /no such page/.test(document.body.textContent), "unknown page message");
    render(null, document.getElementById("app"));
});

test("first run opens the wizard", async () => {
    await boot({ edition: "consumer-server", done: false });
    await until(() => document.querySelector(".q-intro"), "wizard intro");
    await until(() => window.location.hash === "#/wizard", "the address to become #/wizard");
    assert.match(text(".q-topbar"), /Not set up yet/);
    render(null, document.getElementById("app"));
});

test("administrative access: explained, then picked up by itself", async () => {
    const fc = await boot({ edition: "consumer-server", admin: false });
    await until(() => /Administrative access needed/.test(document.body.textContent), "admin message");
    fc.setAdmin(true);
    await until(() => document.querySelector(".q-home"), "home after access was turned on");
    render(null, document.getElementById("app"));
});

test("DOD edition: consent first, classification banners, DOD pages and theme", async () => {
    await boot({ edition: "dod-server" });
    await until(() => document.querySelector(".q-consent"), "consent gate");
    assert.ok(!document.querySelector(".q-main"), "nothing behind the gate yet");
    assert.match(document.querySelector(".q-consent__text").textContent, /U\.S\. Government/);
    assert.match(document.body.textContent, /not accredited for classified information/);
    [...document.querySelectorAll(".q-consent button")].find((b) => /consent/.test(b.textContent)).click();
    await until(() => document.querySelector(".q-home"), "home after consent");
    const bars = [...document.querySelectorAll(".q-classbar")];
    assert.equal(bars.length, 2);
    assert.ok(bars.every((b) => b.textContent === "CUI" && b.classList.contains("q-classbar--cui")));
    assert.deepEqual(navLabels(), ["Home", "Evidence", "Setup"]);
    assert.equal(document.documentElement.dataset.theme, "dod-dark");
    assert.equal(sessionStorage.getItem("quorate.consent"), "true");
    render(null, document.getElementById("app"));
});

test("theme switch: edition default, light, dark", async () => {
    await boot({ edition: "consumer-server" });
    await until(() => document.querySelector(".q-home"), "home");
    const opt = (label) => document.querySelector(`.q-sidebar .q-seg__opt[aria-label="${label}"]`);
    opt("Light").click();
    await until(() => document.documentElement.dataset.theme === "consumer-light", "the light theme");
    assert.equal(localStorage.getItem("quorate.theme"), '"light"');
    opt("Edition default").click();
    await until(() => document.documentElement.dataset.theme === "consumer-dark", "the edition's own theme");
    render(null, document.getElementById("app"));
});

test("the real pages: one navigation, grouped and ordered the same on every edition (U6)", async () => {
    const { readdirSync } = await import("node:fs");
    const { join } = await import("node:path");
    const { HERE } = await import("./helpers.mjs");
    const { buildNav } = await mod("ui/shell.js");
    const files = readdirSync(join(HERE, "../../src/cockpit/quorate/pages")).filter((f) => /^[a-z][a-z0-9-]*\.js$/.test(f));
    const pages = (await Promise.all(files.map(async (f) => normalizePage(await importPage(f), f)))).filter(Boolean);
    const icons = new Set(pages.map((p) => p.icon));
    assert.equal(icons.size, pages.length, "every page has its own icon");
    const { pageMatchesEdition } = await mod("app.js");
    const layout = (edition) => buildNav(pages.filter((p) => pageMatchesEdition(p, edition)))
        .map((g) => `${g.group}: ${g.items.map((p) => p.id).join(" ")}`);
    const dir = files.includes("directory.js") ? " directory" : "";      // S8's page, when it lands
    assert.deepEqual(layout("dod-server"), [
        "Overview: home apps", `People: people devices logins vault${dir}`, "Files & storage: files storage", "AI: ai ai-hardware",
        "Network & security: network compliance", "System: system wizard"]);
    // a page that says another group or order still lands where the layout puts it
    const stray = normalizePage({ id: "directory", title: "Directory", group: "Security", order: 70, Page: () => null }, "directory.js");
    assert.equal(stray.group, "People");
    assert.equal(stray.order, 28);
    assert.deepEqual(layout("consumer-server").map((g) => g.split(":")[0]),
        ["Overview", "People", "Files & storage", "AI", "Network & security", "System"]);
});
