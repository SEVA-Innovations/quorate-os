// api.js: the CLI contract (blueprint 3.4) - superuser, stdin-only secrets, --only, streaming, errors.
import { test } from "node:test";
import assert from "node:assert/strict";
import { setupDom, makeCockpit, mod, TOOL, tick } from "./helpers.mjs";

setupDom();
const { createApi, AdminNeeded, lineSplitter } = await mod("api.js");

test("status, schema and action run quorate-setup as administrator", async () => {
    const { cockpit, calls } = makeCockpit({ actions: { login: { ok: true, values: { auth_url: "https://x" } } } });
    const api = createApi(cockpit);
    const s = await api.status();
    assert.equal(s.edition, "consumer-server");
    assert.deepEqual(calls[0].args, [TOOL, "status"]);
    assert.equal(calls[0].opts.superuser, "require");
    const sch = await api.schema();
    assert.ok(sch.modules.length > 5);
    const r = await api.action("remote-access", "login", { ssh: true });
    assert.equal(r.values.auth_url, "https://x");
    const call = calls.find((c) => c.args[1] === "action");
    assert.deepEqual(call.args, [TOOL, "action", "remote-access", "login"]);
    assert.equal(call.input, JSON.stringify({ ssh: true }));
});

test("apply sends choices on stdin only, streams whole lines, honours --only", async () => {
    const { cockpit, calls } = makeCockpit({ apply: { lines: ["» One", "· a", "» Two", "DONE"] } });
    const api = createApi(cockpit);
    const lines = [];
    const run = api.apply({ user: "jim", modules: { share: { password: "s3cret-pass" } } }, { only: ["share", "system"], onLine: (l) => lines.push(l) });
    assert.equal(await run.promise, "DONE");
    assert.deepEqual(lines, ["» One", "· a", "» Two", "DONE"]);
    const call = calls.find((c) => c.args[1] === "apply");
    assert.deepEqual(call.args, [TOOL, "apply", "--only", "share,system"]);
    assert.equal(call.opts.superuser, "require");
    assert.ok(!call.args.join(" ").includes("s3cret"), "no secret on the command line");
    assert.ok(call.input.includes("s3cret-pass"), "the secret travels on stdin");
});

test("apply that exits with an error ends FAILED, with the message", async () => {
    const { cockpit } = makeCockpit({ apply: { lines: ["» One"], exit: 1 } });
    const lines = [];
    const run = createApi(cockpit).apply({}, { onLine: (l) => lines.push(l) });
    assert.equal(await run.promise, "FAILED");
    assert.equal(lines.at(-1), "FAILED");
    assert.ok(lines.some((l) => l.startsWith("! ")));
});

test("no administrative access becomes AdminNeeded", async () => {
    const { cockpit } = makeCockpit({ admin: false });
    await assert.rejects(createApi(cockpit).status(), AdminNeeded);
});

test("pages are listed without administrative access; edition comes from /etc/quorate/edition", async () => {
    const { cockpit, calls } = makeCockpit({ edition: "dod-server", pages: ["home.js", "wizard.js", "README", "_x.js"] });
    const api = createApi(cockpit);
    assert.deepEqual(await api.listPages(), ["home.js", "wizard.js"]);
    assert.equal(calls[0].opts.superuser, undefined);
    assert.equal(await api.edition(), "dod-server");
});

test("lines split across chunks are joined", async () => {
    const out = [];
    const s = lineSplitter((l) => out.push(l));
    s.push("» Mou"); s.push("nting\n· /mnt/a\r\n· /m"); s.push("nt/b"); s.flush();
    assert.deepEqual(out, ["» Mounting", "· /mnt/a", "· /mnt/b"]);
    await tick();
});

test("detached apply and following a running one (I1's --detach / --follow), public files without root (U6)", async () => {
    const { cockpit, calls } = makeCockpit({ apply: { lines: ["» One", "DONE"] } });
    const api = createApi(cockpit);
    assert.equal(await api.apply({ user: "jim", modules: {} }, { only: ["ai"], detach: true }).promise, "DONE");
    assert.deepEqual(calls.filter((c) => c.args[1] === "apply").at(-1).args, [TOOL, "apply", "--detach", "--only", "ai"]);
    const lines = [];
    assert.equal(await api.follow({ onLine: (l) => lines.push(l), offset: 12 }).promise, "DONE");
    const follow = calls.filter((c) => c.args[1] === "apply").at(-1);
    assert.deepEqual(follow.args, [TOOL, "apply", "--follow", "--offset", "12"]);
    assert.ok(!follow.input, "following sends no choices");
    assert.equal(typeof api.readText, "function");
    assert.equal(typeof api.df, "function");
});
