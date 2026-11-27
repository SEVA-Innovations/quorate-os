/* Apps (S5): the app catalogue of this server - install and remove the app stacks, open each app and its settings,
 * see how they are doing - and CIPHER: its address, the setup code (shown once), updates and capture-station logins.
 * Data: `quorate-setup status` (modules.apps, modules.cipher); changes go through apply --only apps|cipher (streamed)
 * and the cipher actions (show_sign_in, update, update_status, add_capture_account). Styles: pages/apps.css. */
import { html, useState, useEffect, useRef, PageHeader, Card, Button, IconButton, Badge, Pill, StatTile, Toggle,
    Notice, Modal, Sheet, ProgressLog, SecretReveal, KeyValue, EmptyState, Table, AppIcon, Icon, isDod, plural,
    cx } from "../ui/index.js";

export const id = "apps";
export const title = "Apps";
export const icon = "layout-grid";
export const order = 10;
export const group = "Overview";
export const editions = "*";

(function styles() {                                   // CSP: a stylesheet from 'self', no inline styles
    if (typeof document === "undefined" || document.getElementById("q-apps-css")) return;
    const link = document.createElement("link");
    link.id = "q-apps-css";
    link.rel = "stylesheet";
    link.href = new URL("./apps.css", import.meta.url).href;
    document.head.appendChild(link);
})();

const GROUP_ORDER = ["Media", "Library", "Games"];
const RUNNING = ["running"];
const STATE_TONE = { running: "success", "partly running": "warning", stopped: "danger", unhealthy: "danger",
                     starting: "info", "not installed": "neutral", off: "neutral" };
const STATE_WORD = { running: "Running", "partly running": "Partly running", stopped: "Stopped", unhealthy: "Not well",
                     starting: "Starting", "not installed": "Not set up yet", off: "Off" };

function enabledOf(status, mod) {
    const st = status?.state?.[mod];
    if (st && typeof st.enabled === "boolean") return st.enabled;
    return status?.modules?.[mod]?.enabled;
}

/* ------------------------------------------------------------------------------------------- apply (streamed) */
function useApply(ctx) {
    const [run, setRun] = useState(null);       // {title, lines, state}
    const start = (titleText, module, choices) => {
        const lines = [];
        setRun({ title: titleText, lines: [], state: "running" });
        const job = ctx.api.apply({ user: ctx.user?.name, modules: { [module]: choices } }, {
            only: [module], onLine: (l) => { lines.push(l); setRun((r) => r && { ...r, lines: [...lines] }); },
        });
        job.promise.then((res) => {
            setRun((r) => r && { ...r, state: res === "DONE" ? "done" : "failed" });
            ctx.refresh && ctx.refresh();
        }).catch((e) => {
            lines.push(`! ${e.message || e}`, "FAILED");
            setRun((r) => r && { ...r, lines: [...lines], state: "failed" });
        });
    };
    const sheet = run && html`<${Sheet} open title=${run.title} onClose=${() => setRun(null)}
        footer=${html`<${Button} variant=${run.state === "running" ? "secondary" : "primary"} onClick=${() => setRun(null)}>
          ${run.state === "running" ? "Keep working in the background" : "Close"}</${Button}>`}>
        <${ProgressLog} lines=${run.lines} state=${run.state}/></${Sheet}>`;
    return [start, sheet];
}

/* --------------------------------------------------------------------------------------------------- catalogue */
function ServiceRow({ svc, on }) {
    const app = { name: svc.name, icon: svc.icon };
    return html`<li class="qa-svc">
      <${AppIcon} app=${app} size=${34}/>
      <div class="qa-svc__text">
        <p class="qa-svc__name">${svc.name}
          ${svc.sso && html`<${Badge} tone="accent" icon="key-round" title="Signs in with the Quorate account">Sign-in</${Badge}>`}</p>
        <p class="qa-svc__about">${svc.about}</p>
      </div>
      <div class="qa-svc__actions">
        ${on && svc.settings_url && html`<a class="q-btn q-btn--ghost q-btn--sm q-btn--icon-only" href=${svc.settings_url} target="_blank"
            rel="noopener" aria-label=${`${svc.name} settings`} title="Settings"><${Icon} name="settings" size=${15}/></a>`}
        ${on && svc.url ? html`<${Button} size="sm" variant="secondary" iconRight="arrow-up-right" href=${svc.url}
            target="_blank" rel="noopener" aria-label=${`Open ${svc.name}`}>Open</${Button}>`
          : on && svc.lan_url ? html`<${Button} size="sm" variant="ghost" href=${svc.lan_url} target="_blank" rel="noopener">On the network</${Button}>`
          : !on ? null : html`<span class="qa-svc__note">${svc.about}</span>`}
      </div>
    </li>`;
}

function StackCard({ stack, busy, onToggle, transcoding }) {
    const tone = STATE_TONE[stack.state] || "neutral";
    const lead = stack.services[0] || { name: stack.title };
    const gpu = stack.gpu !== "none" && transcoding?.hardware && transcoding?.choice !== "off";
    return html`<section class=${cx("q-card qa-stack", stack.enabled && "is-on")} data-stack=${stack.id}
        aria-labelledby=${`qa-s-${stack.id}`}>
      <div class="qa-stack__head">
        <div class="qa-stack__icons" aria-hidden="true">${stack.services.slice(0, 3).map((s) =>
          html`<${AppIcon} key=${s.name} app=${{ name: s.name, icon: s.icon }} size=${30}/>`)}</div>
        <div class="qa-stack__titles">
          ${String(stack.group).toLowerCase() !== String(stack.title).toLowerCase() && html`<p class="qa-stack__group">${stack.group}</p>`}
          <h3 class="qa-stack__title" id=${`qa-s-${stack.id}`}>${stack.title}</h3>
          <p class="qa-stack__about">${stack.about}</p>
        </div>
        <${Toggle} checked=${stack.enabled} disabled=${busy} aria-label=${`${stack.title}: ${stack.enabled ? "on" : "off"}`}
          onChange=${(v) => onToggle(stack, v)}/>
      </div>
      <div class="qa-stack__meta">
        <${Pill} tone=${tone} pulse=${stack.state === "starting"}>${STATE_WORD[stack.state] || stack.state}</${Pill}>
        ${stack.enabled && stack.containers > 0 && html`<span class="q-muted">${stack.running} of ${plural(stack.containers, "container", "containers")}</span>`}
        ${gpu && stack.enabled && html`<${Badge} tone="info" icon="zap">GPU transcoding</${Badge}>`}
      </div>
      ${stack.enabled ? html`<ul class="qa-svcs">${stack.services.map((s) => html`<${ServiceRow} key=${s.name} svc=${s} on=${true}/>`)}</ul>`
        : html`<p class="qa-stack__off">${lead.name}${stack.services.length > 1 ? ` and ${stack.services.length - 1} more` : ""}: turn it on to set ${stack.services.length > 1 ? "them" : "it"} up.</p>`}
    </section>`;
}

function Catalogue({ ctx, apps, start }) {
    const [ask, setAsk] = useState(null);
    const stacks = apps.stacks || [];
    const groups = {};
    for (const s of stacks) (groups[s.group || "Apps"] = groups[s.group || "Apps"] || []).push(s);
    const rank = (g) => (GROUP_ORDER.includes(g) ? GROUP_ORDER.indexOf(g) : GROUP_ORDER.length);
    const names = Object.keys(groups).sort((a, b) => rank(a) - rank(b) || a.localeCompare(b));
    const confirm = () => {
        const { stack, on } = ask;
        setAsk(null);
        start(`${on ? "Setting up" : "Turning off"} ${stack.title}`, "apps", { [stack.id]: on });
    };
    if (!stacks.length) {
        return html`<${Card}><${EmptyState} icon="layout-grid" title="No app stacks here" compact
            body="This machine offers no media or game apps."/></${Card}>`;
    }
    return html`<div class="qa-catalogue">
      <h2 class="qa-group__title">App stacks</h2>
      <div class="qa-grid">${names.flatMap((g) => groups[g]).map((s) => html`<${StackCard} key=${s.id} stack=${s}
          transcoding=${apps.transcoding} onToggle=${(stack, on) => setAsk({ stack, on })}/>`)}</div>
      <${Modal} open=${!!ask} onClose=${() => setAsk(null)} icon=${ask?.on ? "download" : "power"} tone=${ask?.on ? "accent" : "warning"}
        title=${ask ? `${ask.on ? "Set up" : "Turn off"} ${ask.stack.title}?` : ""}
        description=${ask ? (ask.on ? `Quorate downloads and starts ${ask.stack.services.map((s) => s.name).join(", ")}. Each gets its own address.`
          : `Its apps stop. Their settings and your files stay in ${"/srv/stacks/" + ask.stack.id} and /srv/appdata, so turning it on again picks up where it was.`) : ""}
        footer=${html`<${Button} variant="ghost" onClick=${() => setAsk(null)}>Cancel</${Button}>
          <${Button} variant=${ask?.on ? "primary" : "danger"} icon=${ask?.on ? "check" : "power"} onClick=${confirm} data-autofocus>
            ${ask?.on ? "Set it up" : "Turn it off"}</${Button}>`}/>
    </div>`;
}

/* ------------------------------------------------------------------------------------------------------ CIPHER */
/* The dialogs mount only while open, so each opening starts with fresh state. */
function UpdateModal(props) {
    return props.open ? html`<${UpdateDialog} ...${props}/>` : null;
}

function UpdateDialog({ ctx, cipher, open, onClose }) {
    const [kit, setKit] = useState(cipher.kit_path || "");
    const [idle, setIdle] = useState(true);
    const [phase, setPhase] = useState(cipher.update?.running ? "running" : "ask");    // ask | running | done | failed
    const [lines, setLines] = useState([]);
    const [error, setError] = useState("");
    const offset = useRef(0);
    useEffect(() => {
        if (!open || phase !== "running") return undefined;
        let stop = false;
        const poll = async () => {
            try {
                const r = await ctx.api.action("cipher", "update_status", { offset: offset.current });
                const u = r.values?.update || {};
                if (u.lines?.length) { offset.current = u.next; setLines((l) => [...l, ...u.lines.map((x) => x.replace(/^\d\d:\d\d:\d\d /, ""))]); }
                if (!u.running && (u.state === "done" || u.state === "failed")) { setPhase(u.state); ctx.refresh && ctx.refresh(); return; }
            } catch (e) { setError(e.message || String(e)); }
            if (!stop) setTimeout(poll, 2000);
        };
        poll();
        return () => { stop = true; };
    }, [open, phase]);
    const go = async () => {
        setError("");
        try {
            const r = await ctx.api.action("cipher", "update", { kit_path: kit.trim(), when_idle: idle });
            if (r.ok === false) { setError(r.message); return; }
            ctx.toast && ctx.toast({ title: "CIPHER update started", body: r.message, tone: "info" });
            setPhase("running");
        } catch (e) { setError(e.message || String(e)); }
    };
    const shown = phase === "ask" ? null : [...lines, ...(phase === "done" ? ["DONE"] : phase === "failed" ? ["FAILED"] : [])];
    return html`<${Modal} open=${open} onClose=${onClose} size="lg" icon="refresh-cw" tone="accent" title="Update CIPHER"
        description=${phase === "ask" ? `CIPHER ${cipher.version} runs now. Its own update keeps every recording, account and setting, builds the new version while the old one runs, and puts the old one back by itself if the new one does not start.` : "The update runs on the server: you can close this window, it goes on."}
        footer=${phase === "ask" ? html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
            <${Button} variant="primary" icon="refresh-cw" onClick=${go} disabled=${!kit.trim()}>Update to ${cipher.kit_version || "the new version"}</${Button}>`
          : html`<${Button} variant=${phase === "running" ? "secondary" : "primary"} onClick=${onClose}>${phase === "running" ? "Close (it goes on)" : "Close"}</${Button}>`}>
      ${phase === "ask" ? html`<div class="q-fields">
          <div class="q-field"><label class="q-field__label" for="qa-kit">CIPHER kit</label>
            <input id="qa-kit" class="q-input q-mono" value=${kit} onInput=${(e) => setKit(e.currentTarget.value)}
              placeholder="/run/media/usb/CIPHER-0.21.0.zip" spellcheck="false"/>
            <p class="q-field__help">The new CIPHER zip or folder: the one that came with Quorate, or one on a USB drive.</p></div>
          <${Toggle} checked=${idle} onChange=${setIdle} label="Wait until nothing is recorded"
            description="The new version is built first; CIPHER stops only once no recording and no AI job is running."/>
          <${Notice} tone="info" title="It needs the internet once">CIPHER builds its new version from its kit. An air-gapped server needs the new version's images on a Quorate image or USB drive.</${Notice}>
        </div>` : html`<${ProgressLog} lines=${shown.length ? shown : ["» Starting the update"]} state=${phase === "ask" ? "running" : phase}/>`}
      ${error && html`<${Notice} tone="danger" title="Not started">${error}</${Notice}>`}
    </${Modal}>`;
}

function CaptureModal(props) {
    return props.open ? html`<${CaptureDialog} ...${props}/>` : null;
}

function CaptureDialog({ ctx, open, onClose }) {
    const [name, setName] = useState("");
    const [result, setResult] = useState(null);
    const [error, setError] = useState("");
    const [busy, setBusy] = useState(false);
    const add = async () => {
        setBusy(true); setError("");
        try {
            setResult(await ctx.api.action("cipher", "add_capture_account", { name: name.trim() }));
            ctx.refresh && ctx.refresh();
        } catch (e) { setError(e.message || String(e)); }
        setBusy(false);
    };
    return html`<${Modal} open=${open} onClose=${onClose} icon="video" tone="accent" title="Add a capture station"
        description="A CIPHER login for the computer in an interview room that starts and stops recordings. It gets CIPHER's least role that can record (operator)."
        footer=${result ? html`<${Button} variant="primary" onClick=${onClose}>Done</${Button}>`
          : html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
            <${Button} variant="primary" icon="user-plus" loading=${busy} disabled=${!name.trim()} onClick=${add}>Make the login</${Button}>`}>
      ${result ? html`<p class="qa-capture__made">${result.message}</p>
          <${SecretReveal} value=${result.secret} label=${result.secret_label || "Password"}
            help="Type it on the station once. It is not shown again (CIPHER > Accounts can reset it)."/>`
        : html`<div class="q-field"><label class="q-field__label" for="qa-cap">Station name</label>
          <input id="qa-cap" class="q-input" value=${name} onInput=${(e) => setName(e.currentTarget.value)} placeholder="Room 2" data-autofocus/>
          <p class="q-field__help">Its CIPHER login is the name with capture- in front, for example capture-room-2.</p></div>`}
      ${error && html`<${Notice} tone="danger" title="Not made">${error}</${Notice}>`}
    </${Modal}>`;
}

/* CIPHER's first start on a machine without its images (online install images, the Quorate Master): it builds them
 * from the internet. Status: modules.cipher.images = {ready, online: {disk, time, sources: [{what, hosts}]}}. */
function CipherOnline({ online, dod }) {
    if (!online) return null;
    return html`<${Notice} tone="info" icon="download" title="CIPHER's first start needs the internet">
      CIPHER's programs are not on this machine yet. Its first start builds them from the internet: several gigabytes
      of downloads (${online.disk} on disk), ${online.time}. This server needs HTTPS (port 443) access to:
      <ul class="qa-cipher__online">${(online.sources || []).map((s) => html`<li>${s.what}: <span class="q-mono">${(s.hosts || []).join(", ")}</span></li>`)}</ul>
      ${dod ? "With the egress allow-list on (Setup > Network), allow these names first. " : ""}The offline DOD install image carries CIPHER's images and needs none of this.
    </${Notice}>`;
}

function CipherCard({ ctx, cipher, enabled, start, dod }) {
    const [update, setUpdate] = useState(false);
    const [capture, setCapture] = useState(false);
    const [signin, setSignin] = useState(null);
    if (!cipher || cipher.error) return null;
    const upd = cipher.update || {};
    const health = ctx.summary?.public?.cipher || ctx.summary?.modules?.cipher || {};
    const state = !enabled ? "off" : !cipher.installed ? "waiting" : upd.running ? "updating"
        : health.ok === false ? "problem" : "running";
    const pill = { off: ["neutral", "Off"], waiting: ["warning", cipher.kit_version ? "Not set up yet" : "Waiting for a kit"], updating: ["info", "Updating"],
                   problem: ["danger", "Needs a look"], running: ["success", "Running"] }[state];
    const loadSignin = async () => {
        const r = await ctx.api.action("cipher", "show_sign_in", {});
        if (!r.secret) { setSignin(r.message); throw new Error(r.message || "No setup code"); }
        return r.secret;
    };
    const accounts = cipher.capture_accounts || [];
    if (!enabled) {
        return html`<section class="qa-cipher qa-cipher--add" aria-labelledby="qa-cipher-h">
          <div class="qa-cipher__mark" aria-hidden="true"><${Icon} name="audio-lines" size=${28}/></div>
          <div class="qa-cipher__intro"><p class="q-eyebrow">SEVA Innovations</p>
            <h2 class="qa-cipher__title" id="qa-cipher-h">CIPHER</h2>
            <p class="qa-cipher__lead">Record the cameras of an interview room, with live captions and translation, transcripts and AI analysis - offline, on this server.</p></div>
          <${Button} variant="primary" icon="plus" onClick=${() => start("Setting up CIPHER", "cipher", { enabled: true })}>Add CIPHER</${Button}>
        </section>`;
    }
    return html`<section class="qa-cipher" aria-labelledby="qa-cipher-h" data-state=${state}>
      <div class="qa-cipher__top">
        <div class="qa-cipher__mark" aria-hidden="true"><${Icon} name="audio-lines" size=${28}/></div>
        <div class="qa-cipher__intro">
          <p class="q-eyebrow">SEVA Innovations${dod ? " · installed by default" : ""}</p>
          <h2 class="qa-cipher__title" id="qa-cipher-h">CIPHER <${Pill} tone=${pill[0]} pulse=${state === "updating"}>${pill[1]}</${Pill}></h2>
          <p class="qa-cipher__lead">Interview recording with live captions, transcripts and analysis. Everyone signs in at its address with a CIPHER account.</p>
        </div>
        <div class="qa-cipher__actions">
          ${cipher.url && html`<${Button} variant="primary" iconRight="arrow-up-right" href=${cipher.url} target="_blank" rel="noopener">Open CIPHER</${Button}>`}
          <${IconButton} icon="settings" label="CIPHER settings in Setup" onClick=${() => ctx.navigate("#/wizard/cipher")}/>
        </div>
      </div>
      ${!cipher.installed && cipher.images && !cipher.images.ready ? html`<${CipherOnline} online=${cipher.images.online} dod=${dod}/>` : null}
      ${!cipher.installed ? (cipher.kit_version ? html`<${Notice} tone="info" title=${`CIPHER ${cipher.kit_version} is ready to set up`}>
          Its kit came with Quorate. Apply CIPHER in Setup to install and start it.
          <div class="q-notice__actions"><${Button} size="sm" icon="wand-sparkles" onClick=${() => ctx.navigate("#/wizard/cipher")}>Open CIPHER in Setup</${Button}></div></${Notice}>`
        : html`<${Notice} tone="warning" title="CIPHER waits for its kit">
          Quorate has no CIPHER kit on this machine yet. Put the CIPHER zip on a USB drive, name it in Setup (CIPHER kit) and press Apply.
          <div class="q-notice__actions"><${Button} size="sm" icon="wand-sparkles" onClick=${() => ctx.navigate("#/wizard/cipher")}>Open CIPHER in Setup</${Button}></div></${Notice}>`)
      : html`${cipher.images && !cipher.images.ready ? html`<${CipherOnline} online=${cipher.images.online} dod=${dod}/>` : null}<div class="qa-cipher__grid">
        <div class="qa-cipher__facts">
          <${KeyValue} items=${[
            ["Address", html`<a class="q-link q-mono" href=${cipher.url} target="_blank" rel="noopener">${(cipher.url || "").replace("https://", "")}</a>`],
            ["Version", html`${cipher.version}${cipher.update_available ? html` <${Badge} tone="accent" icon="sparkle">${cipher.kit_version} ready</${Badge}>` : ""}`],
            ["Runs on", cipher.gpu === "nvidia" ? "The NVIDIA GPU" : "The processor"],
            ["AI", cipher.ai === "quorate" ? "Quorate's AI engines (Lemonade)" : "CIPHER's own engines"],
            ["Live video", cipher.live_video ? "WebRTC, port 8189" : "Through the gateway (HTTPS)"],
            ["Folder", html`<span class="q-mono">${cipher.folder}</span>`],
          ]}/>
          ${cipher.update_available || upd.running || upd.state ? html`<div class="qa-cipher__update">
            ${upd.running ? html`<${Notice} tone="info" title=${`Updating to ${upd.to || cipher.kit_version}`}>It runs on the server; recordings and accounts are kept.</${Notice}>`
              : upd.state === "failed" ? html`<${Notice} tone="danger" title="The last update did not finish">CIPHER ${upd.version || cipher.version} runs as before. Its log is in /var/log/quorate/cipher-update.log.</${Notice}>`
              : upd.state === "done" ? html`<${Notice} tone="success" title=${`Updated to ${upd.version}`}>${upd.finished_at || ""}</${Notice}>` : null}
            ${cipher.update_available && !upd.running && html`<${Button} icon="refresh-cw" onClick=${() => setUpdate(true)}>Update to ${cipher.kit_version}</${Button}>`}
            ${upd.running && html`<${Button} variant="ghost" icon="scroll-text" onClick=${() => setUpdate(true)}>Show the update</${Button}>`}
          </div>` : html`<div class="qa-cipher__update"><${Button} variant="ghost" size="sm" icon="refresh-cw" onClick=${() => setUpdate(true)}>Update from a kit</${Button}></div>`}
        </div>
        <div class="qa-cipher__side">
          ${cipher.admin_needed !== false ? html`<div>
              <${SecretReveal} load=${loadSignin} label="CIPHER setup code" revealLabel="Show the setup code"
                help="CIPHER's first visit asks for its administrator's name and password. This code proves it is you; it works until the administrator is made."/>
              ${signin && html`<p class="q-muted qa-cipher__note">${signin}</p>`}</div>`
            : html`<div class="qa-cipher__admin"><${Icon} name="shield-check" size=${18}/><div><p class="qa-cipher__admintitle">Administrator made</p>
              <p class="q-muted">People get their CIPHER accounts from that administrator, in CIPHER > Accounts.</p></div></div>`}
          <div class="qa-capture">
            <div class="qa-capture__head"><h3 class="qa-capture__title">Capture stations</h3>
              <${Button} size="sm" icon="user-plus" onClick=${() => setCapture(true)}>Add</${Button}></div>
            ${accounts.length ? html`<${Table} dense rowKey="username" columns=${[
                { key: "name", label: "Station" }, { key: "username", label: "CIPHER login", render: (r) => html`<span class="q-mono">${r.username}</span>` },
                { key: "role", label: "Role" }]} rows=${accounts}/>`
              : html`<p class="q-muted">None yet. A capture station is the computer in an interview room that starts and stops recordings.</p>`}
          </div>
        </div>
      </div>`}
      <${UpdateModal} ctx=${ctx} cipher=${cipher} open=${update} onClose=${() => setUpdate(false)}/>
      <${CaptureModal} ctx=${ctx} open=${capture} onClose=${() => setCapture(false)}/>
    </section>`;
}

/* --------------------------------------------------------------------------------------------------------- page */
export function Page({ ctx }) {
    const s = ctx.status || {};
    const dod = isDod(ctx.edition);
    const apps = s.modules?.apps;
    const cipher = s.modules?.cipher;
    const cipherOn = !!enabledOf(s, "cipher");
    const [start, sheet] = useApply(ctx);
    const stacks = apps?.stacks || [];
    const on = stacks.filter((x) => x.enabled);
    const services = on.flatMap((x) => x.services);
    const running = on.filter((x) => RUNNING.includes(x.state)).length;
    const sso = services.filter((x) => x.sso).length;
    const tc = apps?.transcoding;
    return html`<div class="q-page qa-page">
      <${PageHeader} eyebrow="Overview" icon="layout-grid" title="Apps"
        subtitle=${dod ? "CIPHER and the services of this server, each at its own address." : "Media, library and games on this server - each at its own address, signed in with your Quorate account where the app can."}
        actions=${html`<${Button} variant="ghost" icon="refresh-cw" onClick=${() => ctx.refresh && ctx.refresh()}>Refresh</${Button}>
          ${apps && html`<${Button} variant="secondary" icon="wand-sparkles" href="#/wizard/apps">App settings</${Button}>`}`}/>
      ${apps && html`<div class="q-stats">
        <${StatTile} label="Running" icon="activity" tone=${running === on.length ? "success" : "warning"}
          value=${`${running}`} unit=${`of ${on.length}`} hint=${on.length ? `${plural(services.length, "app", "apps")} set up` : "Nothing set up yet"}
          progress=${on.length ? running / on.length : 0}/>
        <${StatTile} label="Transcoding" icon="zap" tone=${tc?.hardware && tc?.choice !== "off" ? "accent" : "neutral"}
          value=${tc?.hardware && tc?.choice !== "off" ? (tc.hardware === "nvenc" ? "NVENC" : "VA-API") : "Processor"}
          hint=${tc?.hardware === "nvenc" ? "On the NVIDIA GPU" : tc?.hardware ? "Radeon or Intel graphics" : "No GPU for video"}/>
        <${StatTile} label="Single sign-on" icon="key-round" tone="accent" value=${`${sso}`} unit=${sso === 1 ? "app" : "apps"}
          hint="Sign in with the Quorate account"/>
        <${StatTile} label="CIPHER" icon="audio-lines" tone=${cipherOn && cipher?.installed ? "success" : "neutral"}
          value=${cipherOn ? (cipher?.installed ? cipher.version : "Waiting") : "Off"} hint=${cipherOn ? "Interview recording" : "Add it below"}/>
      </div>`}
      ${dod && html`<${CipherCard} ctx=${ctx} cipher=${cipher} enabled=${cipherOn} start=${start} dod/>`}
      ${dod && !cipher && html`<${Card}><${EmptyState} icon="audio-lines" title="CIPHER is not part of this setup" compact/></${Card}>`}
      ${apps && html`<${Catalogue} ctx=${ctx} apps=${apps} start=${start}/>`}
      ${!dod && cipher && html`<h2 class="qa-group__title">Add-ons</h2>
        <${CipherCard} ctx=${ctx} cipher=${cipher} enabled=${cipherOn} start=${start}/>`}
      ${sheet}
    </div>`;
}
