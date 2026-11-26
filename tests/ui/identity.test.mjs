// People, Device vault and Logins pages (S2): lists come from actions and never carry secrets; a one-time
// password or device password is behind "Show it once"; the payloads follow blueprint 3.9a.
import { test } from "node:test";
import assert from "node:assert/strict";
import { setupDom, makeCockpit, fixture, mod, importPage, until, tick, clickButton, typeInto, text } from "./helpers.mjs";

setupDom();
const ui = await mod("ui/index.js");
const { html, render } = ui;
const { createApi } = await mod("api.js");
const people = await importPage("people.js");
const vault = await importPage("vault.js");
const logins = await importPage("logins.js");

const SECRET = "Kx7m-Qp4t-Wn9h-Rc3v";
const PEOPLE = [
    { username: "jim", name: "Jim", email: "jim@example.com", groups: ["quorate-admins", "quorate-users"], devices: 3, state: "active" },
    { username: "aroha", name: "Aroha Smith", email: "", groups: ["family", "quorate-users"], devices: 1, state: "invited" },
];
const GROUPS = { groups: ["quorate-admins", "quorate-users", "media", "family", "guests"],
                 group_labels: { "quorate-admins": "Administrators", "quorate-users": "Everyone", media: "Media", family: "Family", guests: "Guests" },
                 group_help: { family: "Family apps and files" }, sign_in: "https://auth.quorate.home.arpa/realms/quorate/account" };

function mount(Page, { edition = "consumer-server", actions = {}, status } = {}) {
    setupDom();
    const fc = makeCockpit({ edition, actions });
    const api = createApi(fc.cockpit);
    const toasts = [];
    const st = status || fixture("status", edition);
    const ctx = { api, status: st, edition, isDod: edition.startsWith("dod"), toast: (t) => toasts.push(t), navigate() {},
                  refresh() {}, route: { page: "", rest: [], query: new URLSearchParams() } };
    render(html`<${ui.ToastProvider}><${Page} ctx=${ctx}/></${ui.ToastProvider}>`, document.getElementById("app"));
    return { fc, toasts };
}
const sheetGo = () => document.querySelector(".q-sheet .q-sheet__foot .q-btn--primary").click();
const pick = (key, label) => [...document.querySelectorAll(`[data-key='${key}'] label`)].find((l) => l.textContent.includes(label)).click();
const actionCalls = (fc, name) => fc.calls.filter((c) => c.args[1] === "action" && c.args[3] === name);
const inputOf = (fc, name) => JSON.parse(actionCalls(fc, name).at(-1).p._input);

test("People: the list, groups as badges, states, and no secret anywhere", async () => {
    const { fc } = mount(people.Page, { actions: { list_people: { values: { people: PEOPLE, ...GROUPS } } } });
    await until(() => document.querySelector(".q-table tbody tr"), "people rows");
    const rows = [...document.querySelectorAll(".q-table tbody tr")].map((r) => r.textContent.replace(/\s+/g, " "));
    assert.match(rows[0], /Jim.*jim.*jim@example.com.*Administrators.*3.*Can sign in/);
    assert.match(rows[1], /Aroha Smith.*Family.*Not signed in yet/);
    assert.match(text(".q-stats"), /People\s*2/);
    assert.ok(!document.body.textContent.includes(SECRET));
    assert.match(text(".qi-legend"), /FamilyFamily apps and files/);
    assert.equal(actionCalls(fc, "list_people").length, 1);
});

test("People: adding someone sends the 3.9a payload and shows the QR and the password only once asked", async () => {
    const added = { ok: true, message: "Aroha was added.", secret: SECRET, secret_label: "One-time password for aroha",
                    url: GROUPS.sign_in, qr: GROUPS.sign_in, qr_label: "Scan to sign in as aroha", values: { person: PEOPLE[1] } };
    const { fc } = mount(people.Page, { actions: { list_people: { values: { people: [PEOPLE[0]], ...GROUPS } }, add_person: added } });
    await until(() => document.querySelector(".q-table tbody tr"), "rows");
    clickButton("Add a person");
    await until(() => document.getElementById("person-name"), "the add sheet");
    typeInto(document.getElementById("person-name"), "Aroha Smith");
    await tick(10);
    assert.equal(document.getElementById("person-username").value, "aroha.smith", "user name follows the name");
    typeInto(document.getElementById("person-username"), "aroha");
    pick("groups", "Family");
    await tick(10);
    sheetGo();
    await until(() => document.querySelector("[data-result='ok']"), "the result");
    assert.deepEqual(inputOf(fc, "add_person"), { username: "aroha", name: "Aroha Smith", email: "", groups: ["family"], invite: "password" });
    assert.ok(document.querySelector(".qi-done svg.q-qr__code"), "QR of the sign-in page");
    assert.ok(!document.body.textContent.includes(SECRET), "the password waits behind Show it once");
    clickButton("Show it once");
    await until(() => document.body.textContent.includes(SECRET), "the password, once");
    clickButton("I saved it");
    await until(() => !document.body.textContent.includes(SECRET), "gone again");
    assert.ok(actionCalls(fc, "list_people").length >= 2, "the list is read again");
});

test("People: a desktop offers a computer account, DOD a smart card name; a failed add says why", async () => {
    mount(people.Page, { edition: "dod-desktop", actions: {
        list_people: { values: { people: PEOPLE, ...GROUPS, desktop_accounts: true } },
        get add_person() { return { error: "There is already someone called jim." }; } } });
    await until(() => document.querySelector(".q-table tbody tr"), "rows");
    clickButton("Add a person");
    await until(() => document.getElementById("person-name"), "sheet");
    assert.match(text(".q-sheet"), /Also an account on this computer/);
    assert.match(text(".q-sheet"), /Smart card principal name/);
    typeInto(document.getElementById("person-name"), "Jim");
    await tick(10);
    sheetGo();
    await until(() => /already someone called jim/.test(text(".q-sheet")), "the error");
});

test("People: not set up yet points to Setup", async () => {
    mount(people.Page, { actions: { list_people: { error: "Single sign-on is not set up yet: turn on Accounts in Setup and press Apply." } } });
    await until(() => /Accounts is not set up yet/.test(document.body.textContent), "the notice");
    assert.ok(document.querySelector('a[href="#/wizard/identity"]'));
});

test("People: groups, a new start and removing someone", async () => {
    const { fc, toasts } = mount(people.Page, { actions: {
        list_people: { values: { people: PEOPLE, ...GROUPS } },
        set_groups: { ok: true, message: "aroha is now in: Media, Everyone." },
        reset_person: { ok: true, message: "A new start.", secret: SECRET, qr: GROUPS.sign_in },
        remove_person: { ok: true, message: "aroha was removed." } } });
    await until(() => document.querySelector(".q-table tbody tr"), "rows");
    document.querySelector('[aria-label="Groups of Aroha Smith"]').click();
    await until(() => document.querySelector(".q-modal"), "groups modal");
    clickButton("Save");
    await until(() => actionCalls(fc, "set_groups").length, "set_groups");
    assert.deepEqual(inputOf(fc, "set_groups"), { username: "aroha", groups: ["family"] });
    document.querySelector('[aria-label="A new start for Aroha Smith"]').click();
    await until(() => document.querySelector(".q-modal"), "confirm");
    clickButton("Give a new start");
    await until(() => document.querySelector("[data-result='ok']"), "new start result");
    assert.ok(!document.body.textContent.includes(SECRET));
    clickButton("Done");
    await tick(10);
    document.querySelector('[aria-label="Remove Aroha Smith"]').click();
    await until(() => /Remove Aroha Smith\?/.test(document.body.textContent), "remove confirm");
    clickButton("Remove");
    await until(() => toasts.length >= 2, "toasts");
    assert.deepEqual(inputOf(fc, "remove_person"), { username: "aroha" });
});

const CREDS = [{ id: "router-1a2b3c", name: "Living room router", kind: "router", address: "192.168.1.1", username: "admin",
                 updated_at: "2026-11-26 10:45", onvif: "" },
               { id: "cam-9f", name: "Door camera", kind: "camera", address: "192.168.1.50", username: "quorate",
                 updated_at: "2025-03-02 08:00", onvif: "created" }];

test("Vault (consumer): devices listed without passwords, a new one shown once, the vault one click away", async () => {
    const made = { ok: true, message: "A new password for Garage switch is made.", secret: "Zq3-ExampleOnly-NotReal9",
                   secret_label: "Garage switch: admin", url: "https://vault.quorate.home.arpa", url_label: "Open the vault",
                   values: { credential: { id: "x" } } };
    const { fc } = mount(vault.Page, { actions: {
        list_device_credentials: { values: { credentials: CREDS, backend: "vaultwarden", vault_url: "https://vault.quorate.home.arpa" } },
        add_device_credential: made } });
    await until(() => document.querySelectorAll(".q-table tbody tr").length === 2, "rows");
    assert.match(text(".q-table"), /Living room router.*192\.168\.1\.1.*admin.*Router.*26 Nov/);
    assert.match(text(".q-table"), /Set by Quorate/);
    assert.ok(document.querySelector('a[aria-label="Open Living room router in the vault"]'));
    assert.ok(!document.querySelector('[aria-label^="Show the"]'), "no reveal in consumer editions");
    clickButton("Add a device");
    await until(() => document.getElementById("device-name"), "sheet");
    pick("kind", "Switch");
    await tick(10);
    typeInto(document.getElementById("device-name"), "Garage switch");
    typeInto(document.getElementById("device-address"), "192.168.1.3");
    await tick(10);
    sheetGo();
    await until(() => document.querySelector("[data-result='ok']"), "result");
    assert.deepEqual(inputOf(fc, "add_device_credential"), { name: "Garage switch", kind: "switch", address: "192.168.1.3",
                                                             username: "admin", length: 24, symbols: true });
    assert.ok(!document.body.textContent.includes(made.secret));
    clickButton("Show it once");
    await until(() => document.body.textContent.includes(made.secret), "secret");
});

test("Vault: a camera can be set over ONVIF; its current password is required and sent once", async () => {
    const { fc } = mount(vault.Page, { actions: {
        list_device_credentials: { values: { credentials: [], backend: "vaultwarden" } },
        add_device_credential: { ok: true, message: "Done", secret: "s" } } });
    await until(() => /No devices yet/.test(document.body.textContent), "empty");
    clickButton("Add a device");
    await until(() => document.getElementById("device-name"), "sheet");
    pick("kind", "Camera");
    await tick(10);
    assert.equal(document.getElementById("device-username").value, "quorate", "a camera gets its own account");
    typeInto(document.getElementById("device-name"), "Door camera");
    document.querySelector("[data-key='onvif'] [role='switch']").click();
    await tick(10);
    sheetGo();
    await until(() => document.querySelector("#device-current_password[aria-invalid='true'], .q-field__error"), "needs its password");
    typeInto(document.getElementById("device-current_password"), "12345");
    await tick(10);
    sheetGo();
    await until(() => actionCalls(fc, "add_device_credential").length, "sent");
    assert.deepEqual(inputOf(fc, "add_device_credential").onvif, { current_username: "admin", current_password: "12345", https: false });
});

test("Vault (DOD): sealed, an administrator's look is explicit and logged", async () => {
    const { fc } = mount(vault.Page, { edition: "dod-server", actions: {
        list_device_credentials: { values: { credentials: CREDS, backend: "sealed" } },
        reveal_device_credential: { ok: true, secret: "Sealed-Pw-Example-01", message: "This look was written to the audit log." } } });
    await until(() => document.querySelectorAll(".q-table tbody tr").length === 2, "rows");
    assert.match(text(".q-stats"), /OpenSSL.*FIPS mode/);
    assert.ok(!document.querySelector('a[aria-label$="in the vault"]'));
    document.querySelector('[aria-label="Show the Living room router password"]').click();
    await until(() => document.querySelector(".q-modal"), "modal");
    assert.match(text(".q-modal"), /every look is written to the audit log/);
    assert.equal(actionCalls(fc, "reveal_device_credential").length, 0, "nothing is fetched before the click");
    clickButton("Show it (logged)");
    await until(() => document.body.textContent.includes("Sealed-Pw-Example-01"), "shown");
    assert.deepEqual(inputOf(fc, "reveal_device_credential"), { id: "router-1a2b3c" });
});

test("Logins: kinds per edition, TV and service payloads, CIPHER missing is said plainly", async () => {
    const LOGINS = [{ id: "tv-living-1", name: "Living room TV", kind: "tv", apps: ["jellyfin"], created_at: "2026-11-26 09:00",
                      username: "tv-living-room-tv" }];
    const { fc } = mount(logins.Page, { actions: {
        list_logins: { values: { logins: LOGINS, kinds: { tv: "TV", capture: "CIPHER capture station", service: "Service" },
                                 capture_ready: false, jellyfin_key: true } },
        add_login: { ok: true, message: "On the TV ...", secret: "TvPassword12", qr: "http://192.168.1.10:8096" } } });
    await until(() => document.querySelector(".q-table tbody tr"), "rows");
    const cards = [...document.querySelectorAll(".qi-kindcard")].map((c) => c.textContent.replace(/\s+/g, " "));
    assert.equal(cards.length, 3);
    assert.match(cards[0], /TV 1/);
    document.querySelectorAll(".qi-kindcard")[0].click();
    await until(() => document.getElementById("login-tv-name"), "tv sheet");
    typeInto(document.getElementById("login-tv-name"), "Bedroom TV");
    await tick(10);
    sheetGo();
    await until(() => document.querySelector("[data-result='ok']"), "result");
    assert.deepEqual(inputOf(fc, "add_login"), { name: "Bedroom TV", kind: "tv", apps: ["jellyfin"] });
    clickButton("Done");
    await tick(20);
    document.querySelectorAll(".qi-kindcard")[1].click();
    await until(() => /CIPHER is not on this server yet/.test(document.body.textContent), "capture blocked");
    assert.ok([...document.querySelectorAll(".q-sheet .q-btn--primary")].some((b) => b.disabled), "Add is off");
});

test("Logins (DOD desktop): a kiosk never signs in by itself", async () => {
    const { fc } = mount(logins.Page, { edition: "dod-desktop", actions: {
        list_logins: { values: { logins: [], kinds: { kiosk: "Kiosk screen", capture: "x", service: "y" }, capture_ready: true } },
        add_login: { ok: true, message: "kiosk", secret: "Kiosk-Pass-Word-1" } } });
    await until(() => document.querySelector(".qi-kindcard:not([disabled])"), "cards, once the list is there");
    assert.match(document.body.textContent, /No kiosk signs in by itself here/);
    document.querySelectorAll(".qi-kindcard")[0].click();
    await until(() => document.getElementById("login-kiosk-name"), "kiosk sheet");
    assert.ok(!document.querySelector("[data-key='autologin']"));
    typeInto(document.getElementById("login-kiosk-name"), "Ops wall");
    await tick(10);
    sheetGo();
    await until(() => actionCalls(fc, "add_login").length, "sent");
    const sent = inputOf(fc, "add_login");
    assert.equal(sent.autologin, false);
    assert.match(sent.url, /^https:\/\/homepage\./);
});
