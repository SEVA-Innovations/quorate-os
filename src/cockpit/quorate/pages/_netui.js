/* Shared parts of S1's pages (network.js, devices.js). The file name starts with "_" so the shell does not list it
 * as a page. Styles: pages/network.css (a stylesheet link is allowed by Cockpit's CSP; inline styles are not). */
import { html, useState, useEffect, Button, Notice, Icon, cx } from "../ui/index.js";

let styled = false;
/** Load pages/network.css once. */
export function useNetStyle() {
    if (styled || typeof document === "undefined") return;
    styled = true;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = new URL("./network.css", import.meta.url).href;
    link.dataset.quorate = "network";
    document.head.appendChild(link);
}

export const KIND_ICON = { phone: "smartphone", laptop: "laptop", tv: "tv", server: "server", other: "circle-dot" };
export const KIND_LABEL = { phone: "Phone", laptop: "Laptop", tv: "TV", server: "Server", other: "Other" };
export const VIA = {
    tailscale: { label: "Tailscale", tone: "accent", icon: "waypoints" },
    headscale: { label: "Headscale", tone: "accent", icon: "server" },
    ipsec: { label: "IPsec · FIPS", tone: "success", icon: "shield-check" },
    lan: { label: "Home network", tone: "neutral", icon: "house-wifi" },
};

/** "3 min ago", "yesterday", "12 Nov" for an ISO time. */
export function ago(iso, now = Date.now()) {
    if (!iso) return "";
    const t = Date.parse(iso);
    if (Number.isNaN(t)) return "";
    const s = Math.max(0, Math.round((now - t) / 1000));
    if (s < 90) return "just now";
    if (s < 3600) return `${Math.round(s / 60)} min ago`;
    if (s < 86400) return `${Math.round(s / 3600)} h ago`;
    if (s < 2 * 86400) return "yesterday";
    if (s < 14 * 86400) return `${Math.round(s / 86400)} days ago`;
    return new Date(t).toLocaleDateString("en-US", { day: "numeric", month: "short" });
}

/** "in 23 h", "in 12 min" for a future ISO time. */
export function until(iso, now = Date.now()) {
    const t = Date.parse(iso || "");
    if (Number.isNaN(t)) return "";
    const s = Math.round((t - now) / 1000);
    if (s <= 0) return "expired";
    if (s < 3600) return `in ${Math.max(1, Math.round(s / 60))} min`;
    if (s < 2 * 86400) return `in ${Math.round(s / 3600)} h`;
    return `in ${Math.round(s / 86400)} days`;
}

export function mmss(seconds) {
    const s = Math.max(0, Math.round(seconds));
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

/**
 * A change that waits for "Keep" (network or firewall): a countdown, Keep and Undo now.
 * pending: {module, reason, deadline, seconds_left}. onDone() re-reads the status.
 */
export function PendingChange({ ctx, pending, onDone }) {
    const [left, setLeft] = useState(pending.seconds_left ?? 0);
    const [busy, setBusy] = useState("");
    useEffect(() => {
        const end = Date.now() + (pending.seconds_left ?? 0) * 1000;
        const t = setInterval(() => setLeft(Math.max(0, (end - Date.now()) / 1000)), 1000);
        return () => clearInterval(t);
    }, [pending.deadline]);
    const run = async (name) => {
        setBusy(name);
        try {
            const out = await ctx.api.action(pending.module || "network", name, {});
            ctx.toast && ctx.toast({ title: name === "confirm" ? "Kept" : "Undone", body: out.message,
                tone: name === "confirm" ? "success" : "info" });
        } catch (e) {
            ctx.toast && ctx.toast({ title: "That did not work", body: String(e.message || e), tone: "danger" });
        } finally {
            setBusy("");
            onDone && onDone();
        }
    };
    const pct = pending.seconds_left ? left / Math.max(pending.seconds_left, 1) : 0;
    return html`<section class="q-net-pending" role="alertdialog" aria-labelledby="net-pending-t">
      <div class="q-net-pending__ring" aria-hidden="true" ref=${(el) => el && el.style.setProperty("--q-net-left", `${pct * 360}deg`)}>
        <span class="q-num">${mmss(left)}</span></div>
      <div class="q-net-pending__text">
        <p class="q-eyebrow">Waiting for you</p>
        <h2 class="q-net-pending__title" id="net-pending-t">Keep these settings?</h2>
        <p class="q-net-pending__body">${pending.reason}. If this page still reaches the server, press Keep. If
          nobody does, the old settings come back by themselves in ${mmss(left)}.</p>
        ${(pending.reach || []).length > 0 && html`<p class="q-net-pending__body">From another address:
          <a class="q-link q-mono" href=${pending.reach[0]}>${pending.reach[0].replace(/\/cockpit.*$/, "")}</a></p>`}
      </div>
      <div class="q-net-pending__actions">
        <${Button} variant="primary" icon="check" loading=${busy === "confirm"} onClick=${() => run("confirm")}>Keep</${Button}>
        <${Button} variant="ghost" icon="rotate-ccw" loading=${busy === "revert"} onClick=${() => run("revert")}>Undo now</${Button}>
      </div>
    </section>`;
}

/** A row of small chips (services, ports, addresses). */
export function Chips({ items, mono = false, empty = "none" }) {
    if (!items || !items.length) return html`<span class="q-muted">${empty}</span>`;
    return html`<span class="q-net-chips">${items.map((i) => html`<span key=${i} class=${cx("q-net-chip", mono && "q-mono")}>${i}</span>`)}</span>`;
}

/** An icon in a soft tinted square. */
export function IconTile({ icon, tone = "accent", size = 20 }) {
    return html`<span class=${cx("q-net-icon", `q-tone--${tone}`)}><${Icon} name=${icon} size=${size}/></span>`;
}

/** Download a root-owned file through Cockpit (an IPsec profile). Cockpit's own file channel, administrative
 * access; api.js has no file reader yet (requested from U1). */
export async function downloadFile(path, name) {
    const cp = typeof window !== "undefined" ? window.cockpit : null;
    if (!cp || !cp.file) throw new Error("Cockpit cannot read files here.");
    const f = cp.file(path, { binary: true, superuser: "require" });
    try {
        const data = await f.read();
        if (data === null || data === undefined) throw new Error("The file is not there any more.");
        const blob = new Blob([data], { type: "application/octet-stream" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = name;
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 2000);
    } finally {
        if (f.close) f.close();
    }
}

export function SectionNote({ tone = "info", title, children }) {
    return html`<${Notice} tone=${tone} title=${title} class="q-net-note">${children}</${Notice}>`;
}
