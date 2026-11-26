/* The notification center (U4): a bell in the top bar with what needs a look (health problems with their fixes),
 * updates waiting, new AI packs found on a USB drive, finished setups, and anything a page announces with
 * notify() from dash-ui.js. What was read is remembered in this browser (localStorage). */
import { html, useState, useEffect, useRef, useMemo, useCallback } from "./html.js";
import { Icon } from "./icons.js";
import { cx, readStore, writeStore, plural } from "./util.js";
import { problemsOf, updatesOf, aiOf, healOf, parseTime, relTime, sentence } from "./dash-data.js";
import { useFixes, NOTIFY_EVENT, ensureStyles } from "./dash-ui.js";

const READ_KEY = "quorate.notify.read";
const EVENTS_KEY = "quorate.notify.events";
const WEEK = 7 * 86400 * 1000;

const GROUPS = [
    ["attention", "Needs a look"],
    ["news", "Updates and new things"],
    ["activity", "Recent activity"],
];
const TONE_ICON = { danger: "circle-exclamation-point", warning: "triangle-exclamation-point", success: "circle-check", info: "info", accent: "sparkles", neutral: "bell" };

/** Every notification for this status/summary: [{id, group, tone, icon, title, body, at, fix, quiet}]. */
export function collectNotifications(status, summary, { events = [], now = new Date() } = {}) {
    const out = [];
    if (!status) return out;
    for (const p of problemsOf(status, summary)) {
        out.push({ id: `p:${p.id}`, group: "attention", tone: p.tone, icon: p.icon, title: p.title, body: p.detail, fix: p.fix,
                   at: summary?.generated_at || null });
    }
    const u = updatesOf(status, summary);
    if (u.present && u.pending > 0) {
        out.push({ id: `updates:${u.pending}:${u.checkedAt || ""}`, group: "news", tone: "info", icon: "package",
                   title: `${plural(u.pending, "update")} ready for this server`,
                   body: u.os === "security" || u.os === "all" ? `${u.osLabel}.` : "Install them when it suits you.",
                   at: u.checkedAt, fix: { label: "See updates", kind: "navigate", hash: "#/system/updates" } });
    }
    if (u.present && u.restart) {
        out.push({ id: `restart:${u.last || u.checkedAt || ""}`, group: "attention", tone: "warning", icon: "rotate-ccw",
                   title: "Restart to finish the updates", body: "An update (the kernel, for instance) needs a restart.",
                   fix: { label: "Restart…", kind: "navigate", hash: "#/system/power" } });
    }
    const ai = aiOf(status, summary);
    for (const p of ai.present ? ai.newPacks : []) {
        out.push({ id: `pack:${p.id}`, group: "news", tone: "accent", icon: "usb",
                   title: `AI pack found${p.drive ? ` on ${p.drive}` : " on a USB drive"}: ${p.name}`,
                   body: [p.models && plural(p.models, "model"), p.verified === true && "checksums verified"].filter(Boolean).join(" · ") || "Ready to install.",
                   fix: { label: "Install", kind: "navigate", hash: "#/ai" } });
    }
    const applied = Object.entries(status.state || {}).filter(([, s]) => s && s.applied_at)
        .map(([id, s]) => ({ id, ...s, at: parseTime(s.applied_at) })).filter((s) => s.at && now - s.at < WEEK);
    if (applied.length) {
        const last = applied.reduce((a, b) => (b.at > a.at ? b : a));
        const batch = applied.filter((s) => Math.abs(last.at - s.at) < 15 * 60 * 1000);
        const failed = batch.filter((s) => s.ok === false);
        out.push({ id: `apply:${last.at.getTime()}`, group: "activity", tone: failed.length ? "danger" : "success",
                   icon: failed.length ? "circle-x" : "circle-check", at: last.at,
                   title: failed.length ? `Setup finished, ${plural(failed.length, "part")} with a problem` : "Setup finished",
                   body: failed.length ? failed.map((s) => s.title || s.id).join(", ") : `${plural(batch.length, "part")} set up and checked.`,
                   fix: failed.length ? { label: "Open Setup", kind: "navigate", hash: "#/wizard" } : null,
                   quiet: !failed.length && now - last.at > 24 * 3600 * 1000 });
    }
    for (const e of events) {
        if (!e || !e.title || now - (e.at || 0) > WEEK) continue;
        out.push({ id: `e:${e.id || e.at}`, group: e.group || "activity", tone: e.tone || "info", icon: e.icon || TONE_ICON[e.tone] || "bell",
                   title: e.title, body: e.body || "", at: e.at ? new Date(e.at) : null,
                   fix: e.href ? { label: e.action || "Open", kind: e.href.startsWith("#") ? "navigate" : "open", hash: e.href, url: e.href } : null });
    }
    for (const h of healOf(status, 20)) {
        if (!h.at || now - h.at > 24 * 3600 * 1000) continue;
        out.push({ id: `heal:${h.at.getTime()}:${h.text.slice(0, 40)}`, group: "activity", tone: h.tone === "warning" ? "warning" : "neutral",
                   icon: h.icon, title: sentence(h.text), body: "Quorate Heal, by itself", at: h.at, quiet: true });
    }
    return out;
}

function readSet() {
    return new Set(readStore(READ_KEY, []));
}

/** The bell and its panel. Props: ctx (the page context: status, summary, api, navigate, toast, refresh). */
export function NotificationCenter({ ctx }) {
    ensureStyles();
    const [open, setOpen] = useState(false);
    const [summary, setSummary] = useState(ctx.summary || null);
    const [events, setEvents] = useState(() => readStore(EVENTS_KEY, []));
    const [read, setRead] = useState(readSet);
    const known = useRef(null);
    const born = useRef(Date.now());
    const wrap = useRef(null);
    const panel = useRef(null);
    const bell = useRef(null);
    const fixes = useFixes(ctx);

    useEffect(() => {
        let alive = true;
        const pull = () => ctx.api && ctx.api.summary && Promise.resolve(ctx.api.summary()).then((s) => alive && s && setSummary(s)).catch(() => {});
        const t = setInterval(() => { if (!document.hidden) pull(); }, 60000);
        const onEvent = (e) => {
            const d = e.detail || {};
            setEvents((list) => {
                const next = [...list.filter((x) => x.id !== d.id), { ...d, id: d.id || String(d.at) }].slice(-30);
                writeStore(EVENTS_KEY, next);
                return next;
            });
        };
        window.addEventListener(NOTIFY_EVENT, onEvent);
        return () => { alive = false; clearInterval(t); window.removeEventListener(NOTIFY_EVENT, onEvent); };
    }, []);
    useEffect(() => { if (ctx.summary) setSummary(ctx.summary); }, [ctx.summary]);

    const items = useMemo(() => collectNotifications(ctx.status, summary, { events }), [ctx.status, summary, events]);
    const unread = items.filter((i) => !i.quiet && !read.has(i.id));

    // a toast for what arrives while the Control Center is open (not for what was there when it opened)
    useEffect(() => {
        const ids = new Set(items.map((i) => i.id));
        // the first seconds load the status and the summary: what is there then is not news
        if (known.current && ctx.toast && Date.now() - born.current > 8000) {
            for (const i of items) {
                if (known.current.has(i.id) || i.quiet || read.has(i.id) || i.group === "activity") continue;
                ctx.toast({ tone: i.tone === "neutral" ? "info" : i.tone, title: i.title, body: i.body });
            }
        }
        known.current = ids;
    }, [items]);

    const markRead = useCallback((ids) => {
        setRead((prev) => {
            const next = new Set(prev);
            ids.forEach((id) => next.add(id));
            writeStore(READ_KEY, [...next].slice(-300));
            return next;
        });
    }, []);

    const close = useCallback(() => { setOpen(false); if (bell.current) bell.current.focus(); }, []);
    const where = ctx.route ? `${ctx.route.page}/${(ctx.route.rest || []).join("/")}` : "";
    useEffect(() => setOpen(false), [where]);
    useEffect(() => {
        if (!open) return undefined;
        const onDoc = (e) => { if (wrap.current && !wrap.current.contains(e.target) && !(e.target.closest && e.target.closest(".q-overlay"))) setOpen(false); };
        const onKey = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
        document.addEventListener("mousedown", onDoc);
        document.addEventListener("keydown", onKey);
        if (panel.current) panel.current.focus();
        return () => { document.removeEventListener("mousedown", onDoc); document.removeEventListener("keydown", onKey); };
    }, [open]);

    const act = (item) => {
        markRead([item.id]);
        if (item.fix && (item.fix.kind === "navigate" || item.fix.kind === "open")) setOpen(false);
        if (item.fix) fixes.run(item.fix, item.id);
    };
    const n = unread.length;
    const worst = unread.some((i) => i.tone === "danger") ? "danger" : unread.some((i) => i.tone === "warning") ? "warning" : "accent";
    return html`<div class="q-ntf" ref=${wrap}>
      <button type="button" ref=${bell} class=${cx("q-btn q-btn--ghost q-btn--md q-btn--icon-only q-ntf__bell", open && "is-open", n && "has-unread")}
          aria-label=${n ? `Notifications, ${n} unread` : "Notifications"} title="Notifications" aria-haspopup="dialog" aria-expanded=${open ? "true" : "false"}
          onClick=${() => setOpen(!open)}>
        <${Icon} name=${n ? "bell-ring" : "bell"} size=${18}/>
        ${n > 0 && html`<span class=${cx("q-ntf__count", `q-tone--${worst}`)} aria-hidden="true">${n > 9 ? "9+" : n}</span>`}
      </button>
      ${open && html`<div class="q-ntf__panel" role="dialog" aria-label="Notifications" tabindex="-1" ref=${panel}>
        <div class="q-ntf__head">
          <div><p class="q-ntf__title">Notifications</p>
            <p class="q-ntf__sub">${n ? `${plural(n, "new one")}` : "You are all caught up"}</p></div>
          ${n > 0 && html`<button type="button" class="q-btn q-btn--ghost q-btn--sm" onClick=${() => markRead(items.map((i) => i.id))}>
            <${Icon} name="check-check" size=${15}/><span class="q-btn__label">Mark all read</span></button>`}
        </div>
        <div class="q-ntf__scroll">
          ${items.length === 0 ? html`<div class="q-ntf__empty"><span class="q-ntf__emptyicon"><${Icon} name="bell" size=${22}/></span>
              <p class="q-ntf__emptytitle">Nothing new</p><p class="q-muted">Health problems, updates and new AI packs show up here.</p></div>`
            : GROUPS.map(([g, label]) => {
                const list = items.filter((i) => i.group === g);
                if (!list.length) return null;
                return html`<section class="q-ntf__group" key=${g} aria-label=${label}>
                  <p class="q-ntf__grouptitle">${label}</p>
                  <ul class="q-ntf__list">${list.map((i) => html`<li key=${i.id} class=${cx("q-ntf__item", !i.quiet && !read.has(i.id) && "is-unread", i.quiet && "is-quiet")}>
                    <span class=${cx("q-ntf__icon", `q-tone--${i.tone}`)}><${Icon} name=${i.icon || TONE_ICON[i.tone] || "bell"} size=${16}/></span>
                    <div class="q-ntf__text">
                      <p class="q-ntf__itemtitle">${i.title}</p>
                      ${i.body && html`<p class="q-ntf__body">${i.body}</p>`}
                      <div class="q-ntf__meta">
                        ${i.at && html`<time class="q-ntf__time">${relTime(i.at)}</time>`}
                        ${i.fix && html`<button type="button" class="q-ntf__action" disabled=${fixes.busy === i.id} onClick=${() => act(i)}>
                          ${fixes.busy === i.id ? "Working…" : i.fix.label}<${Icon} name="arrow-right" size=${13}/></button>`}
                      </div>
                    </div>
                    ${!i.quiet && !read.has(i.id) && html`<span class="q-ntf__unread" aria-label="unread" role="img"></span>`}
                  </li>`)}</ul>
                </section>`;
            })}
        </div>
        <div class="q-ntf__foot">
          <a href="#/system/heal" class="q-ntf__footlink" onClick=${() => setOpen(false)}><${Icon} name="life-buoy" size=${14}/>Quorate Heal history</a>
          ${summary?.generated_at && html`<span class="q-muted">Checked ${relTime(summary.generated_at)}</span>`}
        </div>
      </div>`}
      ${fixes.dialogs}
    </div>`;
}
