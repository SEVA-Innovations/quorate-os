/* Compliance (S4, DOD editions): how this machine stands against NIST SP 800-171 Rev. 2 / CMMC Level 2, what Quorate
 * covers and what is the organisation's, the security baseline scan, FIPS / SELinux / audit / USBGuard / AIDE /
 * fapolicyd, the classification and the notice before sign-in, and the evidence report.
 * Quorate helps meet the requirements and produces evidence; it never claims a certification. */
import { html, useState, useEffect, useMemo, useRef, PageHeader, Card, Button, Badge, Pill, StatTile, Notice, Table,
    Section, Skeleton, EmptyState, Modal, Sheet, Toggle, Icon, cx } from "../ui/index.js";

export const id = "compliance";
export const title = "Compliance";
export const icon = "shield-check";
export const order = 60;
export const group = "Network & security";
export const editions = ["dod-server", "dod-desktop"];

export const STATES = [
    { id: "met", label: "Met by Quorate", short: "Met", tone: "success",
      help: "The setting the requirement asks for is in place on this machine and checked." },
    { id: "partial", label: "Partial", short: "Partial", tone: "warning",
      help: "Quorate does its part; your organisation does the rest (said in each row)." },
    { id: "org", label: "Your organisation's", short: "Organisation", tone: "info",
      help: "Policies, training, people, physical security and procedures." },
    { id: "not_met", label: "Not met", short: "Not met", tone: "danger",
      help: "Fix it, or put it on your POA&M where CMMC allows." },
];
const TONE = Object.fromEntries(STATES.map((s) => [s.id, s.tone]));
const LABEL = Object.fromEntries(STATES.map((s) => [s.id, s.label]));
const CHECK_TONE = { met: "success", partial: "warning", not_met: "danger", na: "neutral", unknown: "neutral" };
const CHECK_WORD = { met: "In place", partial: "Partly", not_met: "Not in place", na: "Not here", unknown: "Not known" };
const PAGE = 20;
export const NOT_ACCREDITED = "Quorate is not accredited for classified information. Use it only for UNCLASSIFIED and " +
    "Controlled Unclassified Information (CUI).";
export const HONESTY = "Quorate helps meet NIST SP 800-171 and produces the evidence. It does not make your " +
    "organisation CMMC certified: the requirements marked Your organisation's or Partial need work outside Quorate.";

let cssDone = false;
function useCss() {
    useEffect(() => {
        if (cssDone || typeof document === "undefined") return;
        cssDone = true;
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = new URL("./compliance.css", import.meta.url).href;
        document.head.appendChild(link);
    }, []);
}

/** Filter the matrix rows: {state, family, q}. Exported for the tests. */
export function filterRows(rows, { state = "all", family = "all", q = "" } = {}) {
    const needle = q.trim().toLowerCase();
    return (rows || []).filter((r) => (state === "all" || r.state === state)
        && (family === "all" || r.family_id === family)
        && (!needle || [r.id, r.cmmc, r.text, r.quorate, r.org, r.family].join(" ").toLowerCase().includes(needle)));
}

function when(t) {
    if (!t) return "";
    const d = typeof t === "number" ? new Date(t * 1000) : new Date(t);
    if (Number.isNaN(d.getTime())) return String(t);
    return d.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function download(name, text, type) {
    const blob = new Blob([text], { type });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

/* ------------------------------------------------------------------------------------------------ the score */
function Ring({ counts, total }) {
    const r = 70;
    const c = 2 * Math.PI * r;
    let offset = 0;
    const segs = STATES.map((s) => {
        const len = total ? (counts[s.id] || 0) / total * c : 0;
        const seg = { id: s.id, tone: s.tone, len, offset };
        offset += len;
        return seg;
    });
    return html`<div class="q-cmp__ring" role="img"
        aria-label=${`${counts.met || 0} of ${total} requirements met by Quorate`}>
      <svg viewBox="0 0 168 168" aria-hidden="true">
        <circle class="q-cmp__ring-track" cx="84" cy="84" r=${r} fill="none" stroke-width="14"/>
        ${segs.filter((s) => s.len > 0).map((s) => html`<circle key=${s.id} class=${cx("q-cmp__ring-seg", `q-tone--${s.tone}`)}
            cx="84" cy="84" r=${r} fill="none" stroke-width="14" stroke-dasharray=${`${Math.max(0, s.len - 1.5)} ${c}`}
            stroke-dashoffset=${-s.offset}/>`)}
      </svg>
      <div class="q-cmp__ring-label"><span class="q-cmp__ring-num q-num">${counts.met || 0}</span>
        <span class="q-cmp__ring-of">of ${total}<br/>met by Quorate</span></div>
    </div>`;
}

function Score({ summary, filter, setFilter }) {
    const counts = { met: summary.met || 0, partial: summary.partial || 0, org: summary.org ?? summary.organisation ?? 0,
                     not_met: summary.not_met || 0 };
    const total = summary.total || 110;
    return html`<section class="q-cmp__score" aria-labelledby="cmp-score-h">
      <${Ring} counts=${counts} total=${total}/>
      <div class="q-cmp__legend">
        <h2 class="q-cmp__legend-title" id="cmp-score-h">NIST SP 800-171 Rev. 2 on this machine</h2>
        <p class="q-cmp__legend-note">The 110 requirements CMMC Level 2 assesses. Choose one to filter the matrix.</p>
        ${summary.sentence && html`<p class="q-cmp__legend-note q-cmp__sentence">${summary.sentence}${summary.claims_at ? `. Counted ${String(summary.claims_at).replace("T", " ").slice(0, 16) + " UTC"}` : ""}.</p>`}
        ${STATES.map((s) => html`<button type="button" key=${s.id} class=${cx("q-cmp__key", `q-tone--${s.tone}`, filter === s.id && "is-active")}
            aria-pressed=${filter === s.id ? "true" : "false"} title=${s.help}
            onClick=${() => setFilter(filter === s.id ? "all" : s.id)}>
          <span class="q-cmp__dot" aria-hidden="true"></span><span>${s.label}</span><b class="q-num">${counts[s.id]}</b></button>`)}
      </div>
    </section>`;
}

/* ----------------------------------------------------------------------------------------- system state cards */
/* ------------------------------------------------------------------------------------------------ fapolicyd */

/** What fapolicyd refused, from the compliance status (Jim, 26 Nov: enforce on DOD, one-click allow). Forgiving about
 * the shape: `blocked` or `fapolicyd.blocked`, each a path or {path|program|file, user|uid, count, last|at, id, reason}. */
export function blockedOf(status) {
    const c = status || {};
    const raw = Array.isArray(c.blocked) ? c.blocked : (c.fapolicyd && Array.isArray(c.fapolicyd.blocked) ? c.fapolicyd.blocked : null);
    if (!raw) return null;
    return raw.filter(Boolean).map((b, i) => (typeof b === "string" ? { id: b, path: b } : {
        ...b, id: b.id || b.path || b.program || b.file || String(i), path: b.path || b.program || b.file || b.exe || "",
        user: b.user || b.uid || "", by: b.exe && b.exe !== (b.path || "") ? b.exe : "", count: b.count || b.times || 1,
        last: b.last || b.at || b.when || "",
    }));
}

export function fapolicydMode(status) {
    const c = status || {};
    const m = (c.fapolicyd && (c.fapolicyd.mode || c.fapolicyd.state)) || c.fapolicyd_mode || (typeof c.fapolicyd === "string" ? c.fapolicyd : "");
    return String(m || "").toLowerCase();
}

function Blocked({ list, mode, onAllow, onCheck, busy }) {
    if (!list) return null;
    const enforce = mode === "enforce" || mode === "enforcing";
    return html`<${Card} title="Blocked programs" icon="shield-exclamation-point" class="q-cmp__mt-lg q-cmp__blocked"
        actions=${onCheck && html`<${Button} size="sm" variant="ghost" icon="refresh-cw" loading=${busy === "__check"} onClick=${onCheck}>Check the log now</${Button}>`}
        subtitle=${list.length ? `fapolicyd ${enforce ? "stopped" : "would stop"} ${list.length === 1 ? "this program" : `these ${list.length} programs`}: they are not part of an installed package or Quorate's trust list.`
            : "fapolicyd lets only installed programs run. Nothing was blocked."}>
      ${list.length ? html`<ul class="q-cmp__blist">${list.map((b) => html`<li key=${b.id} class="q-cmp__bitem">
          <span class="q-cmp__bicon"><${Icon} name="file-text" size=${16}/></span>
          <span class="q-cmp__btext"><code class="q-mono">${b.path || b.id}</code>
            <span class="q-muted">${[b.user && `run by ${b.user}`, b.by && `started by ${b.by}`, b.count > 1 && `${b.count} times`, b.last && `last ${when(b.last)}`, b.reason].filter(Boolean).join(" · ")}</span></span>
          <${Button} size="sm" icon="check" loading=${busy === b.id} onClick=${() => onAllow(b)}>Allow</${Button}>
        </li>`)}</ul>
        <p class="q-muted q-cmp__mt">Allow only programs you know. Each one is added to the trust list with its checksum, and the change is recorded in the audit log.</p>`
      : html`<p class="q-muted">${enforce ? "Enforcing." : "Watching only: nothing is stopped yet."}</p>`}
    </${Card}>`;
}

function stateOf(checks, ids) {
    const found = ids.map((i) => checks[i]).filter(Boolean);
    const rank = { not_met: 3, partial: 2, met: 1, na: 0, unknown: 0 };
    const worst = found.reduce((w, c) => (rank[c.state] > rank[w] ? c.state : w), "na");
    // one sentence: the check that is not in place, else the first one
    const lead = found.find((c) => c.state === worst && worst !== "met") || found[0];
    return { state: found.length ? worst : "unknown", detail: lead ? lead.detail : "Not checked yet." };
}

function StateCard({ icon: ic, title: t, state, detail, children }) {
    const tone = CHECK_TONE[state] || "neutral";
    return html`<div class=${cx("q-cmp__state", `q-tone--${tone}`)}>
      <div class="q-cmp__state-head"><span class="q-cmp__state-icon"><${Icon} name=${ic} size=${17}/></span>
        <span class="q-cmp__state-title">${t}</span><${Pill} tone=${tone}>${CHECK_WORD[state] || state}</${Pill}></div>
      <p class="q-cmp__state-detail">${detail}</p>
      ${children && html`<div class="q-cmp__state-actions">${children}</div>`}
    </div>`;
}

/* -------------------------------------------------------------------------------------------------- the matrix */
function Evidence({ row }) {
    const ev = row.evidence || [];
    if (!ev.length) return html`<span class="q-muted">${row.note || "–"}</span>`;
    return html`<details class="q-cmp__ev"><summary>${ev.length} ${ev.length === 1 ? "item" : "items"}</summary>
      <ul>${ev.map((e, i) => html`<li key=${i}><b>${e.title}</b>${e.source !== "compliance" ? ` (${e.source})` : ""}: ${e.detail}
        ${e.evidence && html` <code>${e.evidence}</code>`}</li>`)}
        ${row.note && html`<li>${row.note}</li>`}</ul></details>`;
}

const COLUMNS = [
    { key: "id", label: "Requirement", render: (r) => html`<div class="q-cmp__req"><b>${r.id}</b><span>${r.cmmc}</span>
        <span>${r.points} ${r.points === 1 ? "point" : "points"}</span></div>` },
    { key: "text", label: "What it asks", render: (r) => html`<div class="q-cmp__text">${r.text}</div>` },
    { key: "state", label: "State", render: (r) => html`<${Badge} tone=${TONE[r.state]} dot>${LABEL[r.state]}</${Badge}>
        ${r.state === "not_met" && html`<div class="q-muted q-cmp__req"><span>${r.poam_eligible ? "POA&M allowed" : "Must be met"}</span></div>`}` },
    { key: "who", label: "Quorate / your organisation", render: (r) => html`<div class="q-cmp__who">
        ${r.quorate && html`<p><b>Quorate:</b> ${r.quorate}</p>`}${r.org && html`<p><b>You:</b> ${r.org}</p>`}</div>` },
    { key: "evidence", label: "Evidence", render: (r) => html`<${Evidence} row=${r}/>` },
];

function Matrix({ matrix, filter, setFilter }) {
    const [family, setFamily] = useState("all");
    const [q, setQ] = useState("");
    const [limit, setLimit] = useState(PAGE);
    const rows = matrix.rows || [];
    const families = useMemo(() => {
        const seen = new Map();
        for (const r of rows) if (!seen.has(r.family_id)) seen.set(r.family_id, r.family);
        return [...seen];
    }, [rows]);
    const shown = filterRows(rows, { state: filter, family, q });
    useEffect(() => setLimit(PAGE), [filter, family, q]);
    return html`<div>
      <div class="q-cmp__filters" role="search">
        <div class="q-seg" role="group" aria-label="State">
          ${[{ id: "all", short: "All" }, ...STATES].map((s) => html`<button type="button" key=${s.id}
              class=${cx("q-seg__opt", filter === s.id && "is-on")} aria-pressed=${filter === s.id ? "true" : "false"}
              onClick=${() => setFilter(s.id)}>${s.short}</button>`)}
        </div>
        <select class="q-select q-select--sm" aria-label="Family" value=${family} onChange=${(e) => setFamily(e.target.value)}>
          <option value="all">All families</option>
          ${families.map(([fid, name]) => html`<option key=${fid} value=${fid}>${fid} · ${name}</option>`)}
        </select>
        <input class="q-input q-input--sm q-cmp__search" type="search" placeholder="Search requirements" aria-label="Search requirements"
          value=${q} onInput=${(e) => setQ(e.target.value)}/>
        <span class="q-cmp__count" aria-live="polite">${shown.length} of ${rows.length}</span>
      </div>
      <${Card} flush>
        <${Table} columns=${COLUMNS} rows=${shown.slice(0, limit)} rowKey="id" caption="Control matrix"
          empty="No requirement matches these filters."/>
        ${shown.length > limit && html`<div class="q-cmp__more"><${Button} variant="ghost" icon="chevron-down"
            onClick=${() => setLimit(shown.length)}>Show all ${shown.length}</${Button}></div>`}
      </${Card}>
    </div>`;
}

/* --------------------------------------------------------------------------------- classification and notice */
function MarkingCard({ status, act }) {
    const [level, setLevel] = useState(status.classification || "CUI");
    const [text, setText] = useState(status.banner_text || "");
    const [bottom, setBottom] = useState(false);
    const [busy, setBusy] = useState(false);
    const save = async () => {
        setBusy(true);
        try { await act("set_classification", { level, text, bottom }); } finally { setBusy(false); }
    };
    return html`<${Card} title="Classification" icon="flag" subtitle="Shown on the banner of every screen and on the sign-in page."
        footer=${html`<${Button} variant="primary" icon="check" loading=${busy} onClick=${save}>Save the marking</${Button}>`}>
      <div class="q-cmp__rows">
        <div class="q-cmp__level" role="radiogroup" aria-label="Classification">
          ${["CUI", "UNCLASSIFIED"].map((l) => html`<button type="button" role="radio" key=${l} aria-checked=${level === l ? "true" : "false"}
              class=${cx("q-cmp__level-opt", level === l && "is-on")} onClick=${() => setLevel(l)}>
            <span class=${`q-cmp__swatch q-cmp__swatch--${l.toLowerCase()}`} aria-hidden="true"></span>${l}</button>`)}
        </div>
        <label class="q-field"><span class="q-field__label">Banner text (optional)</span>
          <input class="q-input" value=${text} maxlength="120" placeholder=${level === "CUI" ? "CUI//SP-PRVCY" : "UNCLASSIFIED"}
            onInput=${(e) => setText(e.target.value)}/>
          <span class="q-field__help">Must start with the level, so the words and the color agree.</span></label>
        <${Toggle} label="Also at the bottom of the screen" checked=${bottom} onChange=${setBottom}/>
        <${Notice} tone="warning" title="Not for classified information">${NOT_ACCREDITED}</${Notice}>
      </div>
    </${Card}>`;
}

function NoticeCard({ status, api, act }) {
    const [kind, setKind] = useState(status.notice_kind || "cui");
    const [templates, setTemplates] = useState(null);
    const [own, setOwn] = useState(status.notice_kind === "custom" ? status.consent_text || "" : "");
    const [busy, setBusy] = useState(false);
    useEffect(() => {
        let live = true;
        api.action("compliance", "notice_templates", {}).then((r) => live && setTemplates((r.values || {}).templates || {}))
            .catch(() => live && setTemplates({}));
        return () => { live = false; };
    }, []);
    const preview = kind === "custom" ? own : (templates && templates[kind] && templates[kind].text) || (kind === (status.notice_kind || "cui") ? status.consent_text : "");
    const save = async () => {
        setBusy(true);
        try { await act("set_notice", kind === "custom" ? { kind, text: own } : { kind }); } finally { setBusy(false); }
    };
    return html`<${Card} title="Notice before sign-in" icon="scroll-text"
        subtitle="Console, SSH, the Control Center and the desktop sign-in show it (3.1.9)."
        footer=${html`<${Button} variant="primary" icon="check" loading=${busy} disabled=${kind === "custom" && !own.trim()}
          onClick=${save}>Use this notice</${Button}>`}>
      <div class="q-cmp__rows">
        <div class="q-seg q-seg--field" role="group" aria-label="Notice">
          ${[["cui", "CUI notice"], ["dod", "DoD notice"], ["custom", "Your own text"]].map(([k, l]) => html`
            <button type="button" key=${k} class=${cx("q-seg__opt", kind === k && "is-on")} aria-pressed=${kind === k ? "true" : "false"}
              onClick=${() => { setKind(k); if (k === "custom" && !own) setOwn(preview || ""); }}>${l}</button>`)}
        </div>
        ${kind === "custom" ? html`<label class="q-field"><span class="q-field__label">Your notice</span>
            <textarea class="q-cmp__textarea" value=${own} onInput=${(e) => setOwn(e.target.value)}></textarea>
            <span class="q-field__help">Plain text, one screen at most. Have your counsel review it.</span></label>`
          : templates === null ? html`<${Skeleton} lines=${5}/>`
          : html`<div class="q-cmp__preview" tabindex="0" aria-label="Notice text">${preview}</div>`}
        ${kind === "dod" && html`<p class="q-muted">For U.S. Government information systems. On your own systems with CUI, the CUI notice fits better.</p>`}
      </div>
    </${Card}>`;
}

/* ------------------------------------------------------------------------------------------------ USB devices */
function UsbSheet({ open, onClose, api, toast }) {
    const [devices, setDevices] = useState(null);
    const load = () => api.action("compliance", "usb_devices", {}).then((r) => setDevices((r.values || {}).devices || []))
        .catch((e) => { setDevices([]); toast({ title: "USB devices", body: e.message, tone: "danger" }); });
    useEffect(() => { if (open) { setDevices(null); load(); } }, [open]);
    const allow = async (d) => {
        const r = await api.action("compliance", "usb_allow", { id: d.id, label: d.name || d.usb_id });
        toast({ title: "USB device allowed", body: r.message, tone: "success" });
        load();
    };
    return html`<${Sheet} open=${open} onClose=${onClose} title="USB devices" side="right">
      <p class="q-muted">USBGuard allows the devices connected at setup, smart card readers and the ones you allow here.
        Everything else is blocked and logged.</p>
      <div class="q-cmp__devices">${devices === null ? html`<${Skeleton} lines=${4}/>` : devices.length === 0 ? html`<p>No USB devices.</p>`
        : devices.map((d) => html`<div class="q-cmp__device" key=${d.id}>
            <${Icon} name=${d.smart_card ? "id-card" : "plug"} size=${18}/>
            <div class="q-cmp__device-text"><b>${d.name || d.usb_id}</b><p>${d.usb_id} · interfaces ${d.interfaces}</p></div>
            ${d.target === "allow" ? html`<${Badge} tone="success">Allowed</${Badge}>`
              : html`<${Button} size="sm" icon="check" onClick=${() => allow(d)}>Allow</${Button}>`}</div>`)}</div>
    </${Sheet}>`;
}

/* ------------------------------------------------------------------------------------------------------ page */
export function Page({ ctx }) {
    useCss();
    const status = (ctx.status && ctx.status.modules && ctx.status.modules.compliance) || {};
    const [matrix, setMatrix] = useState(null);
    const [error, setError] = useState("");
    const [filter, setFilter] = useState("all");
    const [busy, setBusy] = useState("");
    const [report, setReport] = useState(null);
    const [confirmFix, setConfirmFix] = useState(false);
    const [usb, setUsb] = useState(false);
    const [bootPw, setBootPw] = useState(false);
    const matrixRef = useRef(null);
    const toast = ctx.toast || (() => {});
    const blocked = blockedOf(status);
    const [allowing, setAllowing] = useState("");
    const allow = async (b) => {
        setAllowing(b.id);
        try {
            const r = await ctx.api.action("compliance", "allow", { path: b.path, ...(b.id && b.id !== b.path ? { id: b.id } : {}) });
            toast({ title: r.ok === false ? "Not allowed" : "Allowed", body: r.message || (r.ok === false ? "" : `${b.path} may run now.`),
                    tone: r.ok === false ? "warning" : "success" });
            ctx.refresh && ctx.refresh();
        } catch (e) {
            toast({ title: "Not allowed", body: e.message || String(e), tone: "danger" });
        } finally {
            setAllowing("");
        }
    };
    const load = () => ctx.api.action("compliance", "matrix", {}).then((r) => { setMatrix((r.values || {}).matrix || null); setError(""); })
        .catch((e) => setError(e.message || String(e)));
    useEffect(() => { load(); }, []);
    // #/compliance/blocked (from Home's notification): scroll to the blocked programs
    const sub = ctx.route && ctx.route.rest && ctx.route.rest[0];
    useEffect(() => {
        if (sub !== "blocked") return;
        const t = setTimeout(() => { const el = document.getElementById("cmp-blocked"); if (el && el.scrollIntoView) el.scrollIntoView({ block: "start" }); }, 200);
        return () => clearTimeout(t);
    }, [sub]);

    const act = async (name, payload = {}, { reload = true } = {}) => {
        setBusy(name);
        try {
            const r = await ctx.api.action("compliance", name, payload);
            toast({ title: r.ok === false ? "Not done" : "Done", body: r.message, tone: r.ok === false ? "warning" : "success" });
            if (reload) { ctx.refresh && ctx.refresh(); load(); }
            return r;
        } catch (e) {
            toast({ title: "That did not work", body: e.message || String(e), tone: "danger" });
            return null;
        } finally {
            setBusy("");
        }
    };
    const exportReport = async () => {
        const r = await act("export_report", {}, { reload: false });
        if (r && r.values) setReport(r.values);
    };
    const pick = (f) => {
        setFilter(f);
        if (matrixRef.current && matrixRef.current.scrollIntoView) matrixRef.current.scrollIntoView({ behavior: "smooth", block: "start" });
    };

    const summary = (matrix && matrix.summary) || status.controls || {};
    const checks = Object.fromEntries(((matrix && Object.values(matrix.checks || {})) || status.checks || []).map((c) => [c.id, c]));
    const fips = status.fips_state || {};
    const scan = status.scan || (matrix && matrix.meta && matrix.meta.scan) || {};
    const st = (ids) => stateOf(checks, ids);
    const poam = (summary.poam || []).length;

    return html`<div class="q-page q-cmp">
      <${PageHeader} eyebrow="Network & security" icon="shield-check" title="Compliance"
        subtitle="NIST SP 800-171 Rev. 2 · CMMC Level 2 · DISA STIG baseline for AlmaLinux OS 10"
        actions=${html`<${Button} variant="secondary" icon="radar" loading=${busy === "scan_now"} disabled=${status.scan_running}
            onClick=${() => act("scan_now")}>${status.scan_running ? "Scanning…" : "Scan now"}</${Button}>
          <${Button} variant="primary" icon="download" loading=${busy === "export_report"} onClick=${exportReport}>Export report</${Button}>`}/>

      <${Notice} tone="info" title="Evidence, not a certificate">${HONESTY}</${Notice}>

      ${report && html`<${Notice} tone="success" title="Report written" class="q-cmp__mt"
          actions=${html`<${Button} size="sm" icon="file-text" onClick=${() => download("quorate-evidence-report.html", report.html, "text/html")}>Download HTML</${Button}>
            <${Button} size="sm" icon="download" onClick=${() => download("quorate-control-matrix.csv", report.csv, "text/csv")}>Download CSV for SSP / POA&M</${Button}>`}>
        Saved on this machine in <code>${(report.report || {}).html}</code> (and .csv, .json). Auditors in the auditors group can read it.</${Notice}>`}

      <div class="q-cmp__lead q-cmp__mt-lg">
        ${matrix || status.controls ? html`<${Score} summary=${summary} filter=${filter} setFilter=${pick}/>`
          : html`<${Card}><${Skeleton} lines=${5}/></${Card}>`}
        <div class="q-cmp__side">
          <${StatTile} label="FIPS mode" icon="lock-keyhole" tone=${fips.enabled ? (fips.validated ? "success" : "warning") : "danger"}
            value=${fips.enabled === undefined ? (status.fips ? "On" : "–") : fips.enabled ? "On" : "Off"}
            hint=${fips.enabled ? (fips.validated ? "Validated modules" : "Modules not validated yet") : "Reinstall to turn it on"}/>
          <${StatTile} label="SELinux" icon="shield" tone=${status.selinux === "enforcing" ? "success" : "danger"}
            value=${status.selinux ? status.selinux[0].toUpperCase() + status.selinux.slice(1) : "–"} hint="Confines every service"/>
          <${StatTile} label="Last baseline scan" icon="scan-line" tone=${scan.failed ? "warning" : scan.finished_at ? "success" : "neutral"}
            value=${scan.finished_at ? `${scan.passed}` : "–"} unit=${scan.finished_at ? `pass · ${scan.failed} fail` : ""}
            hint=${scan.finished_at ? when(scan.finished_at) : "No scan yet"}/>
          <${StatTile} label="POA&M items" icon="list-checks" tone=${poam ? "danger" : "success"} value=${`${poam}`}
            hint=${poam ? "Not met on this machine" : "None on this machine"}/>
        </div>
      </div>
      ${error && html`<${Notice} tone="danger" title="The matrix did not load" class="q-cmp__mt">${error}</${Notice}>`}

      <${Section} title="This machine" description="The settings Quorate keeps in place, checked every time you open this page.">
        <div class="q-cmp__state-grid">
          <${StateCard} icon="lock-keyhole" title="FIPS mode and crypto policy" ...${st(["fips_mode", "crypto_policy"])}>
            ${checks.crypto_policy && checks.crypto_policy.state !== "met" && fips.enabled && html`<${Button} size="sm" icon="wrench"
                loading=${busy === "fips_repair"} onClick=${() => act("fips_repair")}>Set the FIPS policy</${Button}>`}
          </${StateCard}>
          <${StateCard} icon="shield" title="SELinux" ...${st(["selinux"])}>
            ${checks.selinux && checks.selinux.state !== "met" && html`<${Button} size="sm" icon="shield-check" loading=${busy === "selinux_enforce"}
                onClick=${() => act("selinux_enforce")}>Turn on enforcing</${Button}>`}
          </${StateCard}>
          <${StateCard} icon="activity" title="Audit" ...${st(["auditd", "audit_rules", "audit_storage"])}/>
          <${StateCard} icon="plug" title="USB devices (USBGuard)" ...${st(["usbguard"])}>
            <${Button} size="sm" icon="plug" onClick=${() => setUsb(true)}>USB devices</${Button}>
          </${StateCard}>
          <${StateCard} icon="fingerprint-pattern" title="File integrity (AIDE)" ...${st(["aide"])}>
            <${Button} size="sm" icon="refresh-cw" loading=${busy === "aide_now"} disabled=${status.aide_running}
              onClick=${() => act("aide_now")}>${status.aide_running ? "Checking…" : "Check now"}</${Button}>
            ${status.aide && (status.aide.changed || status.aide.added || status.aide.removed) ? html`<${Button} size="sm" variant="ghost"
              icon="check" onClick=${() => act("aide_accept")}>Accept the changes</${Button}>` : null}
          </${StateCard}>
          <${StateCard} icon="lock" title="Allowed programs (fapolicyd)" ...${st(["fapolicyd"])}>
            ${blocked && blocked.length > 0 && html`<${Button} size="sm" icon="shield-exclamation-point" href="#/compliance/blocked">${blocked.length} blocked</${Button}>`}
            ${["enforce", "enforcing"].includes(fapolicydMode(status)) && html`<${Button} size="sm" variant="ghost" icon="eye"
              loading=${busy === "fapolicyd_mode"} onClick=${() => act("fapolicyd_mode", { mode: "watch" })}
              title="If apps or containers are blocked: log instead of stopping, allow what is listed, then enforce again">Switch to watch</${Button}>`}
            ${["watch", "permissive"].includes(fapolicydMode(status)) && html`<${Button} size="sm" icon="lock"
              loading=${busy === "fapolicyd_mode"} onClick=${() => act("fapolicyd_mode", { mode: "enforce" })}>Enforce again</${Button}>`}
            <${Button} size="sm" variant="ghost" icon="settings" href="#/wizard/compliance">Change</${Button}>
          </${StateCard}>
        </div>
        <div id="cmp-blocked"><${Blocked} list=${blocked} mode=${fapolicydMode(status)} onAllow=${allow} busy=${allowing}
            onCheck=${async () => { setAllowing("__check"); try { await ctx.api.action("compliance", "fapolicyd_blocked", {}); ctx.refresh && ctx.refresh(); } catch (e) { toast({ title: "Could not read the log", body: e.message || String(e), tone: "warning" }); } finally { setAllowing(""); } }}/></div>
      </${Section}>

      <div class="q-cmp__two q-cmp__mt-lg">
        <${Card} title="Security baseline" icon="scan-line"
          subtitle=${(status.baseline && status.baseline.profile_title) ? `${status.baseline.profile_title}, tailored for Quorate` : "DISA STIG for AlmaLinux OS 10, tailored for Quorate"}
          actions=${html`<${Button} size="sm" icon="wrench" variant="ghost" onClick=${() => setConfirmFix(true)}
              disabled=${status.fix_running}>${status.fix_running ? "Fixing…" : "Apply safe fixes"}</${Button}>`}>
          ${scan.finished_at ? html`<p class="q-muted">${when(scan.finished_at)}: <b>${scan.passed}</b> rules pass, <b>${scan.failed}</b> fail
              ${scan.high ? html` (<b>${scan.high}</b> high severity)` : ""}.</p>
            ${scan.report && html`<p class="q-muted">Full OpenSCAP report: <code>${scan.report}</code></p>`}
            ${scan.error && html`<${Notice} tone="warning" title="The scan did not finish">${scan.error}</${Notice}>`}`
          : html`<${EmptyState} compact icon="scan-line" title="No scan yet" body="Scan now, or wait for the weekly scan."/>`}
          ${(scan.failed_rules || []).length > 0 && html`<ul class="q-cmp__rules">${scan.failed_rules.slice(0, 6).map((r) => html`<li key=${r.id}>
              <${Badge} tone=${r.severity === "high" ? "danger" : "warning"}>${r.severity || "–"}</${Badge}><span>${r.title}</span></li>`)}</ul>`}
          <p class="q-muted q-cmp__mt">The report lists the rules Quorate leaves out on purpose (containers need packet forwarding,
            the disk layout is your choice in the installer…) so you can approve them as your baseline.</p>
          <${Button} size="sm" variant="ghost" icon="key-round" onClick=${() => setBootPw(true)}>Set a boot menu password</${Button}>
        </${Card}>
        <${Card} title="FIPS-validated cryptography (3.13.11)" icon="lock-keyhole" tone="warning"
          subtitle=${fips.validated ? "Validated modules on this machine" : "Encryption is used, but not yet FIPS-validated"}>
          <p>${(matrix && matrix.fips_position) || status.fips_position || ""}</p>
          ${fips.about && html`<p class="q-muted q-cmp__mt">${fips.about}</p>`}
        </${Card}>
      </div>

      <div class="q-cmp__two q-cmp__mt-lg">
        <${MarkingCard} status=${status} act=${act}/>
        <${NoticeCard} status=${status} api=${ctx.api} act=${act}/>
      </div>

      <div ref=${matrixRef}><${Section} title="Control matrix"
          description="Every requirement, who covers it, and the evidence. The exported CSV has the same columns for your SSP and POA&M.">
        ${matrix ? html`<${Matrix} matrix=${matrix} filter=${filter} setFilter=${setFilter}/>`
          : !error && html`<${Card}><${Skeleton} lines=${8}/></${Card}>`}
      </${Section}></div>

      <p class="q-muted q-cmp__mt-lg">${(matrix && matrix.revision_note) || status.revision_note || ""}</p>

      <${UsbSheet} open=${usb} onClose=${() => setUsb(false)} api=${ctx.api} toast=${toast}/>
      <${Modal} open=${confirmFix} title="Apply the baseline's safe fixes?" size="sm" onClose=${() => setConfirmFix(false)}
        description="OpenSCAP fixes the settings that fail, except the ones that could lock someone out or stop the apps (the report lists them). Then it scans again."
        footer=${html`<${Button} variant="ghost" onClick=${() => setConfirmFix(false)}>Cancel</${Button}>
          <${Button} variant="primary" icon="wrench" onClick=${() => { setConfirmFix(false); act("fix_now"); }}>Apply the fixes</${Button}>`}/>
      <${BootPasswordModal} open=${bootPw} onClose=${() => setBootPw(false)} act=${act}/>
    </div>`;
}

function BootPasswordModal({ open, onClose, act }) {
    const [pw, setPw] = useState("");
    useEffect(() => { if (!open) setPw(""); }, [open]);
    return html`<${Modal} open=${open} title="Boot menu password" size="sm" onClose=${onClose}
        description="Needed to change boot options at the boot menu (DISA STIG). Keep it with your other administrator secrets."
        footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
          <${Button} variant="primary" disabled=${pw.length < 15} onClick=${async () => { await act("set_boot_password", { password: pw }, { reload: false }); onClose(); }}>Set the password</${Button}>`}>
      <label class="q-field"><span class="q-field__label">Password (15 or more characters)</span>
        <input class="q-input" type="password" autocomplete="new-password" value=${pw} onInput=${(e) => setPw(e.target.value)}/></label>
    </${Modal}>`;
}

export default { id, title, icon, order, group, editions, Page };
