/* Setup: the first-run wizard (U5, ui/firstrun.js), and afterwards the place to change any module
 * (#/wizard/<module-id>, or #/wizard/all for every step; U1's engine, ui/wizard.js).
 * The first run also opens again after setup while its finish screen still has invites to hand out. */
import { html, useState, useEffect, Wizard, PageHeader, Card, Button, Badge, Icon, Skeleton, EmptyState, Notice,
    buildSteps, MODULE_ICONS, appsOf } from "../ui/index.js";
import { FirstRun, ensureStyles } from "../ui/firstrun.js";
import { loadDraft } from "../ui/firstrun-plan.js";

ensureStyles();

export const id = "wizard";
export const title = "Setup";
export const icon = "wand-sparkles";
export const order = 900;
export const group = "System";
export const editions = "*";

function Loading() {
    return html`<div class="q-page q-page--narrow" aria-busy="true">
      <${Skeleton} width="30%" height=${14}/><div class="q-gap"></div><${Skeleton} width="55%" height=${34}/>
      <div class="q-gap"></div><${Skeleton} lines=${3}/><div class="q-gap-lg"></div>
      <${Skeleton} height=${180} radius=${16}/><div class="q-gap"></div><${Skeleton} height=${120} radius=${16}/></div>`;
}

function Overview({ schema, ctx }) {
    const steps = buildSteps(schema.modules || [], ctx.edition);
    const mods = ctx.status?.modules || {};
    return html`<div class="q-page">
      <${PageHeader} eyebrow="System" icon="wand-sparkles" title="Setup"
        subtitle="Change any part of how this server is set up. Nothing changes until you review and apply."
        actions=${html`<${Button} variant="primary" icon="wand-sparkles" href="#/wizard/all">Go through every step</${Button}>`}/>
      <div class="q-setup-grid">
        ${steps.map((s) => html`<${Card} key=${s.group} icon=${s.icon} title=${s.title} subtitle=${s.blurb} flush>
          <ul class="q-setup-list">${s.modules.map((m) => {
            const st = mods[m.id] || {};
            const on = !m.optional || (typeof st.enabled === "boolean" ? st.enabled : !!m.default_enabled);
            return html`<li key=${m.id} class="q-setup-item">
              <span class="q-setup-item__icon"><${Icon} name=${m.icon || MODULE_ICONS[m.id] || "settings"} size=${17}/></span>
              <div class="q-setup-item__text"><p class="q-setup-item__title">${m.title}
                ${m.optional && html` <${Badge} tone=${on ? "success" : "neutral"} dot=${true}>${on ? "On" : "Off"}</${Badge}>`}</p>
                ${m.summary && html`<p class="q-setup-item__summary">${m.summary}</p>`}</div>
              <${Button} size="sm" variant="ghost" iconRight="chevron-right" href=${`#/wizard/${encodeURIComponent(m.id)}`}
                aria-label=${`Change ${m.title}`}>Change</${Button}>
            </li>`;
          })}</ul>
        </${Card}>`)}
      </div>
    </div>`;
}

/** Read a file any user may read (the notice templates); null when it is not there. */
export function readText(path, cockpit = typeof window !== "undefined" ? window.cockpit : null) {
    if (!cockpit || !cockpit.file) return Promise.resolve(null);
    const f = cockpit.file(path);
    return Promise.resolve(f.read()).catch(() => null).finally(() => { if (f.close) f.close(); });
}

/** The first-run wizard shows while setup is not done, and after it while its finish screen is still open. */
export function wantsFirstRun(status, edition) {
    if (!status?.done) return true;
    const d = loadDraft(edition);
    return !!d && (d.phase === "finish" || d.phase === "apply");
}

export function Page({ ctx }) {
    const [schema, setSchema] = useState(null);
    const [error, setError] = useState(null);
    // a first run stays in the wizard to its finish screen, even though status turns "done" when it finishes
    const [firstRun] = useState(() => wantsFirstRun(ctx.status, ctx.edition));
    const load = () => {
        setError(null);
        ctx.api.schema().then(setSchema).catch((e) => setError(e));
    };
    useEffect(load, []);
    const sub = ctx.route.rest[0];
    if (error) {
        return html`<div class="q-page q-page--narrow"><${EmptyState} icon="circle-exclamation-point" title="Could not read the setup steps"
            body=${error.message || String(error)} action=${html`<${Button} icon="refresh-cw" onClick=${load}>Try again</${Button}>`}/></div>`;
    }
    if (!schema) return html`<${Loading}/>`;
    if (!sub && firstRun) {
        return html`<div class="q-page q-page--wizard">
          <${FirstRun} schema=${schema} status=${ctx.status} edition=${ctx.edition} api=${ctx.api} user=${ctx.user}
            navigate=${ctx.navigate} toast=${ctx.toast} refresh=${ctx.refresh} onFinished=${() => {}} readFile=${(p) => (ctx.api && ctx.api.readText ? ctx.api.readText(p) : readText(p))}/>
        </div>`;
    }
    if (!sub) return html`<${Overview} schema=${schema} ctx=${ctx}/>`;
    const only = sub !== "all" ? sub.split(",") : null;
    if (only && !(schema.modules || []).some((m) => only.includes(m.id))) {
        return html`<div class="q-page q-page--narrow"><${Notice} tone="warning" title="There is no such setup step">
            <p><a class="q-link" href="#/wizard">Back to Setup</a></p></${Notice}></div>`;
    }
    return html`<div class="q-page q-page--wizard">
      <${Wizard} key=${sub} schema=${schema} status=${ctx.status} edition=${ctx.edition} api=${ctx.api}
        user=${ctx.user} only=${only} onFinished=${ctx.refresh} navigate=${ctx.navigate} toast=${ctx.toast}
        links=${appsOf(ctx.status).filter((a) => a.url)} startAt=${sub === "all" ? "intro" : undefined}/>
    </div>`;
}
