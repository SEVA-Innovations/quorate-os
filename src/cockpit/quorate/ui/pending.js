/* "Keep these settings?" (U6, wave 3). S1's risky changes (a new address, router mode, a VPN, the firewall) undo
 * themselves after about two minutes unless someone confirms them (_safechange.py): status.modules.<id>.pending =
 * {reason, deadline, seconds_left, action: "confirm", revert_action: "revert", module, reach}. Any page or step that
 * applies can show <KeepSettings/>; the shell shows one above every page while a change waits, unless a page or the
 * first-run wizard is showing its own (useKeepOwner). */
import { html, useState, useEffect } from "./html.js";
import { Icon } from "./icons.js";
import { Button } from "./primitives.js";
import { cx } from "./util.js";

/** Every change waiting to be kept: [{module, title, reason, deadline, seconds_left, action, revert_action, reach}]. */
export function pendingChanges(status) {
    const out = [];
    const seen = new Set();
    const mods = (status && status.modules) || {};
    for (const [id, st] of Object.entries(mods)) {
        if (!st || typeof st !== "object") continue;
        // only S1's safe-change records ({reason, deadline, action}); other modules use `pending` for other lists
        const list = [...(Array.isArray(st.pendings) ? st.pendings : []), st.pending]
            .filter((p) => p && typeof p === "object" && !Array.isArray(p) && ("deadline" in p || "seconds_left" in p || p.action === "confirm"));
        for (const p of list) {
            const module = p.module || id;
            if (seen.has(module)) continue;
            seen.add(module);
            out.push({ module, title: p.title || module, reason: p.reason || "", deadline: p.deadline || 0,
                       seconds_left: Math.max(0, Number(p.seconds_left) || 0), action: p.action || "confirm",
                       revert_action: p.revert_action || "revert", reach: p.reach || [] });
        }
    }
    return out.sort((a, b) => a.seconds_left - b.seconds_left);
}

/* who shows the card right now (the shell steps back while a page or the wizard shows its own) */
let owners = 0;
const listeners = new Set();
const tell = () => listeners.forEach((fn) => fn(owners));

/** A component that shows its own "Keep these settings?" calls this while it is mounted. */
export function useKeepOwner(active = true) {
    useEffect(() => {
        if (!active) return undefined;
        owners += 1;
        tell();
        return () => { owners -= 1; tell(); };
    }, [active]);
}

/** True while some page or step shows its own card. */
export function useKeepOwned() {
    const [n, setN] = useState(owners);
    useEffect(() => {
        listeners.add(setN);
        setN(owners);
        return () => listeners.delete(setN);
    }, []);
    return n > 0;
}

const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;
const NAMES = { network: "Network", firewall: "Firewall", "remote-access": "Remote access" };

/**
 * <KeepSettings api pendings onDone toast compact/>: a countdown and Keep / Undo now. Keep runs `action <module>
 * confirm` for every waiting change (network first: its confirm also keeps a firewall change made with it).
 * onDone(kept: boolean) after the last call.
 */
export function KeepSettings({ api, pendings, onDone, onExpired, toast, compact = false, owner = true }) {
    useKeepOwner(owner);
    const first = pendings[0] || { seconds_left: 0 };
    const [left, setLeft] = useState(first.seconds_left);
    const [busy, setBusy] = useState("");
    const [error, setError] = useState("");
    useEffect(() => {
        const end = Date.now() + first.seconds_left * 1000;
        setLeft(first.seconds_left);
        let told = false;
        const t = setInterval(() => {
            const l = Math.max(0, (end - Date.now()) / 1000);
            setLeft(l);
            if (l <= 0 && !told) { told = true; if (onExpired) setTimeout(onExpired, 1500); }
        }, 1000);
        return () => clearInterval(t);
    }, [first.module, first.deadline]);
    if (!pendings.length) return null;
    const run = async (keep) => {
        setBusy(keep ? "keep" : "undo");
        setError("");
        const order = pendings.slice().sort((a, b) => (a.module === "network" ? -1 : b.module === "network" ? 1 : 0));
        let message = "";
        try {
            for (const p of order) {
                const r = (await api.action(p.module, keep ? p.action : p.revert_action, {})) || {};
                if (r.ok === false) throw new Error(r.message || "It did not work.");
                message = r.message || message;
            }
            if (toast) toast({ tone: keep ? "success" : "info", title: keep ? "Settings kept" : "Old settings back", body: message || undefined });
            setBusy("");
            if (onDone) onDone(keep);
        } catch (e) {
            setBusy("");
            setError((e && e.message) || String(e));
        }
    };
    const pct = first.seconds_left ? left / Math.max(first.seconds_left, 1) : 0;
    const reach = pendings.flatMap((p) => p.reach || [])[0];
    const what = pendings.map((p) => p.reason || `${NAMES[p.module] || p.title} settings changed`).filter(Boolean);
    return html`<section class=${cx("q-keep", compact && "q-keep--compact")} role="alertdialog" aria-labelledby="q-keep-t" aria-describedby="q-keep-d">
      <div class="q-keep__ring" aria-hidden="true" ref=${(el) => el && el.style.setProperty("--q-keep-left", `${pct * 360}deg`)}>
        <span class="q-num">${mmss(left)}</span></div>
      <div class="q-keep__text">
        <p class="q-eyebrow">Waiting for you</p>
        <h2 class="q-keep__title" id="q-keep-t">Keep these settings?</h2>
        <div id="q-keep-d">
          ${what.length > 1 ? html`<ul class="q-keep__list">${what.map((w) => html`<li key=${w}>${w}</li>`)}</ul>`
              : html`<p class="q-keep__body">${what[0]}.</p>`}
          <p class="q-keep__body">If this page still reaches the server, press <b>Keep</b>. If nobody does, the old settings come
            back by themselves in ${mmss(left)}, so you cannot get locked out.</p>
          ${reach && html`<p class="q-keep__body">From another address: <a class="q-link q-mono" href=${reach}>${String(reach).replace(/\/cockpit.*$/, "")}</a></p>`}
          ${error && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${error}</p>`}
        </div>
      </div>
      <div class="q-keep__actions">
        <${Button} variant="primary" icon="check" loading=${busy === "keep"} disabled=${!!busy} onClick=${() => run(true)}>Keep</${Button}>
        <${Button} variant="ghost" icon="rotate-ccw" loading=${busy === "undo"} disabled=${!!busy} onClick=${() => run(false)}>Undo now</${Button}>
      </div>
    </section>`;
}
