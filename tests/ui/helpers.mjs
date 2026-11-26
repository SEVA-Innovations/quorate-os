// Shared set-up for the Control Center's jsdom tests: a DOM, a programmable fake `cockpit`, fixtures, small helpers.
import { createRequire } from "node:module";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

export const HERE = dirname(fileURLToPath(import.meta.url));
export const REPO = join(HERE, "../..");
export const QUORATE = join(REPO, "src/cockpit/quorate");
const NODE = process.env.QUORATE_UI_NODE || "/opt/quorate-dev/ui-node";
const require = createRequire(join(NODE, "node_modules", "noop.js"));
const { JSDOM } = require("jsdom");

export const TOOL = "/usr/libexec/quorate/quorate-setup";

/** A fresh DOM as the global window/document (call before rendering). */
export function setupDom(hash = "") {
    const dom = new JSDOM('<!DOCTYPE html><html lang="en"><body><div id="app"></div></body></html>', {
        url: `https://quorate.local:9090/cockpit/@localhost/quorate/index.html${hash}`, pretendToBeVisual: true,
    });
    const w = dom.window;
    const g = globalThis;
    for (const k of ["window", "document", "navigator", "HTMLElement", "Element", "Node", "Event", "KeyboardEvent",
                     "MouseEvent", "CustomEvent", "localStorage", "sessionStorage", "getComputedStyle",
                     "requestAnimationFrame", "cancelAnimationFrame", "DocumentFragment", "SVGElement", "history"]) {
        Object.defineProperty(g, k, { value: w[k], configurable: true, writable: true });
    }
    w.HTMLElement.prototype.scrollIntoView = function () {};
    w.scrollTo = () => {};
    return dom;
}

export function fixture(kind, edition) {
    return JSON.parse(readFileSync(join(HERE, "fixtures", `${kind}-${edition}.json`), "utf8"));
}

export const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));

/** Wait until fn() is truthy (re-renders are async). */
export async function until(fn, what = "condition", ms = 3000) {
    // a loaded machine (the full pytest run, two CPUs) can be several times slower: wait up to 3x before failing
    const end = Date.now() + ms * 3;
    for (;;) {
        const v = fn();
        if (v) return v;
        if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
        await tick(10);
    }
}

/** A cockpit.spawn result: a promise with stream() and input(). */
function proc(run) {
    let streamCb = null;
    const p = new Promise((resolve, reject) => setTimeout(() => run({ resolve, reject, emit: (d) => streamCb && streamCb(d), get input() { return p._input; } }), 0));
    p.stream = (cb) => { streamCb = cb; return p; };
    p.input = (d) => { p._input = d; return p; };
    p.close = () => {};
    return p;
}

/**
 * makeCockpit({edition, done, admin, pages, apply: {lines, delay, fail}, actions})
 * -> {cockpit, calls, setAdmin(v), superuser(cb list)}; calls records [args, opts, input].
 */
export function makeCockpit(opts = {}) {
    const edition = opts.edition || "consumer-server";
    const calls = [];
    const state = { admin: opts.admin !== false, superuserCbs: [] };
    const status = () => {
        const s = fixture("status", edition);
        if (opts.done === false) { s.done = false; for (const m of Object.values(s.modules)) delete m.enabled; }
        return s;
    };
    const cockpit = {
        spawn(args, o = {}) {
            const rec = { args, opts: o };
            calls.push(rec);
            if (args[0] === "ls") {
                return proc(({ resolve }) => resolve((opts.pages || ["home.js", "wizard.js"]).join("\n") + "\n"));
            }
            if (args[0] !== TOOL) return proc(({ reject }) => reject({ problem: "not-found", message: args[0] }));
            const [cmd, ...rest] = args.slice(1);
            if (!state.admin) return proc(({ reject }) => reject({ problem: "access-denied", message: "Not permitted" }));
            if (cmd === "status") return proc(({ resolve }) => resolve(JSON.stringify(status())));
            if (cmd === "schema") return proc(({ resolve }) => resolve(JSON.stringify(fixture("schema", edition))));
            if (cmd === "action") {
                return proc(async ({ resolve }) => {
                    await tick(5);
                    rec.input = rec.p._input;
                    const r = (opts.actions || {})[rest[1]] || { ok: true, message: `ran ${rest[0]}/${rest[1]}` };
                    resolve(JSON.stringify(r));
                });
            }
            if (cmd === "apply") {
                const p = proc(async ({ resolve, reject, emit }) => {
                    await tick(5);
                    rec.input = p._input;
                    const a = opts.apply || {};
                    for (const line of a.lines || ["» Checking this server", "· ok", "» Starting apps", "DONE"]) {
                        emit(`${line}\n`);
                        await tick(a.delay ?? 5);
                    }
                    if (a.exit) reject({ problem: null, exit_status: a.exit, message: "exit 1" });
                    else resolve("");
                });
                rec.p = p;
                return p;
            }
            return proc(({ reject }) => reject({ problem: "not-found", message: cmd }));
        },
        file(path) {
            return { read: () => Promise.resolve(path === "/etc/quorate/edition" ? `${edition}\n` : null), close() {} };
        },
        user: () => Promise.resolve({ name: "jim", full_name: "Jim" }),
        jump: (p) => calls.push({ args: ["jump", p] }),
        dbus: () => ({
            proxy: () => {
                const proxy = { Current: state.admin ? "root" : "none",
                                addEventListener: (_, cb) => state.superuserCbs.push(() => { proxy.Current = state.admin ? "root" : "none"; cb(); }),
                                removeEventListener() {} };
                return proxy;
            },
            close() {},
        }),
    };
    // keep the proc on the record for action input capture
    const spawn = cockpit.spawn;
    cockpit.spawn = (args, o) => { const p = spawn(args, o); calls[calls.length - 1].p = p; return p; };
    return {
        cockpit, calls,
        setAdmin(v) { state.admin = v; state.superuserCbs.forEach((cb) => cb()); },
    };
}

export const importPage = (file) => import(pathToFileURL(join(QUORATE, "pages", file)).href);
export const mod = (rel) => import(pathToFileURL(join(QUORATE, rel)).href);

/** Click the first button whose text includes `text`. */
export function clickButton(text, root = document) {
    const b = [...root.querySelectorAll("button, a.q-btn")].find((x) => x.textContent.replace(/\s+/g, " ").includes(text));
    if (!b) throw new Error(`no button "${text}" (have: ${[...root.querySelectorAll("button")].map((x) => x.textContent.trim()).filter(Boolean).join(" | ")})`);
    b.click();
    return b;
}

/** Type into an input the way a person does (fires input). */
export function typeInto(el, value) {
    el.value = value;
    el.dispatchEvent(new window.Event("input", { bubbles: true }));
}

export const text = (sel, root = document) => (root.querySelector(sel)?.textContent || "").replace(/\s+/g, " ").trim();
