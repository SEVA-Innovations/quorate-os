/* Helpers that read `quorate-setup status` (and /run/quorate/summary.json) the same way on every page. They are
 * forgiving: a module that is missing or older simply gives less, never an error. */
import { classificationLevel } from "./dod.js";

export function hostnameOf(status, summary) {
    return (status && (status.hostname || status.modules?.system?.hostname)) || summary?.hostname ||
        (typeof window !== "undefined" ? window.location.hostname : "") || "Quorate";
}

export function classificationOf(status, summary) {
    return classificationLevel(status?.classification || status?.modules?.compliance?.classification ||
        summary?.classification);
}

/** Every app the server runs, as [{id, name, url, about, icon, group, state}] (stacks module + any module's apps). */
export function appsOf(status) {
    const out = [];
    const mods = status?.modules || {};
    const stacks = mods.stacks?.stacks || mods.apps?.stacks || [];
    const list = Array.isArray(stacks) ? stacks : Object.entries(stacks).map(([id, s]) => ({ id, ...s }));
    for (const s of list) {
        for (const svc of s.services || []) {
            out.push({ id: `${s.id}-${svc.name}`, name: svc.name, url: svc.url, about: svc.about, icon: svc.icon,
                       group: s.title || s.group, state: svc.state || s.state, stack: s.id });
        }
    }
    for (const [id, m] of Object.entries(mods)) {
        if (id === "stacks" || id === "apps" || !m || !Array.isArray(m.links)) continue;
        for (const l of m.links) out.push({ id: `${id}-${l.name}`, group: m.title || id, ...l });
    }
    return out;
}

/** Overall health as {tone, label, detail, issues}. */
export function healthOf(status, summary) {
    if (status && !status.done) return { tone: "accent", label: "Not set up yet" };
    const h = status?.health ?? summary?.health;
    const word = typeof h === "string" ? h : h?.state;
    const issues = (typeof h === "object" && h?.issues) || [];
    const map = {
        ok: ["success", "Healthy"], healthy: ["success", "Healthy"], good: ["success", "Healthy"],
        degraded: ["warning", "Needs a look"], warning: ["warning", "Needs a look"],
        bad: ["danger", "Problem"], down: ["danger", "Problem"], failed: ["danger", "Problem"],
    };
    if (word && map[word]) {
        const [tone, label] = map[word];
        const n = Array.isArray(issues) ? issues.length : Number(issues) || 0;
        return { tone, label: n && tone !== "success" ? `${n} ${n === 1 ? "issue" : "issues"}` : label, detail: typeof h === "object" ? h.detail : undefined, issues };
    }
    if (!status) return null;
    const apps = appsOf(status);
    const bad = apps.filter((a) => a.state && !["running", "healthy", "ok"].includes(a.state));
    if (bad.length) return { tone: "warning", label: `${bad.length} ${bad.length === 1 ? "issue" : "issues"}`, issues: bad.map((a) => `${a.name}: ${a.state}`) };
    return { tone: "success", label: "Healthy" };
}

/** Short edition label for the top bar: "Server", "Desktop", "DOD Server", "DOD Desktop". */
export function editionShort(edition) {
    return ({ "consumer-server": "Server", "consumer-desktop": "Desktop", "dod-server": "DOD Server",
              "dod-desktop": "DOD Desktop" })[edition] || "";
}

export function healLogOf(status) {
    return status?.heal_log || status?.modules?.system?.heal_log || [];
}
