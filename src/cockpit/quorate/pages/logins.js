/* Logins for things: a TV, a kiosk screen, a CIPHER capture station, an automation (S2, the logins module).
 * Each has only the rights it needs and can be taken away without touching anyone's own sign-in. A password or
 * secret is shown once, when it is made. */
import {
    html, useState, useMemo, PageHeader, Card, Button, IconButton, StatTile, Table, Badge, Sheet, Modal, EmptyState,
    Skeleton, Notice, Icon,
} from "../ui/index.js";
import {
    useIdentityStyles, useList, useForm, Form, ActionResult, Confirm, LoadProblem, runAction, errorText, KindIcon,
    shortDate,
} from "./_identity.js";

export const id = "logins";
export const title = "Logins for things";
export const icon = "key-round";
export const order = 24;
export const group = "People";
export const editions = "*";

const ABOUT = {
    tv: ["TV", "Watch only: a Jellyfin account with no settings and no deleting.", "TV"],
    kiosk: ["Kiosk screen", "One app full screen on this computer, nothing else.", "Kiosk"],
    capture: ["CIPHER capture station", "A field kit or camera station that records into CIPHER.", "Capture"],
    service: ["Service", "An API token for a script or another server (OAuth 2).", "Service"],
};

function fieldsFor(kind, ctx, values) {
    const fields = [{ key: "name", type: "text", label: "Name", required: true, width: "full",
                      placeholder: { tv: "Living room TV", kiosk: "Hall screen", capture: "Field kit 1", service: "Backup job" }[kind] }];
    if (kind === "tv") {
        fields.push({ key: "apps", type: "multiselect", label: "Apps on the TV", default: ["jellyfin"],
                      options: [{ value: "jellyfin", label: "Jellyfin", help: "Quorate makes the account" },
                                { value: "plex", label: "Plex", help: "Made on plex.tv (Quorate says how)" }] });
        fields.push({ key: "rating", type: "select", label: "Highest rating it may play", default: "",
                      options: [{ value: "", label: "Anything" }, { value: "G", label: "G" }, { value: "PG", label: "PG" },
                                { value: "PG-13", label: "PG-13" }, { value: "R", label: "R" }] });
    }
    if (kind === "kiosk") {
        fields.push({ key: "url", type: "text", label: "What it shows", monospace: true, required: true, width: "full",
                      default: `https://homepage.${ctx.status?.domain || (ctx.isDod ? "quorate.internal" : "quorate.home.arpa")}`,
                      help: "A web address on this server (the dashboard, CIPHER's live view ...)." });
        if (!ctx.isDod) {
            fields.push({ key: "autologin", type: "toggle", label: "Sign in by itself when the computer starts", default: true,
                          help: "One kiosk per computer. Without it, pick the kiosk on the sign-in screen." });
        }
    }
    if (kind === "service") {
        const groups = (ctx.status?.modules?.identity?.groups || []).filter((g) => !["quorate-admins", "quorate-users"].includes(g));
        const labels = ctx.status?.modules?.identity?.group_labels || {};
        if (groups.length) {
            fields.push({ key: "groups", type: "multiselect", label: "Acts as a member of", default: [],
                          options: groups.map((g) => ({ value: g, label: labels[g] || g })),
                          help: "Apps that check groups treat its tokens like such a member. Never an administrator." });
        }
    }
    return fields;
}

function AddLogin({ ctx, kinds, values, kind, onKind, open, onClose, onDone }) {
    const fields = useMemo(() => fieldsFor(kind, ctx, values), [kind, ctx.isDod]);
    const form = useForm(fields);
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);
    const [result, setResult] = useState(null);
    const close = () => { form.reset(); setResult(null); setError(null); onClose(); };
    const blocked = kind === "capture" && !values.capture_ready
        ? "CIPHER is not on this server yet: turn it on in Setup first." : kind === "tv" && !values.jellyfin_key
            ? "TV logins need Jellyfin's API key: Setup > Logins for things." : null;
    const submit = async () => {
        if (!form.check()) return;
        setBusy(true);
        setError(null);
        try {
            const v = form.collect();
            const payload = { name: v.name, kind, apps: v.apps || [] };
            if (kind === "tv" && v.rating) payload.rating = v.rating;
            if (kind === "kiosk") { payload.url = v.url; payload.autologin = ctx.isDod ? false : v.autologin !== false; }
            if (kind === "service") payload.groups = v.groups || [];
            const res = await runAction(ctx, "logins", "add_login", payload);
            if (res.ok === false) { setError(res.message || "That did not work."); return; }
            setResult(res);
            onDone();
        } catch (e) {
            setError(errorText(e));
        } finally {
            setBusy(false);
        }
    };
    return html`<${Sheet} open=${open} onClose=${close} title=${result ? "Hand this over" : `Add: ${ABOUT[kind][0]}`}
        footer=${html`<div class="qi-sheetfoot">${result
            ? html`<${Button} variant="primary" icon="check" onClick=${close}>Done</${Button}>`
            : html`<${Button} variant="ghost" onClick=${close}>Cancel</${Button}>
                   <${Button} variant="primary" icon="plus" loading=${busy} disabled=${!!blocked} onClick=${submit}>Add</${Button}>`}</div>`}>
      ${result ? html`<${ActionResult} result=${result} title=${`${form.values.name} is ready`}/>`
        : html`<div class="qi-form">
            <div class="q-seg q-seg--field" role="radiogroup" aria-label="Kind of login">
              ${kinds.map((k) => html`<button type="button" key=${k} role="radio" aria-checked=${k === kind ? "true" : "false"}
                  class=${`q-seg__opt${k === kind ? " is-on" : ""}`} onClick=${() => onKind(k)}>${ABOUT[k][2]}</button>`)}
            </div>
            <p class="qi-form__hint">${ABOUT[kind][1]}</p>
            ${blocked && html`<${Notice} tone="warning">${blocked}</${Notice}>`}
            <${Form} fields=${fields} form=${form} prefix=${`login-${kind}`}/>
            ${error && html`<${Notice} tone="danger">${error}</${Notice}>`}
          </div>`}
    </${Sheet}>`;
}

function NewSecret({ ctx, item, onClose }) {
    const [result, setResult] = useState(null);
    const close = () => { setResult(null); onClose(); };
    if (result) {
        return html`<${Modal} open=${!!item} onClose=${close} title="A new one" icon="rotate-ccw"
            footer=${html`<${Button} variant="primary" onClick=${close}>Done</${Button}>`}>
          <${ActionResult} result=${result} title=${item.name}/></${Modal}>`;
    }
    return html`<${Confirm} open=${!!item} onClose=${close} tone="primary" icon="rotate-ccw" button="Make a new one"
        title=${`A new ${item?.kind === "service" ? "secret" : "password"} for ${item?.name || ""}?`}
        body="The old one stops working at once."
        onConfirm=${async () => {
            const res = await runAction(ctx, "logins", "reset_login", { id: item.id });
            if (res.ok === false) throw new Error(res.message);
            setResult(res);
        }}/>`;
}

export function Page({ ctx }) {
    useIdentityStyles();
    const list = useList(ctx, "logins", "list_logins", "logins");
    const [kind, setKind] = useState(null);
    const [resetting, setResetting] = useState(null);
    const [removing, setRemoving] = useState(null);
    const values = list.values || {};
    const kinds = Object.keys(values.kinds || {}).length ? Object.keys(values.kinds)
        : (ctx.isDod ? [] : ["tv"]).concat(ctx.status?.is_desktop ? ["kiosk"] : [], ["capture", "service"]);
    const rows = list.rows || [];
    const count = (k) => rows.filter((r) => r.kind === k).length;

    const columns = [
        { key: "name", label: "Login", render: (r) => html`<div class="qi-who"><${KindIcon} kind=${r.kind}/>
            <div class="qi-who__text"><span class="qi-who__name">${r.name}</span>
              <span class="qi-who__sub">${r.username || r.detail || ""}</span></div></div>` },
        { key: "kind", label: "Kind", render: (r) => html`<${Badge} tone="neutral">${(ABOUT[r.kind] || [r.kind])[0]}</${Badge}>` },
        { key: "apps", label: "Can use", render: (r) => html`<div class="qi-groups">${(r.apps || []).map((a) => html`<${Badge} key=${a} tone="accent">${a}</${Badge}>`)}
            ${!(r.apps || []).length && html`<span class="q-muted">${r.detail || "—"}</span>`}</div>` },
        { key: "created_at", label: "Made", render: (r) => html`<span class="q-muted">${shortDate(r.created_at)}</span>` },
        { key: "actions", label: "", align: "right", render: (r) => html`<div class="qi-rowactions">
            ${r.kind !== "capture" && html`<${IconButton} icon="rotate-ccw" label=${`A new password for ${r.name}`} onClick=${() => setResetting(r)}/>`}
            <${IconButton} icon="trash" label=${`Remove ${r.name}`} onClick=${() => setRemoving(r)}/></div>` },
    ];

    return html`<div class="q-page qi-logins">
      <${PageHeader} eyebrow="People" icon="key-round" title="Logins for things"
        subtitle="Accounts for things, not people. Each one gets only what it needs, and you can take it away at any time."
        actions=${html`<${Button} variant="primary" icon="plus" disabled=${!list.rows || !kinds.length}
            onClick=${() => setKind(kinds[0])}>Add a login</${Button}>`}/>

      <div class="qi-kinds" role="list">
        ${kinds.map((k) => html`<button type="button" role="listitem" key=${k} class="qi-kindcard" disabled=${!list.rows}
            onClick=${() => setKind(k)}>
          <${KindIcon} kind=${k}/>
          <span><span class="qi-kindcard__title">${ABOUT[k][0]}${list.rows && count(k) ? html` <${Badge} tone="neutral">${count(k)}</${Badge}>` : ""}</span>
            <span class="qi-kindcard__body">${ABOUT[k][1]}</span></span>
        </button>`)}
      </div>

      <${Card} flush title="Logins" icon="key-round" subtitle=${list.rows ? `${rows.length} in use` : ""}>
        ${list.error ? html`<div class="qi-empty-card"><${LoadProblem} list=${list} setupHref="#/wizard/logins" what="Logins for things"/></div>`
          : !list.rows ? html`<div class="qi-empty-card"><${Skeleton} lines=${3} height=${18}/></div>`
          : html`<${Table} columns=${columns} rows=${rows} rowKey="id" caption="Logins for things"
              empty=${html`<${EmptyState} compact icon="tv" title="None yet"
                body="Give the TV, a wall screen or a script its own login instead of someone's password."/>`}/>`}
      </${Card}>
      ${ctx.isDod && html`<p class="q-muted qi-form__hint">No kiosk signs in by itself here: the notice and consent come first.
        A shared screen does not say who is using it, so keep CUI work on personal sign-ins.</p>`}

      ${kind && html`<${AddLogin} key=${kind} ctx=${ctx} kinds=${kinds} values=${values} kind=${kind} onKind=${setKind} open=${!!kind}
        onClose=${() => setKind(null)} onDone=${list.reload}/>`}
      ${resetting && html`<${NewSecret} ctx=${ctx} item=${resetting} onClose=${() => setResetting(null)}/>`}
      <${Confirm} open=${!!removing} onClose=${() => setRemoving(null)} button="Remove" icon="trash"
        title=${`Remove ${removing?.name || ""}?`} body="It stops working at once. Nobody's own sign-in changes."
        onConfirm=${async () => {
            const res = await runAction(ctx, "logins", "remove_login", { id: removing.id });
            ctx.toast({ title: "Removed", body: res.message, tone: "success" });
            setRemoving(null);
            list.reload();
        }}/>
    </div>`;
}
