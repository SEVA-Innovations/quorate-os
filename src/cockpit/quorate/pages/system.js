/* System (U4): this machine (hardware profile, live CPU and memory, unified memory), updates, services and health,
 * Quorate Heal's history, fans, graphics/NPU drivers, restart and shut down, and Cockpit's own pages for deep work.
 * Deep links: #/system/updates, /heal, /fans, /graphics, /power. */
import { html, useState, useEffect, useMemo, PageHeader, Button, Icon, Badge, Modal, Toggle, Notice, hostnameOf, editionName,
    isDod, formatBytes, plural } from "../ui/index.js";
import {
    machineOf, updatesOf, healOf, fansOf, driversOf, problemsOf, launcherOf, relTime, dayLabel, formatUptime, sentence, enabledOf,
} from "../ui/dash-data.js";
import { Ring, Sparkline, DHead, Check, ProblemList, FixButton, Dot, useFixes, useNow } from "../ui/dash-ui.js";
import { useMetrics, useLive, useStackMeta, hostOf } from "../ui/host.js";

export const id = "system";
export const title = "System";
export const icon = "server-cog";
export const order = 80;
export const group = "System";
export const editions = "*";

const pct = (v) => (v === null || v === undefined ? "–" : `${Math.round(v * 100)}`);
const ANCHORS = ["updates", "health", "heal", "fans", "graphics", "power", "cockpit"];

/** Scroll to #/system/<section> and flash it. */
function useAnchor(ctx) {
    const target = ctx.route && ctx.route.rest && ctx.route.rest[0];
    useEffect(() => {
        if (!target || !ANCHORS.includes(target)) return undefined;
        const t = setTimeout(() => {
            const el = document.getElementById(`sys-${target}`);
            if (!el) return;
            el.scrollIntoView({ behavior: "smooth", block: "start" });
            el.classList.add("is-target");
            setTimeout(() => el.classList.remove("is-target"), 1800);
        }, 120);
        return () => clearTimeout(t);
    }, [target]);
}

/* ------------------------------------------------------------------------------------------------ machine */
function Spec({ icon, label, value, hint }) {
    if (!value) return null;
    return html`<div class="q-spec"><span class="q-spec__icon"><${Icon} name=${icon} size=${16}/></span>
      <div class="q-spec__text"><span class="q-spec__label">${label}</span><span class="q-spec__value">${value}</span>
        ${hint && html`<span class="q-spec__hint">${hint}</span>`}</div></div>`;
}

function MachineHero({ ctx, machine, metrics, fans }) {
    const s = ctx.status || {};
    const cpu = metrics?.cpu ?? null;
    const mem = metrics?.mem || null;
    const gpuMem = machine.gpuMemory ? `up to ${machine.gpuMemory} GB of it for graphics and AI` : "";
    const temp = fans.present && fans.cpu !== null ? `${Math.round(fans.cpu)} °C` : null;
    return html`<section class="q-mhero" aria-labelledby="sys-machine-h">
      <div>
        <p class="q-eyebrow"><${Icon} name="cpu" size=${14}/>This machine</p>
        <h2 class="q-mhero__name" id="sys-machine-h">${machine.machine || hostnameOf(s, ctx.summary)}</h2>
        <p class="q-mhero__sub">${[hostnameOf(s, ctx.summary), editionName(ctx.edition), machine.os].filter(Boolean).join("  ·  ")}</p>
        <div class="q-mhero__badges">
          ${machine.profileLabel && html`<${Badge} tone="accent" icon="microchip">${machine.profileLabel}</${Badge}>`}
          ${machine.unified && html`<${Badge} tone="info" icon="memory-stick">Unified memory</${Badge}>`}
          ${machine.npu && html`<${Badge} tone="success" icon="zap">NPU</${Badge}>`}
          ${machine.arch && html`<${Badge}>${machine.arch}</${Badge}>`}
        </div>
        <div class="q-specs">
          <${Spec} icon="cpu" label="Processor" value=${machine.cpu} hint=${metrics?.cores ? `${metrics.cores} threads` : ""}/>
          <${Spec} icon="memory-stick" label="Memory" value=${machine.memory ? `${machine.memory} GB${machine.unified ? " unified" : ""}` : ""}
            hint=${machine.unified ? gpuMem || "shared by the processor and graphics" : ""}/>
          <${Spec} icon="gpu" label="Graphics" value=${machine.gpus.join(", ")} hint=${machine.gfx}/>
          <${Spec} icon="microchip" label="NPU" value=${machine.npu ? machine.npuName || "Yes" : ""} hint=${machine.npu ? "AI on very little power" : ""}/>
          <${Spec} icon="server" label="System" value=${machine.os || (s.base === "el" ? "Enterprise Linux" : s.base === "fedora" ? "Fedora" : s.base)}
            hint=${machine.kernel ? `kernel ${machine.kernel}` : s.version ? `Quorate ${s.version}` : ""}/>
          <${Spec} icon="network" label="Address" value=${(s.lan && s.lan.address) || (s.modules?.system?.lan?.address) || ""}
            hint=${s.domain ? `apps under ${s.domain}` : ""}/>
        </div>
      </div>
      <div class="q-mhero__live" aria-label="Live">
        <div class="q-live">
          <${Ring} value=${cpu} size=${70} stroke=${7} tone=${cpu > 0.85 ? "warning" : "accent"} label="Processor in use">
            <span class="q-gauge__num q-num">${pct(cpu)}<small>%</small></span></${Ring}>
          <div class="q-live__text"><span class="q-live__label">Processor</span>
            <span class="q-live__value">${cpu === null ? "Measuring…" : cpu < 0.15 ? "Mostly idle" : cpu < 0.6 ? "Busy" : "Working hard"}</span>
            <span class="q-live__hint">${metrics?.load ? `Load ${metrics.load.map((x) => x.toFixed(2)).join("  ")}` : "Live from this machine"}</span></div>
          <${Sparkline} values=${metrics?.history || []} width=${120} height=${44}/>
        </div>
        <div class="q-live">
          <${Ring} value=${mem ? mem.pct : null} size=${70} stroke=${7} tone=${mem && mem.pct > 0.9 ? "warning" : "info"} label="Memory in use">
            <span class="q-gauge__num q-num">${pct(mem ? mem.pct : null)}<small>%</small></span></${Ring}>
          <div class="q-live__text"><span class="q-live__label">Memory</span>
            <span class="q-live__value">${mem ? `${formatBytes(mem.used)} in use` : "–"}</span>
            <span class="q-live__hint">${mem ? `${formatBytes(mem.avail)} free of ${formatBytes(mem.total)}` : ""}</span></div>
        </div>
        <dl class="q-minis">
          <div class="q-mini"><dt>Up for</dt><dd>${metrics?.uptime ? formatUptime(metrics.uptime) : "–"}</dd></div>
          <div class="q-mini"><dt>Processor heat</dt><dd>${temp || "–"}</dd></div>
          <div class="q-mini"><dt>Time zone</dt><dd title=${s.modules?.system?.timezone || s.timezone || ""}>${(s.modules?.system?.timezone || s.timezone || "–").split("/").pop().replace(/_/g, " ")}</dd></div>
        </dl>
      </div>
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ updates */
function UpdatesCard({ ctx, updates, fixes, now }) {
    if (!updates.present) {
        return html`<section class="q-dcard q-anchor" id="sys-updates"><${DHead} icon="package" title="Updates" subtitle="Not set up yet"/>
          <p class="q-muted">Choose how this server updates itself in Setup.</p>
          <div class="q-row-actions"><${Button} size="sm" icon="wand-sparkles" href="#/wizard/updates">Set up updates</${Button}></div></section>`;
    }
    const n = updates.pending;
    const tone = n ? "info" : "success";
    const can = (name) => updates.actions.includes(name);
    return html`<section class="q-dcard q-anchor" id="sys-updates" aria-labelledby="sys-upd-h">
      <${DHead} icon="package" title="Updates" id="sys-upd-h" subtitle=${updates.checkedAt ? `Checked ${relTime(updates.checkedAt, now)}` : "Looked for every few hours"}/>
      <div class=${`q-upd q-tone--${tone}`}>
        <span class="q-upd__count q-num">${n === null ? "?" : n || html`<${Icon} name="check" size=${26} stroke=${2.4}/>`}</span>
        <div class="q-upd__text">
          <p class="q-upd__title">${n === null ? "Not checked yet" : n ? `${plural(n, "update")} waiting` : "Up to date"}</p>
          <p class="q-muted">${n ? (updates.os === "security" ? "Security updates install by themselves overnight; the rest wait for you."
            : updates.os === "all" ? "They install by themselves overnight." : "Install them when it suits you.")
            : "Nothing to install right now."}</p>
        </div>
      </div>
      ${updates.installing && html`<${Notice} tone="info" icon="loader-circle" title="Installing updates" class="q-gap-top">They install in the background; this page shows the result when they are done.</${Notice}>`}
            ${updates.restart && html`<${Notice} tone="warning" title="A restart finishes the updates" class="q-gap-top">The kernel or another core part was updated.</${Notice}>`}
      <ul class="q-upd__list">
        <li><${Icon} name="shield-check" size=${15}/><span><b>System</b>: ${updates.osLabel}${updates.time ? ` at ${updates.time}` : ""}</span></li>
        ${updates.apps && html`<li><${Icon} name="boxes" size=${15}/><span><b>Apps</b>: ${updates.appsLabel}</span></li>`}
        ${updates.timer === false && updates.os !== "off" && html`<li><${Icon} name="triangle-exclamation-point" size=${15}/><span>The update timer is not running.</span></li>`}
      </ul>
      <div class="q-row-actions">
        ${can("install") ? html`<${FixButton} fix=${{ label: "Install now", kind: "action", module: "updates", name: "install", icon: "download" }} fixes=${fixes}
              variant=${n ? "primary" : "secondary"}/>`
          : html`<${Button} size="sm" variant=${n ? "primary" : "secondary"} icon="download" onClick=${() => hostOf(ctx).jump("/updates")}>
              ${n ? "Install in Cockpit" : "Software updates"}</${Button}>`}
        ${can("check") && html`<${FixButton} fix=${{ label: "Check now", kind: "action", module: "updates", name: "check", icon: "refresh-cw" }} fixes=${fixes}/>`}
        <${Button} size="sm" variant="ghost" icon="calendar-clock" href="#/wizard/updates">Change the schedule</${Button}>
      </div>
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ health */
function HealthCard({ ctx, problems, fixes, summary, now }) {
    const s = ctx.status || {};
    const services = (summary && summary.services) || [];
    const parts = Object.entries(s.state || {}).filter(([, v]) => v && v.enabled);
    const failed = parts.filter(([, v]) => v.ok === false);
    const applied = parts.filter(([, v]) => v.applied_at).map(([, v]) => v.applied_at).sort();
    const last = applied[applied.length - 1];
    return html`<section class="q-dcard q-anchor" id="sys-health" aria-labelledby="sys-health-h">
      <${DHead} icon="heart-pulse" tone=${problems.length ? "warning" : "success"} title="Services and health" id="sys-health-h"
        subtitle=${summary?.generated_at ? `Quorate Heal checked ${relTime(summary.generated_at, now)}` : "Quorate Heal checks every 2 minutes"}
        right=${html`<button type="button" class="q-linkbtn" onClick=${() => hostOf(ctx).jump("/system/services")}>All services<${Icon} name="arrow-up-right" size=${13}/></button>`}/>
      ${problems.length > 0 && html`<div class="q-gap-bottom"><${ProblemList} problems=${problems} fixes=${fixes} limit=${3}/></div>`}
      ${services.length ? html`<ul class="q-svc">${services.map((v, i) => html`<li key=${i}>
          <${Dot} tone=${v.ok ? "success" : "warning"}/>
          <span class="q-svc__name">${v.name}</span><span class="q-svc__detail">${v.detail || ""}</span>
          <span class=${`q-svc__state${v.ok ? "" : " is-bad"}`}>${v.ok ? "OK" : "Needs a look"}</span></li>`)}</ul>`
        : html`<p class="q-muted">Quorate Heal has not written its first report yet (it runs every 2 minutes).</p>`}
      ${parts.length > 0 && html`<p class="q-sub">Setup</p>
        <ul class="q-svc">${failed.length === 0 && html`<li>
          <${Dot} tone=${applied.length ? "success" : "neutral"}/>
          <span class="q-svc__name">${plural(parts.length, "part")}</span>
          <span class="q-svc__detail">${last ? `all set up and checked, last ${relTime(last, now)}` : "not applied yet"}</span>
          <a class="q-linkbtn" href="#/wizard">Open Setup</a></li>`}
        ${failed.map(([pid, v]) => html`<li key=${pid}>
          <${Dot} tone=${v.ok === false ? "danger" : v.ok ? "success" : "neutral"}/>
          <span class="q-svc__name">${v.title || pid}</span>
          <span class="q-svc__detail">${v.error || "did not finish setting up"}</span>
          <${FixButton} fix=${{ label: "Try again", kind: "apply", module: pid, title: `Setting up ${v.title || pid}` }} fixes=${fixes} id=${`retry:${pid}`}/></li>`)}</ul>`}
    </section>`;
}

function HealCard({ entries, now }) {
    const days = [];
    for (const e of entries) {
        const label = dayLabel(e.at, now);
        if (!days.length || days[days.length - 1].label !== label) days.push({ label, items: [] });
        days[days.length - 1].items.push(e);
    }
    return html`<section class="q-dcard q-anchor" id="sys-heal" aria-labelledby="sys-heal-h">
      <${DHead} icon="life-buoy" tone="success" title="Quorate Heal" id="sys-heal-h" subtitle="What it put right by itself"/>
      ${entries.length ? html`<div class="q-hist">${days.map((d) => html`<div key=${d.label}>
          <p class="q-hist__day">${d.label}</p>
          <ol class="q-feed">${d.items.map((e, i) => html`<li key=${i} class=${`q-feed__item q-tone--${e.tone}`}>
            <span class="q-feed__icon"><${Icon} name=${e.icon} size=${14}/></span>
            <div class="q-feed__text">${e.time && html`<time class="q-feed__time">${e.time}</time>`}${sentence(e.text)}</div></li>`)}</ol>
        </div>`)}</div>`
        : html`<p class="q-muted">Nothing needed fixing yet. It restarts apps that stop answering, mounts drives that come back, restarts
            Docker or Tailscale when they hang, and warns before a disk fills up.</p>`}
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ fans */
function FansCard({ ctx, fans, fixes }) {
    const s = ctx.status || {};
    const on = enabledOf(s, "fans") === true;
    const toggle = (v) => fixes.runApply("fans", { enabled: v }, v ? "Turning the quiet fan curve on" : "Giving the fans back to the BIOS");
    return html`<section class="q-dcard q-anchor" id="sys-fans" aria-labelledby="sys-fans-h">
      <${DHead} icon="fan" title="Quiet fans" id="sys-fans-h" subtitle=${on ? "A gentle curve on the fan headers" : "The BIOS controls the fans"}
        right=${fans.channels.length > 0 && html`<${Toggle} checked=${on} aria-label="Quiet fan curve" onChange=${toggle}/>`}/>
      ${on && html`<dl class="q-temps">
        <div class="q-mini"><dt>Processor</dt><dd>${fans.cpu !== null ? `${Math.round(fans.cpu)} °C` : "–"}</dd></div>
        <div class="q-mini"><dt>Hottest disk</dt><dd>${fans.disk !== null ? `${Math.round(fans.disk)} °C` : "–"}</dd></div>
        <div class="q-mini"><dt>Fan speed</dt><dd>${fans.duty !== null ? `${Math.round(fans.duty)} %` : "–"}</dd></div></dl>`}
      ${fans.channels.length ? html`<div class="q-fans">${fans.channels.map((c, i) => html`<div key=${i} class=${`q-fan${c.rpm ? " is-spinning" : ""}`}>
          <span class="q-fan__icon"><${Icon} name="fan" size=${18}/></span>
          <div><p class="q-fan__name">${c.label}</p><p class="q-fan__chip">${c.chip}</p></div>
          <div><p class="q-fan__rpm q-num">${c.rpm !== null ? `${c.rpm} rpm` : "–"}</p>${c.duty !== null && html`<p class="q-fan__duty">${c.duty} %</p>`}</div>
        </div>`)}</div>`
        : html`<p class="q-muted">This board does not let Linux control its fans, so the BIOS keeps them. Nothing to do.</p>`}
      ${fans.channels.length > 0 && html`<p class="q-muted q-small q-gap-top">30 % until 45 °C, full speed at 80 °C; a disk over 50 °C means full speed. When the curve stops, the BIOS takes the fans back.</p>`}
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ drivers */
function GraphicsCard({ drivers, fixes }) {
    return html`<section class="q-dcard q-anchor" id="sys-graphics" aria-labelledby="sys-gfx-h">
      <${DHead} icon="gpu" title="Graphics and AI drivers" id="sys-gfx-h" subtitle="What the media and AI apps can use"/>
      ${drivers.cards.length ? html`<div class="q-drivers">${drivers.cards.map((c) => html`<div class="q-driver" key=${c.id}>
          <div class="q-driver__head"><span class="q-driver__title">${c.title}</span>
            ${c.items.every((x) => x[1]) ? html`<${Badge} tone="success" dot=${true}>Ready</${Badge}>` : html`<${Badge} tone="warning" dot=${true}>Not ready</${Badge}>`}
            ${c.subtitle && html`<span class="q-driver__sub">${c.subtitle}</span>`}</div>
          <ul class="q-checks">${c.items.map(([l, ok, hint]) => html`<${Check} key=${l} ok=${ok} label=${l} hint=${hint}/>`)}</ul>
          ${c.installable && html`<div class="q-row-actions"><${FixButton} variant="primary"
              fix=${{ label: "Install the NVIDIA driver", kind: "legacy", args: ["nvidia-install"], title: "Installing the NVIDIA driver" }} fixes=${fixes}/>
            <span class="q-muted q-small">Needs the internet and a restart afterwards.</span></div>`}
        </div>`)}</div>`
        : html`<p class="q-muted">No graphics card or NPU that needs a driver. The apps use the processor.</p>`}
      ${drivers.secureBoot && html`<p class="q-muted q-small q-gap-top"><${Icon} name="lock" size=${13}/> Secure Boot is on: a driver Quorate installs is signed
        with this server's own key, which the firmware is asked to trust once (on the server's own screen).</p>`}
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ power */
function PowerCard({ ctx, host }) {
    const [ask, setAsk] = useState(null);       // "restart" | "shutdown"
    const [busy, setBusy] = useState(false);
    const go = async () => {
        setBusy(true);
        try {
            await hostOf(ctx).power(ask, ask === "shutdown" ? "Shut down from the Quorate Control Center" : "Restarted from the Quorate Control Center");
            ctx.toast && ctx.toast({ tone: "info", title: ask === "shutdown" ? `${host} is shutting down` : `${host} is restarting`,
                body: ask === "shutdown" ? "Turn it on again with its power button." : "Cockpit reconnects when it is back, in a minute or two." });
            setAsk(null);
        } catch (e) {
            ctx.toast && ctx.toast({ tone: "danger", title: "That did not work", body: (e && e.message) || String(e) });
        } finally {
            setBusy(false);
        }
    };
    const shut = ask === "shutdown";
    return html`<section class="q-dcard q-anchor" id="sys-power" aria-labelledby="sys-power-h">
      <${DHead} icon="power" title="Restart or shut down" id="sys-power-h"/>
      <div class="q-power">
        <button type="button" class="q-power__btn" onClick=${() => setAsk("restart")}>
          <span class="q-power__icon"><${Icon} name="rotate-ccw" size=${18}/></span>
          <span><span class="q-power__label">Restart</span><span class="q-power__hint">Back in about two minutes</span></span></button>
        <button type="button" class="q-power__btn q-power__btn--danger" onClick=${() => setAsk("shutdown")}>
          <span class="q-power__icon"><${Icon} name="power-off" size=${18}/></span>
          <span><span class="q-power__label">Shut down</span><span class="q-power__hint">Until someone presses its power button</span></span></button>
      </div>
      <${Modal} open=${!!ask} onClose=${() => !busy && setAsk(null)} size="sm" icon=${shut ? "power-off" : "rotate-ccw"} tone=${shut ? "danger" : "accent"}
          title=${shut ? `Shut down ${host}?` : `Restart ${host}?`}
          description=${shut ? "Every app, share and remote connection stops until someone turns the machine on again. You cannot turn it on from here."
            : "Every app stops and starts again by itself. People using it see a short break; Cockpit reconnects when it is back."}
          footer=${html`<${Button} onClick=${() => setAsk(null)} disabled=${busy}>Cancel</${Button}>
            <${Button} variant=${shut ? "danger" : "primary"} icon=${shut ? "power-off" : "rotate-ccw"} loading=${busy} onClick=${go} data-autofocus>
              ${shut ? "Shut down" : "Restart"}</${Button}>`}/>
    </section>`;
}

const COCKPIT = [
    ["/system", "layout-dashboard", "Overview"], ["/system/logs", "scroll-text", "Logs"], ["/system/services", "list-checks", "Services"],
    ["/system/terminal", "square-terminal", "Terminal"], ["/updates", "package", "Software updates"], ["/metrics", "chart-line", "Performance"],
    ["/network", "network", "Networking"], ["/storage", "hard-drive", "Storage"], ["/users", "users", "Accounts"],
];

function CockpitCard({ ctx }) {
    return html`<section class="q-dcard q-anchor" id="sys-cockpit" aria-labelledby="sys-ck-h">
      <${DHead} icon="external-link" title="Go deeper in Cockpit" id="sys-ck-h" subtitle="Cockpit's own pages, for everything else"/>
      <div class="q-cockpit">${COCKPIT.map(([path, ic, label]) => html`<button type="button" class="q-cockpit__link" key=${path}
          onClick=${() => hostOf(ctx).jump(path)}><${Icon} name=${ic} size=${16}/><span>${label}</span></button>`)}</div>
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ page */
export function Page({ ctx }) {
    const s = ctx.status || {};
    const summary = useLive(ctx);
    const metrics = useMetrics(ctx, 3000);
    const now = useNow(30000);
    const fixes = useFixes(ctx);
    const meta = useStackMeta(ctx, s);
    useAnchor(ctx);
    const machine = machineOf(s);
    const launcher = useMemo(() => launcherOf(s, summary, meta), [s, summary, meta]);
    const problems = useMemo(() => problemsOf(s, summary, launcher), [s, summary, launcher]);
    const updates = updatesOf(s, summary);
    const fans = fansOf(s);
    const drivers = driversOf(s);
    const heal = healOf(s, 30);
    const host = hostnameOf(s, ctx.summary);
    return html`<div class=${`q-page q-system${isDod(ctx.edition) ? " is-dod" : ""}`}>
      <${PageHeader} eyebrow="System" icon="server-cog" title="System"
        subtitle="The machine, its updates and health, and what Quorate Heal did."
        actions=${html`<${Button} variant="secondary" icon="rotate-ccw" href="#/system/power">Restart…</${Button}>`}/>
      <${MachineHero} ctx=${ctx} machine=${machine} metrics=${metrics} fans=${fans}/>
      <div class="q-dgrid q-gap-top-lg">
        <div class="q-dstack">
          <${UpdatesCard} ctx=${ctx} updates=${updates} fixes=${fixes} now=${now}/>
          <${HealthCard} ctx=${ctx} problems=${problems} fixes=${fixes} summary=${summary} now=${now}/>
          <${PowerCard} ctx=${ctx} host=${host}/>
        </div>
        <div class="q-dstack">
          <${HealCard} entries=${heal} now=${now}/>
          ${fans.present && html`<${FansCard} ctx=${ctx} fans=${fans} fixes=${fixes}/>`}
          <${GraphicsCard} drivers=${drivers} fixes=${fixes}/>
          <${CockpitCard} ctx=${ctx}/>
        </div>
      </div>
      ${fixes.dialogs}
    </div>`;
}
