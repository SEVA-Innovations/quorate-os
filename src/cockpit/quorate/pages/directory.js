/* Directory (S8, every edition; offered first on DOD): one directory of people and groups for this server and every
 * computer that joins it. Three ways in, each explained in plain words: join a FreeIPA / IdM domain, join Active
 * Directory (not in FIPS mode: said why), or run FreeIPA on this server. The join flow finds the domain, takes the
 * administrator's or a one-time password (sent once on stdin by quorate-setup, never kept), shows what will change,
 * then applies only this part with its progress. Once on: servers, people, groups, web sign-in, smart cards, DNS
 * records, and (hosting) the admin password and removal. docs/decisions/directory.md. */
import { html, useState, useEffect, useMemo, PageHeader, Card, Button, Badge, Pill, StatTile, Notice, Table,
    EmptyState, Modal, SecretReveal, Icon, FieldList, ProgressLog, copyText, cx } from "../ui/index.js";

export const id = "directory";
export const title = "Directory";
export const icon = "contact";   // the shell reserves "contact" for the directory (U6); "network" is the Network page
export const order = 22;
export const group = "Manage";
export const editions = "*";

let cssDone = false;
function useCss() {
    useEffect(() => {
        if (cssDone || typeof document === "undefined") return;
        cssDone = true;
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = new URL("./directory.css", import.meta.url).href;
        document.head.appendChild(link);
    }, []);
}

const AD_FIPS = "Active Directory's Kerberos keys use AES with SHA-1; FIPS 140-3 mode allows only the SHA-2 kinds, so a " +
    "DOD machine cannot join AD directly. Join FreeIPA / IdM, or run FreeIPA here.";

function modes(dod, domain) {
    return [
        { value: "join-ipa", icon: "link", title: "Join FreeIPA / IdM", badge: dod ? "Recommended" : "",
          body: "Your organisation runs FreeIPA or Red Hat IdM. This server and its desktops use its accounts, groups, " +
                "sudo rules and smart card mappings." },
        { value: "join-ad", icon: "network", title: "Join Active Directory", disabled: dod,
          badge: dod ? "Not in FIPS mode" : "",
          body: dod ? AD_FIPS : "Windows domain accounts sign in here and to the apps (realmd and SSSD)." },
        { value: "host-ipa", icon: "server", title: "Run FreeIPA here",
          body: `This server becomes the directory (${domain}). Other Linux machines${dod ? " and DOD desktops" : ""} join it; ` +
                "the apps keep their addresses." },
    ];
}

function joinFields(mode, values, dod) {
    const ipa = mode === "join-ipa";
    const otp = ipa && values.enrol === "otp";
    const out = [
        { key: "enrol", type: "select", label: "How this server is allowed in", when: { key: "_ipa", truthy: true }, style: "cards",
          options: [{ value: "password", label: "An administrator signs in once", help: "Used for this join only, never kept." },
                    { value: "otp", label: "A one-time enrolment password", help: "Made by your IdM admin: ipa host-add <name> --random" }] },
        { key: "principal", type: "text", label: "Administrator", width: "half", when: { key: "_otp", truthy: false } },
        { key: "password", type: "password", label: "Their password", width: "half", when: { key: "_otp", truthy: false },
          help: "Sent once to the join, then forgotten." },
        { key: "otp", type: "password", label: "One-time enrolment password", when: { key: "_otp", truthy: true } },
        { key: "host_name", type: "hostname", label: "This server's name in the domain", width: "half",
          placeholder: `quorate.${values.domain || "corp.example.com"}` },
        { key: "server", type: "hostname", label: "Server (optional)", width: "half", placeholder: "ipa1.corp.example.com",
          help: "Leave it empty to use the servers DNS lists." },
    ];
    if (!ipa) out.push({ key: "computer_ou", type: "text", label: "Computer folder (OU, optional)", placeholder: "OU=Servers" },
                       { key: "samba_member", type: "toggle", label: "Windows shares use the domain's accounts (Samba member)" });
    out.push({ key: "homedirs", type: "toggle", label: "Make home folders at the first sign-in" },
             { key: "smartcard", type: "toggle", label: "Smart cards (CAC / PIV) sign in directory accounts",
               help: dod ? "Cards are mapped by the directory; the card authorities stay as the DOD Desktop imported them." : "" },
             { key: "federate", type: "toggle", label: "Web sign-in uses directory accounts",
               help: "Accounts (Keycloak) reads the directory: one password for every app." });
    if (ipa && !otp) out.push({ key: "manage_people", type: "toggle", label: "Quorate adds and changes people in the directory",
                                help: "Through its own limited role and key, not the administrator's rights." });
    if (!ipa || otp) out.push({ key: "bind_dn", type: "text", label: "Account web sign-in reads with (optional)", monospace: true,
                                when: { key: "federate", truthy: true } },
                              { key: "bind_password", type: "password", label: "Its password", when: { key: "federate", truthy: true } });
    return out;
}

function hostFields(dod) {
    return [
        { key: "hbac", type: "toggle", label: "Only Quorate people may sign in to the directory's computers",
          help: "Host-based access control for members of quorate-users (and the directory's admins)." },
        { key: "admin_sudo", type: "toggle", label: "Administrators may use sudo on those computers" },
        { key: "smartcard", type: "toggle", label: "Smart cards (CAC / PIV) sign in directory accounts" },
        { key: "homedirs", type: "toggle", label: "Make home folders at the first sign-in" },
        { key: "federate", type: "toggle", label: "Web sign-in uses directory accounts" },
    ];
}

function Changes({ items, compact }) {
    if (!items || !items.length) return html`<p class="q-muted">Choose a way above to see what it changes.</p>`;
    return html`<ol class=${cx("q-dir__changes", compact && "is-compact")}>${items.map((c, i) => html`
      <li key=${i}><span class="q-dir__change-icon"><${Icon} name=${c.icon || "info"} size=${16}/></span>
        <div><p class="q-dir__change-title">${c.title}</p><p class="q-dir__change-detail">${c.detail}</p></div></li>`)}</ol>`;
}

function ModeCard({ m, chosen, onPick }) {
    return html`<button type="button" role="radio" aria-checked=${chosen ? "true" : "false"} disabled=${m.disabled}
        class=${cx("q-dir__mode", chosen && "is-chosen", m.disabled && "is-disabled")} onClick=${() => !m.disabled && onPick(m.value)}>
      <span class="q-dir__mode-icon"><${Icon} name=${m.icon} size=${22}/></span>
      <span class="q-dir__mode-text"><span class="q-dir__mode-title">${m.title}
        ${m.badge && html`<${Badge} tone=${m.disabled ? "warning" : "accent"}>${m.badge}</${Badge}>`}</span>
        <span class="q-dir__mode-body">${m.body}</span></span>
      <span class="q-dir__mode-check" aria-hidden="true"><${Icon} name=${chosen ? "circle-check" : "circle"} size=${20}/></span>
    </button>`;
}

function Discovered({ d, mode, onSwitch }) {
    if (!d) return null;
    if (!d.found) return html`<${Notice} tone="warning" title="Nothing answered">${d.message}</${Notice}>`;
    const kind = d.kind === "ad" ? "Active Directory" : "FreeIPA / IdM";
    const other = (d.kind === "ad") !== (mode === "join-ad");
    return html`<div class="q-dir__found">
      <span class="q-dir__found-icon"><${Icon} name="circle-check" size=${20}/></span>
      <div class="q-dir__found-text">
        <p class="q-dir__found-title">${d.domain} <${Badge} tone="success">${kind}</${Badge}></p>
        <p class="q-dir__found-meta">Kerberos realm <code>${d.realm}</code>${d.servers && d.servers.length ? html` · ${d.servers.length} server${d.servers.length === 1 ? "" : "s"} (${d.servers.join(", ")})` : ""}</p>
        ${d.packages && d.packages.length ? html`<p class="q-dir__found-meta">Needs: ${d.packages.join(", ")} (on this server)</p>` : ""}
        ${other && html`<div class="q-dir__found-switch">${d.allowed === false
            ? html`<${Notice} tone="warning" title="This is Active Directory">${AD_FIPS}</${Notice}>`
            : html`<${Button} size="sm" variant="secondary" icon="arrow-right" onClick=${() => onSwitch(d.mode)}>
                Join it as ${kind}</${Button}>`}</div>`}
      </div></div>`;
}

function JoinFlow({ ctx, s, onDone }) {
    const dod = !!ctx.isDod;
    const domain = (ctx.status && (ctx.status.domain || (ctx.status.modules && ctx.status.modules.gateway && ctx.status.modules.gateway.domain)))
        || (dod ? "quorate.internal" : "quorate.home.arpa");
    const [mode, setMode] = useState(s.chosen && !(dod && s.chosen === "join-ad") ? s.chosen : "join-ipa");
    const [values, setValues] = useState({ enrol: "password", principal: "admin", homedirs: true, smartcard: dod,
                                           federate: true, manage_people: true, hbac: dod, admin_sudo: true });
    const [found, setFound] = useState(null);
    const [finding, setFinding] = useState(false);
    const [changes, setChanges] = useState(s.changes || []);
    const [run, setRun] = useState(null);        // {lines, state}
    const [errors, setErrors] = useState({});
    const set = (k, v) => setValues((old) => ({ ...old, [k]: v }));
    const view = { ...values, _ipa: mode === "join-ipa", _otp: mode === "join-ipa" && values.enrol === "otp" };
    useEffect(() => {
        let live = true;
        const t = setTimeout(() => {
            ctx.api.action("directory", "preview", { mode, ...values, password: undefined, otp: undefined, bind_password: undefined })
                .then((r) => live && setChanges((r.values || {}).changes || [])).catch(() => {});
        }, 150);
        return () => { live = false; clearTimeout(t); };
    }, [mode, values.homedirs, values.federate, values.smartcard, values.enrol, values.manage_people, values.domain]);

    const find = async () => {
        if (!values.domain) { setErrors({ domain: "Which domain? For example corp.example.com" }); return; }
        setErrors({});
        setFinding(true);
        try {
            const r = await ctx.api.action("directory", "discover", { domain: values.domain });
            setFound({ ...(r.values || {}).discovered, message: r.message });
        } catch (e) {
            setFound({ found: false, message: e.message || String(e) });
        } finally {
            setFinding(false);
        }
    };
    const start = () => {
        const errs = {};
        if (mode !== "host-ipa") {
            if (!values.domain) errs.domain = "Which domain?";
            if (view._otp ? !values.otp : !values.password) errs[view._otp ? "otp" : "password"] = "Needed for the join (used once)";
        }
        setErrors(errs);
        if (Object.keys(errs).length) return;
        const choices = { enabled: true, mode, ...values };
        if (mode === "host-ipa") { delete choices.domain; delete choices.password; delete choices.otp; }
        const lines = [];
        setRun({ lines: [], state: "running" });
        const job = ctx.api.apply({ user: (ctx.user && ctx.user.name) || "", modules: { directory: choices } },
            { only: ["directory"], onLine: (l) => { lines.push(l); setRun({ lines: [...lines], state: "running" }); } });
        job.promise.then((res) => {
            setRun({ lines: [...lines], state: res === "DONE" ? "done" : "failed" });
            if (res === "DONE") { setValues((v) => ({ ...v, password: "", otp: "", bind_password: "" })); onDone && onDone(); }
        }).catch((e) => setRun({ lines: [...lines, `! ${e.message || e}`, "FAILED"], state: "failed" }));
    };
    const fields = mode === "host-ipa" ? hostFields(dod) : joinFields(mode, values, dod);
    const busy = run && run.state === "running";
    return html`<div class="q-dir__flow">
      <div class="q-dir__modes" role="radiogroup" aria-label="How this server gets its directory">
        ${modes(dod, domain).map((m) => html`<${ModeCard} key=${m.value} m=${m} chosen=${mode === m.value}
            onPick=${(v) => { setMode(v); setFound(null); }}/>`)}
      </div>
      <div class="q-dir__two">
        <div class="q-dir__steps">
          ${mode !== "host-ipa" ? html`
            <${Card} title="1. Find the domain" icon="search" subtitle="Quorate asks DNS which servers answer for it.">
              <div class="q-dir__find">
                <${FieldList} idPrefix="dir" fields=${[{ key: "domain", type: "hostname", label: "Domain", placeholder: "corp.example.com", required: true, width: "full" }]}
                  values=${values} errors=${errors} onChange=${set}/>
                <${Button} variant="secondary" icon="search" loading=${finding} onClick=${find}>Find the domain</${Button}>
              </div>
              <${Discovered} d=${found} mode=${mode} onSwitch=${(m) => { setMode(m); }}/>
            </${Card}>
            <${Card} title="2. Allow this server in" icon="key-round"
              subtitle=${mode === "join-ad" ? "A domain administrator's sign-in, used once." : "An administrator's sign-in or a one-time enrolment password."}>
              <${FieldList} idPrefix="dir" fields=${fields} values=${view} errors=${errors} onChange=${set}/>
            </${Card}>`
          : html`<${Card} title="FreeIPA on this server" icon="server" subtitle=${`The directory ${domain}, Kerberos realm ${domain.toUpperCase()}.`}>
              <ul class="q-dir__facts">
                <li><${Icon} name="shield-check" size=${16}/> From the base system's own packages${dod ? " (FIPS mode, SELinux enforcing)" : ""}.</li>
                <li><${Icon} name="lock" size=${16}/> Its own certificate authority signs its certificates; the apps keep Quorate's.</li>
                <li><${Icon} name="waypoints" size=${16}/> Port 443 is shared: FreeIPA's own names pass straight through to it.</li>
                <li><${Icon} name="memory-stick" size=${16}/> About 2 GB of memory; 10 to 20 minutes to set up.</li>
              </ul>
              <${FieldList} idPrefix="dir" fields=${fields} values=${view} errors=${errors} onChange=${set}/>
            </${Card}>`}
        </div>
        <aside class="q-dir__aside">
          <${Card} title=${mode === "host-ipa" ? "What this changes" : "3. What this changes"} icon="list-checks"
            footer=${html`<div class="q-dir__go">
              <${Button} variant="primary" size="lg" icon=${mode === "host-ipa" ? "server" : "link"} loading=${busy} disabled=${busy}
                onClick=${start}>${mode === "host-ipa" ? "Set up FreeIPA here" : mode === "join-ad" ? "Join Active Directory" : "Join the domain"}</${Button}>
              <p class="q-dir__go-help">Everything is undone if a step fails, and again when the directory is switched off.</p></div>`}>
            <${Changes} items=${changes}/>
          </${Card}>
          ${run && html`<${Card} title="Progress" icon="activity" class="q-dir__mt"><${ProgressLog} lines=${run.lines} state=${run.state}/></${Card}>`}
        </aside>
      </div>
    </div>`;
}

function Records({ records, served }) {
    const [copied, setCopied] = useState(false);
    const text = (records || []).map((r) => `${r.name}. 3600 IN ${r.type} ${r.value}`).join("\n");
    const copy = async () => { if (await copyText(text)) { setCopied(true); setTimeout(() => setCopied(false), 1500); } };
    return html`<${Card} title="DNS records" icon="globe" subtitle=${served ? "Quorate's DNS answers these." : "Add these to your DNS: computers find the directory with them."}
        actions=${!served && html`<${Button} size="sm" variant="ghost" icon=${copied ? "check" : "copy"} onClick=${copy}>${copied ? "Copied" : "Copy all"}</${Button}>`}>
      <${Table} class="q-dir__records" columns=${[
          { key: "name", label: "Name", render: (r) => html`<code>${r.name}</code>` },
          { key: "type", label: "Type", render: (r) => html`<${Badge}>${r.type}</${Badge}>` },
          { key: "value", label: "Value", render: (r) => html`<code>${r.value}</code>` }]} rows=${records || []}/>
      <pre class="q-dir__records-pre">${text}</pre>
    </${Card}>`;
}

function OnView({ ctx, s, reload }) {
    const dod = !!ctx.isDod;
    const [people, setPeople] = useState(null);
    const [removing, setRemoving] = useState(false);
    const [confirm, setConfirm] = useState("");
    const [busy, setBusy] = useState(false);
    const toast = ctx.toast || (() => {});
    useEffect(() => {
        let live = true;
        ctx.api.action("directory", "people_summary", {}).then((r) => live && setPeople((r.values || {}).people || [])).catch(() => live && setPeople([]));
        return () => { live = false; };
    }, [s.mode, s.updated_at]);
    const hosting = s.mode === "host-ipa";
    const kind = s.kind === "ad" ? "Active Directory" : "FreeIPA / IdM";
    const fed = s.federation || {};
    const servers = s.servers && s.servers.length ? s.servers : [s.server].filter(Boolean);
    const groups = useMemo(() => {
        const out = {};
        for (const p of people || []) for (const g of p.groups || []) out[g] = (out[g] || 0) + 1;
        return out;
    }, [people]);
    const remove = async () => {
        setBusy(true);
        try {
            const r = await ctx.api.action("directory", "remove_server", { confirm });
            toast({ title: "Directory removed", body: r.message, tone: "success" });
            setRemoving(false);
            reload();
        } catch (e) {
            toast({ title: "Not removed", body: e.message || String(e), tone: "danger" });
        } finally { setBusy(false); }
    };
    return html`<div>
      ${(s.warnings || []).map((w, i) => html`<${Notice} key=${i} tone="warning" title="Waiting for the next Apply" class="q-dir__mb">${w}</${Notice}>`)}
      <div class="q-stats">
        <${StatTile} label="Directory" class="q-dir__stat-name" icon=${hosting ? "server" : "link"} tone="success" value=${s.domain}
          hint=${hosting ? `Runs here · realm ${s.realm}` : `${kind} · realm ${s.realm}`}/>
        <${StatTile} label="People" icon="users-round" tone="accent" value=${`${people ? people.length : s.people || 0}`}
          hint=${s.writable ? "Added on the People page" : "Managed in the directory"}/>
        <${StatTile} label="Servers" icon="server" tone="accent" value=${`${servers.length}`}
          hint=${servers.length > 1 ? "Replicas keep each other in step" : hosting ? "This server" : servers[0] || ""}/>
        <${StatTile} label="Web sign-in" icon="key-round" tone=${fed.id ? "success" : "neutral"} value=${fed.id ? "Directory" : "Own accounts"}
          hint=${fed.id ? "Keycloak reads it (read only)" : "Accounts keeps its own people"}/>
      </div>
      <div class="q-dir__two q-dir__mt">
        <div class="q-dir__steps">
          <${Card} title="Servers" icon="server" subtitle=${hosting ? "FreeIPA's web console is on this server." : `This server is a member of ${s.domain}.`}
            actions=${s.links && s.links[0] && html`<${Button} size="sm" variant="secondary" icon="external-link" href=${s.links[0].url} target="_blank" rel="noopener">Console</${Button}>`}>
            <ul class="q-dir__servers">${servers.map((name) => html`<li key=${name}>
              <span class="q-dir__server-icon"><${Icon} name="server" size=${16}/></span><code>${name}</code>
              ${name === s.fqdn && html`<${Badge} tone="accent">This server</${Badge}>`}</li>`)}</ul>
            ${!hosting && html`<p class="q-dir__note">This server is <code>${s.fqdn}</code> in the domain${s.samba ? "; Samba is a member too (Kerberos)" : ""}.</p>`}
            ${s.ca && s.ca.subject && html`<p class="q-dir__note q-dir__note--icon"><${Icon} name="lock" size=${14}/>
              <span>The directory's own certificate authority: <code>${s.ca.subject}</code>${s.ca.expires ? ` (until ${s.ca.expires})` : ""}. The gateway's certificates stay Quorate's own.</span></p>`}
          </${Card}>
          <${Card} title="People and groups" icon="users-round" class="q-dir__mt"
            subtitle=${s.writable ? "From the directory; add and change people on the People page." : "Managed in the directory itself."}
            actions=${s.writable && html`<${Button} size="sm" variant="secondary" icon="user-plus" href="#/people">People</${Button}>`}>
            ${people === null ? html`<p class="q-muted">Reading the directory…</p>`
              : people.length ? html`<${Table} columns=${[
                  { key: "username", label: "Person", render: (p) => html`<span class="q-dir__person"><b>${p.name || p.username}</b><code>${p.username}</code></span>` },
                  { key: "groups", label: "Groups", render: (p) => html`<span class="q-dir__groups">${(p.groups || []).map((g) => html`<${Badge} key=${g}>${g}</${Badge}>`)}</span>` },
                  { key: "state", label: "State", align: "right", render: (p) => html`<${Pill} tone=${p.state === "active" ? "success" : p.state === "invited" ? "warning" : "neutral"}>${{ invited: "New password due", active: "Active", disabled: "Disabled" }[p.state] || p.state}</${Pill}>` }]}
                  rows=${people}/>`
              : html`<${EmptyState} compact icon="users-round" title="Nobody in quorate-users yet"
                  body=${s.writable ? "Add people on the People page: they go into the directory." : "Ask your directory's administrators to add people to quorate-users."}/>`}
            ${Object.keys(groups).length > 0 && html`<div class="q-dir__groupcounts">${Object.entries(groups).sort().map(([g, n]) => html`
              <span key=${g} class="q-dir__groupcount"><b>${n}</b> ${g}</span>`)}</div>`}
          </${Card}>
          ${s.dns_records && s.dns_records.length > 0 && html`<div class="q-dir__mt"><${Records} records=${s.dns_records} served=${s.dns_served}/></div>`}
        </div>
        <aside class="q-dir__aside">
          <${Card} title="What this changes" icon="list-checks"><${Changes} items=${s.changes} compact/></${Card}>
          <${Card} title="Smart cards" icon="id-card" class="q-dir__mt" subtitle=${s.smartcard ? "Cards sign in directory accounts on this machine's desktop and every joined computer." : "Off: turn it on in Setup > Directory."}>
            ${s.smartcard ? html`<p class="q-dir__note">${s.kind === "ad" ? "AD's altSecurityIdentities or the user's certificate decides who a card is. "
                : "The directory's certificate mapping rule quorate-smartcard decides who a card is. "}${"The card authorities are the ones imported on the DOD Desktop (Smart card)."}</p>` : ""}
          </${Card}>
          ${hosting && html`<${Card} title="FreeIPA admin" icon="lock-keyhole" class="q-dir__mt"
              subtitle="For FreeIPA's own console. Quorate itself uses a limited key, not this password.">
            <${SecretReveal} label="Admin password" help="Shown when you ask, and the asking is recorded. It stays on this server (root only) for recovery."
              load=${() => ctx.api.action("directory", "admin_password", {}).then((r) => r.secret)}/>
          </${Card}>
          <${Card} title="Remove the directory" icon="trash" class="q-dir__mt q-dir__danger"
              subtitle="Deletes FreeIPA from this server with every account in it; the gateway gets port 443 back.">
            <${Button} variant="danger" icon="trash" onClick=${() => { setConfirm(""); setRemoving(true); }}>Remove the directory…</${Button}>
          </${Card}>`}
          ${!hosting && html`<p class="q-dir__note q-dir__mt">To leave ${s.domain}, switch Directory off in <a href="#/wizard/directory">Setup</a>: local accounts and Accounts' own people keep working.</p>`}
        </aside>
      </div>
      <${Modal} open=${removing} onClose=${() => setRemoving(false)} title="Remove the directory?" tone="danger" icon="trash"
        description=${`Every account in ${s.domain} is deleted, and computers that joined it can no longer sign people in.`}
        footer=${html`<${Button} variant="ghost" onClick=${() => setRemoving(false)}>Keep it</${Button}>
          <${Button} variant="danger" icon="trash" loading=${busy} disabled=${confirm !== s.domain} onClick=${remove}>Remove</${Button}>`}>
        <${FieldList} idPrefix="dir-rm" fields=${[{ key: "confirm", type: "text", label: `Type ${s.domain} to confirm` }]}
          values=${{ confirm }} onChange=${(_, v) => setConfirm(v)}/>
      </${Modal}>
    </div>`;
}

export function Page({ ctx }) {
    useCss();
    const s = (ctx.status && ctx.status.modules && ctx.status.modules.directory) || {};
    const dod = !!ctx.isDod;
    const on = !!s.mode;
    const reload = () => ctx.refresh && ctx.refresh();
    return html`<div class="q-page q-dir">
      <${PageHeader} eyebrow="Manage" title="Directory"
        subtitle=${on ? (s.mode === "host-ipa" ? `FreeIPA runs on this server: the directory ${s.domain} for every computer that joins it.`
                                               : `This server is a member of ${s.domain}: its people sign in here, on the desktops and in the apps.`)
                      : "One directory of people and groups for this server and every computer that joins it."}
        actions=${on && html`<${Button} variant="secondary" icon="settings" href="#/wizard/directory">Change</${Button}>`}/>
      ${!on && dod && html`<${Notice} tone="info" title="Made for DOD work" class="q-dir__mb">
          Directory accounts sign in on DOD desktops with their smart card, follow one password policy (15 characters, 3 tries)
          and one set of groups. FreeIPA runs in FIPS mode here; Active Directory cannot be joined in FIPS mode.</${Notice}>`}
      ${on ? html`<${OnView} ctx=${ctx} s=${s} reload=${reload}/>` : html`<${JoinFlow} ctx=${ctx} s=${s} onDone=${reload}/>`}
    </div>`;
}
