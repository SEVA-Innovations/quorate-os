/* Device vault: a strong, different admin password for every router, camera, switch and printer (S2, the vault
 * module). Consumer editions keep them in Vaultwarden's Devices collection (people open it there); DOD editions
 * seal them with the server's FIPS-mode OpenSSL, and an administrator may look again, each look logged.
 * A new password is shown once, when it is made. The list never carries one. */
import {
    html, useState, useMemo, PageHeader, Card, Button, IconButton, StatTile, Table, Badge, Sheet, Modal, EmptyState,
    Skeleton, Notice, Icon, SecretReveal,
} from "../ui/index.js";
import {
    useIdentityStyles, useList, useForm, Form, ActionResult, Confirm, LoadProblem, runAction, errorText, KindIcon,
    shortDate,
} from "./_identity.js";

export const id = "vault";
export const title = "Device vault";
export const icon = "vault";
export const order = 26;
export const group = "People";
export const editions = "*";

export const KINDS = { router: "Router", camera: "Camera", switch: "Switch", printer: "Printer", nas: "Storage (NAS)",
                       other: "Other device" };
const KIND_HELP = { router: "Wi-Fi and internet box", camera: "Network camera (ONVIF)", switch: "Network switch",
                    printer: "Printer or scanner", nas: "Network drive", other: "Anything with an admin page" };
const DEFAULT_USER = { router: "admin", camera: "quorate", switch: "admin", printer: "admin", nas: "admin", other: "admin" };

/** What the device is: a compact grid of six (a radio group). */
function KindPicker({ value, onChange }) {
    return html`<div class="q-field" data-key="kind">
      <div class="q-field__labelrow"><span class="q-field__label" id="device-kind-label">What is it</span></div>
      <div class="qi-kindpick" role="radiogroup" aria-labelledby="device-kind-label">
        ${Object.entries(KINDS).map(([k, label]) => html`<label key=${k} class=${`qi-kindpick__opt${value === k ? " is-on" : ""}`}
            title=${KIND_HELP[k]}>
          <input type="radio" class="q-visually-hidden" name="device-kind" value=${k} checked=${value === k}
            onChange=${() => onChange(k)}/>
          <${KindIcon} kind=${k}/><span>${label}</span></label>`)}
      </div></div>`;
}

function deviceFields(dod) {
    return [
        { key: "kind", type: "select", label: "What is it", default: "router", hidden: true,
          options: Object.keys(KINDS).map((value) => ({ value, label: KINDS[value] })) },
        { key: "name", type: "text", label: "Name", required: true, placeholder: "Living room router", width: "half" },
        { key: "address", type: "text", label: "Address (optional)", placeholder: "192.168.1.1", monospace: true, width: "half",
          help: "Its IP address or web address, so the vault can find its sign-in page." },
        { key: "username", type: "text", label: "Admin user name", width: "half", monospace: true },
        { key: "length", type: "number", label: "Password length", default: 24, min: 12, max: 64, width: "half" },
        { key: "symbols", type: "toggle", label: "Symbols in the password", default: true,
          help: "Turn off for devices that only take letters and digits." },
        { key: "onvif", type: "toggle", label: "Set it on the camera for me (ONVIF)", default: false,
          when: { key: "kind", equals: "camera" },
          help: dod ? "Over https only: the new password would otherwise cross the network unencrypted."
              : "Quorate adds the account on the camera. Over plain http the new password crosses your network unencrypted." },
        { key: "current_username", type: "text", label: "The camera's admin user now", default: "admin", width: "half",
          when: [{ key: "kind", equals: "camera" }, { key: "onvif", truthy: true }] },
        { key: "current_password", type: "password", label: "Its password now", width: "half", required: true,
          when: [{ key: "kind", equals: "camera" }, { key: "onvif", truthy: true }], help: "Used once, never kept." },
        { key: "https", type: "toggle", label: "The camera answers on https", default: !!dod,
          when: [{ key: "kind", equals: "camera" }, { key: "onvif", truthy: true }] },
    ];
}

function payloadOf(v) {
    const p = { name: v.name, kind: v.kind, address: v.address || "", username: v.username || DEFAULT_USER[v.kind],
                length: Number(v.length) || 24, symbols: v.symbols !== false };
    if (v.kind === "camera" && v.onvif) {
        p.onvif = { current_username: v.current_username || "admin", current_password: v.current_password || "",
                    https: !!v.https };
    }
    return p;
}

function AddDevice({ ctx, open, onClose, onDone, dod }) {
    const fields = useMemo(() => deviceFields(ctx.isDod), [ctx.isDod]);
    const form = useForm(fields, { username: "admin" });
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState(null);
    const [result, setResult] = useState(null);
    const close = () => { form.reset({ username: "admin" }); setResult(null); setError(null); onClose(); };
    const onChange = (k, v) => {
        if (k === "kind" && (!form.values.username || form.values.username === DEFAULT_USER[form.values.kind])) {
            form.onChange("username", DEFAULT_USER[v]);
        }
        form.onChange(k, v);
    };
    const submit = async () => {
        if (!form.check()) return;
        setBusy(true);
        setError(null);
        try {
            const res = await runAction(ctx, "vault", "add_device_credential", payloadOf(form.values));
            form.onChange("current_password", "");
            setResult(res);
            onDone();
        } catch (e) {
            setError(errorText(e));
        } finally {
            setBusy(false);
        }
    };
    return html`<${Sheet} open=${open} onClose=${close} title=${result ? "The new password" : "Add a device"}
        footer=${html`<div class="qi-sheetfoot">${result
            ? html`<${Button} variant="primary" icon="check" onClick=${close}>Done</${Button}>`
            : html`<${Button} variant="ghost" onClick=${close}>Cancel</${Button}>
                   <${Button} variant="primary" icon="key-round" loading=${busy} onClick=${submit}>Make a password</${Button}>`}</div>`}>
      ${result ? html`<${ActionResult} result=${result} title="Kept in the vault"
            help=${dod ? "Shown once here. Set it on the device now." : "Shown once here. Set it on the device; it stays in the vault."}/>`
        : html`<div class="qi-form">
            <p class="qi-form__hint">Quorate makes a strong password only this device has, keeps it encrypted, and shows
              it to you once so you can set it on the device.</p>
            <${KindPicker} value=${form.values.kind} onChange=${(k) => onChange("kind", k)}/>
            <${Form} fields=${fields.filter((f) => !f.hidden)} form=${{ ...form, onChange }} prefix="device"/>
            ${error && html`<${Notice} tone="danger">${error}</${Notice}>`}
          </div>`}
    </${Sheet}>`;
}

function Reveal({ ctx, item, onClose }) {
    return html`<${Modal} open=${!!item} onClose=${onClose} title=${`${item?.name || ""}`} icon="eye" size="sm"
        description="Only administrators can look, and every look is written to the audit log."
        footer=${html`<${Button} variant="primary" onClick=${onClose}>Done</${Button}>`}>
      <${SecretReveal} label=${`${item?.username || "admin"} password`} revealLabel="Show it (logged)"
        load=${async () => (await runAction(ctx, "vault", "reveal_device_credential", { id: item.id })).secret}/>
    </${Modal}>`;
}

function Rotated({ ctx, item, onClose, onDone }) {
    const [result, setResult] = useState(null);
    const close = () => { setResult(null); onClose(); };
    if (result) {
        return html`<${Modal} open=${!!item} onClose=${close} title="A new password" icon="refresh-cw"
            footer=${html`<${Button} variant="primary" onClick=${close}>Done</${Button}>`}>
          <${ActionResult} result=${result} title=${`${item.name}: set this one on the device`}
            help="Shown once here. The vault keeps only this one now."/></${Modal}>`;
    }
    return html`<${Confirm} open=${!!item} onClose=${close} tone="primary" icon="refresh-cw" button="Make a new one"
        title=${`A new password for ${item?.name || ""}?`}
        body="The vault keeps only the new one: set it on the device straight away."
        onConfirm=${async () => { setResult(await runAction(ctx, "vault", "rotate_device_credential", { id: item.id })); onDone(); }}/>`;
}

export function Page({ ctx }) {
    useIdentityStyles();
    const list = useList(ctx, "vault", "list_device_credentials", "credentials");
    const [adding, setAdding] = useState(false);
    const [revealing, setRevealing] = useState(null);
    const [rotating, setRotating] = useState(null);
    const [removing, setRemoving] = useState(null);
    const values = list.values || {};
    const dod = values.backend ? values.backend === "sealed" : ctx.isDod;
    const vs = ctx.status?.modules?.vault || {};
    const confirmed = Object.values(vs.members || {}).filter((m) => m === "confirmed").length;
    const rows = list.rows || [];
    const kinds = {};
    for (const r of rows) kinds[r.kind] = (kinds[r.kind] || 0) + 1;
    const top = Object.entries(kinds).sort((a, b) => b[1] - a[1]).slice(0, 3)
        .map(([k, n]) => `${n} ${(KINDS[k] || k).toLowerCase()}${n === 1 ? "" : "s"}`).join(", ");

    const columns = [
        { key: "device", label: "Device", render: (d) => html`<div class="qi-who"><${KindIcon} kind=${d.kind}/>
            <div class="qi-who__text"><span class="qi-who__name">${d.name}</span>
              <span class="qi-who__sub">${d.address || KINDS[d.kind] || d.kind}</span></div></div>` },
        { key: "username", label: "Admin user", render: (d) => html`<span class="qi-mono">${d.username}</span>` },
        { key: "kind", label: "Kind", render: (d) => html`<${Badge} tone="neutral">${KINDS[d.kind] || d.kind}</${Badge}>
            ${d.onvif && d.onvif !== "dry run" && html` <${Badge} tone="success" icon="check">Set by Quorate</${Badge}>`}` },
        { key: "updated_at", label: "Password made", render: (d) => html`<span class="q-muted">${shortDate(d.updated_at)}</span>` },
        { key: "actions", label: "", align: "right", render: (d) => html`<div class="qi-rowactions">
            ${dod ? html`<${IconButton} icon="eye" label=${`Show the ${d.name} password`} onClick=${() => setRevealing(d)}/>`
                  : html`<a class="q-btn q-btn--ghost q-btn--md q-btn--icon-only" href=${values.vault_url} target="_blank"
                       rel="noopener" aria-label=${`Open ${d.name} in the vault`} title="Open in the vault"><${Icon} name="external-link" size=${17}/></a>`}
            <${IconButton} icon="refresh-cw" label=${`A new password for ${d.name}`} onClick=${() => setRotating(d)}/>
            <${IconButton} icon="trash" label=${`Take ${d.name} out`} onClick=${() => setRemoving(d)}/></div>` },
    ];

    return html`<div class="q-page qi-vault">
      <${PageHeader} eyebrow="People" icon="vault" title="Device vault"
        subtitle=${dod ? "A strong, different admin password for every router, camera, switch and printer, sealed on this server."
            : "A strong, different admin password for every router, camera, switch and printer, kept in your vault."}
        actions=${html`${!dod && values.vault_url && html`<${Button} variant="secondary" icon="external-link"
              href=${values.vault_url} target="_blank" rel="noopener">Open the vault</${Button}>`}
          <${Button} variant="primary" icon="plus" onClick=${() => setAdding(true)} disabled=${!list.rows}>Add a device</${Button}>`}/>

      <div class="q-stats">
        <${StatTile} label="Devices" icon="router" value=${list.rows ? rows.length : "–"} loading=${list.loading && !list.rows}
          hint=${top || "None yet"}/>
        <${StatTile} label=${dod ? "Sealed with" : "Kept in"} icon="vault" tone="success"
          value=${dod ? "OpenSSL" : "Vaultwarden"} hint=${dod ? "FIPS mode, AES-256-GCM" : "Devices collection, encrypted"}/>
        <${StatTile} label="Who can see them" icon="shield-check" tone="accent" value="Admins"
          hint=${dod ? "Each look is logged" : "With their own sign-in"}/>
        ${dod ? html`<${StatTile} label="Recovery copy" icon="life-buoy" tone=${vs.escrow ? "success" : "warning"}
              value=${vs.escrow ? "Made" : "Not yet"} hint=${vs.escrow ? "Key kept offline" : "Setup > Device vault"}/>`
          : html`<${StatTile} label="Sharing" icon="users" tone="accent" value=${confirmed}
              unit=${`of ${Object.keys(vs.members || {}).length || confirmed}`} hint="Admins with the Devices collection"/>`}
      </div>

      <div class="qi-layout">
        <${Card} flush title="Devices" icon="router" subtitle="Passwords are never shown here, only when they are made">
          ${list.error ? html`<div class="qi-empty-card"><${LoadProblem} list=${list} setupHref="#/wizard/vault" what="The device vault"/></div>`
            : !list.rows ? html`<div class="qi-empty-card"><${Skeleton} lines=${4} height=${18}/></div>`
            : html`<${Table} columns=${columns} rows=${rows} rowKey="id" caption="Devices"
                empty=${html`<${EmptyState} compact icon="router" title="No devices yet"
                  body="Start with the router: it guards everything else."
                  action=${html`<${Button} icon="plus" onClick=${() => setAdding(true)}>Add a device</${Button}>`}/>`}/>`}
        </${Card}>
        <aside class="qi-side">
          <${Card} title="Why one each" icon="key-round">
            <ol class="qi-steps">
              <li>Factory passwords are public: anyone on your network can try them.</li>
              <li>A different one per device means one leak opens <b>one</b> device, not all of them.</li>
              <li>${dod ? html`Sealed with the server's <b>FIPS-mode OpenSSL</b>; the recovery key is in Setup.`
                        : html`Your administrators find them in the vault's <b>Devices</b> collection, on any device.`}</li>
            </ol>
          </${Card}>
        </aside>
      </div>

      <${AddDevice} ctx=${ctx} dod=${dod} open=${adding} onClose=${() => setAdding(false)} onDone=${list.reload}/>
      ${revealing && html`<${Reveal} ctx=${ctx} item=${revealing} onClose=${() => setRevealing(null)}/>`}
      ${rotating && html`<${Rotated} ctx=${ctx} item=${rotating} onClose=${() => setRotating(null)} onDone=${list.reload}/>`}
      <${Confirm} open=${!!removing} onClose=${() => setRemoving(null)} button="Take it out" icon="trash"
        title=${`Take ${removing?.name || ""} out of the vault?`}
        body=${dod ? "Its sealed password is deleted. The device keeps working with the password it has."
            : "Its password goes to the vault's trash (kept 30 days). The device keeps working."}
        onConfirm=${async () => {
            const res = await runAction(ctx, "vault", "remove_device_credential", { id: removing.id });
            ctx.toast({ title: "Taken out", body: res.message, tone: "success" });
            setRemoving(null);
            list.reload();
        }}/>
    </div>`;
}
