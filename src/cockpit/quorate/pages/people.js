/* People: one sign-in per person for every app (S2, the identity module's actions, blueprint 3.9a).
 * Add someone and hand them a QR code and a one-time password; change their groups; give them a new start;
 * remove them. Passwords are never listed: a one-time password is shown once, when it is made. */
import {
    html, useState, useMemo, PageHeader, Card, Button, IconButton, StatTile, Table, Avatar, Badge, Pill, Sheet,
    Modal, EmptyState, Skeleton, Notice, isDod,
} from "../ui/index.js";
import { useIdentityStyles, useList, useForm, Form, ActionResult, Confirm, LoadProblem, runAction, errorText } from "./_identity.js";

export const id = "people";
export const title = "People";
export const icon = "users";
export const order = 20;
export const group = "People";
export const editions = "*";

const STATES = { active: ["success", "Can sign in"], invited: ["warning", "Not signed in yet"], disabled: ["neutral", "Off"] };

export function usernameFrom(name) {
    const first = String(name || "").trim().toLowerCase().normalize("NFD").replace(/[̀-ͯ]/g, "")
        .replace(/[^a-z0-9]+/g, ".").replace(/^[^a-z]+|\.+$/g, "").replace(/\.{2,}/g, ".");
    return first.slice(0, 32);
}

function groupOptions(values) {
    const groups = (values.groups || []).filter((g) => g !== "quorate-users");
    return groups.map((g) => ({ value: g, label: (values.group_labels || {})[g] || g, help: (values.group_help || {})[g] }));
}

function personFields(values, ctx, withName = true) {
    const fields = [];
    if (withName) {
        fields.push({ key: "name", type: "text", label: "Name", required: true, placeholder: "Aroha Smith",
                      autocomplete: "off", width: "half" });
        fields.push({ key: "username", type: "text", label: "User name", required: true, width: "half", monospace: true,
                      pattern: "[a-z][a-z0-9._-]{1,31}", pattern_message: "2-32 lower-case letters, digits, '.', '_' or '-'",
                      help: "Their sign-in name for every app." });
        fields.push({ key: "email", type: "email", label: "Email (optional)", width: "full",
                      help: values.mail ? "With an email they can get an invitation and reset their own password."
                          : "For their apps (and password resets once a mail server is set)." });
    }
    fields.push({ key: "groups", type: "multiselect", label: "What they may use", options: groupOptions(values),
                  help: "Everyone is in Everyone. Administrators can change this server." });
    if (withName && values.mail) {
        fields.push({ key: "invite", type: "select", label: "How they start", default: "password", style: "segmented",
                      options: [{ value: "password", label: "One-time password" }, { value: "email", label: "Email invitation" }] });
    }
    if (withName && values.desktop_accounts) {
        fields.push({ key: "os_account", type: "toggle", label: "Also an account on this computer",
                      help: ctx.isDod ? "A local account; map their smart card to it afterwards (quorate-smartcard map)."
                          : "They sign in to the desktop with the same one-time password the first time." });
    }
    if (withName && ctx.isDod) {
        fields.push({ key: "cac_upn", type: "text", label: "Smart card principal name (optional)", monospace: true,
                      placeholder: "1234567890@mil", help: "From their CAC or PIV card: signs them in with the card." });
    }
    return fields;
}

function AddPerson({ ctx, values, open, onClose, onDone }) {
    const fields = useMemo(() => personFields(values, ctx), [values, ctx.isDod]);
    const form = useForm(fields, { groups: [] });
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);
    const [result, setResult] = useState(null);
    const [touched, setTouched] = useState(false);
    const close = () => { form.reset({ groups: [] }); setResult(null); setError(null); setTouched(false); onClose(); };
    const onChange = (k, v) => {
        form.onChange(k, v);
        if (k === "username") setTouched(true);
        if (k === "name" && !touched) form.onChange("username", usernameFrom(v));
    };
    const submit = async () => {
        if (!form.check()) return;
        setBusy(true);
        setError(null);
        try {
            const v = form.collect();
            const payload = { username: v.username, name: v.name, email: v.email || "", groups: v.groups || [],
                              invite: v.invite || "password" };
            if (v.os_account) payload.os_account = true;
            if (v.cac_upn) payload.cac_upn = v.cac_upn;
            const res = await runAction(ctx, "identity", "add_person", payload);
            setResult(res);
            onDone();
        } catch (e) {
            setError(errorText(e));
        } finally {
            setBusy(false);
        }
    };
    const name = form.values.name || "They";
    return html`<${Sheet} open=${open} onClose=${close} title=${result ? "Hand this over" : "Add a person"}
        footer=${html`<div class="qi-sheetfoot">${result
            ? html`<${Button} variant="primary" icon="check" onClick=${close}>Done</${Button}>`
            : html`<${Button} variant="ghost" onClick=${close}>Cancel</${Button}>
                   <${Button} variant="primary" icon="user-plus" loading=${busy} onClick=${submit}>Add</${Button}>`}</div>`}>
      ${result ? html`<${ActionResult} result=${result} title=${`${name} can sign in`}/>`
        : html`<div class="qi-form">
            <p class="qi-form__hint">One sign-in for every app on this server. They choose their own password the first
              time they sign in.</p>
            <${Form} fields=${fields} form=${{ ...form, onChange }} prefix="person"/>
            ${error && html`<${Notice} tone="danger">${error}</${Notice}>`}
          </div>`}
    </${Sheet}>`;
}

function EditGroups({ ctx, values, person, onClose, onDone }) {
    const fields = useMemo(() => personFields(values, ctx, false), [values]);
    const form = useForm(fields, { groups: (person?.groups || []).filter((g) => g !== "quorate-users") });
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);
    const save = async () => {
        setBusy(true);
        setError(null);
        try {
            const res = await runAction(ctx, "identity", "set_groups", { username: person.username, groups: form.values.groups || [] });
            ctx.toast({ title: "Groups changed", body: res.message, tone: "success" });
            onDone();
            onClose();
        } catch (e) {
            setError(errorText(e));
        } finally {
            setBusy(false);
        }
    };
    return html`<${Modal} open=${!!person} onClose=${onClose} title=${`What ${person?.name || ""} may use`} icon="users"
        footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
          <${Button} variant="primary" loading=${busy} onClick=${save}>Save</${Button}>`}>
      <${Form} fields=${fields} form=${form} prefix="groups"/>
      ${error && html`<p class="q-field__error" role="alert">${error}</p>`}
    </${Modal}>`;
}

function Reset({ ctx, person, onClose, onDone }) {
    const [result, setResult] = useState(null);
    const close = () => { setResult(null); onClose(); };
    if (result) {
        return html`<${Modal} open=${!!person} onClose=${close} title="A new start" icon="rotate-ccw"
            footer=${html`<${Button} variant="primary" onClick=${close}>Done</${Button}>`}>
          <${ActionResult} result=${result} title=${`${person.name} can sign in again`}/></${Modal}>`;
    }
    return html`<${Confirm} open=${!!person} onClose=${close} tone="primary" icon="rotate-ccw" button="Give a new start"
        title=${`A new start for ${person?.name || ""}?`}
        body="Their old password stops working, they are signed out everywhere, and they get a one-time password to choose a new one."
        onConfirm=${async () => { setResult(await runAction(ctx, "identity", "reset_person", { username: person.username })); onDone(); }}/>`;
}

export function Page({ ctx }) {
    useIdentityStyles();
    const list = useList(ctx, "identity", "list_people", "people");
    const [adding, setAdding] = useState(false);
    const [editing, setEditing] = useState(null);
    const [resetting, setResetting] = useState(null);
    const [removing, setRemoving] = useState(null);
    const [query, setQuery] = useState("");
    const values = list.values || {};
    const labels = values.group_labels || {};
    const people = (list.rows || []).filter((p) => !query || `${p.name} ${p.username} ${p.email}`.toLowerCase()
        .includes(query.toLowerCase()));
    const all = list.rows || [];
    const admins = all.filter((p) => (p.groups || []).includes("quorate-admins")).length;
    const waiting = all.filter((p) => p.state === "invited").length;
    const sso = ctx.status?.modules?.identity || {};

    const columns = [
        { key: "who", label: "Person", render: (p) => html`<div class="qi-who"><${Avatar} name=${p.name} size=${34}/>
            <div class="qi-who__text"><span class="qi-who__name">${p.name}</span>
              <span class="qi-who__sub">${p.username}</span>
              ${p.email && html`<span class="qi-who__mail">${p.email}</span>`}</div></div>` },
        { key: "groups", label: "Groups", render: (p) => html`<div class="qi-groups">${(p.groups || [])
            .filter((g) => g !== "quorate-users").map((g) => html`<${Badge} key=${g}
                tone=${g === "quorate-admins" ? "accent" : "neutral"} icon=${g === "quorate-admins" ? "shield-check" : undefined}>
                ${labels[g] || g}</${Badge}>`)}
            ${(p.groups || []).filter((g) => g !== "quorate-users").length === 0 && html`<span class="q-muted">Everyone</span>`}</div>` },
        { key: "devices", label: "Devices", align: "right", render: (p) => html`<span class="q-num">${p.devices || 0}</span>` },
        { key: "state", label: "Sign-in", render: (p) => {
            const [tone, text] = STATES[p.state] || ["neutral", p.state];
            return html`<span class="qi-state"><${Pill} tone=${tone}>${text}</${Pill}>
              ${p.second_step && html` <${Badge} tone="info" icon="key-round">2nd step to set up</${Badge}>`}</span>`;
        } },
        { key: "actions", label: "", align: "right", render: (p) => html`<div class="qi-rowactions">
            <${IconButton} icon="users" label=${`Groups of ${p.name}`} onClick=${() => setEditing(p)}/>
            <${IconButton} icon="rotate-ccw" label=${`A new start for ${p.name}`} onClick=${() => setResetting(p)}/>
            <${IconButton} icon="trash" label=${`Remove ${p.name}`} onClick=${() => setRemoving(p)}/></div>` },
    ];

    return html`<div class="q-page qi-people">
      <${PageHeader} eyebrow="People" icon="users" title="People"
        subtitle="One sign-in per person for every app on this server. Groups decide what each person may use."
        actions=${html`<${Button} variant="primary" icon="user-plus" onClick=${() => setAdding(true)}
            disabled=${!list.rows}>Add a person</${Button}>`}/>

      ${(ctx.isDod || isDod(ctx.edition)) && (sso.controls || []).filter((c) => c && c.state && c.state !== "met").slice(0, 3).map((c) => html`
        <${Notice} key=${c.id} tone=${c.state === "not_met" ? "warning" : "info"} class="qi-control"
          title=${`${c.id} ${c.title || ""}: ${c.state === "not_met" ? "not met yet" : "partly met"}`}
          actions=${html`<${Button} size="sm" variant="secondary" icon="settings" href="#/wizard/identity">Change in Setup</${Button}>`}>
          ${c.detail || ""}</${Notice}>`)}

      <div class="q-stats">
        <${StatTile} label="People" icon="users" value=${list.rows ? all.length : "–"} loading=${list.loading && !list.rows}
          hint=${list.rows ? `${admins} ${admins === 1 ? "administrator" : "administrators"}` : ""}/>
        <${StatTile} label="Not signed in yet" icon="user-plus" tone=${waiting ? "warning" : "success"}
          value=${list.rows ? waiting : "–"} hint=${waiting ? "One-time password given" : "All have started"}/>
        <${StatTile} label="Single sign-on" icon="key-round" tone=${sso.sso === false ? "warning" : "success"}
          value=${sso.sso === false ? "Off" : "On"}
          hint=${(values.sign_in || "").replace(/^https:\/\//, "").split("/")[0] || "Keycloak"}/>
        <${StatTile} label="Apps behind the sign-in" icon="shield-check" tone="accent"
          value=${(sso.gated || []).length || "–"} hint="Gateway asks first"/>
      </div>

      <div class="qi-layout">
        <${Card} flush title="Everyone" icon="users" subtitle=${list.rows ? `${all.length} ${all.length === 1 ? "person" : "people"}` : ""}>
          ${list.error ? html`<div class="qi-empty-card"><${LoadProblem} list=${list} setupHref="#/wizard/identity" what="Accounts"/></div>`
            : !list.rows ? html`<div class="qi-empty-card"><${Skeleton} lines=${4} height=${18}/></div>`
            : html`${all.length > 6 && html`<div class="qi-toolbar"><input class="q-input qi-search" type="search"
                  aria-label="Find a person" placeholder="Find a person" value=${query}
                  onInput=${(e) => setQuery(e.currentTarget.value)}/></div>`}
              <${Table} columns=${columns} rows=${people} rowKey="username" caption="People"
                empty=${html`<${EmptyState} compact icon="user-plus" title="Nobody yet" body="Add the people who use this server."/>`}/>`}
        </${Card}>
        <aside class="qi-side">
          <${Card} title="Groups" icon="layers" subtitle="What each one opens">
            <ul class="qi-legend">${(values.groups || []).map((g) => html`<li key=${g}>
              <span class="qi-legend__name">${labels[g] || g}</span>
              <span class="qi-legend__help">${(values.group_help || {})[g]}</span></li>`)}</ul>
          </${Card}>
          <${Card} title="Signing in" icon="smartphone">
            <ol class="qi-steps">
              <li>Add them here: you get a <b>QR code</b> and a <b>one-time password</b>.</li>
              <li>They scan the code (or open ${html`<span class="qi-mono">${(values.sign_in || "").replace(/^https:\/\//, "").split("/")[0] || "auth."}</span>`}) and sign in.</li>
              <li>They choose their own password${ctx.isDod ? " (15 characters or more) and set up the second step" : ""}.</li>
            </ol>
          </${Card}>
        </aside>
      </div>

      <${AddPerson} ctx=${ctx} values=${values} open=${adding} onClose=${() => setAdding(false)} onDone=${list.reload}/>
      ${editing && html`<${EditGroups} ctx=${ctx} values=${values} person=${editing} onClose=${() => setEditing(null)} onDone=${list.reload}/>`}
      ${resetting && html`<${Reset} ctx=${ctx} person=${resetting} onClose=${() => setResetting(null)} onDone=${list.reload}/>`}
      <${Confirm} open=${!!removing} onClose=${() => setRemoving(null)} button="Remove" icon="trash"
        title=${`Remove ${removing?.name || ""}?`}
        body="They cannot sign in to any app any more. Their files and their own vault stay where they are."
        onConfirm=${async () => {
            const res = await runAction(ctx, "identity", "remove_person", { username: removing.username });
            ctx.toast({ title: "Removed", body: res.message, tone: "success" });
            setRemoving(null);
            list.reload();
        }}/>
    </div>`;
}
