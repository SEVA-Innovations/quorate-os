/* Dashboard components (U4): gauges, sparklines, segmented bars, one-click fixes and the "apply one module" dialog
 * used by Home, System, Storage and the notification center. Styles live in ui/dashboard.css (loaded once from here,
 * so U1's index.html stays as it is). */
import { html, useState, useRef, useEffect } from "./html.js";
import { Icon } from "./icons.js";
import "./icons-dash.js";
import { Button, Badge } from "./primitives.js";
import { Modal } from "./overlay.js";
import { ProgressLog } from "./progress.js";
import { QR } from "./qr.js";
import { cx } from "./util.js";
import { hostOf } from "./host.js";

/* ------------------------------------------------------------------------------------------------ styles */
export function ensureStyles() {
    if (typeof document === "undefined" || !document.head) return;
    if (document.querySelector('link[data-quorate="dashboard"]')) return;
    const link = document.createElement("link");
    link.rel = "stylesheet";
    link.href = new URL("./dashboard.css", import.meta.url).href;
    link.dataset.quorate = "dashboard";
    document.head.appendChild(link);
}
ensureStyles();

/* ------------------------------------------------------------------------------------------------ events */
export { NOTIFY_EVENT, notify } from "./events.js";

/* ------------------------------------------------------------------------------------------------ visuals */
const setVar = (name, value) => (el) => el && el.style.setProperty(name, value);

/** A ring gauge: <Ring value=${0.42} size=${88} tone="accent" label="CPU">42 %</Ring> */
export function Ring({ value, size = 84, stroke = 8, tone = "accent", label, children, class: klass }) {
    const r = (size - stroke) / 2;
    const c = 2 * Math.PI * r;
    const v = typeof value === "number" && !Number.isNaN(value) ? Math.max(0, Math.min(1, value)) : null;
    return html`<div class=${cx("q-ring", `q-tone--${tone}`, v === null && "is-empty", klass)} ref=${setVar("--q-ring-size", `${size}px`)}
        role=${label ? "meter" : undefined} aria-label=${label} aria-valuemin=${label ? 0 : undefined} aria-valuemax=${label ? 100 : undefined}
        aria-valuenow=${label && v !== null ? Math.round(v * 100) : undefined}>
      <svg width=${size} height=${size} viewBox=${`0 0 ${size} ${size}`} aria-hidden="true">
        <circle class="q-ring__track" cx=${size / 2} cy=${size / 2} r=${r} stroke-width=${stroke} fill="none"/>
        ${v !== null && html`<circle class="q-ring__value" cx=${size / 2} cy=${size / 2} r=${r} stroke-width=${stroke} fill="none"
            stroke-linecap="round" stroke-dasharray=${`${Math.max(0.001, v * c)} ${c}`} transform=${`rotate(-90 ${size / 2} ${size / 2})`}/>`}
      </svg>
      <div class="q-ring__inner">${children}</div>
    </div>`;
}

/** A small line chart of recent values (0..1): <Sparkline values=${[0.1, 0.3]} tone="accent"/> */
export function Sparkline({ values = [], width = 120, height = 32, tone = "accent", max = 1, class: klass }) {
    const pts = values.slice(-40);
    if (pts.length < 2) return html`<svg class=${cx("q-spark", `q-tone--${tone}`, klass)} width=${width} height=${height} aria-hidden="true"></svg>`;
    const step = width / (pts.length - 1);
    const y = (v) => height - 2 - (Math.max(0, Math.min(max, v)) / max) * (height - 4);
    const line = pts.map((v, i) => `${(i * step).toFixed(1)},${y(v).toFixed(1)}`).join(" ");
    return html`<svg class=${cx("q-spark", `q-tone--${tone}`, klass)} width=${width} height=${height} viewBox=${`0 0 ${width} ${height}`}
        preserveAspectRatio="none" aria-hidden="true">
      <polygon class="q-spark__area" points=${`0,${height} ${line} ${width},${height}`}/>
      <polyline class="q-spark__line" points=${line} fill="none"/>
    </svg>`;
}

/** A bar split in parts: <SegBar parts=${[{value, label, hue}]} total=${n}/> */
export function SegBar({ parts = [], total, label = "Usage", class: klass }) {
    const sum = total || parts.reduce((n, p) => n + (p.value || 0), 0) || 1;
    return html`<div class=${cx("q-segbar", klass)} role="img" aria-label=${label}>
      ${parts.filter((p) => p.value > 0).map((p, i) => html`<span key=${i} class=${cx("q-segbar__part", p.tone && `q-tone--${p.tone}`)}
          title=${p.label} ref=${(el) => { if (el) { el.style.setProperty("--q-w", `${(p.value / sum) * 100}%`); if (p.hue !== undefined) el.style.setProperty("--q-hue", p.hue); } }}></span>`)}
    </div>`;
}

/** A thin meter with a tone that turns warning/danger as it fills: <Meter value=${0.8}/> */
export function Meter({ value, tone, label, class: klass }) {
    const v = typeof value === "number" ? Math.max(0, Math.min(1, value)) : 0;
    const t = tone || (v >= 0.95 ? "danger" : v >= 0.85 ? "warning" : "accent");
    return html`<div class=${cx("q-dmeter", `q-tone--${t}`, klass)} role="meter" aria-label=${label || "Used"} aria-valuemin="0"
        aria-valuemax="100" aria-valuenow=${Math.round(v * 100)}>
      <span class="q-dmeter__fill" ref=${setVar("--q-fill", `${v * 100}%`)}></span></div>`;
}

export function Dot({ tone = "success", pulse = false, label }) {
    return html`<span class=${cx("q-dot", `q-tone--${tone}`, pulse && "q-dot--pulse")} role=${label ? "img" : undefined}
        aria-label=${label} aria-hidden=${label ? undefined : "true"}></span>`;
}

/** Card heading row used across the dashboard: icon chip, title, subtitle, right side. */
export function DHead({ icon, tone = "accent", title, subtitle, right, level = 2, id }) {
    const H = `h${level}`;
    return html`<div class="q-dhead">
      ${icon && html`<span class=${cx("q-dhead__icon", `q-tone--${tone}`)}><${Icon} name=${icon} size=${17}/></span>`}
      <div class="q-dhead__titles"><${H} class="q-dhead__title" id=${id}>${title}</${H}>
        ${subtitle && html`<p class="q-dhead__sub">${subtitle}</p>`}</div>
      ${right && html`<div class="q-dhead__right">${right}</div>`}
    </div>`;
}

/** A check-list row: <Check ok label="amdgpu driver" hint="..."/> */
export function Check({ ok, label, hint }) {
    return html`<li class=${cx("q-check", ok ? "is-ok" : "is-missing")}>
      <span class="q-check__icon"><${Icon} name=${ok ? "check" : "x"} size=${13} stroke=${2.6}/></span>
      <span class="q-check__label">${label}</span>
      ${hint && html`<span class="q-check__hint">${hint}</span>`}
      <span class="q-visually-hidden">${ok ? "ready" : "missing"}</span>
    </li>`;
}

/** A button that opens one of Cockpit's own pages (cockpit.jump). */
export function CockpitLink({ ctx, path, icon = "external-link", children, variant = "ghost", size = "sm" }) {
    return html`<${Button} variant=${variant} size=${size} icon=${icon} onClick=${() => hostOf(ctx).jump(path)}>${children}</${Button}>`;
}

/* ------------------------------------------------------------------------------------------------ fixes */
/**
 * The dialogs a fix may need (apply progress, an action's result). const fixes = useFixes(ctx);
 * fixes.run(fix) runs it; render fixes.dialogs somewhere in the page.
 *   fix.kind: "stack" (quorate-setup stack up <id>), "apply" (apply --only <module> with `choices`), "action"
 *   (quorate-setup action <module> <name>), "jump" (a Cockpit page), "navigate" (#/page), "open" (url)
 */
export function useFixes(ctx) {
    const [job, setJob] = useState(null);      // {title, lines, state, module}
    const [result, setResult] = useState(null); // {title, message, url, url_label, qr, qr_label}
    const [busy, setBusy] = useState(null);     // id of the running fix
    const runApply = (module, choices = {}, title) => new Promise((resolve) => {
        const label = title || `Setting up ${module}`;
        setJob({ title: label, module, lines: [], state: "running" });
        let lines = [];
        let run;
        try {
            run = ctx.api.apply({ user: (ctx.user && ctx.user.name) || "", modules: { [module]: choices } }, {
                only: [module],
                onLine: (l) => { lines = [...lines, l]; setJob((j) => j && { ...j, lines }); },
            });
        } catch (e) {
            setJob({ title: label, module, lines: [`! ${e.message || e}`, "FAILED"], state: "failed" });
            resolve("FAILED");
            return;
        }
        run.promise.then((r) => {
            setJob((j) => j && { ...j, state: r === "DONE" ? "done" : "failed" });
            notify({ id: `apply:${module}:${Date.now()}`, tone: r === "DONE" ? "success" : "danger",
                     title: r === "DONE" ? `${label}: done` : `${label}: stopped with a problem`, href: "#/system" });
            if (ctx.refresh) ctx.refresh();
            resolve(r);
        }).catch((e) => {
            setJob((j) => j && { ...j, lines: [...lines, `! ${e.message || e}`, "FAILED"], state: "failed" });
            resolve("FAILED");
        });
    });
    /** A Quorate 1 command (nvidia-install ...): its whole output is shown when it ends. */
    const runLegacy = async (args, label) => {
        setJob({ title: label, lines: [`» ${label}`], state: "running" });
        try {
            const out = await ctx.api.legacy(args);
            const lines = String(out || "").split("\n").filter((l) => l.trim());
            const failed = lines.some((l) => l.trim() === "FAILED");
            setJob({ title: label, lines: lines.length ? lines : [`» ${label}`, "DONE"], state: failed ? "failed" : "done" });
            notify({ id: `legacy:${args.join("-")}:${Date.now()}`, tone: failed ? "danger" : "success", title: `${label}: ${failed ? "stopped with a problem" : "done"}` });
            if (ctx.refresh) ctx.refresh();
        } catch (e) {
            setJob({ title: label, lines: [`» ${label}`, `! ${(e && e.message) || e}`, "FAILED"], state: "failed" });
        }
    };
    const run = async (fix, key) => {
        if (!fix) return;
        const id = key || fix.label;
        const toast = ctx.toast || (() => {});
        if (fix.kind === "navigate") { ctx.navigate(fix.hash); return; }
        if (fix.kind === "jump") { hostOf(ctx).jump(fix.path); return; }
        if (fix.kind === "open") { window.open(fix.url, "_blank", "noopener"); return; }
        if (fix.kind === "apply") { await runApply(fix.module, fix.choices || {}, fix.title || `${fix.label}: ${fix.module}`); return; }
        if (fix.kind === "legacy") { await runLegacy(fix.args, fix.title || fix.label); return; }
        setBusy(id);
        try {
            if (fix.kind === "stack") {
                await ctx.api.legacy(["stack", fix.action || "up", fix.stack]);
                toast({ tone: "success", title: `${fix.title || fix.stack} ${fix.action === "down" ? "stopped" : "started"}`,
                        body: "Its apps answer again in a moment." });
                if (ctx.refresh) ctx.refresh();
            } else if (fix.kind === "action") {
                const r = await ctx.api.action(fix.module, fix.name, fix.payload || {});
                if (r && r.ok === false) throw new Error(r.message || "That did not work.");
                if (r && (r.url || r.qr || r.secret)) setResult({ title: fix.resultTitle || fix.label, ...r });
                else toast({ tone: "success", title: (r && r.message) || `${fix.label}: done` });
                if (ctx.refresh) ctx.refresh();
            }
        } catch (e) {
            toast({ tone: "danger", title: `${fix.label} did not work`, body: (e && e.message) || String(e) });
        } finally {
            setBusy(null);
        }
    };
    const close = () => setJob(null);
    const dialogs = html`
      <${Modal} open=${!!job} onClose=${close} dismissible=${!job || job.state !== "running"} size="lg" icon="wand-sparkles"
          title=${job ? job.title : ""} description=${job && job.state === "running" ? "Quorate is working on it. You can close this when it is done." : ""}
          footer=${job && html`<${Button} variant=${job.state === "running" ? "secondary" : "primary"} disabled=${job.state === "running"} onClick=${close}>
            ${job.state === "running" ? "Working…" : "Close"}</${Button}>`}>
        ${job && html`<${ProgressLog} lines=${job.lines} state=${job.state}/>`}
      </${Modal}>
      <${Modal} open=${!!result} onClose=${() => setResult(null)} title=${result ? result.title : ""} icon="sparkles"
          description=${result && result.message} footer=${result && html`
            ${result.url && html`<${Button} variant="primary" iconRight="arrow-up-right" href=${result.url} target="_blank" rel="noopener">
              ${result.url_label || "Open"}</${Button}>`}
            <${Button} onClick=${() => setResult(null)}>Done</${Button}>`}>
        ${result && result.qr && html`<${QR} value=${result.qr} label=${result.qr_label || "Scan with your phone"}/>`}
      </${Modal}>`;
    return { run, runApply, runLegacy, busy, dialogs, job };
}

/** <FixButton fix=${p.fix} fixes=${fixes}/>: the one-click fix of a problem. */
export function FixButton({ fix, fixes, id, size = "sm", variant = "secondary" }) {
    if (!fix) return null;
    const icon = fix.icon || { stack: "rotate-ccw", apply: "wand-sparkles", action: "zap", jump: "external-link", navigate: "arrow-right",
        open: "arrow-up-right", legacy: "download" }[fix.kind];
    return html`<${Button} size=${size} variant=${variant} icon=${icon} loading=${fixes.busy === (id || fix.label)}
        onClick=${() => fixes.run(fix, id || fix.label)}>${fix.label}</${Button}>`;
}

/** The list of problems with their fixes (Home's health band, System's health card). */
export function ProblemList({ problems, fixes, limit = 6, compact = false }) {
    const [all, setAll] = useState(false);
    const shown = all ? problems : problems.slice(0, limit);
    return html`<ul class=${cx("q-problems", compact && "q-problems--compact")}>
      ${shown.map((p) => html`<li key=${p.id} class=${cx("q-problem", `q-tone--${p.tone}`)}>
        <span class="q-problem__icon"><${Icon} name=${p.icon || "triangle-exclamation-point"} size=${16}/></span>
        <div class="q-problem__text"><p class="q-problem__title">${p.title}</p>
          ${p.detail && html`<p class="q-problem__detail">${p.detail}</p>`}</div>
        ${p.fix && html`<div class="q-problem__fix"><${FixButton} fix=${p.fix} fixes=${fixes} id=${p.id}/></div>`}
      </li>`)}
      ${problems.length > limit && html`<li class="q-problems__more"><button type="button" class="q-linkbtn" onClick=${() => setAll(!all)}>
        ${all ? "Show fewer" : `Show all ${problems.length}`}</button></li>`}
    </ul>`;
}

/** Tone badge for a state word. */
export function StateBadge({ tone, children }) {
    return html`<${Badge} tone=${tone} dot=${true}>${children}</${Badge}>`;
}

/** Calls fn every ms while mounted (and once now). */
export function usePoll(fn, ms, deps = []) {
    const saved = useRef(fn);
    saved.current = fn;
    useEffect(() => {
        saved.current();
        if (!ms) return undefined;
        const t = setInterval(() => saved.current(), ms);
        return () => clearInterval(t);
    }, deps);
}

/** A clock that re-renders every `ms` (relative times stay right). */
export function useNow(ms = 30000) {
    const [now, setNow] = useState(() => new Date());
    useEffect(() => {
        const t = setInterval(() => setNow(new Date()), ms);
        return () => clearInterval(t);
    }, []);
    return now;
}
