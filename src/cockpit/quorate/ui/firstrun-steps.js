/* First-run screens: Welcome (per edition), Purpose (presets), This machine (hardware discovery + the Basics
 * modules), Compliance (DOD: classification, system-use notice, FIPS, NIST network profile) and the generic step
 * that shows a group of modules as cards (U1's ModuleBlock). Used by ui/firstrun.js. */
import { html, useState, useEffect, useMemo } from "./html.js";
import { Icon } from "./icons.js";
import { Mark } from "./brand.js";
import { Button, Badge, Notice, Toggle } from "./primitives.js";
import { Modal } from "./overlay.js";
import { FieldList } from "./fields.js";
import { ModuleBlock } from "./wizard.js";
import { NOT_ACCREDITED, DOD_CONSENT_TEXT } from "./dod.js";
import { isDod, editionName } from "./theme.js";
import { cx } from "./util.js";
import {
    presetsFor, presetEffect, aiCapable, hardwareFacts, hardwareLine, machinePlan, profileName, DRIVER_STATES, fieldOf,
} from "./firstrun-plan.js";

/* ------------------------------------------------------------------------------------------------ welcome */

const WELCOME = {
    consumer: {
        title: (name) => (name ? `Hi ${name}. Let’s make this server yours.` : "Let’s make this server yours."),
        lead: "A few friendly questions, then Quorate sets up your apps, the people in your home, their phones and your own private AI. Nothing changes until you say so.",
        points: [
            ["layout-grid", "Your apps, ready", "Media, files and backups, each behind one sign-in."],
            ["users", "Everyone gets a way in", "An invite code for each person and each phone."],
            ["sparkles", "AI on your hardware", "Models and agents tuned to this machine. Your data stays here."],
            ["key-round", "Nothing preset", "Every password and key is made here, for you, and shown once."],
        ],
        time: "About 10 minutes",
    },
    desktop: {
        title: (name) => (name ? `Hi ${name}. Let’s set up your Quorate Desktop.` : "Let’s set up your Quorate Desktop."),
        lead: "Everything Quorate Server does, on the computer in front of you: apps, the people in your home, their devices and your own private AI.",
        points: [
            ["monitor", "A desktop and a server", "Use it every day while it serves your home."],
            ["users", "Everyone gets a way in", "An invite code for each person and each phone."],
            ["sparkles", "AI on your hardware", "Models and agents tuned to this machine. Your data stays here."],
            ["key-round", "Nothing preset", "Every password and key is made here, for you, and shown once."],
        ],
        time: "About 10 minutes",
    },
    dod: {
        title: () => "Set up this system for CUI work",
        lead: "This guided setup configures accounts, CIPHER, AI services and the NIST SP 800-171 / CMMC Level 2 hardening Quorate can cover. Nothing changes until you review and apply.",
        terms: [
            ["shield-check", "FIPS", "FIPS mode, turned on by the installer: only FIPS-approved algorithms are used. AlmaLinux 10's modules are not FIPS 140-3 validated yet."],
            ["file-text", "CUI", "Controlled Unclassified Information: sensitive government information that needs protection but is not classified."],
            ["cable", "Air gap", "Works with no internet at all. Models, drivers and updates come from the install image or USB."],
        ],
        time: "About 15 minutes",
    },
};

export function Welcome({ edition, status, user, steps, draft, onStart, onResume, onRestart }) {
    const dod = isDod(edition);
    const copy = dod ? WELCOME.dod : edition === "consumer-desktop" ? WELCOME.desktop : WELCOME.consumer;
    const first = String(user?.full_name || "").trim().split(/\s+/)[0] || "";
    const resumeStep = draft && steps.find((s) => s.id === draft.stepId);
    const resumable = draft && ["step", "review", "apply", "interrupted"].includes(draft.phase);
    const hw = status?.hardware;
    return html`<div class=${cx("q-intro q-fr-welcome", dod && "is-dod")}>
      <div class="q-fr-welcome__hero">
        <div class="q-intro__mark"><${Mark} size=${72} dod=${dod}/></div>
        <p class="q-eyebrow">${editionName(edition)}${status?.version ? ` · ${status.version}` : ""}</p>
        <h1 class="q-fr-welcome__title">${copy.title(dod ? "" : first)}</h1>
        <p class="q-fr-welcome__lead">${copy.lead}</p>
        ${resumable ? html`<div class="q-fr-resume" role="region" aria-label="Continue where you left off">
            <span class="q-fr-resume__icon"><${Icon} name="rotate-ccw" size=${18}/></span>
            <div class="q-fr-resume__text"><p class="q-fr-resume__title">Welcome back</p>
              <p class="q-fr-resume__body">${draft.phase === "apply" || draft.phase === "interrupted"
                  ? "Setup was interrupted while it ran. Your choices are kept; pick up where it stopped."
                  : `You were on ${resumeStep ? `“${resumeStep.title}”` : "the review"}${draft.presetTitle ? `, setting up a ${draft.presetTitle.toLowerCase()}` : ""}. Your choices are kept (passwords are never saved in the browser).`}</p></div>
            <div class="q-fr-resume__actions">
              <${Button} variant="primary" iconRight="arrow-right" onClick=${onResume} data-autofocus>Continue</${Button}>
              <${Button} variant="ghost" onClick=${onRestart}>Start over</${Button}>
            </div>
          </div>`
        : html`<div class="q-fr-welcome__cta">
            <${Button} variant="primary" size="lg" iconRight="arrow-right" onClick=${onStart} data-autofocus>${dod ? "Begin setup" : "Let’s go"}</${Button}>
            <p class="q-fr-welcome__time"><${Icon} name="clock" size=${14}/>${copy.time} · nothing changes until you press Set up</p>
          </div>`}
      </div>
      ${dod ? html`<dl class="q-fr-terms">${copy.terms.map(([icon, term, def]) => html`<div key=${term} class="q-fr-term">
          <dt><span class="q-fr-term__icon"><${Icon} name=${icon} size=${16}/></span>${term}</dt><dd>${def}</dd></div>`)}</dl>
        <${Notice} tone="info" icon="info" title="Not for classified information" class="q-fr-welcome__notice">${NOT_ACCREDITED}</${Notice}>`
      : html`<ul class="q-intro__features">${copy.points.map(([icon, title, body]) => html`
          <li key=${title} class="q-feature"><span class="q-feature__icon"><${Icon} name=${icon} size=${20}/></span>
            <p class="q-feature__title">${title}</p><p class="q-feature__body">${body}</p></li>`)}</ul>`}
      ${hw && hardwareLine(hw) && html`<div class="q-fr-welcome__hw"><${Icon} name="cpu" size=${15}/><span>Found: <b>${hardwareLine(hw)}</b></span></div>`}
      <ol class="q-fr-welcome__steps" aria-label="The steps">
        ${steps.map((s, i) => html`<li key=${s.id}><span class="q-fr-welcome__n">${i + 1}</span>${s.title}</li>`)}
        <li><span class="q-fr-welcome__n">${steps.length + 1}</span>Review</li>
      </ol>
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ purpose */

export function PurposeStep({ edition, modules, status, preset, onPreset, error }) {
    const presets = presetsFor(edition);
    const hw = status?.hardware;
    const aiHw = aiCapable(hw);
    return html`<div class="q-fr-purpose">
      ${error && html`<${Notice} tone="danger" title="Choose one to continue">Pick the closest match. You can change every part on the next steps.</${Notice}>`}
      <div class="q-fr-presets" role="radiogroup" aria-label="What is this machine for?">
        ${presets.map((p) => {
            const eff = presetEffect(p, modules);
            const on = preset === p.id;
            const chips = [...eff.apps.slice(0, 4), ...eff.on.filter((t) => !/vault|quiet fans/i.test(t)).slice(0, 3), ...(eff.ai ? [eff.ai] : [])];
            return html`<label key=${p.id} class=${cx("q-fr-preset", on && "is-on", p.custom && "is-custom")} data-preset=${p.id}>
              <input type="radio" class="q-visually-hidden" name="q-fr-preset" value=${p.id} checked=${on} onChange=${() => onPreset(p.id)}/>
              <span class="q-fr-preset__top">
                <span class="q-fr-preset__icon"><${Icon} name=${p.icon} size=${22}/></span>
                ${p.forAi && aiHw && html`<${Badge} tone="accent" icon="sparkles">Great on this machine</${Badge}>`}
                <span class="q-fr-preset__check" aria-hidden="true"><${Icon} name="check" size=${14} stroke=${3}/></span>
              </span>
              <span class="q-fr-preset__title">${p.title}${p.subtitle && html` <span class="q-fr-preset__sub">(${p.subtitle})</span>`}</span>
              <span class="q-fr-preset__lead">${p.lead}</span>
              ${chips.length > 0 && html`<span class="q-fr-preset__chips">${chips.map((c) => html`<span key=${c} class="q-fr-chip">${c}</span>`)}</span>`}
              ${eff.off.length > 0 && html`<span class="q-fr-preset__off">Off: ${eff.off.join(", ")}</span>`}
            </label>`;
        })}
      </div>
      <p class="q-fr-hint"><${Icon} name="info" size=${14}/>This only fills in sensible choices for the next steps. Nothing is set up until you review and apply.</p>
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ machine */

function MemoryBar({ total, gpu }) {
    if (!total || !gpu) return null;
    const pct = Math.max(5, Math.min(95, (gpu / total) * 100));
    return html`<div class="q-fr-membar" role="img" aria-label=${`${gpu} GB of ${total} GB for the GPU`}>
      <span class="q-fr-membar__track"><span class="q-fr-membar__gpu" ref=${(el) => el && el.style.setProperty("--w", `${pct}%`)}></span></span>
      <span class="q-fr-membar__legend"><span><i class="is-gpu"></i>GPU and AI ${gpu} GB</span><span><i></i>Apps and system ${Math.round(total - gpu)} GB</span></span>
    </div>`;
}

export function MachineStep({ step, status, modules, values, enabled, children }) {
    const hw = status?.hardware;
    const facts = hardwareFacts(hw);
    const plan = machinePlan(hw, status, modules, values);
    const hasAi = modules.some((m) => m.id === "ai");
    const things = [];
    if (hasAi && plan.runtime) {
        things.push({ icon: "sparkles", title: `AI with ${plan.runtime.name}`, body: plan.runtime.detail || "", tag: plan.runtime.source === "guess" ? "Suggested" : null });
    }
    if (hasAi && hw?.npu) things.push({ icon: "mic", title: "Speech on the NPU", body: "Transcription runs on the low-power AI engine, so the GPU stays free for chat." });
    if (plan.video && hw?.profile !== "cpu" && modules.some((m) => m.id === "stacks" || m.id === "apps")) {
        things.push({ icon: "film", title: "Hardware video for the media apps", body: "Plex and Jellyfin convert video on the GPU instead of the processor." });
    }
    if (hw?.profile === "cpu") things.push({ icon: "cpu", title: "Small AI models on the processor", body: "This machine has no graphics card Quorate can use for AI. Small models still work." });
    return html`<div class="q-fr-machine">
      ${hw ? html`<section class="q-fr-hw" aria-label="Found on this machine">
        <div class="q-fr-hw__head">
          <span class="q-fr-hw__glyph"><${Icon} name="cpu" size=${26}/></span>
          <div><p class="q-eyebrow">Found on this machine</p>
            <h2 class="q-fr-hw__name">${hw.machine || hw.cpu_model || "This machine"}</h2>
            ${profileName(hw) && html`<p class="q-fr-hw__profile">${profileName(hw)}${hw.arch ? ` · ${hw.arch}` : ""}</p>`}</div>
        </div>
        <ul class="q-fr-hw__facts">${facts.map((f) => html`<li key=${f.id} class="q-fr-fact" data-fact=${f.id}>
          <span class="q-fr-fact__icon"><${Icon} name=${f.icon} size=${17}/></span>
          <span class="q-fr-fact__label">${f.label}</span><span class="q-fr-fact__value">${f.value}</span>
          ${f.detail && html`<span class="q-fr-fact__detail">${f.detail}</span>`}</li>`)}</ul>
        ${hw.unified_memory && plan.gpuMemory && html`<${MemoryBar} total=${hw.memory_gb} gpu=${plan.gpuMemory}/>`}
      </section>` : html`<${Notice} tone="info" title="Quorate could not read this machine’s hardware">The defaults work anyway; AI settings can be changed later.</${Notice}>`}

      ${things.length > 0 && html`<section class="q-fr-plan" aria-labelledby="q-fr-plan-t">
        <h2 class="q-fr-section__title" id="q-fr-plan-t">What Quorate will do with it</h2>
        <ul class="q-fr-plan__list">${things.map((t) => html`<li key=${t.title} class="q-fr-plan__item">
          <span class="q-fr-plan__icon"><${Icon} name=${t.icon} size=${17}/></span>
          <div><p class="q-fr-plan__title">${t.title}${t.tag && html` <${Badge}>${t.tag}</${Badge}>`}</p>${t.body && html`<p class="q-fr-plan__body">${t.body}</p>`}</div></li>`)}</ul>
        ${plan.drivers.length > 0 && html`<div class="q-fr-drivers" aria-label="Drivers">
          <p class="q-fr-drivers__title"><${Icon} name="package" size=${14}/>Drivers and runtimes</p>
          <ul>${plan.drivers.map((d) => {
              const [tone, word] = DRIVER_STATES[d.state] || DRIVER_STATES.unknown;
              return html`<li key=${d.name}><span class="q-fr-drivers__name">${d.name}</span>
                ${d.detail && html`<span class="q-fr-drivers__detail">${d.detail}</span>`}<${Badge} tone=${tone} dot=${true}>${word}</${Badge}></li>`;
          })}</ul></div>`}
      </section>`}
      ${step.modules.length > 0 && html`<h2 class="q-fr-section__title q-fr-section__title--gap">Name it</h2>`}
      ${children}
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ DOD */

const NOTICE_DIR = "/usr/share/quorate/notices/";
const NOTICE_SUMMARY = {
    dod: "You are accessing a U.S. Government (USG) Information System (IS) that is provided for USG-authorized use only. By using this IS, you consent to monitoring, inspection and seizure of its data…",
    cui: "This computer system is provided by your organization for authorized use only. It stores, processes and transmits Controlled Unclassified Information (CUI)…",
};

/** The notice texts: the compliance module's own templates (action notice_templates), else the files of the DOD
 * desktop's notices package, else the built-in summary. */
function NoticeText({ option, readFile, full, templates }) {
    const [text, setText] = useState(null);
    useEffect(() => {
        let alive = true;
        const file = option.file || (option.value === "dod" ? "dod-notice-and-consent.txt" : option.value === "cui" ? "cui-system-use.txt" : null);
        if (!templates?.[option.value] && file && readFile) {
            Promise.resolve(readFile(NOTICE_DIR + file)).then((t) => alive && t && setText(String(t))).catch(() => {});
        }
        return () => { alive = false; };
    }, [option.value, templates]);
    const body = templates?.[option.value]?.text || text
        || (option.value === "dod" && full ? DOD_CONSENT_TEXT : NOTICE_SUMMARY[option.value] || option.help || "");
    if (full) return html`<div class="q-fr-notice__full">${body}</div>`;
    const first = body.split(/\n\s*\n/)[0];
    return html`<p class="q-fr-notice__preview">${first.length > 260 ? `${first.slice(0, 250).replace(/\s+\S*$/, "")}…` : first}</p>`;
}

export function DodStep({ step, values, enabled, setEnabled, onChange, onValues, errors, api, status, all, readFile, renderModule }) {
    const comp = step.modules.find((m) => m.id === "compliance");
    const fw = step.modules.find((m) => m.id === "firewall");
    const cv = values.compliance || {};
    // the level is `classification` in the contract, `level` in S4's module; lowest level first
    const classKey = fieldOf(comp, "classification") ? "classification" : "level";
    const classField = fieldOf(comp, classKey);
    const noticeField = fieldOf(comp, "notice");
    const bannerFields = ["banner_text", "banner_bottom"].map((k) => fieldOf(comp, k)).filter(Boolean);
    const [reading, setReading] = useState(null);
    const [templates, setTemplates] = useState(null);
    useEffect(() => {
        let alive = true;
        if (noticeField && api && api.action) {
            Promise.resolve(api.action("compliance", "notice_templates", {}))
                .then((r) => alive && r && r.values && r.values.templates && setTemplates(r.values.templates)).catch(() => {});
        }
        return () => { alive = false; };
    }, []);
    const fips = status?.modules?.compliance?.fips;
    const fipsField = fieldOf(comp, "fips") || fieldOf(comp, "fips_info");
    const levels = ["UNCLASSIFIED", "CUI"].map((v) => (classField?.options || []).find((o) => o.value === v)).filter(Boolean);
    const custom = new Set([classKey, "notice", "fips", "fips_info", "not_accredited", ...bannerFields.map((f) => f.key)]);
    const rest = comp ? { ...comp, fields: (comp.fields || []).filter((f) => !custom.has(f.key)) } : null;
    const nistOpt = fw && (fieldOf(fw, "profile")?.options || []).find((o) => o.nist || ["nist", "cmmc", "strict"].includes(o.value));
    const nistOn = !!(fw && enabled.firewall !== false && nistOpt && values.firewall?.profile === nistOpt.value);
    const setNist = (on) => {
        if (!fw) return;
        if (fw.optional) setEnabled("firewall", on);
        const prof = fieldOf(fw, "profile");
        if (on && nistOpt) onChange("firewall")("profile", nistOpt.value);
        if (!on && !fw.optional && prof) {
            const other = (prof.options || []).find((o) => o !== nistOpt);
            if (other) onChange("firewall")("profile", other.value);
        }
    };
    const others = step.modules.filter((m) => m.id !== "compliance" && m.id !== "firewall");
    const cerr = errors.compliance || {};
    return html`<div class="q-fr-dod">
      ${classField && html`<section class="q-fr-card" aria-labelledby="q-fr-class-t" data-module="compliance" data-key="classification">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="flag" size=${18}/></span>
          <div><h2 class="q-fr-card__title" id="q-fr-class-t">Classification level</h2>
            <p class="q-fr-card__sub">The highest level of information this system will hold. It sets the banner on every screen and the marking of new files.</p></div></header>
        <div class="q-fr-card__body"><div class="q-fr-levels" role="radiogroup" aria-labelledby="q-fr-class-t">
          ${levels.map((o) => html`<label key=${o.value} class=${cx("q-fr-level", `q-fr-level--${o.value.toLowerCase()}`, cv[classKey] === o.value && "is-on")}>
            <input type="radio" class="q-visually-hidden" name="q-fr-class" value=${o.value} checked=${cv[classKey] === o.value}
              onChange=${() => onChange("compliance")(classKey, o.value)}/>
            <span class="q-fr-level__strip">${o.value}</span>
            <span class="q-fr-level__text">${o.value === "CUI" ? "Controlled Unclassified Information: contract data, export-controlled, privacy, law enforcement and the like."
                : "Only public or unclassified information. No CUI may be stored or processed."}</span>
          </label>`)}
        </div>
        <p class="q-fr-accredit"><${Icon} name="shield-exclamation-point" size=${16}/><span><b>Not accredited for classified information.</b> ${NOT_ACCREDITED.replace(/^Quorate is not accredited for classified information\.\s*/, "")}</span></p>
        ${cerr[classKey] && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${cerr[classKey]}</p>`}
        ${bannerFields.length > 0 && html`<div class="q-fr-dod__banner"><${FieldList} fields=${bannerFields} values=${cv} all=${all} errors=${cerr}
            onChange=${onChange("compliance")} onValues=${onValues("compliance")} idPrefix="f-compliance-banner"/></div>`}
      </div></section>`}

      ${noticeField && html`<section class="q-fr-card" aria-labelledby="q-fr-notice-t" data-module="compliance" data-key="notice">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="scroll-text" size=${18}/></span>
          <div><h2 class="q-fr-card__title" id="q-fr-notice-t">System-use notice</h2>
            <p class="q-fr-card__sub">Shown before every sign-in: the desktop, the Control Center, SSH and the console. People must accept it to continue.</p></div></header>
        <div class="q-fr-card__body"><div class="q-fr-notices" role="radiogroup" aria-labelledby="q-fr-notice-t">
          ${(noticeField.options || []).map((o) => html`<div key=${o.value} class=${cx("q-fr-notice", cv.notice === o.value && "is-on")}>
            <label class="q-fr-notice__pick">
              <input type="radio" class="q-visually-hidden" name="q-fr-notice" value=${o.value} checked=${cv.notice === o.value}
                onChange=${() => onChange("compliance")("notice", o.value)}/>
              <span class="q-choice__mark" aria-hidden="true"></span>
              <span><span class="q-fr-notice__label">${o.label}</span><span class="q-fr-notice__help">${o.help}</span></span>
            </label>
            <${NoticeText} option=${o} readFile=${readFile} templates=${templates}/>
            ${o.value !== "custom" && html`<button type="button" class="q-fr-linkbtn" onClick=${() => setReading(o)}><${Icon} name="book-open" size=${14}/>Read the whole notice</button>`}
          </div>`)}
        </div></div>
        <${Modal} open=${!!reading} onClose=${() => setReading(null)} title=${reading ? reading.label : ""} icon="scroll-text" size="lg"
          description=${reading?.value === "dod" ? "The Standard Mandatory DoD Notice and Consent Banner, word for word (it must not be edited)." : "You can edit a copy for your organization later, ideally with your counsel."}
          footer=${html`<${Button} variant="primary" onClick=${() => { onChange("compliance")("notice", reading.value); setReading(null); }}>Use this notice</${Button}>`}>
          ${reading && html`<${NoticeText} option=${reading} readFile=${readFile} full=${true} templates=${templates}/>`}
        </${Modal}>
      </section>`}

      <section class="q-fr-card q-fr-fips" aria-label="FIPS mode">
        <header class="q-fr-card__head">
          <span class=${cx("q-fr-card__icon", fips === false ? "q-tone--warning" : "q-tone--success")}><${Icon} name=${fips === false ? "shield-exclamation-point" : "shield-check"} size=${18}/></span>
          <div><h2 class="q-fr-card__title">FIPS 140 mode ${fips === false ? html`<${Badge} tone="warning" dot=${true}>Off</${Badge}>` : fips === true || fipsField ? html`<${Badge} tone="success" dot=${true}>On</${Badge}>` : html`<${Badge}>Checked during setup</${Badge}>`}</h2>
            <p class="q-fr-card__sub">${fips === false
                ? "This system is not in FIPS mode, so it cannot protect CUI yet. Install from the Quorate DOD media (it turns FIPS on from the start), or turn it on from a terminal with fips-mode-setup --enable and restart."
                : "Set by the installer: only FIPS-approved algorithms are used. AlmaLinux 10's modules are not FIPS 140-3 validated yet (Compliance shows 3.13.11 as a gap). Tailscale and WireGuard are not FIPS-approved, so remote access for CUI uses IPsec."}</p></div>
        </header>
      </section>

      ${fw && html`<section class=${cx("q-fr-card", nistOn && "is-on")} data-module="firewall" aria-labelledby="q-fr-nist-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="shield" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-nist-t">NIST SP 800-171 network profile <${Badge}>Optional</${Badge}></h2>
            <p class="q-fr-card__sub">${nistOpt?.help || "Deny by default: only the services in use, only from the networks you list."} Covers 3.13.1 and 3.13.6. Leave it off if another firewall already does this for your network.</p></div>
          <${Toggle} checked=${nistOn} onChange=${setNist} aria-label="Use the NIST SP 800-171 network profile"/>
        </header>
        ${enabled.firewall !== false && html`<div class="q-fr-card__body"><${FieldList} fields=${(fw.fields || []).filter((f) => f.key !== "profile" || !nistOpt)}
            values=${values.firewall || {}} all=${all} errors=${errors.firewall || {}} onChange=${onChange("firewall")} onValues=${onValues("firewall")}
            ctx=${{ runAction: (n, p) => api.action("firewall", n, p) }} idPrefix="f-firewall"/></div>`}
      </section>`}

      ${rest && rest.fields.length > 0 && renderModule({ ...rest, title: "Hardening and evidence", summary: rest.summary, icon: "clipboard-check" })}
      ${others.map((m) => renderModule(m))}
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ modules */

/** A step that is just modules as cards (U1's ModuleBlock). */
export function ModulesStep({ step, renderModule }) {
    return html`<div class="q-step__modules">${step.modules.map((m) => renderModule(m))}</div>`;
}

export { ModuleBlock };
