/* The setup wizard engine. It renders whatever modules `quorate-setup schema` returns: modules are grouped into steps
 * by their `group` (Basics, Storage, Connect, People, Apps, AI, Security, Advanced), optional modules are cards that
 * can be switched on, then a review, then `apply` with a live ProgressLog, then a success screen.
 *
 *   <Wizard schema=${{modules}} status=${status} edition="consumer-server" api=${api} user=${{name}}
 *           only=${["network"]} onFinished=${() => refresh()} navigate=${fn} links=${[...]}/>
 *
 * The first-run experience (ui/firstrun*.js, U5) builds on the exported pieces: Stepper, ModuleBlock, Hardware,
 * isEnabledInitially, draftValues, buildSteps, buildPayload and validateStep.
 */
import { html, useState, useEffect, useMemo, useRef, useCallback } from "./html.js";
import { Icon } from "./icons.js";
import { Mark } from "./brand.js";
import { Button, Badge, Card, Notice, Toggle, Progress, KeyValue, EmptyState } from "./primitives.js";
import { FieldList, initialValues, validateFields, collectValues, formatValue, isVisible, INPUT_TYPES } from "./fields.js";
import { ProgressLog } from "./progress.js";
import { NOT_ACCREDITED } from "./dod.js";
import { isDod, editionName } from "./theme.js";
import { cx, readStore, writeStore, reducedMotion, gpuName, nominalGb } from "./util.js";
import { AppTile } from "./apps.js";

export const GROUP_ORDER = ["Basics", "Storage", "Connect", "People", "Apps", "AI", "Security", "Advanced"];

export const GROUP_META = {
    Basics: { icon: "server", blurb: "Name this server and set its clock." },
    Storage: { icon: "hard-drive", blurb: "Choose where apps, files and media live. Quorate never formats a drive." },
    Connect: { icon: "network", blurb: "How this server joins your network, and how you reach it from anywhere." },
    People: { icon: "users", blurb: "One sign-in for everyone, and a safe place for the keys." },
    Apps: { icon: "layout-grid", blurb: "Pick what runs here. You can turn anything on or off later." },
    AI: { icon: "sparkles", blurb: "Models and agents that run on this machine. Your data stays here." },
    Security: { icon: "shield-check", blurb: "Protection for this server and the evidence that it is in place." },
    Advanced: { icon: "sliders-horizontal", blurb: "Fine-tuning. The defaults suit most servers." },
};

const DOD_BLURBS = {
    Security: "FIPS mode, audit, integrity checks and the banners, with evidence for NIST SP 800-171 / CMMC Level 2.",
    People: "One sign-in per person, CAC-ready, with roles for CIPHER and CUI.",
    Apps: "CIPHER and the work services this server runs.",
};

export const MODULE_ICONS = {
    system: "server", storage: "hard-drive", gateway: "globe", network: "network", firewall: "shield",
    "remote-access": "waypoints", identity: "users", vault: "vault", logins: "key-round", share: "folder-open",
    files: "files", stacks: "layout-grid", apps: "layout-grid", ai: "sparkles", cipher: "audio-lines",
    compliance: "shield-check", gpu: "cpu", fans: "fan", updates: "refresh-cw", secrets: "key-round",
};

const INTRO = {
    "consumer-server": {
        title: "Let’s set up your private server",
        lead: "A few choices and Quorate does the rest: apps, storage, remote access and AI, all on this machine. It takes about ten minutes.",
        features: [
            ["layout-grid", "Your apps, ready", "Media, files, backups and more, each behind one sign-in."],
            ["waypoints", "Reach it from anywhere", "Private access from your phone and laptop. Nothing opened to the internet."],
            ["sparkles", "AI on your hardware", "Models and agents tuned to this machine. Your data stays here."],
            ["key-round", "Nothing preset", "Every password and key is made on this server, for you, and shown once."],
        ],
    },
    "consumer-desktop": {
        title: "Let’s set up your Quorate Desktop",
        lead: "Everything Quorate Server does, on the computer in front of you: apps, storage, remote access and AI. It takes about ten minutes.",
        features: [
            ["monitor", "A desktop and a server", "Use it every day while it serves your home."],
            ["waypoints", "Reach it from anywhere", "Private access from your phone and laptop. Nothing opened to the internet."],
            ["sparkles", "AI on your hardware", "Models and agents tuned to this machine. Your data stays here."],
            ["key-round", "Nothing preset", "Every password and key is made on this computer, for you, and shown once."],
        ],
    },
    "dod-server": {
        title: "Set up a hardened server for CUI work",
        lead: "FIPS mode, audit and the NIST SP 800-171 / CMMC Level 2 controls Quorate can cover, with CIPHER and AI services that work fully offline.",
        features: [
            ["shield-check", "Hardened from the start", "FIPS mode, SELinux enforcing, audit and integrity checks."],
            ["clipboard-check", "Evidence, not promises", "Quorate helps meet NIST SP 800-171 controls and says which ones are yours."],
            ["audio-lines", "CIPHER, offline", "Capture and analysis that never needs the internet."],
            ["id-card", "CAC-ready accounts", "One sign-in per person, with smart-card support and roles."],
        ],
    },
    "dod-desktop": {
        title: "Set up a hardened workstation for CUI work",
        lead: "Everything Quorate DOD Server does, plus a desktop with classification and consent banners and smart-card sign-in.",
        features: [
            ["shield-check", "Hardened from the start", "FIPS mode, SELinux enforcing, audit and integrity checks."],
            ["clipboard-check", "Evidence, not promises", "Quorate helps meet NIST SP 800-171 controls and says which ones are yours."],
            ["audio-lines", "CIPHER, offline", "Capture and analysis that never needs the internet."],
            ["id-card", "Smart-card sign-in", "CAC-ready accounts for the desktop and the Control Center."],
        ],
    },
};

/** [{group, title, icon, blurb, modules: [...]}] in the blueprint's group order (unknown groups before Advanced). */
export function buildSteps(modules = [], edition) {
    const by = new Map();
    for (const m of modules) {
        const g = m.group || "Advanced";
        if (!by.has(g)) by.set(g, []);
        by.get(g).push(m);
    }
    const known = GROUP_ORDER.filter((g) => by.has(g) && g !== "Advanced");
    const unknown = [...by.keys()].filter((g) => !GROUP_ORDER.includes(g)).sort();
    const order = [...known, ...unknown, ...(by.has("Advanced") ? ["Advanced"] : [])];
    return order.map((g) => ({
        group: g,
        title: g,
        icon: (GROUP_META[g] || {}).icon || "settings",
        blurb: (isDod(edition) && DOD_BLURBS[g]) || (GROUP_META[g] || {}).blurb || "",
        // what must be set up comes first, then the optional extras; each by apply order
        modules: by.get(g).slice().sort((a, b) => (!!a.optional - !!b.optional) || ((a.order ?? 0) - (b.order ?? 0))),
    }));
}

/** Whether an optional module starts on: the schema's `enabled` (the engine's own record) first, then status.state,
 * then status.modules (the gateway's `enabled` there means "routes live", not "chosen"), then `default_enabled`. */
export function isEnabledInitially(m, status) {
    if (!m.optional) return true;
    if (typeof m.enabled === "boolean") return m.enabled;
    const rec = status?.state?.[m.id];
    if (rec && typeof rec.enabled === "boolean") return rec.enabled;
    const st = status?.modules?.[m.id];
    if (st && typeof st.enabled === "boolean") return st.enabled;
    return !!m.default_enabled;
}

/** The JSON `apply` reads on stdin: {user, modules: {id: choices}}; optional modules carry `enabled`. */
export function buildPayload(modules, enabled, values, user) {
    const out = {};
    for (const m of modules) {
        const on = enabled[m.id] !== false;
        if (m.optional && !on) { out[m.id] = { enabled: false }; continue; }
        const choices = collectValues(m.fields || [], values[m.id] || {}, values);
        out[m.id] = m.optional ? { enabled: true, ...choices } : choices;
    }
    return { user: user || "", modules: out };
}

/** Errors for every enabled module of a step: {moduleId: {key: message}} (empty when fine). */
export function validateStep(step, enabled, values) {
    const errors = {};
    for (const m of step.modules) {
        if (m.optional && !enabled[m.id]) continue;
        const e = validateFields(m.fields || [], values[m.id] || {}, values);
        if (Object.keys(e).length) errors[m.id] = e;
    }
    return errors;
}

function draftKey(edition, only) {
    return `quorate.wizard.${edition || "x"}${only ? `.${only.join(",")}` : ""}`;
}

/** Draft without secrets: passwords and their confirmations never go to storage. */
export function draftValues(modules, values) {
    const out = {};
    for (const m of modules) {
        const v = { ...(values[m.id] || {}) };
        for (const f of m.fields || []) {
            if (f.type === "password") { delete v[f.key]; delete v[`${f.key}__confirm`]; }
            if (!INPUT_TYPES.has(f.type)) delete v[f.key];
            if (f.type === "table") v[f.key] = (v[f.key] || []).map((r) => {
                const row = { ...r };
                for (const c of f.columns || []) if (c.type === "password") delete row[c.key];
                return row;
            });
        }
        out[m.id] = v;
    }
    return out;
}

/* ------------------------------------------------------------------------------------------------ pieces */
export function Stepper({ steps, index, phase, onJump, maxReached }) {
    const items = [...steps.map((s) => ({ title: s.title, icon: s.icon })), { title: "Review", icon: "list-checks" }];
    const cur = phase === "review" ? steps.length : phase === "step" ? index : steps.length + 1;
    return html`<ol class="q-stepper" aria-label="Setup steps">
      ${items.map((it, i) => {
        const state = i < cur ? "done" : i === cur ? "current" : "upcoming";
        const can = i <= maxReached && phase !== "apply" && phase !== "done";
        return html`<li key=${it.title} class=${cx("q-stepper__item", `is-${state}`)}>
          <button type="button" class="q-stepper__btn" disabled=${!can} aria-current=${state === "current" ? "step" : undefined}
              onClick=${() => can && onJump(i)}>
            <span class="q-stepper__dot">${state === "done" ? html`<${Icon} name="check" size=${13} stroke=${2.6}/>` : i + 1}</span>
            <span class="q-stepper__label">${it.title}</span>
          </button>
        </li>`;
      })}
    </ol>`;
}

export function ModuleBlock({ module: m, on, onToggle, values, all, errors, onChange, onValues, api }) {
    const icon = m.icon || MODULE_ICONS[m.id] || "settings";
    const fields = m.fields || [];
    const ctx = useMemo(() => ({ runAction: (name, payload) => api.action(m.id, name, payload) }), [m.id, api]);
    const nErr = Object.keys(errors || {}).length;
    const showFields = !m.optional || on;
    return html`<section class=${cx("q-module", m.optional && "q-module--optional", on && "is-on", nErr && "has-error")}
        data-module=${m.id} aria-labelledby=${`m-${m.id}-t`}>
      <header class="q-module__head">
        <span class="q-module__icon"><${Icon} name=${icon} size=${19}/></span>
        <div class="q-module__titles">
          <h3 class="q-module__title" id=${`m-${m.id}-t`}>${m.title}
            ${m.badge && html` <${Badge} tone="accent">${m.badge}</${Badge}>`}
            ${m.optional && !on && m.recommended && html` <${Badge} tone="accent">Recommended</${Badge}>`}</h3>
          ${m.summary && html`<p class="q-module__summary">${m.summary}</p>`}
        </div>
        ${m.optional && html`<${Toggle} checked=${on} onChange=${onToggle} aria-label=${`Use ${m.title}`}/>`}
      </header>
      ${showFields && fields.length > 0 && html`<div class="q-module__body">
        <${FieldList} fields=${fields} values=${values} all=${all} errors=${errors || {}} ctx=${ctx}
          onChange=${onChange} onValues=${onValues} idPrefix=${`f-${m.id}`}/></div>`}
    </section>`;
}

export function Hardware({ hw }) {
    if (!hw) return null;
    const all = (hw.gpus || []).filter(Boolean);
    const real = all.filter((g) => typeof g === "string" || g.vendor !== "intel");
    const gpus = [...new Set((real.length ? real : all).map((g) => gpuName(g, hw)).filter(Boolean))];
    const bits = [
        hw.machine || hw.cpu_model,
        hw.memory_gb && `${nominalGb(hw.memory_gb)} GB ${hw.unified_memory ? "unified memory" : "memory"}`,
        gpus.length && gpus.join(" · "),
        hw.npu && "NPU",
    ].filter(Boolean);
    if (!bits.length) return null;
    return html`<div class="q-hw"><span class="q-hw__icon"><${Icon} name="cpu" size=${18}/></span>
      <div><p class="q-hw__label">Found on this machine</p><p class="q-hw__text">${bits.join("  ·  ")}</p></div></div>`;
}

function Intro({ edition, status, steps, onStart, resume, onResume, editing }) {
    const copy = INTRO[edition] || INTRO["consumer-server"];
    const dod = isDod(edition);
    return html`<div class="q-intro">
      <div class="q-intro__hero">
        <div class="q-intro__mark"><${Mark} size=${76} dod=${dod}/></div>
        <p class="q-eyebrow">${editionName(edition)}${status?.version ? ` · ${status.version}` : ""}</p>
        <h1 class="q-intro__title">${editing ? "Change your setup" : copy.title}</h1>
        <p class="q-intro__lead">${editing ? "Go through any step again. Nothing changes until you review it and press Apply." : copy.lead}</p>
        <div class="q-intro__cta">
          <${Button} variant="primary" size="lg" iconRight="arrow-right" onClick=${onStart} data-autofocus>
            ${editing ? "Start" : "Get started"}</${Button}>
          ${resume && html`<${Button} size="lg" variant="ghost" icon="rotate-ccw" onClick=${onResume}>Continue where you left off</${Button}>`}
        </div>
        <${Hardware} hw=${status?.hardware}/>
      </div>
      ${!editing && html`<ul class="q-intro__features">${copy.features.map(([icon, title, body]) => html`
        <li key=${title} class="q-feature"><span class="q-feature__icon"><${Icon} name=${icon} size=${20}/></span>
          <p class="q-feature__title">${title}</p><p class="q-feature__body">${body}</p></li>`)}</ul>`}
      <div class="q-intro__steps" aria-label="What we will go through">
        ${steps.map((s, i) => html`<span key=${s.group} class="q-intro__step"><span class="q-intro__stepn">${i + 1}</span>${s.title}</span>`)}
        <span class="q-intro__step"><span class="q-intro__stepn">${steps.length + 1}</span>Review</span>
      </div>
      ${dod && html`<${Notice} tone="info" title="Not for classified information" class="q-intro__notice">${NOT_ACCREDITED}</${Notice}>`}
    </div>`;
}

function Review({ steps, enabled, values, onEdit, editing }) {
    return html`<div class="q-review">
      ${steps.map((s, i) => html`<${Card} key=${s.group} icon=${s.icon} title=${s.title} class="q-review__card"
          actions=${!editing && html`<${Button} size="sm" variant="ghost" icon="pencil" onClick=${() => onEdit(i)}>Edit</${Button}>`}>
        <div class="q-review__mods">
          ${s.modules.map((m) => {
            const on = !m.optional || enabled[m.id];
            const vals = values[m.id] || {};
            const items = on ? (m.fields || []).filter((f) => INPUT_TYPES.has(f.type) && isVisible(f, vals, values) && f.review !== false)
                .map((f) => [f.label || f.key, html`<span class=${cx(f.type === "password" && "q-review__secret")}>
                  ${f.type === "password" && html`<${Icon} name="lock" size=${13}/>`}${formatValue(f, vals[f.key])}</span>`]) : [];
            return html`<div class="q-review__mod" key=${m.id}>
              <div class="q-review__modhead"><${Icon} name=${m.icon || MODULE_ICONS[m.id] || "settings"} size=${15}/>
                <span class="q-review__modtitle">${m.title}</span>
                ${m.optional && html`<${Badge} tone=${on ? "success" : "neutral"} dot=${true}>${on ? "On" : "Off"}</${Badge}>`}</div>
              ${items.length > 0 && html`<${KeyValue} items=${items}/>`}
            </div>`;
          })}
        </div>
      </${Card}>`)}
    </div>`;
}

function Result({ ok, editing, lines, links = [], onHome, onBack, onRetry, edition }) {
    const problems = lines.filter((l) => String(l).trim().startsWith("!")).map((l) => String(l).trim().slice(1).trim());
    if (ok) {
        return html`<div class="q-result q-result--ok">
          <div class="q-result__badge"><span class="q-result__ring"></span><${Icon} name="check" size=${34} stroke=${2.4}/></div>
          <h1 class="q-result__title">${editing ? "Changes applied" : isDod(edition) ? "This server is ready" : "Your server is ready"}</h1>
          <p class="q-result__lead">${editing ? "Everything is in place." : "Everything is set up and running. You can change any of it later from Setup."}</p>
          ${problems.length > 0 && html`<${Notice} tone="warning" title="Worth a look">${problems.slice(-3).map((p) => html`<p>${p}</p>`)}</${Notice}>`}
          <div class="q-result__actions">
            <${Button} variant="primary" size="lg" icon="house" onClick=${onHome}>Go to Home</${Button}>
          </div>
          ${links.length > 0 && html`<div class="q-result__links">
            <p class="q-eyebrow">Open your apps</p>
            <div class="q-linkgrid">${links.slice(0, 8).map((l) => html`<${AppTile} key=${l.id || l.name} app=${l} compact=${true}/>`)}</div></div>`}
        </div>`;
    }
    return html`<div class="q-result q-result--failed">
      <div class="q-result__badge"><${Icon} name="x" size=${32} stroke=${2.4}/></div>
      <h1 class="q-result__title">Setup stopped</h1>
      <p class="q-result__lead">Nothing was formatted and your choices are kept. Fix what it says below, then try again.</p>
      ${problems.length > 0 && html`<${Notice} tone="danger" title="What went wrong">${problems.slice(-4).map((p) => html`<p>${p}</p>`)}</${Notice}>`}
      <div class="q-result__actions">
        <${Button} variant="primary" size="lg" icon="refresh-cw" onClick=${onRetry}>Try again</${Button}>
        <${Button} size="lg" variant="ghost" icon="arrow-left" onClick=${onBack}>Back to review</${Button}>
      </div>
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ the wizard */
export function Wizard({ schema, status, edition, api, user, only, onFinished, navigate, links = [], toast, startAt }) {
    const allModules = schema?.modules || [];
    const modules = useMemo(() => (only && only.length ? allModules.filter((m) => only.includes(m.id)) : allModules),
        [allModules, only && only.join(",")]);
    const steps = useMemo(() => buildSteps(modules, edition), [modules, edition]);
    // decided once: a first run stays a first run after `status` turns done at its end
    const [editing] = useState(() => !!(only && only.length) || !!status?.done);
    const key = draftKey(edition, only);
    const saved = useMemo(() => readStore(key, null, "session"), [key]);

    const [phase, setPhase] = useState(startAt || (only && only.length ? "step" : "intro"));
    const [index, setIndex] = useState(0);
    const [maxReached, setMaxReached] = useState(0);
    const [enabled, setEnabled] = useState(() => Object.fromEntries(modules.map((m) => [m.id, isEnabledInitially(m, status)])));
    const [values, setValues] = useState(() => Object.fromEntries(modules.map((m) => [m.id, initialValues(m.fields || [])])));
    const [errors, setErrors] = useState({});
    const [lines, setLines] = useState([]);
    const [busy, setBusy] = useState(false);
    const head = useRef(null);
    const linesRef = useRef([]);

    // keep a draft (no secrets) so a reload does not lose the person's choices
    useEffect(() => {
        if (phase === "intro" || phase === "apply" || phase === "done") return;
        writeStore(key, { index, maxReached, phase, enabled, values: draftValues(modules, values) }, "session");
    }, [phase, index, enabled, values]);

    const focusHead = () => setTimeout(() => {
        if (head.current) head.current.focus({ preventScroll: true });
        const scroller = document.scrollingElement || document.documentElement;
        if (scroller && scroller.scrollTo) scroller.scrollTo({ top: 0, behavior: reducedMotion() ? "auto" : "smooth" });
    }, 0);

    const go = (p, i = index) => {
        setPhase(p);
        setIndex(i);
        if (p === "step") setMaxReached((m) => Math.max(m, i));
        if (p === "review") setMaxReached(steps.length);
        focusHead();
    };

    const resume = () => {
        if (!saved) return;
        setEnabled((e) => ({ ...e, ...saved.enabled }));
        setValues((v) => {
            const n = { ...v };
            for (const [id, vals] of Object.entries(saved.values || {})) if (n[id]) n[id] = { ...n[id], ...vals };
            return n;
        });
        setMaxReached(Math.min(saved.maxReached || 0, steps.length));
        go(saved.phase === "review" ? "review" : "step", Math.min(saved.index || 0, steps.length - 1));
    };

    const onChange = useCallback((moduleId) => (k, v) => {
        setValues((all) => ({ ...all, [moduleId]: { ...all[moduleId], [k]: v } }));
        setErrors((e) => (e[moduleId] && e[moduleId][k] ? { ...e, [moduleId]: { ...e[moduleId], [k]: undefined } } : e));
    }, []);
    const onValues = useCallback((moduleId) => (patch) => {
        setValues((all) => ({ ...all, [moduleId]: { ...all[moduleId], ...patch } }));
    }, []);

    const next = () => {
        const step = steps[index];
        const errs = validateStep(step, enabled, values);
        if (Object.keys(errs).length) {
            setErrors(errs);
            setTimeout(() => {
                const el = document.querySelector(".q-module.has-error .has-error, .q-module.has-error");
                if (el) {
                    if (el.scrollIntoView) el.scrollIntoView({ behavior: reducedMotion() ? "auto" : "smooth", block: "center" });
                    const input = el.querySelector("input,select,textarea,button");
                    if (input) input.focus({ preventScroll: true });
                }
            }, 0);
            return;
        }
        setErrors({});
        if (index < steps.length - 1) go("step", index + 1);
        else go("review");
    };
    const back = () => {
        if (phase === "review") go("step", steps.length - 1);
        else if (index > 0) go("step", index - 1);
        else if (!(only && only.length)) go("intro");
        else if (navigate) navigate("#/wizard");
    };

    const apply = async () => {
        // validate everything once more: a step may have been skipped by jumping
        for (let i = 0; i < steps.length; i++) {
            const errs = validateStep(steps[i], enabled, values);
            if (Object.keys(errs).length) { setErrors(errs); go("step", i); return; }
        }
        const payload = buildPayload(modules, enabled, values, user?.name);
        linesRef.current = [];
        setLines([]);
        setBusy(true);
        go("apply");
        let result = "FAILED";
        try {
            const run = api.apply(payload, {
                only: only && only.length ? only : undefined,
                onLine: (line) => { linesRef.current = [...linesRef.current, line]; setLines(linesRef.current); },
            });
            result = await run.promise;
        } catch (e) {
            linesRef.current = [...linesRef.current, `! ${e.message || e}`, "FAILED"];
            setLines(linesRef.current);
        }
        setBusy(false);
        // passwords are sent once and then forgotten
        setValues((all) => {
            const n = { ...all };
            for (const m of modules) for (const f of m.fields || []) if (f.type === "password" && n[m.id]) n[m.id] = { ...n[m.id], [f.key]: "", [`${f.key}__confirm`]: "" };
            return n;
        });
        if (result === "DONE") {
            writeStore(key, undefined, "session");
            setPhase("done");
            if (onFinished) onFinished();
            if (toast) toast({ tone: "success", title: editing ? "Changes applied" : "Setup finished" });
        } else {
            setPhase("failed");
        }
        focusHead();
    };

    if (!modules.length) {
        return html`<${EmptyState} icon="wand-sparkles" title="Nothing to set up here"
            body="This server did not offer any setup steps. Check that the quorate-os package is installed."/>`;
    }

    if (phase === "intro") {
        return html`<div class="q-wizard q-wizard--intro">
          <${Intro} edition=${edition} status=${status} steps=${steps} onStart=${() => go("step", 0)}
            resume=${saved && saved.phase !== "intro"} onResume=${resume} editing=${editing}/></div>`;
    }

    const step = steps[index];
    const total = steps.length + 1;
    const position = phase === "review" ? total : index + 1;
    const errCount = Object.values(errors).reduce((n, e) => n + Object.values(e).filter(Boolean).length, 0);
    const running = phase === "apply";
    const pct = running ? Math.min(0.94, 1 - Math.exp(-(lines.filter((l) => String(l).trim().startsWith("»")).length) / Math.max(4, modules.length * 1.6))) : phase === "done" ? 1 : 0;

    return html`<div class=${cx("q-wizard", `is-${phase}`)}>
      ${(phase === "step" || phase === "review") && html`<aside class="q-wizard__rail">
        <p class="q-wizard__railtitle">${editing ? "Change setup" : "Setup"}</p>
        <${Stepper} steps=${steps} index=${index} phase=${phase} maxReached=${maxReached}
          onJump=${(i) => (i >= steps.length ? go("review") : go("step", i))}/>
        <p class="q-wizard__railnote"><${Icon} name="lock" size=${13}/> Nothing changes until you review and apply.</p>
      </aside>`}
      <div class="q-wizard__main">
        ${(phase === "step" || phase === "review") && html`<div class="q-wizard__mobilebar" aria-hidden="true">
          <span>Step ${position} of ${total}</span><span>${phase === "review" ? "Review" : step.title}</span>
          <${Progress} value=${position / total} label="Setup progress"/></div>`}

        ${phase === "step" && html`<div class="q-step" key=${`s${index}`}>
          <header class="q-step__head">
            <p class="q-eyebrow"><${Icon} name=${step.icon} size=${14}/>Step ${index + 1} of ${total}</p>
            <h1 class="q-step__title" tabindex="-1" ref=${head}>${step.title}</h1>
            ${step.blurb && html`<p class="q-step__blurb">${step.blurb}</p>`}
          </header>
          ${errCount > 0 && html`<${Notice} tone="danger" title=${errCount === 1 ? "One thing needs your attention" : `${errCount} things need your attention`}>
            Look for the messages in red below.</${Notice}>`}
          <div class="q-step__modules">
            ${step.modules.map((m) => html`<${ModuleBlock} key=${m.id} module=${m} on=${enabled[m.id] !== false}
                onToggle=${(v) => setEnabled((e) => ({ ...e, [m.id]: v }))} values=${values[m.id] || {}} all=${values}
                errors=${errors[m.id]} onChange=${onChange(m.id)} onValues=${onValues(m.id)} api=${api}/>`)}
          </div>
        </div>`}

        ${phase === "review" && html`<div class="q-step" key="review">
          <header class="q-step__head">
            <p class="q-eyebrow"><${Icon} name="list-checks" size=${14}/>Step ${total} of ${total}</p>
            <h1 class="q-step__title" tabindex="-1" ref=${head}>Review</h1>
            <p class="q-step__blurb">Here is what Quorate will ${editing ? "change" : "set up"}. Nothing happens until you press
              ${editing ? " Apply changes" : " Set up this server"}.</p>
          </header>
          <${Review} steps=${steps} enabled=${enabled} values=${values} onEdit=${(i) => go("step", i)} editing=${false}/>
          <${Notice} tone="accent" icon="clock" title="What happens next">
            Quorate sets everything up in order and shows each step as it goes. It usually takes 5 to 15 minutes;
            keep this page open. You can run it again any time: it only changes what is different.</${Notice}>
        </div>`}

        ${running && html`<div class="q-step q-apply" key="apply">
          <header class="q-step__head q-apply__head">
            <div class="q-apply__mark"><${Mark} size=${44} dod=${isDod(edition)} spin=${true}/></div>
            <div><h1 class="q-step__title" tabindex="-1" ref=${head}>${editing ? "Applying your changes" : "Setting up your server"}</h1>
              <p class="q-step__blurb">This can take a few minutes. Keep this page open.</p></div>
          </header>
          <${Progress} value=${pct} label="Setup progress" class="q-apply__progress"/>
          <${ProgressLog} lines=${lines} state="running"/>
        </div>`}

        ${(phase === "done" || phase === "failed") && html`<div class="q-step q-finish" key="finish">
          <span tabindex="-1" ref=${head} class="q-visually-hidden">${phase === "done" ? "Finished" : "Stopped"}</span>
          <${Result} ok=${phase === "done"} editing=${editing} lines=${lines} links=${links} edition=${edition}
            onHome=${() => navigate && navigate("#/home")} onBack=${() => go("review")} onRetry=${apply}/>
          <details class="q-finish__log"><summary>Show what it did</summary>
            <${ProgressLog} lines=${lines} state=${phase === "done" ? "done" : "failed"}/></details>
        </div>`}

        ${(phase === "step" || phase === "review") && html`<footer class="q-wizard__footer">
          <${Button} variant="ghost" icon="arrow-left" onClick=${back}>${phase === "step" && index === 0 && only && only.length ? "Cancel" : "Back"}</${Button}>
          <span class="q-wizard__count">${position} / ${total}</span>
          ${phase === "step" ? html`<${Button} variant="primary" iconRight="arrow-right" onClick=${next}>
              ${index === steps.length - 1 ? "Review" : "Continue"}</${Button}>`
          : html`<${Button} variant="primary" icon="rocket" loading=${busy} onClick=${apply}>
              ${editing ? "Apply changes" : "Set up this server"}</${Button}>`}
        </footer>`}
      </div>
    </div>`;
}
