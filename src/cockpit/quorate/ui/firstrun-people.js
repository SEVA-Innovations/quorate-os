/* First-run People and Devices steps. People, logins for things, devices and equipment passwords are collected
 * here and created with the blueprint 3.9a actions right after apply (identity add_person, logins add_login,
 * remote-access enroll_device, vault add_device_credential): nothing changes before the person presses Set up. */
import { html, useEffect, useState } from "./html.js";
import { Icon } from "./icons.js";
import { Avatar, Badge, Button, Notice, Toggle } from "./primitives.js";
import { FieldList, isEmail, isIP, isHostname } from "./fields.js";
import { isDod } from "./theme.js";
import { cx } from "./util.js";
import {
    availableGroups, groupLabel, rolesFor, roleOf, usernameFrom, USERNAME_RE, newId, DEVICE_KINDS, LOGIN_KINDS,
    CRED_KINDS, kindOf, moduleLive,
} from "./firstrun-plan.js";

/* ------------------------------------------------------------------------------------------------ bits */

function Seg({ options, value, onChange, label, name }) {
    return html`<div class="q-fr-seg" role="radiogroup" aria-label=${label}>
      ${options.map((o) => html`<label key=${o.value} class=${cx("q-fr-seg__opt", value === o.value && "is-on")}>
        <input type="radio" class="q-visually-hidden" name=${name} value=${o.value} checked=${value === o.value} onChange=${() => onChange(o.value)}/>
        ${o.icon && html`<${Icon} name=${o.icon} size=${15}/>`}<span>${o.label}</span></label>`)}
    </div>`;
}

function Input({ id, label, value, onInput, placeholder, mono, type = "text", error, hint, autocomplete = "off", prefix }) {
    return html`<div class=${cx("q-fr-in", error && "has-error")}>
      <label class="q-field__label" for=${id}>${label}</label>
      <div class=${cx(prefix && "q-inputgroup")}>
        ${prefix && html`<span class="q-inputgroup__addon">${prefix}</span>`}
        <input id=${id} class=${cx("q-input", mono && "q-mono")} type=${type} value=${value || ""} placeholder=${placeholder}
          autocomplete=${autocomplete} spellcheck="false" aria-invalid=${error ? "true" : undefined}
          onInput=${(e) => onInput(e.currentTarget.value)}/>
      </div>
      ${error ? html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${error}</p>`
        : hint && html`<p class="q-field__help">${hint}</p>`}
    </div>`;
}

function QueueState({ item }) {
    if (item.state === "done") return html`<${Badge} tone="success" icon="check">Done</${Badge}>`;
    if (item.state === "failed") return html`<${Badge} tone="danger" icon="x">Did not work</${Badge}>`;
    return html`<${Badge} tone="accent" icon="clock">After setup</${Badge}>`;
}

function RemoveBtn({ label, onClick }) {
    return html`<button type="button" class="q-btn q-btn--ghost q-btn--sm q-btn--icon-only" aria-label=${label} onClick=${onClick}>
      <${Icon} name="x" size=${15}/></button>`;
}

/** A card with an optional on/off switch (for logins and vault, both optional modules). */
function ModuleCard({ module, on, onToggle, icon, title, sub, children, badge }) {
    const optional = module && module.optional;
    return html`<section class=${cx("q-fr-card", optional && !on && "is-off", optional && on && "is-on")} data-module=${module?.id}
        aria-labelledby=${`q-fr-${module?.id || icon}-t`}>
      <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name=${icon} size=${18}/></span>
        <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id=${`q-fr-${module?.id || icon}-t`}>${title}${badge}</h2>
          ${sub && html`<p class="q-fr-card__sub">${sub}</p>`}</div>
        ${optional && html`<${Toggle} checked=${on} onChange=${onToggle} aria-label=${`Use ${module.title}`}/>`}
      </header>
      ${(!optional || on) && children && html`<div class="q-fr-card__body">${children}</div>`}
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ people */

export function validatePerson(p, taken) {
    const e = {};
    if (!String(p.name || "").trim()) e.name = "Type their name.";
    const u = String(p.username || "").trim();
    if (!u) e.username = "Choose a user name.";
    else if (!USERNAME_RE.test(u)) e.username = "Lower-case letters, digits, dots and hyphens; start with a letter.";
    else if (taken.includes(u)) e.username = "Someone already has this user name.";
    if (p.email && !isEmail(p.email)) e.email = "Use an email address like name@example.com.";
    if (!(p.groups || []).length) e.groups = "Choose what they can use.";
    return e;
}

export function PeopleStep({ step, edition, status, user, values, enabled, setEnabled, onChange, onValues, errors, api, all,
                             queue, setQueue, composer, setComposer, renderModule, cipherOn }) {
    const dod = isDod(edition);
    const identity = step.modules.find((m) => m.id === "identity");
    const logins = step.modules.find((m) => m.id === "logins");
    const others = step.modules.filter((m) => m.id !== "identity" && m.id !== "logins");
    const groups = availableGroups(identity, status, edition);
    const roles = rolesFor(edition, groups, { cipher: cipherOn });
    const [existing, setExisting] = useState([]);
    const live = moduleLive(status, "identity");
    useEffect(() => {
        if (!live) return;
        api.action("identity", "list_people", {}).then((r) => setExisting((r && r.values && r.values.people) || [])).catch(() => {});
    }, [live]);

    const c = composer.person || { name: "", username: "", email: "", groups: (roles[0] || {}).groups || [], auto: true, errors: {} };
    const set = (patch) => setComposer("person", { ...c, ...patch, errors: {} });
    const admin = user?.name || "";
    const taken = [admin, ...queue.people.map((p) => p.username), ...existing.map((p) => p.username)].filter(Boolean);
    const onName = (name) => set({ name, username: c.auto ? usernameFrom(name, taken) : c.username });
    const add = () => {
        const p = { name: c.name.trim(), username: c.username.trim(), email: c.email.trim(), groups: c.groups };
        const e = validatePerson(p, taken);
        if (Object.keys(e).length) { setComposer("person", { ...c, errors: e }); return; }
        setQueue("people", [...queue.people, { id: newId("p"), ...p, state: "pending" }]);
        setComposer("person", { name: "", username: "", email: "", groups: c.groups, auto: true, errors: {} });
        setTimeout(() => { const el = document.getElementById("q-fr-p-name"); if (el) el.focus(); }, 0);
    };
    const role = roleOf(c.groups, roles);
    const [fine, setFine] = useState(false);
    const idFields = identity ? (identity.fields || []) : [];
    const loginsOn = logins && (!logins.optional || enabled.logins !== false);

    return html`<div class="q-fr-people">
      <section class="q-fr-card" data-module="identity" aria-labelledby="q-fr-you-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="user-round" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-you-t">You</h2>
            <p class="q-fr-card__sub">${dod ? "The administrator. Your sign-in is the one you used for this Control Center." : "You run this server. You sign in with the account you made in the installer."}</p></div></header>
        <div class="q-fr-card__body">
          <div class="q-fr-person q-fr-person--you">
            <${Avatar} name=${user?.full_name || admin || "You"} size=${40}/>
            <div class="q-fr-person__text"><p class="q-fr-person__name">${user?.full_name || admin || "You"}</p>
              <p class="q-fr-person__meta">${admin && html`<span class="q-mono">@${admin}</span> · `}Administrator</p></div>
            <${Badge} tone="success" icon="check">Ready</${Badge}>
          </div>
          ${idFields.length > 0 && html`<${FieldList} fields=${idFields} values=${values.identity || {}} all=${all}
              errors=${errors.identity || {}} onChange=${onChange("identity")} onValues=${onValues("identity")}
              ctx=${{ runAction: (n, p) => api.action("identity", n, p) }} idPrefix="f-identity"/>`}
        </div>
      </section>

      <section class="q-fr-card" aria-labelledby="q-fr-people-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="users" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-people-t">${dod ? "People who use this system" : "The people who use it"}
            ${queue.people.length > 0 && html` <${Badge} tone="accent">${queue.people.length}</${Badge}>`}</h2>
            <p class="q-fr-card__sub">${dod ? "Each person gets an account with the roles they need. After setup you get a one-time password or an enrollment code to hand to each of them."
                : "Each person gets one sign-in for every app. After setup you get an invite code to show or send each of them; they choose their own password."}</p></div></header>
        <div class="q-fr-card__body">
          ${existing.length > 0 && html`<p class="q-fr-sublabel">Already on this server</p>
            <ul class="q-fr-people__list">${existing.map((p) => html`<li key=${p.username} class="q-fr-person">
              <${Avatar} name=${p.name || p.username} size=${36}/>
              <div class="q-fr-person__text"><p class="q-fr-person__name">${p.name || p.username}</p>
                <p class="q-fr-person__meta"><span class="q-mono">@${p.username}</span>${p.email ? ` · ${p.email}` : ""}</p></div>
              <${Badge} tone=${p.state === "active" ? "success" : "neutral"}>${p.state || "active"}</${Badge}></li>`)}</ul>`}
          ${queue.people.length > 0 && html`<ul class="q-fr-people__list" aria-label="People to invite">${queue.people.map((p) => {
              const r = roleOf(p.groups, roles);
              return html`<li key=${p.id} class="q-fr-person" data-person=${p.username}>
                <${Avatar} name=${p.name} size=${36}/>
                <div class="q-fr-person__text"><p class="q-fr-person__name">${p.name}</p>
                  <p class="q-fr-person__meta"><span class="q-mono">@${p.username}</span>${p.email ? ` · ${p.email}` : ""}</p></div>
                <span class="q-fr-person__role">${r ? r.label : p.groups.map((g) => groupLabel(g, identity)).join(", ")}</span>
                <${QueueState} item=${p}/>
                ${p.state !== "done" && html`<${RemoveBtn} label=${`Remove ${p.name}`} onClick=${() => setQueue("people", queue.people.filter((x) => x.id !== p.id))}/>`}
              </li>`;
          })}</ul>`}
          ${!queue.people.length && !existing.length && html`<p class="q-fr-empty"><${Icon} name="user-plus" size=${16}/>${dod ? "Only you so far. Add the people who will use this system, or do it later on the People page." : "Just you for now? That is fine: you can add people any time from People."}</p>`}

          <div class="q-fr-composer" role="group" aria-label="Add a person">
            <div class="q-fr-composer__row">
              <${Input} id="q-fr-p-name" label="Name" value=${c.name} onInput=${onName} placeholder=${dod ? "A. Chen" : "Aroha"} error=${c.errors?.name}/>
              <${Input} id="q-fr-p-user" label="User name" value=${c.username} mono=${true} prefix="@" error=${c.errors?.username}
                onInput=${(v) => set({ username: v.toLowerCase(), auto: false })} placeholder=${dod ? "achen" : "aroha"} hint="For signing in."/>
              <${Input} id="q-fr-p-email" label="Email (optional)" type="email" value=${c.email} error=${c.errors?.email}
                onInput=${(v) => set({ email: v })} placeholder=${dod ? "a.chen@example.org" : "aroha@example.com"}/>
            </div>
            <div class="q-fr-composer__roles">
              <span class="q-field__label" id="q-fr-p-role">${dod ? "Role" : "What they can use"}</span>
              <div class="q-fr-roles" role="radiogroup" aria-labelledby="q-fr-p-role">
                ${roles.map((r) => html`<label key=${r.id} class=${cx("q-fr-role", role && role.id === r.id && "is-on")}>
                  <input type="radio" class="q-visually-hidden" name="q-fr-role" checked=${role && role.id === r.id} onChange=${() => set({ groups: r.groups })}/>
                  <${Icon} name=${r.icon} size=${16}/><span class="q-fr-role__text"><span class="q-fr-role__label">${r.label}</span>
                  <span class="q-fr-role__help">${r.help}</span></span></label>`)}
              </div>
              <button type="button" class="q-fr-linkbtn" aria-expanded=${fine ? "true" : "false"} onClick=${() => setFine(!fine)}>
                <${Icon} name=${fine ? "chevron-up" : "chevron-down"} size=${14}/>${fine ? "Hide groups" : "Choose groups instead"}</button>
              ${fine && html`<div class="q-chips" role="group" aria-label="Groups">${groups.map((g) => {
                  const on = c.groups.includes(g);
                  return html`<label key=${g} class=${cx("q-chip", on && "is-on")}><input type="checkbox" class="q-visually-hidden" checked=${on}
                    onChange=${() => set({ groups: on ? c.groups.filter((x) => x !== g) : [...c.groups, g] })}/>
                    <${Icon} name=${on ? "check" : "plus"} size=${14}/><span>${groupLabel(g, identity)}</span></label>`;
              })}</div>`}
              ${c.errors?.groups && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${c.errors.groups}</p>`}
            </div>
            <div class="q-fr-composer__foot">
              <${Button} icon="user-plus" onClick=${add}>Add ${c.name.trim() ? c.name.trim().split(/\s+/)[0] : "person"}</${Button}>
            </div>
          </div>
        </div>
      </section>

      ${logins && html`<${ModuleCard} module=${logins} on=${loginsOn} onToggle=${(v) => setEnabled("logins", v)} icon="key-round"
          title=${logins.title || "Logins for things"} sub=${logins.summary}
          badge=${queue.logins.length > 0 && loginsOn ? html` <${Badge} tone="accent">${queue.logins.length}</${Badge}>` : null}>
        <${LoginsComposer} logins=${logins} queue=${queue} setQueue=${setQueue} composer=${composer} setComposer=${setComposer}
          values=${values} enabled=${enabled} status=${status} all=${all} errors=${errors} onChange=${onChange} onValues=${onValues} api=${api} cipherOn=${cipherOn} dod=${dod}/>
      </${ModuleCard}>`}
      ${others.map((m) => renderModule(m))}
    </div>`;
}

/* the apps a kind of login is for (names as the stacks report them) */
const LOGIN_APPS = { tv: ["Plex", "Jellyfin", "Seerr", "Jellyseerr", "Overseerr", "RomM"], kiosk: ["Homepage", "Uptime Kuma", "Home Assistant"] };

/** Apps a login can open: the services of the stacks that will run (status + this run's choices), for its kind. */
function appChoices(status, values, kind) {
    const want = LOGIN_APPS[kind];
    if (!want) return [];
    const st = status?.modules?.stacks?.stacks || status?.stacks || {};
    const list = Array.isArray(st) ? st : Object.entries(st).map(([id, s]) => ({ id, ...s }));
    const on = values.stacks || {};
    const out = [];
    for (const s of list) {
        const chosen = s.required || (typeof on[s.id] === "boolean" ? on[s.id] : Array.isArray(on.stacks) ? on.stacks.includes(s.id) : s.default !== false);
        if (!chosen) continue;
        for (const svc of s.services || []) {
            const name = typeof svc === "string" ? svc : svc.name;
            if (name && want.includes(name) && !out.includes(name)) out.push(name);
        }
    }
    return out;
}

function LoginsComposer({ logins, queue, setQueue, composer, setComposer, values, status, cipherOn, dod, all, errors, onChange, onValues, api }) {
    const kinds = LOGIN_KINDS.filter((k) => cipherOn || !k.cipher);
    const c = composer.login || { name: "", kind: kinds[0].value, apps: [], errors: {} };
    const set = (patch) => setComposer("login", { ...c, ...patch, errors: {} });
    const apps = appChoices(status, values, c.kind);
    const add = () => {
        const e = {};
        if (!c.name.trim()) e.name = "Name it, like Living room TV.";
        if (queue.logins.some((l) => l.name.toLowerCase() === c.name.trim().toLowerCase())) e.name = "There is already a login with this name.";
        if (Object.keys(e).length) { setComposer("login", { ...c, errors: e }); return; }
        setQueue("logins", [...queue.logins, { id: newId("l"), name: c.name.trim(), kind: c.kind, apps: c.apps, state: "pending" }]);
        setComposer("login", { name: "", kind: c.kind, apps: [], errors: {} });
    };
    return html`
      ${(logins.fields || []).length > 0 && html`<${FieldList} fields=${logins.fields} values=${values.logins || {}} all=${all}
          errors=${errors.logins || {}} onChange=${onChange("logins")} onValues=${onValues("logins")}
          ctx=${{ runAction: (n, p) => api.action("logins", n, p) }} idPrefix="f-logins"/>`}
      ${queue.logins.length > 0 && html`<ul class="q-fr-people__list" aria-label="Logins to make">${queue.logins.map((l) => {
          const k = kindOf(LOGIN_KINDS, l.kind);
          return html`<li key=${l.id} class="q-fr-person">
            <span class="q-fr-thing"><${Icon} name=${k.icon} size=${18}/></span>
            <div class="q-fr-person__text"><p class="q-fr-person__name">${l.name}</p>
              <p class="q-fr-person__meta">${k.label}${l.apps.length ? ` · ${l.apps.join(", ")}` : ""}</p></div>
            <${QueueState} item=${l}/>
            ${l.state !== "done" && html`<${RemoveBtn} label=${`Remove ${l.name}`} onClick=${() => setQueue("logins", queue.logins.filter((x) => x.id !== l.id))}/>`}
          </li>`;
      })}</ul>`}
      <div class="q-fr-composer" role="group" aria-label="Add a login">
        <div class="q-fr-composer__row q-fr-composer__row--2">
          <${Input} id="q-fr-l-name" label="Name" value=${c.name} onInput=${(v) => set({ name: v })} placeholder=${dod ? "Capture bay 1" : "Living room TV"} error=${c.errors?.name}/>
          <div class="q-fr-in"><span class="q-field__label">Kind</span>
            <${Seg} options=${kinds} value=${c.kind} onChange=${(v) => set({ kind: v, apps: [] })} label="Kind of login" name="q-fr-l-kind"/></div>
        </div>
        ${apps.length > 0 && html`<div class="q-fr-in"><span class="q-field__label" id="q-fr-l-apps">Apps it opens</span>
          <div class="q-chips" role="group" aria-labelledby="q-fr-l-apps">${apps.map((a) => {
              const on = c.apps.includes(a);
              return html`<label key=${a} class=${cx("q-chip", on && "is-on")}><input type="checkbox" class="q-visually-hidden" checked=${on}
                onChange=${() => set({ apps: on ? c.apps.filter((x) => x !== a) : [...c.apps, a] })}/>
                <${Icon} name=${on ? "check" : "plus"} size=${14}/><span>${a}</span></label>`;
          })}</div></div>`}
        <div class="q-fr-composer__foot"><${Button} icon="plus" onClick=${add}>Add login</${Button}></div>
      </div>`;
}

/* ------------------------------------------------------------------------------------------------ devices */

export function DevicesStep({ step, edition, status, user, values, enabled, setEnabled, onChange, onValues, errors, api, all,
                              queue, setQueue, composer, setComposer, modules, goToStep, renderModule }) {
    const dod = isDod(edition);
    const ra = modules.find((m) => m.id === "remote-access");
    const gateway = modules.find((m) => m.id === "gateway");
    const vault = step.modules.find((m) => m.id === "vault");
    const others = step.modules.filter((m) => m.id !== "vault");
    const raOn = ra && (!ra.optional || enabled["remote-access"] !== false);
    const gwOn = gateway && (!gateway.optional || enabled.gateway !== false);
    const owners = [{ value: user?.name || "admin", label: user?.full_name ? `${user.full_name} (you)` : "You" },
                    ...queue.people.map((p) => ({ value: p.username, label: p.name }))];
    const c = composer.device || { owner: owners[0].value, kind: "phone", name: "", auto: true, errors: {} };
    const ownerLabel = (v) => (owners.find((o) => o.value === v) || {}).label || v;
    const suggest = (owner, kind) => {
        const who = owner === owners[0].value ? (user?.full_name || "My").split(/\s+/)[0] : ownerLabel(owner).split(/\s+/)[0];
        const k = kindOf(DEVICE_KINDS, kind).label.toLowerCase();
        return `${who}’s ${k === "computer" ? "computer" : k}`;
    };
    const name = c.auto ? suggest(c.owner, c.kind) : c.name;
    const set = (patch) => setComposer("device", { ...c, ...patch, errors: {} });
    const add = () => {
        const n = name.trim();
        if (!n) { setComposer("device", { ...c, errors: { name: "Name the device." } }); return; }
        if (queue.devices.some((d) => d.name.toLowerCase() === n.toLowerCase())) { setComposer("device", { ...c, errors: { name: "There is already a device with this name." } }); return; }
        setQueue("devices", [...queue.devices, { id: newId("d"), owner: c.owner, name: n, kind: c.kind, state: "pending" }]);
        setComposer("device", { owner: c.owner, kind: c.kind, name: "", auto: true, errors: {} });
    };
    const caUrl = (gateway && ((gateway.fields || []).find((f) => f.type === "qr") || {}).value) || null;

    return html`<div class="q-fr-devices">
      ${gateway && html`<section class="q-fr-card q-fr-trust" aria-labelledby="q-fr-trust-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="badge-check" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-trust-t">Trust this server on each device</h2>
            <p class="q-fr-card__sub">Every app gets its own https:// address with a certificate this server makes. Each phone and laptop installs the server’s certificate once, by scanning a code, and then trusts every app.</p></div></header>
        <div class="q-fr-card__body q-fr-trust__body">
          <div class="q-fr-qrghost" aria-hidden="true"><${Icon} name="qr-code" size=${44}/></div>
          <ol class="q-fr-howto">
            <li>After setup, the code for the certificate appears on the last screen${caUrl ? html` (<span class="q-mono">${caUrl}</span>)` : ""}.</li>
            <li>Scan it with each device’s camera and install the certificate.</li>
            <li>${gwOn ? "Open any app: no warnings, the padlock is there." : "Names and certificates are off in Connect; turn them on to get this."}</li>
          </ol>
        </div>
      </section>`}

      ${ra && html`<section class=${cx("q-fr-card", !raOn && "is-off")} data-module="remote-access" aria-labelledby="q-fr-dev-t">
        <header class="q-fr-card__head"><span class="q-fr-card__icon"><${Icon} name="smartphone" size=${18}/></span>
          <div class="q-fr-card__titles"><h2 class="q-fr-card__title" id="q-fr-dev-t">${dod ? "Computers that reach this system from outside" : "Phones and laptops"}
            ${queue.devices.length > 0 && raOn && html` <${Badge} tone="accent">${queue.devices.length}</${Badge}>`}</h2>
            <p class="q-fr-card__sub">${raOn ? (dod ? "Each device gets an enrollment code for remote access. Use IPsec for CUI; Tailscale is not FIPS-approved."
                  : "Each device gets its own code. Scan it once in the Tailscale app and that device reaches this server from anywhere, privately.")
                : dod ? "Remote access is off, which suits most CUI sites: computers on this network reach the apps once they trust the server."
                : "Remote access is off, so devices reach this server only at home. They still need to trust it (above)."}</p></div></header>
        <div class="q-fr-card__body">
          ${!raOn ? html`<${Button} size="sm" icon="waypoints" onClick=${() => { setEnabled("remote-access", true); }}>Turn on remote access</${Button}>`
          : html`
            ${queue.devices.length > 0 && html`<ul class="q-fr-people__list" aria-label="Devices to enroll">${queue.devices.map((d) => {
                const k = kindOf(DEVICE_KINDS, d.kind);
                return html`<li key=${d.id} class="q-fr-person" data-device=${d.name}>
                  <span class="q-fr-thing"><${Icon} name=${k.icon} size=${18}/></span>
                  <div class="q-fr-person__text"><p class="q-fr-person__name">${d.name}</p>
                    <p class="q-fr-person__meta">${k.label} · ${ownerLabel(d.owner)}</p></div>
                  <${QueueState} item=${d}/>
                  ${d.state !== "done" && html`<${RemoveBtn} label=${`Remove ${d.name}`} onClick=${() => setQueue("devices", queue.devices.filter((x) => x.id !== d.id))}/>`}
                </li>`;
            })}</ul>`}
            <div class="q-fr-composer" role="group" aria-label="Add a device">
              <div class="q-fr-in"><span class="q-field__label">Kind</span>
                <${Seg} options=${DEVICE_KINDS} value=${c.kind} onChange=${(v) => set({ kind: v })} label="Kind of device" name="q-fr-d-kind"/></div>
              <div class="q-fr-composer__row q-fr-composer__row--2e">
                <div class="q-fr-in"><label class="q-field__label" for="q-fr-d-owner">Whose</label>
                  <div class="q-select"><select id="q-fr-d-owner" class="q-input" value=${c.owner} onChange=${(e) => set({ owner: e.currentTarget.value })}>
                    ${owners.map((o) => html`<option key=${o.value} value=${o.value} selected=${o.value === c.owner}>${o.label}</option>`)}
                  </select><${Icon} name="chevron-down" size=${16} class="q-select__chev"/></div></div>
                <${Input} id="q-fr-d-name" label="Name" value=${name} onInput=${(v) => set({ name: v, auto: false })} error=${c.errors?.name}/>
              </div>
              <div class="q-fr-composer__foot"><${Button} icon="plus" onClick=${add}>Add device</${Button}></div>
            </div>`}
        </div>
      </section>`}
      ${!ra && html`<${Notice} tone="info" title="Remote access is not part of this server yet">Devices on your network still reach the apps once they trust the server.</${Notice}>`}

      ${vault && html`<${ModuleCard} module=${vault} on=${!vault.optional || enabled.vault !== false} onToggle=${(v) => setEnabled("vault", v)}
          icon="vault" title=${dod ? "Equipment passwords" : "Passwords for your gear"}
          sub=${dod ? "The vault makes a strong admin password for each piece of equipment and keeps it encrypted, with a record of who looked."
              : "Your router, cameras and printer still have the password they came with? Quorate makes a strong one for each and keeps it in the vault."}
          badge=${queue.creds.length > 0 && enabled.vault !== false ? html` <${Badge} tone="accent">${queue.creds.length}</${Badge}>` : null}>
        <${CredsComposer} vault=${vault} queue=${queue} setQueue=${setQueue} composer=${composer} setComposer=${setComposer}
          values=${values} all=${all} errors=${errors} onChange=${onChange} onValues=${onValues} api=${api}/>
      </${ModuleCard}>`}
      ${others.map((m) => renderModule(m))}
    </div>`;
}

function CredsComposer({ vault, queue, setQueue, composer, setComposer, values, all, errors, onChange, onValues, api }) {
    const c = composer.cred || { name: "", kind: "router", address: "", username: "admin", errors: {} };
    const set = (patch) => setComposer("cred", { ...c, ...patch, errors: {} });
    const add = () => {
        const e = {};
        const n = c.name.trim() || kindOf(CRED_KINDS, c.kind).label;
        if (c.address && !isIP(c.address) && !isHostname(c.address)) e.address = "Use an address like 192.168.1.1 or router.home.arpa.";
        if (queue.creds.some((x) => x.name.toLowerCase() === n.toLowerCase())) e.name = "There is already one with this name.";
        if (Object.keys(e).length) { setComposer("cred", { ...c, errors: e }); return; }
        setQueue("creds", [...queue.creds, { id: newId("c"), name: n, kind: c.kind, address: c.address.trim(), username: c.username.trim(), state: "pending" }]);
        setComposer("cred", { name: "", kind: "camera", address: "", username: "admin", errors: {} });
    };
    return html`
      ${(vault.fields || []).length > 0 && html`<${FieldList} fields=${vault.fields} values=${values.vault || {}} all=${all}
          errors=${errors.vault || {}} onChange=${onChange("vault")} onValues=${onValues("vault")}
          ctx=${{ runAction: (n, p) => api.action("vault", n, p) }} idPrefix="f-vault"/>`}
      <p class="q-fr-sublabel">Equipment</p>
      ${queue.creds.length > 0 && html`<ul class="q-fr-people__list" aria-label="Equipment passwords to make">${queue.creds.map((x) => {
          const k = kindOf(CRED_KINDS, x.kind);
          return html`<li key=${x.id} class="q-fr-person">
            <span class="q-fr-thing"><${Icon} name=${k.icon} size=${18}/></span>
            <div class="q-fr-person__text"><p class="q-fr-person__name">${x.name}</p>
              <p class="q-fr-person__meta">${[k.label, x.address, x.username && `user ${x.username}`].filter(Boolean).join(" · ")}</p></div>
            <${QueueState} item=${x}/>
            ${x.state !== "done" && html`<${RemoveBtn} label=${`Remove ${x.name}`} onClick=${() => setQueue("creds", queue.creds.filter((y) => y.id !== x.id))}/>`}
          </li>`;
      })}</ul>`}
      <div class="q-fr-composer" role="group" aria-label="Add equipment">
        <div class="q-fr-in"><span class="q-field__label">Kind</span>
          <${Seg} options=${CRED_KINDS} value=${c.kind} onChange=${(v) => set({ kind: v })} label="Kind of equipment" name="q-fr-c-kind"/></div>
        <div class="q-fr-composer__row">
          <${Input} id="q-fr-c-name" label="Name" value=${c.name} onInput=${(v) => set({ name: v })} placeholder=${kindOf(CRED_KINDS, c.kind).label} error=${c.errors?.name}/>
          <${Input} id="q-fr-c-addr" label="Address (optional)" value=${c.address} mono=${true} onInput=${(v) => set({ address: v })} placeholder="192.168.1.1" error=${c.errors?.address}/>
          <${Input} id="q-fr-c-user" label="Admin user name" value=${c.username} mono=${true} onInput=${(v) => set({ username: v })} placeholder="admin"/>
        </div>
        <div class="q-fr-composer__foot"><${Button} icon="plus" onClick=${add}>Add</${Button}></div>
      </div>`;
}
