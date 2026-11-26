/* Home (U4): where people land. How the server is doing (with one-click fixes), its apps by stack with live state,
 * storage, AI, people and devices, what Quorate Heal did lately and quick actions. DOD adds the classification
 * strip, the compliance score and CIPHER. Every wave-2 module is optional: a missing one simply shows less. */
import { html, useState, useEffect, useMemo, PageHeader, Button, Icon, EmptyState, AppIcon, Mark, Badge,
    hostnameOf, editionName, isDod, greeting, formatBytes, plural, classificationOf } from "../ui/index.js";
import {
    launcherOf, appsFlat, homepageUrl, problemsOf, overallOf, drivesOf, storageTotals, splitBytes, aiOf, peopleOf,
    complianceOf, cipherOf, updatesOf, healOf, machineOf, relTime, formatUptime, stateLabel, slug, sentence,
} from "../ui/dash-data.js";
import { Ring, Sparkline, Meter, Dot, DHead, FixButton, ProblemList, useFixes, useNow } from "../ui/dash-ui.js";
import { useMetrics, useDf, useLive, useStackMeta, hostOf } from "../ui/host.js";

export const id = "home";
export const title = "Home";
export const icon = "house";
export const order = 0;
export const group = "Overview";
export const editions = "*";

const firstName = (user) => String((user && (user.full_name || user.name)) || "").trim().split(/\s+/)[0];
const hasPage = (ctx, id) => (ctx.pages || []).some((p) => p.id === id);
const pct = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}`);
const UPDATE_SHORT = { security: "Automatic", all: "Automatic", download: "You install them", off: "Manual" };


/* ------------------------------------------------------------------------------------------------ health */
function HealthBand({ ctx, overall, problems, fixes, apps, summary, metrics, now }) {
    const running = apps.filter((a) => !["unhealthy", "stopped"].includes(a.state)).length;
    const checked = summary?.generated_at ? `checked ${relTime(summary.generated_at, now)}` : "checks every 2 minutes";
    const icon = overall.tone === "success" ? "circle-check" : overall.tone === "danger" ? "circle-exclamation-point" : "triangle-exclamation-point";
    return html`<section class=${`q-band q-tone--${overall.tone}`} aria-labelledby="q-band-title">
      <div class="q-band__main">
        <span class="q-band__icon" aria-hidden="true"><span class="q-band__halo"></span><${Icon} name=${icon} size=${26}/></span>
        <div class="q-band__text">
          <p class="q-eyebrow">Health</p>
          <h2 class="q-band__title" id="q-band-title">${overall.title}</h2>
          <p class="q-band__detail">Quorate Heal ${checked}${problems.length ? "; it puts most things right by itself." : " and puts things right by itself."}</p>
        </div>
        <dl class="q-band__facts">
          <div><dt>Apps running</dt><dd><span class="q-num">${running}</span><span class="q-band__of">/${apps.length}</span></dd></div>
          <div><dt>Need a look</dt><dd class=${problems.length ? "is-warn" : ""}><span class="q-num">${problems.length}</span></dd></div>
          ${metrics && metrics.uptime ? html`<div><dt>Up for</dt><dd>${formatUptime(metrics.uptime)}</dd></div>` : null}
        </dl>
      </div>
      ${problems.length > 0 && html`<div class="q-band__problems"><${ProblemList} problems=${problems} fixes=${fixes} limit=${4}/></div>`}
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ tiles */
function Tile({ label, icon, tone = "accent", value, unit, hint, children, href, onClick }) {
    const Tag = href ? "a" : onClick ? "button" : "div";
    return html`<${Tag} class=${`q-tile q-tone--${tone}`} href=${href} type=${onClick ? "button" : undefined} onClick=${onClick}>
      <div class="q-tile__top"><span class="q-tile__label">${label}</span>
        <span class="q-tile__icon"><${Icon} name=${icon} size=${16}/></span></div>
      <div class="q-tile__value"><span class="q-num">${value}</span>${unit && html`<span class="q-tile__unit">${unit}</span>`}</div>
      ${children}
      ${hint && html`<div class="q-tile__hint">${hint}</div>`}
    </${Tag}>`;
}

function StorageTile({ drives }) {
    const t = storageTotals(drives);
    if (!t.size) return html`<${Tile} label="Storage" icon="hard-drive" value="–" hint="No drives chosen yet" href="#/storage"/>`;
    const [v, u] = splitBytes(t.used);
    const tone = t.pct >= 0.9 ? "warning" : "accent";
    return html`<${Tile} label="Storage" icon="hard-drive" tone=${tone} value=${v} unit=${`${u} used`} href="#/storage"
        hint=${`${formatBytes(t.free)} free of ${formatBytes(t.size)} · ${plural(t.count, "drive")}`}>
      <${Meter} value=${t.pct} label="Storage used"/></${Tile}>`;
}

function AiTile({ ai, machine }) {
    if (!ai.present) {
        const mem = machine.memory ? `${machine.memory} GB${machine.unified ? " unified" : ""}` : "";
        return html`<${Tile} label="AI" icon="sparkles" tone="neutral" value="Not set up" hint=${mem ? `${mem} ready for models` : "Choose it in Setup"} href="#/wizard"/>`;
    }
    const more = ai.models.length > 1 ? ` +${ai.models.length - 1}` : "";
    return html`<${Tile} label="AI" icon="sparkles" tone=${ai.tone === "success" ? "accent" : ai.tone} value=${ai.label}
        hint=${ai.model ? `${ai.model}${more}${ai.runtime ? ` · ${ai.runtime}` : ""}` : "No model loaded yet"} href=${"#/ai"}/>`;
}

function PeopleTile({ people }) {
    if (!people.present) return html`<${Tile} label="People and devices" icon="users" tone="neutral" value="–" hint="Set up in Setup > People" href="#/wizard"/>`;
    const p = people.people;
    const d = people.devices;
    return html`<${Tile} label="People and devices" icon="users" tone="accent" value=${p === null ? "–" : p} unit=${p === 1 ? "person" : "people"}
        href=${"#/people"} hint=${[d !== null && plural(d, "device"), people.remote && `remote access ${people.remote.label.toLowerCase()}`].filter(Boolean).join(" · ") || "One sign-in for every app"}/>`;
}

function UpdatesTile({ updates }) {
    if (!updates.present) return html`<${Tile} label="Updates" icon="package" tone="neutral" value="–" hint="Not checked yet" href="#/system/updates"/>`;
    const n = updates.pending;
    return html`<${Tile} label="Updates" icon=${n ? "package" : "package-check"} tone=${n ? "info" : "success"}
        value=${n === null ? "–" : n ? n : "Up to date"} unit=${n ? "waiting" : ""} href="#/system/updates"
        hint=${[UPDATE_SHORT[updates.os] || "", updates.checkedAt && `checked ${relTime(updates.checkedAt)}`].filter(Boolean).join(" · ")}/>`;
}

/* R1-005: the same count and words as the Compliance page (met of all requirements; the organisation's said beside
 * it); the tone follows what is not met, not a percentage of an unequal denominator */
function compTone(comp) {
    if (comp.met === null && comp.pct === null) return "neutral";
    if (comp.notMet !== null && comp.notMet !== undefined) return comp.notMet === 0 ? "success" : "warning";
    return comp.pct >= 0.95 ? "success" : comp.pct >= 0.8 ? "warning" : "danger";
}

function ComplianceTile({ comp }) {
    if (!comp.present) return html`<${Tile} label="Compliance" icon="shield-check" tone="neutral" value="–" hint="Not checked yet" href="#/compliance"/>`;
    const tone = compTone(comp);
    return html`<${Tile} label="Compliance" icon="shield-check" tone=${tone} value=${comp.met ?? pct(comp.pct)} unit=${comp.total ? `of ${comp.total}` : "%"}
        href="#/compliance" hint=${comp.org ? `met by Quorate · ${comp.org} are your organisation's` : "met by Quorate"}>
      <${Meter} value=${comp.pct} tone=${tone === "neutral" ? "accent" : tone} label="Requirements met by Quorate"/></${Tile}>`;
}

/* ------------------------------------------------------------------------------------------------ apps */
function LaunchTile({ app }) {
    const tone = { running: "success", starting: "info", unhealthy: "danger", stopped: "neutral", partial: "warning" }[app.state] || "neutral";
    const Tag = app.url ? "a" : "div";
    const state = app.state === "unknown" ? "" : stateLabel(app.state);
    return html`<${Tag} class=${`q-launch is-${app.state}`} href=${app.url || undefined} target=${app.url ? "_blank" : undefined}
        rel=${app.url ? "noopener" : undefined} title=${app.url ? `${app.name}: ${app.url.replace(/^https?:\/\//, "")}` : app.name}>
      <${AppIcon} app=${app} size=${40}/>
      <span class="q-launch__text"><span class="q-launch__name">${app.name}</span>
        <span class="q-launch__about">${app.about || (app.url ? app.url.replace(/^https?:\/\//, "") : "On your network")}</span></span>
      <span class="q-launch__state">${app.state !== "unknown" && html`<${Dot} tone=${tone} label=${state} pulse=${app.state === "starting"}/>`}</span>
      ${app.url && html`<${Icon} name="arrow-up-right" size=${15} class="q-launch__go"/>`}
    </${Tag}>`;
}

function Launcher({ groups, fixes }) {
    const [q, setQ] = useState("");
    const all = appsFlat(groups);
    const term = slug(q);
    const shown = groups.map((g) => ({ ...g, apps: term ? g.apps.filter((a) => slug(`${a.name} ${a.about} ${g.title}`).includes(term)) : g.apps }))
        .filter((g) => g.apps.length);
    if (!all.length) {
        return html`<div class="q-dcard"><${EmptyState} icon="layout-grid" title="No apps yet" compact
            body="Choose apps in Setup and they appear here, each at its own address."
            action=${html`<${Button} icon="wand-sparkles" href="#/wizard">Open Setup</${Button}>`}/></div>`;
    }
    // many small stacks read better side by side: each one a short column
    const compact = shown.length > 2 && all.length / shown.length < 2.5;
    return html`<div class=${`q-launcher${compact ? " q-launcher--compact" : ""}`}>
      ${all.length > 8 && html`<label class="q-search"><${Icon} name="search" size=${16}/>
        <input class="q-search__input" type="search" placeholder=${`Find an app (${all.length})`} value=${q}
          aria-label="Find an app" onInput=${(e) => setQ(e.target.value)}/></label>`}
      <div class="q-lgroups">${shown.map((g) => html`<section class="q-lgroup" key=${g.id} aria-label=${g.title}>
        <div class="q-lgroup__head">
          <p class="q-lgroup__title">${g.title}</p>
          ${g.state !== "running" && g.state !== "unknown" && html`<${Badge} tone=${g.tone} dot=${true} title=${stateLabel(g.state)}
              aria-label=${stateLabel(g.state)}>${compact ? "" : stateLabel(g.state)}</${Badge}>`}
          ${!compact && html`<span class="q-lgroup__count">${plural(g.apps.length, "app")}</span>`}
          ${["partial", "stopped", "unhealthy"].includes(g.state) && ["stacks", "apps"].includes(g.module) && html`<span class="q-lgroup__fix">
            <${FixButton} fix=${{ label: g.state === "stopped" ? "Start" : "Restart", kind: "stack", stack: g.id, title: g.title }} fixes=${fixes}
              id=${`stack:${g.id}`} variant="ghost"/></span>`}
        </div>
        <div class="q-lgrid">${g.apps.map((a) => html`<${LaunchTile} key=${a.id} app=${a}/>`)}</div>
      </section>`)}</div>
      ${!shown.length && html`<p class="q-muted q-launcher__none">No app matches “${q}”.</p>`}
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ side cards */
function MachineCard({ machine, metrics }) {
    const cpu = metrics?.cpu ?? null;
    const mem = metrics?.mem || null;
    const facts = [machine.machine, machine.memory && `${machine.memory} GB${machine.unified ? " unified" : ""}`,
        machine.gpus[0], machine.npu && (machine.npuName ? `${machine.npuName} NPU` : "NPU")].filter(Boolean);
    return html`<section class="q-dcard q-machine" aria-labelledby="q-machine-h">
      <${DHead} icon="cpu" title="This machine" id="q-machine-h" subtitle=${machine.profileLabel || machine.arch}
        right=${html`<a class="q-linkbtn" href="#/system">Details<${Icon} name="arrow-right" size=${14}/></a>`}/>
      <div class="q-machine__gauges">
        <div class="q-gauge">
          <${Ring} value=${cpu} size=${58} stroke=${6} tone=${cpu > 0.85 ? "warning" : "accent"} label="Processor in use">
            <span class="q-gauge__num q-num">${pct(cpu)}<small>%</small></span></${Ring}>
          <div class="q-gauge__text"><p class="q-gauge__label">Processor</p>
            <p class="q-gauge__hint">${metrics?.load ? `Load ${metrics.load[0].toFixed(2)}` : "Live"}</p></div>
          <${Sparkline} values=${metrics?.history || []} width=${92} height=${34} class="q-gauge__spark"/>
        </div>
        <div class="q-gauge">
          <${Ring} value=${mem ? mem.pct : null} size=${58} stroke=${6} tone=${mem && mem.pct > 0.9 ? "warning" : "info"} label="Memory in use">
            <span class="q-gauge__num q-num">${pct(mem ? mem.pct : null)}<small>%</small></span></${Ring}>
          <div class="q-gauge__text"><p class="q-gauge__label">Memory</p>
            <p class="q-gauge__hint">${mem ? `${formatBytes(mem.used)} of ${formatBytes(mem.total)}` : machine.memory ? `${machine.memory} GB` : ""}</p></div>
          ${metrics?.uptime ? html`<span class="q-gauge__side">up ${formatUptime(metrics.uptime)}</span>` : null}
        </div>
      </div>
      ${facts.length > 0 && html`<ul class="q-chips-row">${facts.map((f, i) => html`<li key=${i} class="q-chipfact">${f}</li>`)}</ul>`}
    </section>`;
}

function Activity({ entries, now }) {
    return html`<section class="q-dcard" aria-labelledby="q-act-h">
      <${DHead} icon="life-buoy" title="Recent activity" id="q-act-h" subtitle="What Quorate Heal put right by itself"
        right=${entries.length > 0 && html`<a class="q-linkbtn" href="#/system/heal">All<${Icon} name="arrow-right" size=${14}/></a>`}/>
      ${entries.length ? html`<ol class="q-feed">${entries.slice(0, 5).map((e, i) => html`<li key=${i} class=${`q-feed__item q-tone--${e.tone}`}>
          <span class="q-feed__icon"><${Icon} name=${e.icon} size=${14}/></span>
          <div class="q-feed__text"><p>${sentence(e.text)}</p>
            ${e.at && html`<time class="q-feed__time">${relTime(e.at, now)}</time>`}</div></li>`)}</ol>`
        : html`<p class="q-muted q-feed__none">Nothing needed fixing. Quorate Heal looks every 2 minutes.</p>`}
    </section>`;
}

function QuickActions({ ctx, dod, homepage, launcher, updates }) {
    const logs = appsFlat(launcher).find((a) => slug(a.name) === "dozzle");
    const page = (id, fallback) => (hasPage(ctx, id) ? `#/${id}` : fallback);
    const waiting = updates.present && updates.pending ? `${updates.pending} waiting` : "Up to date";
    const items = [
        !dod && homepage && { icon: "layout-dashboard", label: "Homepage", hint: "App dashboard", href: homepage, ext: true },
        dod && { icon: "file-text", label: "Evidence", hint: "For assessors", href: "#/compliance" },
        { icon: "user-plus", label: "Add a person", hint: "One sign-in", href: page("people", "#/wizard/identity") },
        { icon: "monitor-smartphone", label: "Add a device", hint: "Scan a QR code", href: page("devices", "#/wizard/remote-access") },
        !dod && { icon: "hard-drive-upload", label: "Add a drive", hint: "Never erased", href: "#/storage/add" },
        { icon: "package", label: "Updates", hint: waiting, href: "#/system/updates" },
        { icon: "square-terminal", label: "Terminal", hint: "Cockpit", jump: "/system/terminal" },
        { icon: "scroll-text", label: "Logs", hint: logs ? "Dozzle" : "Cockpit", href: logs && logs.url, ext: !!logs, jump: logs ? null : "/system/logs" },
    ].filter(Boolean).slice(0, 6);
    return html`<section class="q-dcard" aria-labelledby="q-qa-h">
      <${DHead} icon="zap" title="Quick actions" id="q-qa-h"/>
      <div class="q-qa">${items.map((a) => {
        const inner = html`<span class="q-qa__icon"><${Icon} name=${a.icon} size=${17}/></span>
          <span class="q-qa__text"><span class="q-qa__label">${a.label}</span><span class="q-qa__hint">${a.hint}</span></span>`;
        return a.jump && !a.href ? html`<button type="button" class="q-qa__item" key=${a.label} onClick=${() => hostOf(ctx).jump(a.jump)}>${inner}</button>`
            : html`<a class="q-qa__item" key=${a.label} href=${a.href} target=${a.ext ? "_blank" : undefined} rel=${a.ext ? "noopener" : undefined}>${inner}</a>`;
      })}</div>
    </section>`;
}

function CipherCard({ cipher }) {
    const facts = [
        cipher.sources !== null && [cipher.sources, cipher.sources === 1 ? "capture source" : "capture sources"],
        cipher.recording !== null && [cipher.recording, "recording now"],
        cipher.today !== null && [cipher.today, "recordings today"],
        cipher.queue !== null && [cipher.queue, "waiting for analysis"],
    ].filter(Boolean);
    return html`<section class="q-dcard q-cipher" aria-labelledby="q-cipher-h">
      <${DHead} icon="audio-lines" title="CIPHER" id="q-cipher-h" subtitle="Offline capture and AI analysis"
        right=${html`<${Badge} tone=${cipher.tone} dot=${true}>${cipher.label}</${Badge}>`}/>
      ${facts.length > 0 && html`<dl class="q-cipher__facts">${facts.map(([n, l], i) => html`<div key=${i}><dt>${l}</dt><dd class="q-num">${n}</dd></div>`)}</dl>`}
      <div class="q-cipher__foot">
        <p class="q-muted">${[cipher.marking && `Recordings marked ${cipher.marking}`, cipher.retention && `kept ${cipher.retention}`].filter(Boolean).join(", ") || "Recordings stay on this server."}</p>
        ${cipher.url ? html`<${Button} variant="primary" size="sm" iconRight="arrow-up-right" href=${cipher.url} target="_blank" rel="noopener">Open CIPHER</${Button}>`
          : html`<${Button} size="sm" icon="wand-sparkles" href="#/wizard/cipher">Set up</${Button}>`}
      </div>
    </section>`;
}

function ComplianceCard({ comp, now }) {
    const tone = compTone(comp);
    return html`<section class="q-dcard q-comp" aria-labelledby="q-comp-h">
      <${DHead} icon="shield-check" title="Compliance" id="q-comp-h" subtitle=${comp.profile}
        right=${html`<a class="q-linkbtn" href="#/compliance">Open<${Icon} name="arrow-right" size=${14}/></a>`}/>
      <div class="q-comp__body">
        <${Ring} value=${comp.pct} size=${92} stroke=${8} tone=${tone} label="Requirements met by Quorate">
          <span class="q-gauge__num q-num">${comp.met ?? pct(comp.pct)}<small>${comp.met !== null ? `/${comp.total}` : "%"}</small></span></${Ring}>
        <div class="q-comp__text">
          ${comp.sentence && html`<p>${comp.sentence}</p>`}
          ${comp.partial > 0 && html`<p class="q-muted">${comp.partial} partly (they need the organisation's part too)</p>`}
          ${comp.failing > 0 && html`<p class="q-comp__gap">${plural(comp.failing, "requirement")} not met</p>`}
          ${comp.countedAt && html`<p class="q-muted">Counted ${relTime(comp.countedAt, now)}</p>`}
          ${comp.checkedAt && html`<p class="q-muted">Checked ${relTime(comp.checkedAt, now)}</p>`}
        </div>
      </div>
      ${comp.checks.length > 0 && html`<ul class="q-flags">${comp.checks.map(([l, ok]) => html`<li key=${l} class=${ok ? "is-ok" : "is-off"}>
        <${Icon} name=${ok ? "check" : "x"} size=${12} stroke=${2.6}/>${l}</li>`)}</ul>`}
      <p class="q-comp__honest">Quorate helps meet NIST SP 800-171 and CMMC Level 2 and keeps the evidence; it does not certify anyone.</p>
    </section>`;
}

function DodStrip({ level, status }) {
    const fips = status?.modules?.compliance?.fips;
    return html`<div class=${`q-dodstrip q-dodstrip--${level.toLowerCase()}`} role="note">
      <span class="q-dodstrip__level">${level}</span>
      <span class="q-dodstrip__text">${level === "CUI" ? "This system holds Controlled Unclassified Information." : "This system holds unclassified information only."}
        <span class="q-muted"> Not accredited for classified information.</span></span>
      ${fips !== undefined && html`<span class="q-dodstrip__flag"><${Icon} name="lock" size=${13}/>FIPS mode ${fips ? "on" : "off"}</span>`}
    </div>`;
}

/* ------------------------------------------------------------------------------------------------ page */
export function Page({ ctx }) {
    const s = ctx.status || {};
    const dod = isDod(ctx.edition);
    const summary = useLive(ctx);
    const metrics = useMetrics(ctx, 4000);
    const df = useDf(ctx);
    const now = useNow(30000);
    const fixes = useFixes(ctx);
    const [counts, setCounts] = useState({});

    const meta = useStackMeta(ctx, s);
    const launcher = useMemo(() => launcherOf(s, summary, meta), [s, summary, meta]);
    const apps = appsFlat(launcher);
    const problems = useMemo(() => problemsOf(s, summary, launcher), [s, summary, launcher]);
    const overall = overallOf(s, summary, problems);
    const drives = useMemo(() => drivesOf(s, df), [s, df]);
    const ai = aiOf(s, summary);
    const people0 = peopleOf(s);
    const people = { ...people0, people: people0.people ?? counts.people ?? null, devices: people0.devices ?? counts.devices ?? null };
    const comp = complianceOf(s, summary);
    const cipher = cipherOf(s, summary);
    const updates = updatesOf(s, summary);
    const heal = healOf(s, 12);
    const machine = machineOf(s);
    const homepage = homepageUrl(launcher);
    const host = hostnameOf(s, ctx.summary);
    const name = firstName(ctx.user);

    // people and devices: the counts come from the list actions when the status does not carry them
    useEffect(() => {
        let alive = true;
        const ask = (module, action, key, list) => {
            if (!s.modules || !s.modules[module] || people0[key] !== null || s.modules[module].enabled === false) return;
            Promise.resolve(ctx.api.action(module, action, {})).then((r) => {
                const v = r && r.values && r.values[list];
                if (alive && Array.isArray(v)) setCounts((c) => ({ ...c, [key]: v.length }));
            }).catch(() => {});
        };
        if (s.done) { ask("identity", "list_people", "people", "people"); ask("remote-access", "list_devices", "devices", "devices"); }
        return () => { alive = false; };
    }, [s.done]);

    const subtitle = [editionName(ctx.edition), s.version && `Quorate ${s.version}`,
        s.base === "el" ? "Enterprise Linux" : s.base === "fedora" ? "Fedora" : s.base, s.arch].filter(Boolean).join("  ·  ");

    return html`<div class=${`q-page q-home q-home2${dod ? " is-dod" : ""}`}>
      <${PageHeader} eyebrow=${`${greeting(now)}${name ? `, ${name}` : ""}`} title=${host} subtitle=${subtitle}
        actions=${html`${homepage && !dod && html`<${Button} variant="secondary" icon="layout-dashboard" iconRight="arrow-up-right" href=${homepage}
            target="_blank" rel="noopener">Homepage</${Button}>`}
          <${Button} variant=${s.done ? "ghost" : "secondary"} icon="wand-sparkles" href="#/wizard">Setup</${Button}>`}/>

      ${dod && html`<${DodStrip} level=${classificationOf(s, summary)} status=${s}/>`}

      ${!s.done && html`<section class="q-hero">
        <div class="q-hero__glow" aria-hidden="true"></div>
        <div class="q-hero__mark"><${Mark} size=${54} dod=${dod}/></div>
        <div class="q-hero__text"><p class="q-eyebrow">Almost there</p>
          <h2 class="q-hero__title">Finish setting up ${host}</h2>
          <p class="q-hero__body">A few choices and Quorate sets up storage, apps, remote access and AI for you.</p></div>
        <${Button} variant="primary" size="lg" iconRight="arrow-right" href="#/wizard">Start setup</${Button}>
      </section>`}

      ${s.done && html`<${HealthBand} ctx=${ctx} overall=${overall} problems=${problems} fixes=${fixes} apps=${apps}
          summary=${summary} metrics=${metrics} now=${now}/>`}

      ${ai.present && ai.newPacks.length > 0 && html`<section class="q-callout" aria-label="New AI pack">
        <span class="q-callout__icon"><${Icon} name="usb" size=${20}/></span>
        <div class="q-callout__text">
          <p class="q-callout__title">AI pack found on ${ai.newPacks[0].drive || "a USB drive"}: ${ai.newPacks[0].name}</p>
          <p class="q-callout__body">${[ai.newPacks[0].models && plural(ai.newPacks[0].models, "model"), ai.newPacks[0].size && formatBytes(ai.newPacks[0].size),
            ai.newPacks[0].verified === true && "checksums verified"].filter(Boolean).join(" · ")}${ai.newPacks.length > 1 ? ` · ${ai.newPacks.length - 1} more` : ""}.
            Quorate checks every file before it copies anything, and it all works offline.</p>
        </div>
        <${Button} variant="primary" size="sm" icon="download" href="#/ai">Install it</${Button}>
      </section>`}

      <div class="q-tiles">
        ${dod ? html`<${ComplianceTile} comp=${comp}/>` : html`<${StorageTile} drives=${drives}/>`}
        ${dod ? html`<${StorageTile} drives=${drives}/>` : html`<${AiTile} ai=${ai} machine=${machine}/>`}
        ${dod ? html`<${AiTile} ai=${ai} machine=${machine}/>` : html`<${PeopleTile} people=${people}/>`}
        <${UpdatesTile} updates=${updates}/>
      </div>

      <div class="q-home2__grid">
        <div class="q-home2__main">
          ${dod && cipher.present && html`<${CipherCard} cipher=${cipher}/>`}
          <section aria-labelledby="q-apps-h">
            <div class="q-section__head"><div><h2 class="q-section__title" id="q-apps-h">Apps</h2>
              <p class="q-section__desc">${apps.length ? `${apps.length} on this server, each at its own address${s.domain ? ` under ${s.domain}` : ""}.`
                : "Apps you choose in Setup show up here."}</p></div></div>
            <${Launcher} groups=${launcher} fixes=${fixes}/>
          </section>
        </div>
        <aside class="q-home2__side" aria-label="At a glance">
          ${dod && comp.present && html`<${ComplianceCard} comp=${comp} now=${now}/>`}
          <${MachineCard} machine=${machine} metrics=${metrics}/>
          <${QuickActions} ctx=${ctx} dod=${dod} homepage=${homepage} launcher=${launcher} updates=${updates}/>
          <${Activity} entries=${heal} now=${now}/>
        </aside>
      </div>
      ${fixes.dialogs}
    </div>`;
}
