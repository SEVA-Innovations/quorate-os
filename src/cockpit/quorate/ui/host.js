/* Read-only facts about this machine that need no administrative access (U4): CPU and memory from /proc, mounted
 * drives from df, plus the power commands, and the live hooks built on them. The reading itself is api.js's
 * (readText, df, power, jump; folded in by U6); a bare `cockpit` object still works for tests and old callers. */
import { useEffect, useRef, useState } from "./html.js";
import { parseDf } from "./dash-data.js";

function cockpitOf(ctx) {
    return (ctx && ctx.api && ctx.api.cockpit) || (typeof window !== "undefined" && window.cockpit) || null;
}

/** host = hostOf(ctx): read(path), df(), power("restart" | "shutdown", message) */
export function hostOf(ctx) {
    const ck = cockpitOf(ctx);
    const api = ctx && ctx.api;
    return {
        async read(path) {
            if (api && typeof api.readText === "function") return api.readText(path);
            if (api && typeof api.file === "function") return api.file(path);
            if (!ck || !ck.file) return null;
            const f = ck.file(path);
            try {
                return await f.read();
            } catch (e) {
                return null;
            } finally {
                if (f.close) f.close();
            }
        },
        /** {target: {source, target, fstype, size, used, avail}} for every mounted filesystem (no root needed). */
        async df() {
            if (api && typeof api.df === "function") {
                const out = await api.df();
                return out === null || out === undefined ? null : parseDf(out);
            }
            if (!ck || !ck.spawn) return null;
            try {
                const out = await ck.spawn(["df", "-B1", "--output=source,target,fstype,size,used,avail"], { err: "message" });
                return parseDf(out);
            } catch (e) {
                return null;
            }
        },
        /** Restart or shut down, as Cockpit's own Overview page does (shutdown, with administrative access). */
        async power(kind, message = "") {
            if (api && typeof api.power === "function") return api.power(kind, message);
            if (!ck || !ck.spawn) throw new Error("Cockpit is not available.");
            const args = ["shutdown", kind === "shutdown" ? "--poweroff" : "--reboot", "now"];
            if (message) args.push(message);
            return ck.spawn(args, { superuser: "require", err: "message" });
        },
        jump(path) {
            if (api && api.jump) api.jump(path);
            else if (ck && ck.jump) ck.jump(path);
        },
    };
}

/* ------------------------------------------------------------------------------------------------ /proc */
export function parseStat(text) {
    const line = String(text || "").split("\n").find((l) => l.startsWith("cpu "));
    if (!line) return null;
    const v = line.trim().split(/\s+/).slice(1).map(Number);
    const idle = (v[3] || 0) + (v[4] || 0);
    const total = v.slice(0, 8).reduce((a, b) => a + (b || 0), 0);
    const cores = String(text).split("\n").filter((l) => /^cpu\d+\s/.test(l)).length;
    return { idle, total, cores };
}

export function parseMeminfo(text) {
    const kb = {};
    for (const l of String(text || "").split("\n")) {
        const m = l.match(/^(\w+):\s+(\d+)/);
        if (m) kb[m[1]] = Number(m[2]) * 1024;
    }
    if (!kb.MemTotal) return null;
    const avail = kb.MemAvailable ?? (kb.MemFree || 0) + (kb.Cached || 0);
    return { total: kb.MemTotal, used: kb.MemTotal - avail, avail, pct: (kb.MemTotal - avail) / kb.MemTotal };
}

/** One sample: {cpu (0..1 since prev), cores, mem, load: [1, 5, 15], uptime, stat}. */
export async function sample(host, prev) {
    const [stat, mem, load, up] = await Promise.all(["/proc/stat", "/proc/meminfo", "/proc/loadavg", "/proc/uptime"]
        .map((p) => host.read(p).catch(() => null)));
    const s = parseStat(stat);
    let cpu = null;
    if (s && prev && prev.stat && s.total > prev.stat.total) {
        cpu = 1 - (s.idle - prev.stat.idle) / (s.total - prev.stat.total);
        cpu = Math.max(0, Math.min(1, cpu));
    }
    const l = String(load || "").trim().split(/\s+/).slice(0, 3).map(Number);
    return {
        cpu, cores: s ? s.cores : null, stat: s, mem: parseMeminfo(mem),
        load: l.length === 3 && l.every((x) => !Number.isNaN(x)) ? l : null,
        uptime: up ? Number(String(up).split(/\s+/)[0]) : null,
    };
}

/**
 * Live CPU/memory: const m = useMetrics(ctx, 4000) -> {cpu, cores, mem, load, uptime, history: [cpu...]} or null.
 * Pauses while the tab is hidden.
 */
export function useMetrics(ctx, ms = 4000, keep = 40) {
    const [m, setM] = useState(null);
    const prev = useRef(null);
    const hist = useRef([]);
    useEffect(() => {
        const host = hostOf(ctx);
        let alive = true;
        let timer = null;
        const tick = async () => {
            if (typeof document !== "undefined" && document.hidden) { timer = setTimeout(tick, ms); return; }
            try {
                const s = await sample(host, prev.current);
                if (!alive) return;
                prev.current = s;
                if (s.cpu !== null) hist.current = [...hist.current, s.cpu].slice(-keep);
                if (s.mem || s.load || s.cpu !== null) setM({ ...s, history: hist.current });
            } catch (e) { /* no /proc access: the cards simply show less */ }
            // the first samples come quickly so the graph has a line at once
            if (alive) timer = setTimeout(tick, hist.current.length < 4 ? 700 : ms);
        };
        tick();
        return () => { alive = false; clearTimeout(timer); };
    }, []);
    return m;
}

/** Mounted drives (df), read once and then every `ms`. */
export function useDf(ctx, ms = 60000) {
    const [df, setDf] = useState(null);
    useEffect(() => {
        const host = hostOf(ctx);
        let alive = true;
        const load = () => host.df().then((d) => alive && d && setDf(d));
        load();
        const t = setInterval(load, ms);
        return () => { alive = false; clearInterval(t); };
    }, []);
    return df;
}

/**
 * Keep a page fresh: the public summary (cheap, written by Heal every 2 minutes) every `summaryMs`, and the full
 * status every `statusMs` while the tab is visible. Returns the latest summary (or ctx.summary).
 */
export function useLive(ctx, { summaryMs = 30000, statusMs = 90000 } = {}) {
    const [summary, setSummary] = useState(ctx && ctx.summary);
    useEffect(() => {
        if (!ctx || !ctx.api) return undefined;
        let alive = true;
        const pull = () => {
            if (typeof document !== "undefined" && document.hidden) return;
            Promise.resolve(ctx.api.summary && ctx.api.summary()).then((s) => alive && s && setSummary(s)).catch(() => {});
        };
        pull();
        const a = setInterval(pull, summaryMs);
        const b = statusMs ? setInterval(() => { if (!(typeof document !== "undefined" && document.hidden) && ctx.refresh) ctx.refresh(); }, statusMs) : null;
        return () => { alive = false; clearInterval(a); if (b) clearInterval(b); };
    }, []);
    return summary || (ctx && ctx.summary) || null;
}

/* ------------------------------------------------------------------------------------------------ stack.json */
export const STACKS_DIR = "/usr/share/quorate/stacks";
const metaCache = new Map();

/** The stack.json files of these stacks (world-readable): services' about, icon, route, container. */
export async function stackMeta(ctx, ids) {
    const host = hostOf(ctx);
    const out = {};
    await Promise.all(ids.map(async (id) => {
        if (!/^[a-z0-9][a-z0-9-]{0,31}$/.test(id)) return;
        if (!metaCache.has(id)) {
            metaCache.set(id, host.read(`${STACKS_DIR}/${id}/stack.json`).then((t) => {
                try { return t ? (typeof t === "string" ? JSON.parse(t) : t) : null; } catch (e) { return null; }
            }).catch(() => null));
        }
        const m = await metaCache.get(id);
        if (m) out[id] = m;
    }));
    return out;
}

/** const meta = useStackMeta(ctx, status): {stackId: stack.json} for the stacks the status lists. */
export function useStackMeta(ctx, status) {
    const [meta, setMeta] = useState({});
    const ids = [];
    for (const modId of ["stacks", "apps"]) {
        const st = status && status.modules && status.modules[modId] && status.modules[modId].stacks;
        if (st && !Array.isArray(st)) ids.push(...Object.keys(st));
    }
    const key = ids.sort().join(",");
    useEffect(() => {
        let alive = true;
        if (ids.length) stackMeta(ctx, ids).then((m) => alive && setMeta(m));
        return () => { alive = false; };
    }, [key]);
    return meta;
}
