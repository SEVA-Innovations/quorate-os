/* Small helpers shared by the components. */

/** Join class names, skipping falsy ones: cx("a", on && "b") */
export function cx(...parts) {
    return parts.flat().filter(Boolean).join(" ");
}

let counter = 0;
/** A document-unique id for aria-* wiring. */
export function uid(prefix = "q") {
    counter += 1;
    return `${prefix}-${counter}`;
}

/** 14000000000000 -> "14 TB" (decimal units, like disk labels). */
export function formatBytes(bytes, digits) {
    if (bytes === null || bytes === undefined || Number.isNaN(Number(bytes))) return "";
    const units = ["B", "KB", "MB", "GB", "TB", "PB"];
    let n = Number(bytes);
    let i = 0;
    while (n >= 1000 && i < units.length - 1) { n /= 1000; i += 1; }
    const d = digits ?? (n < 10 && i ? 1 : 0);
    return `${n.toFixed(d)} ${units[i]}`;
}

export function plural(n, one, many) {
    return `${n} ${n === 1 ? one : (many || `${one}s`)}`;
}

export function reducedMotion() {
    try {
        return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    } catch (e) {
        return false;
    }
}

/** Read a dotted path from an object: get({a: {b: 1}}, "a.b") -> 1 */
export function get(obj, path) {
    if (!path) return undefined;
    return String(path).split(".").reduce((o, k) => (o === null || o === undefined ? undefined : o[k]), obj);
}

export function store(kind = "local") {
    try {
        return kind === "session" ? window.sessionStorage : window.localStorage;
    } catch (e) {
        return null;
    }
}

export function readStore(key, fallback, kind) {
    const s = store(kind);
    if (!s) return fallback;
    try {
        const v = s.getItem(key);
        return v === null ? fallback : JSON.parse(v);
    } catch (e) {
        return fallback;
    }
}

export function writeStore(key, value, kind) {
    const s = store(kind);
    if (!s) return;
    try {
        if (value === undefined) s.removeItem(key);
        else s.setItem(key, JSON.stringify(value));
    } catch (e) { /* private mode or full: the UI works without it */ }
}

/** Copy text; resolves true when it worked. */
export async function copyText(text) {
    try {
        await navigator.clipboard.writeText(text);
        return true;
    } catch (e) {
        try {
            const ta = document.createElement("textarea");
            ta.value = text;
            ta.setAttribute("readonly", "");
            ta.className = "q-visually-hidden";
            document.body.appendChild(ta);
            ta.select();
            const ok = document.execCommand && document.execCommand("copy");
            ta.remove();
            return !!ok;
        } catch (e2) {
            return false;
        }
    }
}

export function greeting(date = new Date()) {
    const h = date.getHours();
    if (h < 5) return "Good evening";
    if (h < 12) return "Good morning";
    if (h < 18) return "Good afternoon";
    return "Good evening";
}

/** A GPU's name as people know it. lspci gives "Strix Halo [Radeon Graphics / Radeon 8050S Graphics / Radeon 8060S
 * Graphics]" or "AD104 [GeForce RTX 4070]": take the bracketed marketing name, the one the CPU name mentions
 * ("... w/ Radeon 8060S") when there are several. */
export function gpuName(gpu, hw = {}) {
    const raw = String((gpu && (typeof gpu === "string" ? gpu : gpu.name)) || "").trim();
    if (!raw) return "";
    const m = raw.match(/\[([^\]]+)\]\s*$/);
    let name = raw;
    if (m) {
        const parts = m[1].split("/").map((s) => s.trim().replace(/\s+Graphics$/, "")).filter(Boolean);
        const cpuWith = String(hw.cpu_model || "").match(/w\/\s*(.+)$/i);
        name = (cpuWith && parts.find((p) => p.toLowerCase() === cpuWith[1].trim().toLowerCase()))
            || parts.filter((p) => /\d/.test(p)).pop() || parts[parts.length - 1] || raw;
    }
    // a part pci.ids does not name yet (Gorgon Halo's GPU is "Device [1002:1590]"): the CPU's own name for it
    if (!name || /^Device\b/i.test(name)) {
        const cpuWith = String(hw.cpu_model || "").match(/w\/\s*(.+)$/i);
        const vendor = typeof gpu === "object" ? gpu.vendor : "";
        name = cpuWith ? cpuWith[1].trim() : vendor === "amd" ? "AMD graphics" : vendor === "nvidia" ? "NVIDIA graphics" : "Graphics";
    }
    name = name.replace(/^NVIDIA\s+(?=GeForce|RTX|Quadro)/i, "");
    if (/^GB10$/i.test(name)) name = "NVIDIA GB10";
    return name;
}

/** Memory as sold: the kernel sees a little less than is fitted (firmware, carve-outs), so 125 GB is a 128 GB machine. */
export function nominalGb(gb) {
    const n = Number(gb);
    if (!Number.isFinite(n) || n <= 0) return null;
    const sizes = [4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256, 384, 512, 768, 1024];
    const hit = sizes.find((s) => s >= n - 0.5 && s - n <= s * 0.08);
    return hit || Math.round(n);
}
