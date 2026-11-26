// The U4 dashboard fixtures for the jsdom tests (same rules as tests/ui/dashboard_fixtures.py): U1's status fixture
// with dashboard-<edition>.json deep-merged over it, relative times ("@-90m", "@-1mZ") made absolute.
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { HERE, makeCockpit, TOOL } from "./helpers.mjs";

const UNIT = { m: 60, h: 3600, d: 86400 };
const pad = (n) => String(n).padStart(2, "0");

export function merge(base, over) {
    if (base && over && typeof base === "object" && typeof over === "object" && !Array.isArray(base) && !Array.isArray(over)) {
        const out = { ...base };
        for (const [k, v] of Object.entries(over)) if (!k.startsWith("_")) out[k] = k in base ? merge(base[k], v) : v;
        return out;
    }
    return over;
}

export function resolve(v, now = Date.now()) {
    if (Array.isArray(v)) return v.map((x) => resolve(x, now));
    if (v && typeof v === "object") return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, resolve(x, now)]));
    if (typeof v === "string") {
        const m = v.match(/^@-(\d+)([mhd])(Z?)([\s\S]*)$/);
        if (m) {
            const d = new Date(now - Number(m[1]) * UNIT[m[2]] * 1000);
            const stamp = m[3] ? d.toISOString().replace(/\.\d+Z$/, "Z")
                : `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
            return stamp + m[4];
        }
    }
    return v;
}

const read = (name) => JSON.parse(readFileSync(join(HERE, "fixtures", name), "utf8"));

export function dashStatus(edition, extra = {}) {
    let s = read(`status-${edition}.json`);
    if (existsSync(join(HERE, "fixtures", `dashboard-${edition}.json`))) s = merge(s, read(`dashboard-${edition}.json`));
    return merge(resolve(s), extra);
}

export function dashSummary(edition) {
    const f = `dashboard-summary-${edition}.json`;
    return existsSync(join(HERE, "fixtures", f)) ? resolve(read(f)) : null;
}

const PROC = {
    "/proc/stat": (n) => `cpu  ${1000 + n * 40} 0 ${500 + n * 20} ${9000 + n * 140} 10 0 0 0 0 0\ncpu0 1 0 1 1 0 0 0 0 0 0\ncpu1 1 0 1 1 0 0 0 0 0 0\n`,
    "/proc/meminfo": () => "MemTotal:       131072000 kB\nMemFree:         8000000 kB\nMemAvailable:   91750400 kB\nCached:          2000000 kB\n",
    "/proc/loadavg": () => "1.24 0.98 0.80 2/900 12345\n",
    "/proc/uptime": () => "1065600.12 2000000.00\n",
};
const DF = `Filesystem Mounted on Type 1B-blocks Used Avail
/dev/nvme1n1p1 /srv xfs 2000398934016 412000000000 1588398934016
/dev/sda2 /mnt/media/movies fuseblk 14000519643136 13050000000000 950519643136
/dev/sdb1 /mnt/media/backup exfat 8001563222016 2210000000000 5791563222016
`;

/**
 * A fake cockpit with the dashboard fixtures: makeDashCockpit({edition, status, summary, actions, legacy, apply, df})
 * -> {cockpit, calls}. /proc, df and /run/quorate/summary.json are answered; everything else as helpers.mjs.
 */
export function makeDashCockpit(opts = {}) {
    const edition = opts.edition || "consumer-server";
    const fc = makeCockpit({ edition, ...opts });
    const status = opts.status || dashStatus(edition);
    const summary = opts.summary === undefined ? dashSummary(edition) : opts.summary;
    let n = 0;
    const base = fc.cockpit.spawn;
    const fake = (value, fail) => {
        const p = fail ? Promise.reject(value) : Promise.resolve(value);
        p.stream = () => p; p.input = () => p; p.close = () => {};
        return p;
    };
    fc.cockpit.spawn = (args, o) => {
        if (args[0] === TOOL && args[1] === "status") {
            fc.calls.push({ args, opts: o });
            return fake(JSON.stringify(typeof status === "function" ? status() : status));
        }
        if (args[0] === TOOL && args[1] === "stack") {
            fc.calls.push({ args, opts: o });
            return fake(opts.legacy ? opts.legacy(args) : "» Starting\nDONE\n");
        }
        if (args[0] === "df") { fc.calls.push({ args, opts: o }); return opts.df === null ? fake({ message: "no df" }, true) : fake(opts.df || DF); }
        if (args[0] === "shutdown") { fc.calls.push({ args, opts: o }); return fake(""); }
        return base(args, o);
    };
    const file = fc.cockpit.file;
    fc.cockpit.file = (path) => {
        if (PROC[path]) return { read: () => Promise.resolve(PROC[path](n++)), close() {} };
        if (path === "/run/quorate/summary.json") return { read: () => Promise.resolve(summary), close() {} };
        const st = /^\/usr\/share\/quorate\/stacks\/([a-z0-9-]+)\/stack\.json$/.exec(path);
        if (st) {
            const f = join(HERE, "../../src/stacks", st[1], "stack.json");
            return { read: () => Promise.resolve(existsSync(f) ? readFileSync(f, "utf8") : null), close() {} };
        }
        return file(path);
    };
    return fc;
}
