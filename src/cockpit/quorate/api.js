/* The only place the Control Center talks to the server (blueprint 3.4). Everything root goes through
 * /usr/libexec/quorate/quorate-setup with Cockpit's administrative access; secrets only ever travel on stdin. */

export const TOOL = "/usr/libexec/quorate/quorate-setup";
export const PAGES_DIR = "/usr/share/cockpit/quorate/pages/";
export const EDITION_FILE = "/etc/quorate/edition";
export const SUMMARY_FILE = "/run/quorate/summary.json";
const DENIED = new Set(["access-denied", "authentication-failed", "not-authorized"]);

/** Thrown when Cockpit's administrative access is off (the page explains how to turn it on). */
export class AdminNeeded extends Error {
    constructor(message) {
        super(message || "Administrative access is needed.");
        this.name = "AdminNeeded";
        this.problem = "access-denied";
    }
}

export function isAdminProblem(e) {
    return !!e && (e instanceof AdminNeeded || DENIED.has(e.problem));
}

function normalize(e) {
    if (isAdminProblem(e)) return new AdminNeeded(e.message);
    if (e instanceof Error) return e;
    const err = new Error((e && (e.message || e.problem)) || String(e));
    if (e && e.problem) err.problem = e.problem;
    if (e && e.exit_status !== undefined) err.exitStatus = e.exit_status;
    return err;
}

/** Split a stream of chunks into whole lines. */
export function lineSplitter(onLine) {
    let buf = "";
    return {
        push(chunk) {
            buf += chunk;
            let i;
            while ((i = buf.indexOf("\n")) >= 0) {
                const line = buf.slice(0, i).replace(/\r$/, "");
                buf = buf.slice(i + 1);
                if (line.trim()) onLine(line);
            }
        },
        flush() {
            if (buf.trim()) onLine(buf.replace(/\r$/, ""));
            buf = "";
        },
    };
}

/**
 * api = createApi(cockpit)
 *   status()                         -> {version, edition, base, arch, hardware, done, modules: {id: status}}
 *   schema()                         -> {modules: [schema, ...]}
 *   apply(choices, {only, onLine})   -> {promise: Promise<"DONE"|"FAILED">, cancel()}; onLine(line) per line
 *   action(module, name, payload)    -> one JSON object
 *   legacy(args, input)              -> Quorate 1 commands (tailscale-login, nvidia-install, stack up|down NAME)
 *   edition(), summary(), user(), listPages(), onSuperuserChange(cb), jump(path)
 * and what needs no quorate-setup (U4's host.js shim, folded in by U6), all without administrative access unless said:
 *   readText(path) / readFile(path)  -> text or null (public files: /proc, notices, stack.json, summary.json)
 *   readJson(path)                   -> parsed JSON or null
 *   df()                             -> `df -B1 --output=source,target,fstype,size,used,avail` text, or null
 *   power("restart" | "shutdown", message)  shutdown --reboot|--poweroff now, with administrative access
 */
export function createApi(cockpit) {
    const root = (args, opts) => cockpit.spawn([TOOL, ...args], { superuser: "require", err: "message", ...(opts || {}) });

    async function json(args, input) {
        let out;
        try {
            const proc = root(args);
            if (input !== undefined) proc.input(JSON.stringify(input));
            out = await proc;
        } catch (e) {
            throw normalize(e);
        }
        try {
            return JSON.parse(out);
        } catch (e) {
            throw new Error(`quorate-setup ${args[0]} did not answer with JSON: ${String(out).slice(0, 200)}`);
        }
    }

    /** apply: `detach` runs it as its own systemd unit (I1: quorate-setup apply --detach) so closing the browser
     * does not stop it; `follow` re-attaches to the running one (--follow --offset N) instead of starting anything. */
    function apply(choices, { only, onLine = () => {}, detach = false, follow = false, offset = 0 } = {}) {
        const args = ["apply"];
        if (follow) args.push("--follow", "--offset", String(offset || 0));
        else if (detach) args.push("--detach");
        if (only && only.length && !follow) args.push("--only", only.join(","));
        let last = null;
        const lines = lineSplitter((line) => { last = line.trim(); onLine(line); });
        let proc;
        const promise = new Promise((resolve, reject) => {
            try {
                proc = root(args, { err: "out" });
            } catch (e) {
                reject(normalize(e));
                return;
            }
            proc.stream((data) => lines.push(data));
            proc.input(follow ? "" : JSON.stringify(choices));
            proc.then(() => {
                lines.flush();
                resolve(last === "FAILED" ? "FAILED" : "DONE");
            }).catch((e) => {
                lines.flush();
                if (isAdminProblem(e)) { reject(new AdminNeeded(e.message)); return; }
                if (last !== "FAILED") {
                    if (e && e.message) onLine(`! ${e.message}`);
                    onLine("FAILED");
                }
                resolve("FAILED");
            });
        });
        return { promise, cancel: () => proc && proc.close && proc.close("terminated") };
    }

    async function readFile(path, syntax) {
        if (!cockpit.file) return null;
        const f = cockpit.file(path, syntax ? { syntax } : undefined);
        try {
            return await f.read();
        } catch (e) {
            return null;
        } finally {
            if (f.close) f.close();
        }
    }

    return {
        cockpit,
        readText: (path) => readFile(path),
        readFile: (path) => readFile(path),
        readJson: (path) => readFile(path, JSON),
        async df() {
            if (!cockpit.spawn) return null;
            try {
                return await cockpit.spawn(["df", "-B1", "--output=source,target,fstype,size,used,avail"], { err: "message" });
            } catch (e) {
                return null;
            }
        },
        power(kind, message = "") {
            const args = ["shutdown", kind === "shutdown" ? "--poweroff" : "--reboot", "now"];
            if (message) args.push(message);
            return cockpit.spawn(args, { superuser: "require", err: "message" }).catch((e) => { throw normalize(e); });
        },
        status: () => json(["status"]),
        schema: () => json(["schema"]),
        action: (module, name, payload = {}) => json(["action", module, name], payload),
        apply,
        /** Re-attach to a setup that runs on (status.apply.state === "running"): lines from `offset` until DONE/FAILED. */
        follow: ({ onLine, offset = 0 } = {}) => apply(null, { onLine, follow: true, offset }),
        async legacy(args, input) {
            try {
                const proc = root(args, { err: "out" });
                if (input !== undefined) proc.input(JSON.stringify(input));
                return await proc;
            } catch (e) {
                throw normalize(e);
            }
        },
        /** The edition id from /etc/quorate/edition (readable without administrative access). */
        async edition() {
            const text = await readFile(EDITION_FILE);
            return text ? text.trim() : null;
        },
        /** /run/quorate/summary.json: non-secret state any user may read (hostname, health, classification). */
        summary: () => readFile(SUMMARY_FILE, JSON),
        user: () => (cockpit.user ? cockpit.user() : Promise.resolve({ name: "" })),
        /** File names in the pages folder (no administrative access needed). */
        async listPages() {
            const out = await cockpit.spawn(["ls", "-1", PAGES_DIR], { err: "message" });
            return String(out).split("\n").map((s) => s.trim()).filter((s) => /^[a-z0-9][a-z0-9_-]*\.js$/.test(s));
        },
        /** Calls cb("root" | "none" | ...) when the person turns administrative access on or off. */
        onSuperuserChange(cb) {
            if (!cockpit.dbus) return () => {};
            try {
                const client = cockpit.dbus(null, { bus: "internal" });
                const proxy = client.proxy("cockpit.Superuser", "/superuser");
                const handler = () => cb(proxy.Current);
                proxy.addEventListener("changed", handler);
                return () => { proxy.removeEventListener("changed", handler); if (client.close) client.close(); };
            } catch (e) {
                return () => {};
            }
        },
        jump(path) {
            if (cockpit.jump) cockpit.jump(path);
        },
    };
}
