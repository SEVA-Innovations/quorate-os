/* First-run review (grouped by what will happen), apply (live progress per module, retry one module with
 * `apply --only`), the finish screen (invites, device codes, the "trust this server" code, next steps, apps) and the
 * screen shown when a setup was interrupted (the browser closed while it ran). */
import { html, useState, useEffect, useRef } from "./html.js";
import { Icon } from "./icons.js";
import { Mark } from "./brand.js";
import { Avatar, Badge, Button, Card, KeyValue, Notice, Progress } from "./primitives.js";
import { formatValue, INPUT_TYPES, isVisible } from "./fields.js";
import { ProgressLog } from "./progress.js";
import { QR } from "./qr.js";
import { SecretReveal } from "./secret.js";
import { AppTile } from "./apps.js";
import { MODULE_ICONS } from "./wizard.js";
import { NOT_ACCREDITED } from "./dod.js";
import { isDod } from "./theme.js";
import { cx } from "./util.js";
import {
    outcomes, fieldOf, groupLabel, rolesFor, roleOf, availableGroups, kindOf, DEVICE_KINDS, LOGIN_KINDS, CRED_KINDS,
    machinePlan, modelInfo, QUEUES, FR_ICONS,
} from "./firstrun-plan.js";

const iconOf = (m) => m.icon || MODULE_ICONS[m.id] || FR_ICONS[m.id] || "settings";
const isOn = (m, enabled) => !m.optional || enabled[m.id] !== false;

/** U1's review lines for one module: visible input fields in plain words. */
export function moduleItems(m, values, all, skip = new Set()) {
    const vals = values[m.id] || {};
    return (m.fields || []).filter((f) => INPUT_TYPES.has(f.type) && !skip.has(f.key) && isVisible(f, vals, all) && f.review !== false && !f.stack)
        .map((f) => [f.label || f.key, html`<span class=${cx(f.type === "password" && "q-review__secret")}>
          ${f.type === "password" && html`<${Icon} name="lock" size=${13}/>`}${formatValue(f, vals[f.key])}</span>`]);
}

function stackLabels(m, values) {
    const vals = values[m.id] || {};
    const out = [];
    for (const f of m.fields || []) {
        if (f.type === "toggle" && f.stack && vals[f.key]) out.push(f.label || f.key);
        if (f.type === "multiselect" && (m.id === "stacks" || f.key === "stacks")) {
            for (const o of f.options || []) if ((vals[f.key] || []).includes(o.value)) out.push(o.label);
        }
    }
    return out;
}

function Chips({ items, tone }) {
    if (!items.length) return null;
    return html`<span class="q-fr-chips">${items.map((t) => html`<span key=${t} class=${cx("q-fr-chip", tone && `q-fr-chip--${tone}`)}>${t}</span>`)}</span>`;
}

function ModLine({ m, on, children }) {
    return html`<div class="q-review__mod">
      <div class="q-review__modhead"><${Icon} name=${iconOf(m)} size=${15}/><span class="q-review__modtitle">${m.title}</span>
        ${m.optional && html`<${Badge} tone=${on ? "success" : "neutral"} dot=${true}>${on ? "On" : "Off"}</${Badge}>`}</div>
      ${on && children}
    </div>`;
}

export function Review({ modules, steps, edition, enabled, values, queue, user, status, onEdit }) {
    const dod = isDod(edition);
    const groups = outcomes(modules, steps, edition);
    const identity = modules.find((m) => m.id === "identity");
    const roles = rolesFor(edition, availableGroups(identity, status, edition));
    const off = modules.filter((m) => m.optional && enabled[m.id] === false);
    const plan = machinePlan(status?.hardware, status, modules, values);
    const body = (g) => {
        if (g.id === "people") {
            const logins = modules.find((m) => m.id === "logins");
            return html`<ul class="q-fr-rpeople">
                <li><${Avatar} name=${user?.full_name || user?.name || "You"} size=${28}/><span><b>${user?.full_name || user?.name || "You"}</b> · Administrator</span></li>
                ${queue.people.map((p) => {
                    const r = roleOf(p.groups, roles);
                    return html`<li key=${p.id}><${Avatar} name=${p.name} size=${28}/><span><b>${p.name}</b> <span class="q-mono q-muted">@${p.username}</span> · ${r ? r.label : p.groups.map((x) => groupLabel(x, identity)).join(", ")}</span></li>`;
                })}
              </ul>
              ${!queue.people.length && html`<p class="q-fr-muted">Just you for now. Add people any time on the People page.</p>`}
              ${identity && moduleItems(identity, values, values).length > 0 && html`<${KeyValue} items=${moduleItems(identity, values, values)}/>`}
              ${logins && html`<${ModLine} m=${logins} on=${isOn(logins, enabled)}>
                ${queue.logins.length ? html`<${Chips} items=${queue.logins.map((l) => `${l.name} (${kindOf(LOGIN_KINDS, l.kind).label})`)}/>` : html`<p class="q-fr-muted">No logins added.</p>`}</${ModLine}>`}`;
        }
        if (g.id === "devices") {
            const ra = modules.find((m) => m.id === "remote-access");
            const vault = modules.find((m) => m.id === "vault");
            const gw = modules.find((m) => m.id === "gateway");
            return html`
              ${gw && isOn(gw, enabled) && html`<p class="q-fr-rline"><${Icon} name="badge-check" size=${15}/>A code to trust this server, for every phone and laptop</p>`}
              ${ra && html`<${ModLine} m=${ra} on=${isOn(ra, enabled)}>
                ${queue.devices.length > 0 && html`<${Chips} items=${queue.devices.map((d) => d.name)}/>`}
                ${moduleItems(ra, values, values).length > 0 && html`<${KeyValue} items=${moduleItems(ra, values, values)}/>`}</${ModLine}>`}
              ${vault && html`<${ModLine} m=${vault} on=${isOn(vault, enabled)}>
                ${queue.creds.length > 0 && html`<${Chips} items=${queue.creds.map((c) => `${c.name} (${kindOf(CRED_KINDS, c.kind).label})`)}/>`}
                ${moduleItems(vault, values, values).length > 0 && html`<${KeyValue} items=${moduleItems(vault, values, values)}/>`}</${ModLine}>`}`;
        }
        return html`${g.modules.map((m) => {
            const on = isOn(m, enabled);
            if (m.id === "stacks" || m.id === "apps") {
                return html`<${ModLine} key=${m.id} m=${m} on=${on}><${Chips} items=${stackLabels(m, values)}/>
                  ${moduleItems(m, values, values, new Set(["stacks"])).length > 0 && html`<${KeyValue} items=${moduleItems(m, values, values, new Set(["stacks"]))}/>`}</${ModLine}>`;
            }
            if (m.id === "ai") {
                const models = fieldOf(m, "models");
                const agents = fieldOf(m, "agents");
                const pick = (f, k) => (f ? (f.options || []).filter((o) => (values.ai?.[k] || []).includes(o.value)) : []);
                return html`<${ModLine} key=${m.id} m=${m} on=${on}>
                  ${plan.runtime && html`<p class="q-fr-rline"><${Icon} name="server" size=${15}/>Model server: <b>${plan.runtime.name}</b></p>`}
                  ${models && models.type === "multiselect" && html`<${Chips} items=${pick(models, "models").map((o) => { const s = modelInfo(o).size; return s ? `${o.label} · ${s < 1 ? `${Math.round(s * 1000)} MB` : `${s} GB`}` : o.label; })}/>`}
                  ${agents && agents.type === "multiselect" && pick(agents, "agents").length > 0 && html`<p class="q-fr-rline"><${Icon} name="bot" size=${15}/>Agents: ${pick(agents, "agents").map((o) => o.label).join(", ")}</p>`}
                  ${queue.models.length > 0 && html`<p class="q-fr-rline"><${Icon} name="package" size=${15}/>Then add: ${queue.models.map((x) => x.name).join(", ")}</p>`}
                  ${moduleItems(m, values, values, new Set(["models", "agents"])).length > 0 && html`<${KeyValue} items=${moduleItems(m, values, values, new Set(["models", "agents"]))}/>`}
                </${ModLine}>`;
            }
            if (m.id === "compliance") {
                const level = (values.compliance?.classification ?? values.compliance?.level);
                const notice = fieldOf(m, "notice");
                const no = notice && (notice.options || []).find((o) => o.value === values.compliance?.notice);
                return html`<div class="q-review__mod" key=${m.id}>
                  ${level && html`<p class=${cx("q-fr-rlevel", `q-fr-rlevel--${String(level).toLowerCase()}`)}>${level}</p>`}
                  ${no && html`<p class="q-fr-rline"><${Icon} name="scroll-text" size=${15}/>${no.label} before every sign-in</p>`}
                  <${KeyValue} items=${moduleItems(m, values, values, new Set(["classification", "level", "notice"]))}/>
                  <p class="q-fr-rnote"><${Icon} name="info" size=${13}/>${NOT_ACCREDITED}</p></div>`;
            }
            const items = moduleItems(m, values, values);
            return html`<${ModLine} key=${m.id} m=${m} on=${on}>${items.length > 0 && html`<${KeyValue} items=${items}/>`}</${ModLine}>`;
        })}`;
    };
    return html`<div class="q-review q-fr-review">
      ${groups.map((g) => html`<${Card} key=${g.id} icon=${g.icon} title=${g.title} class="q-review__card"
          actions=${g.stepId && html`<${Button} size="sm" variant="ghost" icon="pencil" onClick=${() => onEdit(g.stepId)}
            aria-label=${`Change ${g.title}`}>Change</${Button}>`}>
        <div class="q-review__mods">${body(g)}</div></${Card}>`)}
      ${off.length > 0 && html`<${Card} icon="circle-dot" title="Left off for now" class="q-review__card"
          subtitle="Turn any of these on later from Setup.">
        <${Chips} items=${off.map((m) => m.title)} tone="muted"/></${Card}>`}
      ${dod ? null : null}
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ apply */

const ROW_STATE = {
    waiting: ["neutral", "Waiting"], active: ["accent", "Working"], done: ["success", "Done"], failed: ["danger", "Failed"],
    skipped: ["warning", "Skipped"],
};

const ACTION_WORD = {
    people: (i) => `Invite ${i.name}`, logins: (i) => `Login for ${i.name}`, devices: (i) => `Code for ${i.name}`,
    creds: (i) => `Password for ${i.name}`, models: (i) => (i.url ? `Add ${i.name}` : "Look for AI packs on USB drives"),
};

export function actionTitle(kind, item) {
    return (ACTION_WORD[kind] || ((x) => x.name))(item);
}

function StateIcon({ state }) {
    if (state === "active") return html`<span class="q-spinner q-spinner--sm" aria-hidden="true"></span>`;
    const icon = { done: "check", failed: "x", skipped: "minus", waiting: "circle" }[state] || "circle";
    return html`<${Icon} name=${icon} size=${state === "waiting" ? 8 : 13} stroke=${2.6}/>`;
}

export function ApplyView({ rows, final, running, lines, edition, actions, onRetry, onFix, onContinue, modulesById, retrying }) {
    const dod = isDod(edition);
    const total = rows.length + actions.length;
    const done = rows.filter((r) => r.state === "done").length + actions.filter((a) => a.state === "done").length;
    const bad = rows.filter((r) => r.state === "failed" || r.state === "skipped");
    const failedOnly = rows.filter((r) => r.state === "failed");
    const stopped = !running && final === "failed";
    const title = running ? (dod ? "Setting up this system" : "Setting up your server") : stopped ? "Almost there: a part needs a hand" : "Finishing";
    // keep the part that is running in view
    const list = useRef(null);
    const activeId = (rows.find((r) => r.state === "active") || {}).id || (actions.find((a) => a.state === "running") || {}).item?.id;
    useEffect(() => {
        const el = list.current && list.current.querySelector(".q-fr-row.is-active, .q-fr-row.is-running");
        if (el && el.scrollIntoView) el.scrollIntoView({ block: "nearest", behavior: "smooth" });
    }, [activeId]);
    return html`<div class="q-fr-apply">
      <header class="q-step__head q-apply__head">
        <div class="q-apply__mark"><${Mark} size=${44} dod=${dod} spin=${running}/></div>
        <div><h1 class="q-step__title" tabindex="-1">${title}</h1>
          <p class="q-step__blurb">${running ? "Each part is set up in order. This can take a few minutes; keep this page open."
              : stopped ? "Everything else is in place. Nothing was formatted and your choices are kept. Retry the part that stopped, change its settings, or carry on without it."
              : "Making the invites and codes."}</p></div>
      </header>
      <div class="q-fr-apply__progress"><${Progress} value=${total ? done / total : 0} tone=${stopped ? "warning" : "accent"} label="Setup progress"/>
        <span class="q-fr-apply__count">${done} of ${total}</span></div>
      <ol class="q-fr-rows" aria-label="Parts of the setup" ref=${list}>
        ${rows.map((r) => {
            const [tone, word] = ROW_STATE[r.state] || ROW_STATE.waiting;
            const m = modulesById[r.id] || {};
            return html`<li key=${r.id} class=${cx("q-fr-row", `is-${r.state}`)} data-row=${r.id}>
              <span class="q-fr-row__state"><${StateIcon} state=${r.state}/></span>
              <span class="q-fr-row__icon"><${Icon} name=${iconOf({ ...m, id: r.id })} size=${16}/></span>
              <div class="q-fr-row__text"><p class="q-fr-row__title">${r.title}</p>
                ${r.error ? html`<p class="q-fr-row__error">${r.error}</p>` : r.detail && html`<p class="q-fr-row__detail">${r.detail}</p>`}
                ${r.problems.slice(-2).map((p, i) => html`<p key=${i} class="q-fr-row__warn"><${Icon} name="triangle-exclamation-point" size=${13}/>${p}</p>`)}
              </div>
              ${(r.state === "failed" || (r.state === "skipped" && !running)) && !running ? html`<div class="q-fr-row__actions">
                  ${r.state === "failed" && html`<${Button} size="sm" icon="refresh-cw" loading=${retrying === r.id} onClick=${() => onRetry([r.id])}>Retry</${Button}>`}
                  ${r.state === "failed" && onFix && html`<${Button} size="sm" variant="ghost" icon="pencil" onClick=${() => onFix(r.id)}>Change</${Button}>`}
                </div>` : html`<span class="q-visually-hidden">${word}</span><${Badge} tone=${tone} class="q-fr-row__badge">${word}</${Badge}>`}
            </li>`;
        })}
        ${actions.length > 0 && html`<li class="q-fr-rows__sep" aria-hidden="true">Invites and codes</li>`}
        ${actions.map((a) => html`<li key=${a.item.id} class=${cx("q-fr-row", `is-${a.state}`)} data-action=${a.kind}>
          <span class="q-fr-row__state"><${StateIcon} state=${a.state === "running" ? "active" : a.state === "pending" ? "waiting" : a.state}/></span>
          <span class="q-fr-row__icon"><${Icon} name=${{ people: "user-plus", logins: "key-round", devices: "smartphone", creds: "vault", models: "package" }[a.kind]} size=${16}/></span>
          <div class="q-fr-row__text"><p class="q-fr-row__title">${actionTitle(a.kind, a.item)}</p>
            ${a.item.error && html`<p class="q-fr-row__error">${a.item.error}</p>`}</div>
          <${Badge} tone=${a.state === "done" ? "success" : a.state === "failed" ? "danger" : a.state === "running" ? "accent" : "neutral"} class="q-fr-row__badge">
            ${{ done: "Done", failed: "Failed", running: "Working", pending: "Waiting" }[a.state] || "Waiting"}</${Badge}>
        </li>`)}
      </ol>
      ${stopped && html`<div class="q-fr-apply__actions">
        ${failedOnly.length > 0 && html`<${Button} variant="primary" icon="refresh-cw" loading=${retrying === "all"} onClick=${() => onRetry(failedOnly.map((r) => r.id), "all")}>
          ${failedOnly.length === 1 ? `Retry ${failedOnly[0].title}` : `Retry ${failedOnly.length} parts`}</${Button}>`}
        <${Button} variant="ghost" iconRight="arrow-right" onClick=${onContinue}>Carry on without ${bad.length === 1 ? "it" : "them"}</${Button}>
      </div>`}
      <details class="q-fr-apply__log" open=${stopped}><summary>Show every step</summary>
        <${ProgressLog} lines=${lines} state=${running ? "running" : final === "done" ? "done" : "failed"}/></details>
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ finish */

function expiresWords(v) {
    if (!v) return "";
    const d = new Date(typeof v === "number" ? v * (v < 1e12 ? 1000 : 1) : v);
    if (Number.isNaN(d.getTime())) return String(v);
    const mins = Math.round((d.getTime() - Date.now()) / 60000);
    if (mins > 0 && mins < 120) return `Works for ${mins} minutes`;
    return `Works until ${d.toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`;
}

/** One result of a 3.9a action: QR + link, one-time secret, message. */
function ResultBody({ result, qrLabel, secretLabel, secretHelp }) {
    if (!result) return null;
    const qr = result.qr || result.url;
    const exp = result.values && (result.values.expires_at || result.values.expires);
    return html`<div class="q-fr-result">
      ${qr && html`<${QR} value=${qr} size=${148} label=${result.qr_label || qrLabel} caption=${exp ? expiresWords(exp) : undefined}/>`}
      ${result.secret && html`<${SecretReveal} value=${result.secret} label=${result.secret_label || secretLabel} help=${secretHelp}/>`}
      ${result.message && html`<p class="q-fr-result__msg">${result.message}</p>`}
    </div>`;
}

function HandoutCard({ kind, item, result, onAgain, busy, identity, roles }) {
    const k = kind === "devices" ? kindOf(DEVICE_KINDS, item.kind) : kind === "logins" ? kindOf(LOGIN_KINDS, item.kind) : kind === "creds" ? kindOf(CRED_KINDS, item.kind) : null;
    const r = kind === "people" ? roleOf(item.groups, roles) : null;
    const labels = {
        people: ["Scan to finish signing up", "One-time password", "They choose their own password when they first sign in."],
        devices: ["Scan in the Tailscale app", "Enrollment key", ""],
        logins: ["Scan on the device", "Password for this login", "Type it once on the device."],
        creds: ["", "New admin password", `Set this as the admin password on ${item.name}${item.address ? ` (${item.address})` : ""}. It is kept in the vault.`],
    }[kind];
    return html`<article class=${cx("q-fr-hand", `is-${item.state}`)} data-hand=${kind}>
      <header class="q-fr-hand__head">
        ${kind === "people" ? html`<${Avatar} name=${item.name} size=${38}/>` : html`<span class="q-fr-thing"><${Icon} name=${k.icon} size=${18}/></span>`}
        <div class="q-fr-hand__titles"><p class="q-fr-hand__name">${item.name}</p>
          <p class="q-fr-hand__meta">${kind === "people" ? html`<span class="q-mono">@${item.username}</span>${r ? ` · ${r.label}` : ""}`
              : kind === "devices" ? `${k.label}` : k ? k.label : ""}</p></div>
      </header>
      ${item.state === "failed" ? html`<div class="q-fr-hand__fail"><p class="q-fr-row__error">${item.error || "This did not work."}</p>
          <${Button} size="sm" icon="refresh-cw" loading=${busy} onClick=${onAgain}>Try again</${Button}></div>`
      : result ? html`<${ResultBody} result=${result} qrLabel=${labels[0]} secretLabel=${labels[1]} secretHelp=${labels[2]}/>`
      : item.state === "done" ? html`<div class="q-fr-hand__lost"><p>${kind === "creds" ? "Made and kept in the vault." : "Made. The code is shown only once."}</p>
          ${QUEUES[kind].again && html`<${Button} size="sm" icon="refresh-cw" loading=${busy} onClick=${onAgain}>Make a new code</${Button}>`}</div>`
      : html`<p class="q-fr-hand__wait"><span class="q-spinner q-spinner--sm" aria-hidden="true"></span>Making it…</p>`}
    </article>`;
}

export function Finish({ edition, status, modules, enabled, queue, results, busy, onAgain, links, navigate, problems, failedRows,
                         onRetryFailed, hostname, caUrl, api, onDone, level: chosenLevel }) {
    const dod = isDod(edition);
    const identity = modules.find((m) => m.id === "identity");
    const roles = rolesFor(edition, availableGroups(identity, status, edition));
    const [tsResult, setTs] = useState(null);
    const [tsBusy, setTsBusy] = useState(false);
    const level = status?.classification || status?.modules?.compliance?.classification || chosenLevel;
    const ra = modules.find((m) => m.id === "remote-access");
    const tsState = status?.tailscale?.state || status?.modules?.["remote-access"]?.tailscale?.state;
    const needTs = !dod && ra && enabled["remote-access"] !== false && (fieldOf(ra, "login") || ra.fields?.some((f) => f.action === "login"))
        && tsState !== "Running";
    const signIn = async () => {
        setTsBusy(true);
        try { setTs(await api.action("remote-access", "login", {})); } catch (e) { setTs({ ok: false, message: e.message || String(e) }); }
        setTsBusy(false);
    };
    const section = (kind, title, sub, icon) => {
        const items = queue[kind] || [];
        if (!items.length) return null;
        return html`<section class="q-fr-finish__section" aria-labelledby=${`q-fr-h-${kind}`}>
          <h2 class="q-fr-section__title" id=${`q-fr-h-${kind}`}><${Icon} name=${icon} size=${18}/>${title}</h2>
          ${sub && html`<p class="q-fr-section__sub">${sub}</p>`}
          <div class="q-fr-hands">${items.map((it) => html`<${HandoutCard} key=${it.id} kind=${kind} item=${it} result=${results[it.id]}
              busy=${busy === it.id} onAgain=${() => onAgain(kind, it)} identity=${identity} roles=${roles}/>`)}</div>
        </section>`;
    };
    const ai = modules.find((m) => m.id === "ai");
    const chat = (links || []).find((l) => /open webui|chat/i.test(l.name || ""));
    const next = [
        needTs && { icon: "waypoints", title: "Sign this server in to Tailscale", body: "So your phones and laptops reach it from anywhere.",
                    action: html`<${Button} size="sm" icon="link" loading=${tsBusy} onClick=${signIn}>Sign in</${Button}>` },
        ai && enabled.ai !== false && { icon: "sparkles", title: dod ? "Check the AI endpoint" : "Say hello to your AI", body: chat ? `Open ${chat.name} and ask it anything.` : "The models load in the background; the AI page shows when they are ready.",
                                         action: chat ? html`<${Button} size="sm" href=${chat.url} iconRight="arrow-up-right">Open</${Button}>` : html`<${Button} size="sm" href="#/ai">AI page</${Button}>` },
        dod && { icon: "clipboard-check", title: "Make the first evidence report", body: "Shows which NIST SP 800-171 controls the system covers and which are your organization’s.",
                 action: html`<${Button} size="sm" href="#/compliance">Compliance</${Button}>` },
        { icon: "layout-dashboard", title: "See everything at a glance", body: "Home shows your apps, health and what needs a look.",
          action: html`<${Button} size="sm" href="#/home">Home</${Button}>` },
    ].filter(Boolean);
    const anyPeople = (queue.people || []).length > 0;
    return html`<div class="q-fr-finish">
      <header class="q-fr-finish__hero">
        <div class="q-result__badge"><span class="q-result__ring"></span><${Icon} name="check" size=${34} stroke=${2.4}/></div>
        ${hostname && html`<p class="q-fr-host"><${Icon} name="server" size=${14}/><span class="q-mono">${hostname}</span>${status?.domain ? html`<span class="q-fr-host__dot">·</span><span class="q-mono">${status.domain}</span>` : null}</p>`}
        <h1 class="q-result__title" tabindex="-1">${dod ? "This system is ready" : "Your server is ready"}</h1>
        <p class="q-result__lead">${dod ? "The hardening, accounts and services are in place. Hand out the codes below; each is shown once."
            : anyPeople ? "Everything is set up and running. Now hand out the invites: each code is shown once, so do it while they are here (or make a new one later)."
            : "Everything is set up and running. A couple of things left for you below."}</p>
        ${dod && level && html`<p class=${cx("q-fr-rlevel", `q-fr-rlevel--${String(level).toLowerCase()}`)}>${level}</p>`}
      </header>
      ${failedRows.length > 0 && html`<${Notice} tone="warning" title=${`${failedRows.length === 1 ? "One part is" : `${failedRows.length} parts are`} not set up yet`}
          actions=${html`<${Button} size="sm" icon="refresh-cw" onClick=${onRetryFailed}>Retry</${Button}>`}>
        ${failedRows.map((r) => html`<p key=${r.id}><b>${r.title}</b>${r.error ? `: ${r.error}` : ""}</p>`)}</${Notice}>`}
      ${problems.length > 0 && html`<${Notice} tone="warning" title="Worth a look">${problems.slice(-3).map((p, i) => html`<p key=${i}>${p}</p>`)}</${Notice}>`}

      ${section("people", dod ? "Accounts to hand out" : "Invite your people", dod ? "Give each person their code in person. Smart cards work once they are enrolled." : "Show the code on this screen or send the link. The person scans it with their phone and picks a password.", "users")}

      ${caUrl && html`<section class="q-fr-finish__section" aria-labelledby="q-fr-h-trust">
        <h2 class="q-fr-section__title" id="q-fr-h-trust"><${Icon} name="badge-check" size=${18}/>Trust this server on each device</h2>
        <div class="q-fr-trustcard">
          <${QR} value=${caUrl} size=${148} label="This server’s certificate" caption="Scan with the camera, then install it"/>
          <ol class="q-fr-howto">
            <li><b>iPhone or iPad:</b> scan, tap <i>Allow</i>, then Settings › Profile Downloaded › Install, and turn it on in Settings › General › About › Certificate Trust Settings.</li>
            <li><b>Android:</b> scan, download, then Settings › Security › Install a certificate › CA certificate.</li>
            <li><b>Windows, Mac and Linux:</b> open the address, then open the file and trust it for websites.</li>
          </ol>
        </div>
      </section>`}

      ${section("devices", dod ? "Remote access enrollment" : "Add your devices", dod ? "" : "Open the Tailscale app on each device and scan its code. Each code works once.", "smartphone")}
      ${section("logins", "Logins for things", "", "key-round")}
      ${section("creds", dod ? "Equipment passwords" : "New passwords for your gear", "Each is kept in the vault, so you can look it up later.", "vault")}
      ${(queue.models || []).length > 0 && html`<section class="q-fr-finish__section" aria-labelledby="q-fr-h-models">
        <h2 class="q-fr-section__title" id="q-fr-h-models"><${Icon} name="package" size=${18}/>More AI</h2>
        <ul class="q-fr-mlist">${queue.models.map((m) => html`<li key=${m.id}><${Icon} name=${m.url ? "link" : "memory-stick"} size=${15}/>
          <span>${m.url ? m.name : "AI packs on USB drives"}</span><span class="q-fr-muted">${results[m.id]?.message || m.error || (m.state === "done" ? "Started" : "")}</span>
          ${m.state === "failed" && html`<${Button} size="sm" variant="ghost" icon="refresh-cw" onClick=${() => onAgain("models", m)}>Try again</${Button}>`}</li>`)}</ul>
      </section>`}

      <section class="q-fr-finish__section" aria-labelledby="q-fr-h-next">
        <h2 class="q-fr-section__title" id="q-fr-h-next"><${Icon} name="list-checks" size=${18}/>Next</h2>
        <ul class="q-fr-next">${next.map((n) => html`<li key=${n.title} class="q-fr-next__item">
          <span class="q-fr-next__icon"><${Icon} name=${n.icon} size=${17}/></span>
          <div class="q-fr-next__text"><p class="q-fr-next__title">${n.title}</p><p class="q-fr-next__body">${n.body}</p></div>
          ${n.action}</li>`)}</ul>
        ${tsResult && html`<div class="q-fr-ts">${tsResult.message && html`<p>${tsResult.message}</p>`}
          ${(tsResult.values?.auth_url || tsResult.url) && html`<${QR} value=${tsResult.values?.auth_url || tsResult.url} size=${140} label="Sign in on your phone"/>`}</div>`}
      </section>

      ${links.length > 0 && html`<section class="q-fr-finish__section" aria-labelledby="q-fr-h-apps">
        <h2 class="q-fr-section__title" id="q-fr-h-apps"><${Icon} name="layout-grid" size=${18}/>Open your apps</h2>
        <div class="q-linkgrid">${links.slice(0, 12).map((l) => html`<${AppTile} key=${l.id || l.name} app=${l} compact=${true}/>`)}</div>
      </section>`}

      <div class="q-fr-finish__done">
        <${Button} variant="primary" size="lg" icon="house" onClick=${onDone}>I’m done, go to Home</${Button}>
      </div>
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ interrupted */

export function Interrupted({ status, plan, onFinish, onReview, onFollow }) {
    const st = status?.state || {};
    const rows = plan.map((p) => ({ ...p, s: st[p.id] || {} }));
    const done = rows.filter((r) => r.s.ok === true || (r.s.applied_at && r.s.ok !== false)).length;
    if (onFollow) {
        return html`<div class="q-fr-interrupted">
          <header class="q-step__head">
            <p class="q-eyebrow"><${Icon} name="loader-circle" size=${14}/>Setup is still running</p>
            <h1 class="q-step__title" tabindex="-1">Welcome back</h1>
            <p class="q-step__blurb">Setup kept going on the server while this page was closed. ${done} of ${rows.length} parts are done so far.</p>
          </header>
          <div class="q-fr-apply__actions"><${Button} variant="primary" icon="eye" onClick=${onFollow}>Follow it</${Button}></div>
        </div>`;
    }
    return html`<div class="q-fr-interrupted">
      <header class="q-step__head">
        <p class="q-eyebrow"><${Icon} name="rotate-ccw" size=${14}/>Setup was interrupted</p>
        <h1 class="q-step__title" tabindex="-1">Let’s finish setting up</h1>
        <p class="q-step__blurb">Setup stopped part way. ${done} of ${rows.length} parts finished.
          Your choices are kept; running it again only changes what is different.</p>
      </header>
      <ol class="q-fr-rows">${rows.map((r) => {
          const ok = r.s.ok === true || (r.s.applied_at && r.s.ok !== false);
          const state = ok ? "done" : r.s.ok === false ? "failed" : "waiting";
          return html`<li key=${r.id} class=${cx("q-fr-row", `is-${state}`)}>
            <span class="q-fr-row__state"><${StateIcon} state=${state}/></span>
            <span class="q-fr-row__icon"><${Icon} name=${iconOf(r)} size=${16}/></span>
            <div class="q-fr-row__text"><p class="q-fr-row__title">${r.title}</p>${r.s.error && html`<p class="q-fr-row__error">${r.s.error}</p>`}</div>
            <${Badge} tone=${ok ? "success" : r.s.ok === false ? "danger" : "neutral"} class="q-fr-row__badge">${ok ? "Done" : r.s.ok === false ? "Failed" : "Not yet"}</${Badge}></li>`;
      })}</ol>
      <div class="q-fr-apply__actions">
        <${Button} variant="primary" icon="rocket" onClick=${onFinish}>Finish setting up</${Button}>
        <${Button} variant="ghost" icon="list-checks" onClick=${onReview}>Review my choices first</${Button}>
      </div>
    </div>`;
}
