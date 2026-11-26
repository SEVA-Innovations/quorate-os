/* Dashboard data (U4): pure functions that read `quorate-setup status` and /run/quorate/summary.json for Home, System,
 * Storage and the notification center. They accept both shapes of the stacks module (the Control Center fixtures'
 * list of stacks with service objects, and the engine's {id: {services: [names], routes, links}} + stack_states) and
 * every wave-2 module as optional: a module that is missing gives `present: false`, never an error. */
import { formatBytes, gpuName, nominalGb } from "./util.js";

const OK_STATES = new Set(["running", "healthy", "ok", "up", "ready"]);
const STARTING = new Set(["starting", "restarting", "created", "loading", "installing", "pulling"]);

export const slug = (s) => String(s || "").toLowerCase().replace(/[^a-z0-9]/g, "");
const num = (v) => (v === null || v === undefined || v === "" || Number.isNaN(Number(v)) ? null : Number(v));
const arr = (v) => (Array.isArray(v) ? v : []);
const mods = (status) => (status && status.modules) || {};

/** A module's status, or null when this edition/build does not have it (or it is switched off: `enabledOnly`). */
export function moduleOf(status, id, { enabledOnly = false } = {}) {
    const m = mods(status)[id];
    if (!m || typeof m !== "object") return null;
    if (enabledOnly && enabledOf(status, id) === false) return null;
    return m;
}

/** true / false / undefined (unknown) from modules.<id>.enabled or state.<id>.enabled. */
export function enabledOf(status, id) {
    const m = mods(status)[id];
    if (m && typeof m.enabled === "boolean") return m.enabled;
    const st = status && status.state && status.state[id];
    if (st && typeof st.enabled === "boolean") return st.enabled;
    return undefined;
}

export function domainOf(status, summary) {
    return (status && (status.domain || mods(status).gateway?.domain)) || summary?.domain || "";
}

export function lanAddressOf(status) {
    const lan = (status && (status.lan || mods(status).system?.lan)) || {};
    const a = lan.address || mods(status).network?.address || "";
    return String(a).split("/")[0];
}

/* ------------------------------------------------------------------------------------------------ time */
/** "2026-11-25 09:30[:12]" / ISO / epoch seconds -> Date (local time for the plain form, as Heal writes it). */
export function parseTime(v) {
    if (v === null || v === undefined || v === "") return null;
    if (v instanceof Date) return v;
    if (typeof v === "number") return new Date(v < 1e12 ? v * 1000 : v);
    const m = String(v).match(/^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d)(?::(\d\d))?(Z|[+-]\d\d:?\d\d)?$/);
    if (m && !m[7]) return new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
    const d = new Date(v);
    return Number.isNaN(d.getTime()) ? null : d;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const pad = (n) => String(n).padStart(2, "0");
const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

/** "just now", "12 min ago", "3 h ago", "yesterday 14:02", "Mon 14:02", "24 Nov". */
export function relTime(v, now = new Date()) {
    const d = parseTime(v);
    if (!d) return "";
    const s = Math.round((now - d) / 1000);
    if (s < 45 && s > -60) return "just now";
    if (s < 3600 && s > 0) return `${Math.max(1, Math.round(s / 60))} min ago`;
    if (s < 6 * 3600 && s > 0) return `${Math.round(s / 3600)} h ago`;
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (sameDay(d, now)) return `today ${hm}`;
    const y = new Date(now);
    y.setDate(now.getDate() - 1);
    if (sameDay(d, y)) return `yesterday ${hm}`;
    if (s > 0 && s < 6 * 86400) return `${WEEKDAYS[d.getDay()]} ${hm}`;
    return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** "Today", "Yesterday", "Monday 24 November" for grouping a timeline by day. */
export function dayLabel(d, now = new Date()) {
    if (!d) return "Earlier";
    if (sameDay(d, now)) return "Today";
    const y = new Date(now);
    y.setDate(now.getDate() - 1);
    if (sameDay(d, y)) return "Yesterday";
    const long = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][d.getDay()];
    return `${long} ${d.getDate()} ${["January", "February", "March", "April", "May", "June", "July", "August",
        "September", "October", "November", "December"][d.getMonth()]}`;
}

export function formatUptime(seconds) {
    const s = num(seconds);
    if (s === null) return "";
    const d = Math.floor(s / 86400);
    const h = Math.floor((s % 86400) / 3600);
    const m = Math.floor((s % 3600) / 60);
    if (d) return `${d} ${d === 1 ? "day" : "days"}${h ? `, ${h} h` : ""}`;
    if (h) return `${h} h ${m} min`;
    return `${m} min`;
}

/* ------------------------------------------------------------------------------------------------ Heal */
/** One Heal log line ("2026-11-25 09:30:12  restarted x" or {time, text}) as {at, time, text, tone, icon}. */
export function parseHeal(entry) {
    let at = null;
    let text = "";
    if (entry && typeof entry === "object") {
        at = parseTime(entry.time || entry.at);
        text = entry.text || entry.message || "";
    } else {
        const m = String(entry || "").match(/^(\d{4}-\d\d-\d\d[ T]\d\d:\d\d(?::\d\d)?)\s+(.*)$/);
        if (m) { at = parseTime(m[1].replace("T", " ")); text = m[2]; } else text = String(entry || "");
    }
    text = text.trim();
    const low = text.toLowerCase();
    let tone = "success";
    let icon = "wrench";
    if (/gave up|still failing|leaving it|failed|not answering|full\b/.test(low)) { tone = "warning"; icon = "triangle-exclamation-point"; }
    if (/restart/.test(low)) icon = tone === "warning" ? icon : "rotate-ccw";
    else if (/mount/.test(low)) icon = "hard-drive";
    else if (/update|package/.test(low)) icon = "package";
    else if (/clear|prune|freed|old .*images/.test(low)) icon = "sparkles";
    else if (/certificate|renew/.test(low)) icon = "shield-check";
    else if (/full|space/.test(low)) icon = "hard-drive";
    return { at, time: at ? `${pad(at.getHours())}:${pad(at.getMinutes())}` : "", text, tone, icon };
}

const HEAL_WORDS = /^(updates|restarted|cleared|renewed|mounted|remounted|docker|tailscale(d)?|the|a|an|heal)\b/i;
/** Heal writes "restarted x" or "qbittorrent: ...": a capital for words, never for a container name or a path. */
export function sentence(t) {
    const s = String(t || "");
    if (s.startsWith("/") || (/^[a-z0-9_.-]+:/.test(s) && !HEAL_WORDS.test(s))) return s;
    return s.replace(/^./, (c) => c.toUpperCase());
}

/** Quorate Heal's log, newest first (the engine already gives newest first; the fixtures oldest first). */
export function healOf(status, limit = 50) {
    const raw = arr(status?.heal_log).length ? status.heal_log : arr(mods(status).system?.heal_log);
    const list = raw.map(parseHeal).filter((e) => e.text);
    const dated = list.every((e) => e.at);
    if (dated) list.sort((a, b) => b.at - a.at);
    return list.slice(0, limit);
}

/* ------------------------------------------------------------------------------------------------ apps */
export function stateWord(state) {
    const s = String(state || "").toLowerCase();
    if (!s || OK_STATES.has(s)) return "running";
    if (STARTING.has(s)) return "starting";
    if (s === "partial" || s === "degraded") return "partial";
    if (s === "unhealthy" || s === "failed" || s === "error" || s === "exited" || s === "dead") return "unhealthy";
    if (s === "stopped" || s === "off" || s === "down") return "stopped";
    return s;
}

export const STATE_LABEL = {
    running: ["success", "Running"], starting: ["info", "Starting"], partial: ["warning", "Partly running"],
    unhealthy: ["danger", "Not well"], stopped: ["neutral", "Stopped"], unknown: ["neutral", "Unknown"],
};
export function stateTone(state) {
    return (STATE_LABEL[stateWord(state)] || ["warning", state])[0];
}
export function stateLabel(state) {
    const w = stateWord(state);
    return (STATE_LABEL[w] || ["warning", String(state || "")])[1];
}

/** A stack's state from the engine's counts {made, containers, running, unhealthy}. */
export function stackStateOf(st) {
    if (!st) return "unknown";
    if (st.unhealthy > 0) return "unhealthy";
    if (!st.containers) return st.made ? "stopped" : "unknown";
    if (st.running >= st.containers) return "running";
    return st.running > 0 ? "partial" : "stopped";
}

/** Container names Heal reported as not well ("12 running; not well: qbittorrent, x"). */
export function failingContainers(summary) {
    const apps = arr(summary?.services).find((s) => s && s.name === "Apps");
    const m = apps && /not well:\s*(.+)$/.exec(apps.detail || "");
    return m ? m[1].split(/,\s*/).map(slug).filter(Boolean) : [];
}

function routeFor(name, routes, i, sameLength) {
    const n = slug(name);
    const label = (r) => slug(String(r).split(".")[0]);
    const exact = routes.find((r) => label(r) === n);
    if (exact) return exact;
    const prefix = routes.find((r) => { const l = label(r); return l.length >= 3 && (n.startsWith(l) || l.startsWith(n)); });
    if (prefix) return prefix;
    return sameLength ? routes[i] : null;
}

/**
 * The app launcher: [{id, title, about, module, state, tone, running, total, apps: [{id, name, about, url, icon,
 * state, stack}]}], one group per installed stack (stacks and apps modules), then the `links` other modules offer.
 */
export function launcherOf(status, summary, meta = {}) {
    const m = mods(status);
    const domain = domainOf(status, summary);
    const host = lanAddressOf(status) || (typeof window !== "undefined" ? window.location.hostname : "");
    const failing = new Set(failingContainers(summary));
    const groups = [];
    const live = summary?.public?.stacks?.stacks || {};
    for (const modId of ["stacks", "apps"]) {
        const mod = m[modId];
        if (!mod || !mod.stacks) continue;
        const states = mod.stack_states || (modId === "stacks" ? status.stack_states : null) || {};
        const list = Array.isArray(mod.stacks) ? mod.stacks : Object.entries(mod.stacks).map(([id, s]) => ({ id, ...s }));
        for (const s of list) {
            const owner = s.module && s.module !== modId ? m[s.module] : null;
            if (owner && (owner.stacks || (Array.isArray(owner.links) && owner.links.length))) continue;   // listed by its module
            const counts = states[s.id] || live[s.id];
            if (!Array.isArray(mod.stacks) && Object.keys(states).length && !(counts && (counts.made || counts.containers))) continue;
            // S5's apps module lists every stack it offers: one that is off and not installed is not an app here (U6)
            if (Array.isArray(mod.stacks) && s.enabled === false && !s.installed && !(counts && counts.containers)) continue;
            const routes = arr(s.routes);
            const links = arr(s.links);
            const services = arr(s.items).length ? arr(s.items) : arr(s.services);     // I1: items = [{name, about, icon, route, url, container}]
            const named = services.filter((x) => typeof x === "string");
            const sameLength = named.length === routes.length;
            let stackState = s.state ? stateWord(s.state) : counts ? stackStateOf(counts) : "unknown";
            const known = arr(meta[s.id] && meta[s.id].services);
            const apps = services.map((svc, i) => {
                const o = typeof svc === "string" ? { name: svc } : { ...svc };
                const k = known.find((x) => x && slug(x.name) === slug(o.name));
                if (k) {
                    for (const key of ["about", "icon", "route", "path", "container"]) if (o[key] === undefined && k[key] !== undefined) o[key] = k[key];
                }
                const pub = summary?.urls || {};          // I1: summary.urls = every module's public urls ({name: url})
                if (!o.url && (pub[slug(o.name)] || pub[o.name])) o.url = pub[slug(o.name)] || pub[o.name];
                if (!o.url) {
                    const r = o.route ? (String(o.route).includes(".") ? o.route : domain && `${o.route}.${domain}`)
                        : routeFor(o.name, routes, i, sameLength);
                    if (r) o.url = `https://${r}${o.path || ""}`;
                    else {
                        const l = links.find((x) => Array.isArray(x) && slug(x[0]) === slug(o.name));
                        if (l && host) o.url = `${l[2] || "http"}://${host}:${l[1]}${l[3] || ""}`;
                    }
                }
                let st = o.state ? stateWord(o.state) : stackState;
                if (failing.has(slug(o.container || o.name)) || failing.has(slug(o.name))) st = "unhealthy";
                else if (!o.state && stackState === "partial") st = "unknown";
                return { id: `${s.id}-${slug(o.name)}`, name: o.name, about: o.about || "", url: o.url || "",
                         icon: o.icon, state: st, stack: s.id, group: s.title || s.id };
            }).filter((a) => a.name);
            if (!apps.length) continue;
            if (apps.some((a) => a.state === "unhealthy")) {
                if (stackState === "running") stackState = "partial";
                // the parts Heal did not name are fine
                for (const a of apps) if (a.state === "unknown") a.state = "running";
            }
            const total = counts?.containers ?? apps.length;
            const running = counts?.running ?? apps.filter((a) => a.state === "running").length;
            groups.push({ id: s.id, title: s.title || s.id, about: s.about || "", module: modId, state: stackState,
                          tone: stateTone(stackState), running, total, apps });
        }
    }
    for (const [id, mod] of Object.entries(m)) {
        if (id === "stacks" || id === "apps" || !mod || !Array.isArray(mod.links) || !mod.links.length) continue;
        if (mod.links.some((l) => Array.isArray(l))) continue;
        const apps = mod.links.filter((l) => l && l.name).map((l) => ({
            id: `${id}-${slug(l.name)}`, name: l.name, about: l.about || "", url: l.url || "", icon: l.icon,
            state: stateWord(l.state), stack: null, group: mod.title || id }));
        if (apps.length) groups.push({ id, title: mod.title || id, module: id, state: "running", tone: "success", running: apps.length, total: apps.length, apps });
    }
    return groups;
}

export const appsFlat = (groups) => groups.flatMap((g) => g.apps);

/** The Homepage dashboard's address, when the core stack runs it. */
export function homepageUrl(groups) {
    const a = appsFlat(groups).find((x) => slug(x.name) === "homepage");
    return a ? a.url : "";
}

/* ------------------------------------------------------------------------------------------------ storage */
/** Mounted filesystems from `df -B1 --output=source,target,fstype,size,used,avail` text. */
export function parseDf(text) {
    const out = {};
    for (const line of String(text || "").split("\n").slice(1)) {
        const p = line.trim().split(/\s+/);
        if (p.length < 6) continue;
        const [source, target, fstype, size, used, avail] = p;
        out[target] = { source, target, fstype, size: +size, used: +used, avail: +avail };
    }
    return out;
}

/**
 * Drives as [{id, name, label, model, path, fstype, size, used, avail, pct, mount, role, roleLabel, usb, hue}].
 * role: "apps" (/srv), "media" (/mnt/media/<name>), "mounted" (somewhere else), "free" (not used by Quorate).
 */
export function drivesOf(status, df = null) {
    const s = mods(status).storage || {};
    const disks = arr(s.disks || s.drives);
    const media = arr(s.media);
    const out = disks.map((d, i) => {
        const mounts = arr(d.mountpoints).concat(d.mount ? [d.mount] : []).filter(Boolean);
        const asMedia = media.find((x) => x.uuid && x.uuid === d.uuid);
        let mount = mounts[0] || "";
        let role = "free";
        if ((s.apps_disk && d.uuid === s.apps_disk) || mounts.includes("/srv")) { role = "apps"; mount = "/srv"; }
        else if (asMedia) { role = "media"; mount = `/mnt/media/${asMedia.name}`; }
        else if (mounts.some((x) => x.startsWith("/mnt/media/"))) { role = "media"; mount = mounts.find((x) => x.startsWith("/mnt/media/")); }
        else if (mounts.length) role = "mounted";
        const usage = (df && mount && df[mount]) || null;
        const size = num(usage?.size) ?? num(d.size);
        const used = num(usage?.used) ?? num(d.used);
        const avail = num(usage?.avail) ?? (size !== null && used !== null ? size - used : null);
        const name = role === "media" ? mount.split("/").pop() : role === "apps" ? "apps" : (d.name || d.label || String(d.path || "").split("/").pop() || `drive ${i + 1}`);
        const roleLabel = { apps: "Apps and their settings", media: "Media", mounted: `Mounted at ${mount}`, free: "Not used yet" }[role];
        return { id: d.uuid || d.path || d.name || String(i), name, label: d.label || d.name || "", model: d.model || "",
                 path: d.path || "", uuid: d.uuid || "", fstype: String(d.fstype || "").toLowerCase(), size, used, avail,
                 pct: size && used !== null ? Math.max(0, Math.min(1, used / size)) : null, mount, role, roleLabel,
                 usb: !!d.usb, mounted: !!usage || mounts.length > 0 || !!d.mount };
    });
    const order = { apps: 0, media: 1, mounted: 2, free: 3 };
    return out.sort((a, b) => order[a.role] - order[b.role] || String(a.name).localeCompare(b.name));
}

export function storageTotals(drives) {
    // the drives Quorate looks after (apps, media); a stick mounted elsewhere only when there is nothing else
    let used = drives.filter((d) => (d.role === "apps" || d.role === "media") && d.size && d.used !== null);
    if (!used.length) used = drives.filter((d) => d.role === "mounted" && d.size && d.used !== null);
    const size = used.reduce((n, d) => n + d.size, 0);
    const u = used.reduce((n, d) => n + d.used, 0);
    return { size, used: u, free: size - u, pct: size ? u / size : null, count: used.length };
}

/** "9.8 TB" -> ["9.8", "TB"] for big-number displays. */
export function splitBytes(n) {
    const t = formatBytes(n);
    const i = t.lastIndexOf(" ");
    return i > 0 ? [t.slice(0, i), t.slice(i + 1)] : [t, ""];
}

/** Linux filesystems hold apps and databases; the others (NTFS, exFAT) only media. */
export const LINUX_FS = new Set(["xfs", "ext4", "btrfs"]);
export const FS_LABEL = { ntfs: "NTFS", ntfs3: "NTFS", exfat: "exFAT", vfat: "FAT32", ext4: "ext4", xfs: "XFS", btrfs: "Btrfs" };

/** A media folder name the storage module accepts (it would turn anything else into '-'). */
export function mediaName(text) {
    return String(text || "").toLowerCase().trim().replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 32);
}

/** The file share (module share, consumer) and the DOD file services (module files) as one list. */
export function sharesOf(status) {
    const out = [];
    const share = moduleOf(status, "share");
    if (share) {
        const on = enabledOf(status, "share");
        out.push({ id: "share", module: "share", name: "media", protocol: "SMB", path: share.path || "",
                   user: share.user || "", on: on !== false && (share.running || on === true),
                   running: !!share.running, enabled: on, about: "The media drives, for Windows and Mac computers" });
    }
    const files = moduleOf(status, "files");
    for (const f of arr(files?.shares).filter((x) => x && typeof x === "object")) {
        out.push({ id: `files-${f.name}`, module: "files", name: f.name, protocol: f.protocol || "SMB", path: f.path || f.unc || "",
                   user: f.access || f.group || "", on: f.state ? stateWord(f.state) === "running" : true,
                   running: f.state ? stateWord(f.state) === "running" : true, enabled: true, about: f.about || f.description || "" });
    }
    return out;
}

/* ------------------------------------------------------------------------------------------------ machine */
const PROFILES = { "amd-halo": "AMD Ryzen AI Max", "nvidia-gb10": "NVIDIA GB10", nvidia: "NVIDIA graphics", amd: "AMD graphics", cpu: "CPU only" };

export function machineOf(status) {
    const hw = status?.hardware || mods(status).gpu?.hardware || {};
    const all = arr(hw.gpus).filter(Boolean);
    const real = all.filter((g) => typeof g === "string" || g.vendor !== "intel");      // an iGPU next to a real GPU does no AI
    const gpus = [...new Set((real.length ? real : all).map((g) => gpuName(g, hw)).filter(Boolean))];
    return {
        machine: hw.machine || hw.cpu_model || "", cpu: hw.cpu_model || hw.machine || "", profile: hw.profile || "",
        profileLabel: PROFILES[hw.profile] || hw.profile || "", gpus, gfx: hw.gfx || "", npu: !!hw.npu,
        npuName: hw.npu_name || (hw.npu ? (hw.profile === "amd-halo" ? "XDNA 2" : "NPU") : ""),
        memory: nominalGb(hw.memory_gb) || num(hw.memory_gb), unified: !!hw.unified_memory, gpuMemory: num(hw.gpu_memory_gb),
        arch: status?.arch || hw.arch || "", os: status?.os || mods(status).system?.os || "",
        kernel: mods(status).gpu?.ready?.amd?.kernel || "", cores: num(hw.cores || hw.cpu_cores),
    };
}

/** Graphics/NPU driver readiness from the gpu module as [{id, title, items: [[label, ok, hint]], action}]. */
export function driversOf(status) {
    const g = mods(status).gpu || {};
    const ready = g.ready || {};
    const out = [];
    if (ready.amd) {
        const a = ready.amd;
        out.push({ id: "amd", title: "AMD graphics", subtitle: [a.gfx, a.kernel && `kernel ${a.kernel}`].filter(Boolean).join(" · "),
                   items: [["amdgpu driver", !!a.amdgpu], ["Compute (/dev/kfd)", !!a.kfd],
                           ["Render nodes", arr(a.render_nodes).length > 0, arr(a.render_nodes).join(", ")],
                           ["ROCm", !!a.rocm, a.rocm ? "" : "comes with the AI stack"]] });
    }
    if (ready.nvidia) {
        const n = ready.nvidia;
        out.push({ id: "nvidia", title: "NVIDIA graphics", subtitle: ready.profile === "nvidia-gb10" ? "Driver comes with the system" : "",
                   items: [["Driver", !!n.driver], ["Container toolkit", !!n.container_toolkit], ["Docker GPU runtime", !!n.docker_runtime]],
                   installable: !!n.installable && !(n.driver && n.container_toolkit && n.docker_runtime) });
    }
    if (ready.npu) {
        const n = ready.npu;
        out.push({ id: "npu", title: `NPU${n.name ? ` (${n.name})` : ""}`, subtitle: "",
                   items: [["Driver (amdxdna)", !!n.driver], ["Device /dev/accel", !!n.device]] });
    }
    if (!out.length && g.gpus) {
        const l = g.gpus;
        if (l.nvidia) out.push({ id: "nvidia", title: "NVIDIA graphics", items: [["Driver", !!l.nvidia_driver]], installable: !l.nvidia_driver });
        else if (l.dri) out.push({ id: "dri", title: "Graphics", items: [["/dev/dri for transcoding", true]] });
    }
    return { cards: out, secureBoot: !!g.secure_boot };
}

/* ------------------------------------------------------------------------------------------------ modules */
export const UPDATE_MODES = {
    security: "Security updates install by themselves", all: "All updates install by themselves",
    download: "Updates are downloaded; you install them", off: "Quorate does not look for updates",
};
export const APP_POLICIES = { auto: "Apps update by themselves at 4 AM", notify: "New app versions are only reported", off: "Apps are not checked" };

export function updatesOf(status, summary) {
    const u = moduleOf(status, "updates");
    const pub = summary?.updates || {};
    if (!u && !summary?.updates) return { present: false };
    const pending = num(u?.pending) ?? num(pub.pending);
    const os = u?.os || pub.os || "security";
    const apps = u?.stacks || pub.stacks || null;
    return {
        present: true, pending, security: num(u?.security ?? pub.security), checkedAt: u?.checked_at || pub.checked_at || null,
        os, osLabel: UPDATE_MODES[os] || os, apps, appsLabel: apps ? APP_POLICIES[apps] || apps : "",
        time: u?.time || u?.at || null, timer: u?.timer, restart: !!(u?.reboot_needed || u?.restart_needed || pub.reboot_needed),
        actions: arr(u?.actions), last: u?.last_run || u?.applied_at || null, installing: !!u?.installing,
    };
}

const AI_RUNTIMES = { lemonade: "Lemonade", vllm: "vLLM", "llama.cpp": "llama.cpp", llamacpp: "llama.cpp", ollama: "Ollama", rocm: "ROCm", cuda: "CUDA", vulkan: "Vulkan" };

export function aiOf(status, summary) {
    const a = moduleOf(status, "ai") || summary?.ai || null;
    const packsMod = moduleOf(status, "ai-models");
    if (!a && !packsMod) return { present: false };
    const enabled = enabledOf(status, "ai");
    const models = arr(a?.models).map((x) => (typeof x === "string" ? { name: x } : { ...x, name: x.name || x.id }))
        .filter((x) => x.name);
    const model = a?.model || a?.default_model || (models[0] && models[0].name) || "";
    const state = enabled === false ? "off" : stateWord(a?.state || (model ? "ready" : "unknown"));
    const runtime = a?.runtime || a?.backend || "";
    const packs = packsOf(status);
    return {
        present: true, enabled, state, tone: state === "off" ? "neutral" : stateTone(state),
        label: state === "off" ? "Off" : state === "running" ? "Ready" : stateLabel(state), model, models,
        runtime: AI_RUNTIMES[String(runtime).toLowerCase()] || runtime, endpoint: a?.endpoint || a?.url || "",
        agents: num(a?.agents) ?? (Array.isArray(a?.agents) ? a.agents.length : null), packs,
        newPacks: packs.filter((p) => p.state === "available"),
    };
}

/** AI packs (module ai-models): [{id, name, source, state, models, size, drive}]; USB packs waiting are "available". */
export function packsOf(status) {
    const p = moduleOf(status, "ai-models");
    if (!p) return [];
    const list = [...arr(p.packs), ...arr(p.usb_packs).map((x) => ({ source: "usb", ...x })), ...arr(p.found).map((x) => ({ source: "usb", ...x }))];
    for (const d of arr(p.usb)) for (const x of arr(d.packs)) list.push({ source: "usb", drive: d.label || d.device, ...x });
    const seen = new Set();
    return list.filter((x) => x && (x.id || x.name) && !seen.has(x.id || x.name) && seen.add(x.id || x.name)).map((x) => ({
        id: x.id || slug(x.name), name: x.name || x.id, source: x.source || "usb",
        state: String(x.state || (x.installed ? "installed" : "available")).toLowerCase(),
        models: Array.isArray(x.models) ? x.models.length : num(x.models), size: num(x.size || x.bytes),
        drive: x.drive || x.device || "", verified: x.verified ?? x.signed ?? null,
    }));
}

/** People and devices (modules identity and remote-access), counts when the status carries them. */
export function peopleOf(status) {
    const id = moduleOf(status, "identity");
    const ra = moduleOf(status, "remote-access");
    const count = (v) => (Array.isArray(v) ? v.length : num(v));
    const people = id ? count(id.people ?? id.users ?? id.count) : null;
    let devices = ra ? count(ra.devices ?? ra.device_count) : null;
    const ts = ra?.tailscale || {};
    const remoteOn = enabledOf(status, "remote-access");
    let remote = null;
    if (ra) {
        if (remoteOn === false) remote = { tone: "neutral", label: "Off", detail: "Only on your own network" };
        else if (ts.state === "Running" || ra.state === "connected" || ra.connected) remote = { tone: "success", label: "On", detail: arr(ts.ips)[0] || ts.name || "Connected" };
        else if (ts.state === "NeedsLogin" || ts.state === "NeedsMachineAuth" || ra.state === "needs-login") remote = { tone: "warning", label: "Waiting", detail: "Sign this server in to finish" };
        else remote = { tone: "neutral", label: ts.state && ts.state !== "Unknown" ? ts.state : "Not yet", detail: "Remote access" };
        if (devices === null && arr(ts.peers).length) devices = ts.peers.length;
    }
    return { present: !!(id || ra), identity: !!id, remoteAccess: !!ra, people, devices, remote,
             sso: id ? !!(id.sso ?? id.enabled) : false, groups: count(id?.groups) };
}

export function complianceOf(status, summary) {
    const c = moduleOf(status, "compliance") || summary?.public?.compliance || null;
    if (!c) return { present: false };
    // R1-005: one count for Home and the Compliance page, made by the compliance module (matrix.summary_only):
    // met of all 110 requirements, the organisation's share said beside it, and the same sentence
    const ctl = c.controls || {};
    const met = num(ctl.met ?? c.met);
    const total = num(ctl.total ?? c.total);
    const org = num(ctl.organization ?? ctl.organisation ?? ctl.org ?? c.organization ?? c.organisation);
    const system = num(ctl.system) ?? (total !== null ? total - (org || 0) : null);
    let score = num(ctl.score ?? c.score);
    if (score !== null && score <= 1 && ctl.score === undefined) score *= 100;
    if (score === null && met !== null && total) score = Math.min(100, (met / total) * 100);
    const notMet = num(ctl.not_met);
    const sentence = ctl.sentence || (met !== null && total !== null
        ? `${met} of ${total} requirements met by Quorate${org ? ` (${org} are your organisation's)` : ""}` : "");
    const flag = (k) => {
        const v = c[k];
        if (v === undefined || v === null) return null;
        if (typeof v === "string") return ["enforcing", "on", "enabled", "active", "yes", "true", "ok"].includes(v.toLowerCase());
        return typeof v === "object" ? !!(v.on ?? v.enabled ?? v.ok) : !!v;
    };
    return {
        present: true, met, total, org, system, score, pct: score === null ? null : score / 100, sentence, notMet,
        partial: num(ctl.partial), countedAt: ctl.claims_at || ctl.generated_at || null,
        profile: c.profile || c.scap?.profile || "NIST SP 800-171 (CUI)", checkedAt: c.checked_at || c.last_scan || c.scap?.at || null,
        failing: notMet ?? num(ctl.failing ?? c.failing) ?? (met !== null && system !== null ? Math.max(0, system - met) : null),
        checks: [["FIPS mode", flag("fips")], ["SELinux enforcing", flag("selinux")], ["Audit (auditd)", flag("audit") ?? flag("auditd")],
                 ["USBGuard", flag("usbguard")], ["File integrity (AIDE)", flag("aide")]].filter(([, v]) => v !== null),
        evidence: c.evidence_url || c.report || c.evidence?.url || "", consentText: c.consent_text,
    };
}

export function cipherOf(status, summary) {
    const c = moduleOf(status, "cipher") || summary?.public?.cipher || null;
    if (!c) return { present: false };
    const enabled = enabledOf(status, "cipher");
    const on = enabled !== false && c.state !== "off" && c.enabled !== false;
    const domain = domainOf(status, summary);
    const state = on ? stateWord(c.state || "running") : "off";
    return {
        present: true, on, state, tone: on ? stateTone(state) : "neutral", label: on ? stateLabel(state) : "Off",
        url: c.url || (on && domain ? `https://${c.route || "cipher"}.${domain}` : ""),
        sources: num(c.sources ?? c.capture_sources ?? (Array.isArray(c.devices) ? c.devices.length : c.devices)),
        recording: num(c.recording ?? c.active_captures), today: num(c.recordings_today ?? c.today),
        queue: num(c.queue ?? c.analysis_queue), retention: c.retention_days ? `${c.retention_days} days` : c.retention || "",
        marking: c.marking || c.classification || "",
    };
}

/** Fans: {present, on, channels: [{label, rpm, duty}], cpu, disk, duty}. */
export function fansOf(status) {
    const f = moduleOf(status, "fans");
    if (!f) return { present: false };
    const on = enabledOf(status, "fans");
    const channels = arr(f.channels || f.fans).map((c) => ({ label: c.label || c.name || c.header, chip: c.name || c.chip || "",
        rpm: num(c.rpm), duty: num(c.duty_pct), writable: c.writable !== false }));
    const now = f.now || {};
    return { present: true, on: on === true, channels, cpu: num(now.cpu_c), disk: num(now.disk_c), duty: num(now.duty_pct) };
}

/* ------------------------------------------------------------------------------------------------ health */
/**
 * Everything that needs a look, each with an optional one-click fix:
 * [{id, tone, title, detail, icon, fix: {label, kind: stack|apply|action|jump|navigate|open, ...}}].
 */
export function problemsOf(status, summary, groups = null) {
    const out = [];
    const seen = new Set();
    const add = (p) => { if (!seen.has(p.id)) { seen.add(p.id); out.push(p); } };
    const launcher = groups || launcherOf(status, summary);
    const title = (id) => status?.state?.[id]?.title || mods(status)[id]?.title || id;

    for (const s of arr(summary?.services)) {
        if (!s || s.ok !== false) continue;
        const n = String(s.name || "");
        if (n === "Docker") add({ id: "svc:docker", tone: "danger", icon: "container", title: "Docker is not answering",
            detail: "Every app is down until it is back. Quorate Heal restarts it by itself.",
            fix: { label: "Open Docker in Cockpit", kind: "jump", path: "/system/services#/docker.service" } });
        else if (n === "Apps") continue;          // shown per stack below
        else if (n === "Tailscale") add({ id: "svc:tailscale", tone: "warning", icon: "waypoints", title: "Remote access is not running",
            detail: s.detail ? `Tailscale: ${s.detail}` : "", fix: { label: "Connect again", kind: "action", module: "remote-access", name: "login" } });
        else if (n === "Network") add({ id: "svc:network", tone: "danger", icon: "network", title: "The network gateway does not answer",
            detail: s.detail || "", fix: { label: "Open Networking", kind: "jump", path: "/network" } });
        else if (n === "Drives") add({ id: "svc:drives", tone: "warning", icon: "hard-drive", title: "A drive is not mounted",
            detail: s.detail ? `${s.detail.replace(/^not mounted:/, "Not mounted:")}. Plug it in, then mount it again.` : "",
            fix: { label: "Mount again", kind: "apply", module: "storage" } });
        else if (n === "Disk space") add({ id: "svc:space", tone: "warning", icon: "hard-drive", title: "A disk is nearly full",
            detail: s.detail ? `${s.detail.replace(/^nearly full:/, "Nearly full:")}.` : "", fix: { label: "See storage", kind: "navigate", hash: "#/storage" } });
        else add({ id: `svc:${slug(n)}`, tone: "warning", icon: "heart-pulse", title: `${n} is not running`, detail: s.detail || "",
            fix: s.module ? { label: "Set it up again", kind: "apply", module: s.module } : null });
    }
    for (const g of launcher) {
        if (!g.module || !["stacks", "apps"].includes(g.module)) continue;
        if (!["partial", "stopped", "unhealthy"].includes(g.state)) continue;
        const bad = g.apps.filter((a) => a.state === "unhealthy" || a.state === "stopped");
        const names = bad.map((a) => a.name);
        add({ id: `stack:${g.id}`, tone: g.state === "stopped" ? "warning" : g.state === "unhealthy" ? "danger" : "warning", icon: "boxes",
              title: g.state === "stopped" ? `${g.title} is stopped` : names.length ? `${names.join(", ")} ${names.length === 1 ? "is" : "are"} not well`
                  : `Part of ${g.title} is not running`,
              detail: g.state === "stopped" ? "Its apps do not answer." : `${g.running} of ${g.total} parts of ${g.title} are running.`,
              fix: { label: g.state === "stopped" ? "Start" : "Restart", kind: "stack", stack: g.id, title: g.title } });
    }
    const issues = status?.health && typeof status.health === "object" ? arr(status.health.issues) : [];
    for (const i of issues) {
        const text = typeof i === "string" ? i : i.text || i.message || "";
        const name = text.split(":")[0];
        const app = appsFlat(launcher).find((a) => slug(a.name) === slug(name));
        if (app && seen.has(`stack:${app.stack}`)) continue;
        add({ id: `issue:${slug(text)}`, tone: "warning", icon: "heart-pulse", title: text,
              detail: "", fix: app && app.stack ? { label: "Restart", kind: "stack", stack: app.stack, title: app.group } : null });
    }
    for (const [id, st] of Object.entries(status?.state || {})) {
        if (!st || st.ok !== false || st.enabled === false) continue;
        add({ id: `setup:${id}`, tone: "danger", icon: "wand-sparkles", title: `${st.title || title(id)} did not finish setting up`,
              detail: st.error || "", fix: { label: "Try again", kind: "apply", module: id } });
    }
    const ts = mods(status)["remote-access"]?.tailscale;
    if (ts && enabledOf(status, "remote-access") !== false && /NeedsLogin|NeedsMachineAuth/.test(ts.state || "") && !seen.has("svc:tailscale")) {
        add({ id: "remote:login", tone: "warning", icon: "waypoints", title: "Remote access is waiting for you to sign in",
              detail: "Sign this server in to Tailscale so your devices can reach it from anywhere.",
              fix: { label: "Sign in", kind: "action", module: "remote-access", name: "login" } });
    }
    for (const card of driversOf(status).cards) {
        if (card.id === "nvidia" && card.installable && !card.items[0][1]) {
            add({ id: "gpu:nvidia", tone: "info", icon: "zap", title: "The NVIDIA driver is not installed",
                  detail: "The media and AI apps cannot use the graphics card until it is.", fix: { label: "Install it", kind: "navigate", hash: "#/system/graphics" } });
        }
    }
    for (const d of drivesOf(status)) {
        if (d.role !== "free" && d.pct !== null && d.pct >= 0.9) {
            add({ id: `full:${d.id}`, tone: d.pct >= 0.95 ? "danger" : "warning", icon: "hard-drive", title: `${d.name} is ${Math.round(d.pct * 100)} % full`,
                  detail: `${formatBytes(d.avail)} left on ${d.mount || d.name}.`, fix: { label: "See storage", kind: "navigate", hash: "#/storage" } });
        }
    }
    const ai = aiOf(status, summary);
    if (ai.present && ai.state === "unhealthy") add({ id: "ai:down", tone: "warning", icon: "sparkles", title: "AI is not answering",
        detail: ai.model ? `Model: ${ai.model}` : "", fix: { label: "Open AI", kind: "navigate", hash: "#/ai" } });
    // DOD: fapolicyd (enforce since 26 Nov) refused programs; Compliance lists them with one-click Allow (U6)
    const comp = mods(status).compliance || {};
    const blocked = Array.isArray(comp.blocked) ? comp.blocked : (comp.fapolicyd && Array.isArray(comp.fapolicyd.blocked) ? comp.fapolicyd.blocked : []);
    if (blocked.length) {
        const first = blocked[0];
        const path = typeof first === "string" ? first : (first && (first.path || first.program || first.file)) || "";
        add({ id: `fapolicyd:${blocked.length}:${path}`, tone: "warning", icon: "shield-exclamation-point",
              title: blocked.length === 1 ? "A program was blocked" : `${blocked.length} programs were blocked`,
              detail: `fapolicyd lets only installed programs run${path ? `: ${path.split("/").pop()}${blocked.length > 1 ? " and others" : ""}` : ""}. Allow the ones you know.`,
              fix: { label: "Review", kind: "navigate", hash: "#/compliance/blocked" } });
    }
    const rank = { danger: 0, warning: 1, info: 2, accent: 3, neutral: 4, success: 5 };
    return out.sort((a, b) => rank[a.tone] - rank[b.tone]);
}

/** Overall: {tone, title, detail} for the health band. */
export function overallOf(status, summary, problems) {
    if (status && !status.done) return { tone: "accent", title: "Not set up yet", detail: "Finish setup to start the apps." };
    const worst = problems[0];
    const failing = summary?.health === "failing";
    if (!problems.length && !failing) return { tone: "success", title: "Everything is running", detail: "" };
    const n = problems.length;
    return { tone: failing || worst?.tone === "danger" ? "danger" : "warning",
             title: n === 1 ? "One thing needs a look" : `${n} things need a look`, detail: "" };
}
