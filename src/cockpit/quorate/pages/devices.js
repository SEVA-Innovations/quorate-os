/* Devices: everyone's phones, laptops and TVs that reach this server from anywhere, per person, online or not, with
 * "Add a device" (an enrolment QR code and a one-time key or profile) and "Trust this server" (the CA certificate).
 * Actions of blueprint 3.9a: remote-access list_devices / enroll_device / remove_device. Owner: S1. */
import { html, useState, useEffect, useCallback, PageHeader, Card, StatTile, Button, IconButton, Badge, Pill,
    EmptyState, Notice, Modal, Sheet, QR, SecretReveal, Avatar, Skeleton, FieldList, validateFields, Icon,
    isDod, hostnameOf, plural, cx } from "../ui/index.js";
import { useNetStyle, KIND_ICON, KIND_LABEL, VIA, ago, until, downloadFile, IconTile } from "./_netui.js";

export const id = "devices";
export const title = "Devices";
export const icon = "smartphone";
export const order = 22;
export const group = "People";
export const editions = "*";

const METHOD = { tailscale: "Tailscale", headscale: "Headscale on this server", ipsec: "IPsec (FIPS, for CUI)" };
const METHOD_HINT = { tailscale: "Sign in with your Tailscale account", headscale: "Your own control server, no outside account",
                      ipsec: "IKEv2, a certificate per device" };

/** Devices grouped by person (owner), people in name order, devices online first. */
export function byOwner(devices) {
    const groups = new Map();
    for (const d of devices || []) {
        const owner = d.owner || "";
        if (!groups.has(owner)) groups.set(owner, []);
        groups.get(owner).push(d);
    }
    for (const list of groups.values()) list.sort((a, b) => (b.online - a.online) || a.name.localeCompare(b.name));
    return [...groups.entries()].sort(([a], [b]) => (a === "" ? 1 : b === "" ? -1 : a.localeCompare(b)));
}

function stateOf(d) {
    if (d.revoked) return { tone: "danger", label: "Revoked", pulse: false };
    if (d.pending) return { tone: "warning", label: d.expires_at ? `Waiting to join · key ends ${until(d.expires_at)}` : "Waiting to join", pulse: false };
    if (d.online) return { tone: "success", label: "Online", pulse: true };
    return { tone: "neutral", label: d.last_seen ? `Seen ${ago(d.last_seen)}` : "Offline", pulse: false };
}

function DeviceCard({ d, onRemove }) {
    const st = stateOf(d);
    const via = VIA[d.via] || VIA.lan;
    return html`<article class=${cx("q-net-device", d.online && "is-online")} data-id=${d.id}>
      <${IconTile} icon=${KIND_ICON[d.kind] || "circle-dot"} tone=${d.online ? "success" : "neutral"} size=${20}/>
      <div class="q-net-device__text">
        <h4 class="q-net-device__name">${d.name}</h4>
        <p class="q-net-device__meta"><span>${KIND_LABEL[d.kind] || "Device"}</span>
          ${d.address && html`<span class="q-mono">${d.address}</span>`}</p>
        <div class="q-net-device__badges">
          <${Pill} tone=${st.tone} pulse=${st.pulse}>${st.label}</${Pill}>
          <${Badge} tone=${via.tone} icon=${via.icon}>${via.label}</${Badge}>
        </div>
      </div>
      ${d.via !== "lan" && html`<${IconButton} icon="trash" label=${`Remove ${d.name}`} size="sm" onClick=${() => onRemove(d)}/>`}
    </article>`;
}

function Trust({ ctx, open, onClose, url }) {
    return html`<${Modal} open=${open} onClose=${onClose} icon="shield-check" title="Trust this server on a device" size="sm"
        description="Once per phone or laptop. Then every app and this server's VPN open without warnings.">
      <div class="q-net-trust">
        <${QR} value=${url} size=${200} label="Scan with the device's camera" caption="Then install the certificate it downloads."/>
        <ol class="q-net-steps">
          <li><b>iPhone, iPad:</b> install the profile in Settings, then turn it on in General › About › Certificate Trust Settings.</li>
          <li><b>Android:</b> Settings › Security › Encryption & credentials › Install a certificate › CA certificate.</li>
          <li><b>Windows, Mac, Linux:</b> open the address and add it to the trusted roots.</li>
        </ol>
      </div>
    </${Modal}>`;
}

function AddDevice({ ctx, open, onClose, onDone, people, methods, dod }) {
    const me = ctx.user?.name || "";
    const preset = typeof open === "string" ? open : null;
    const blank = { owner: preset || (people.some((p) => p.username === me) ? me : (people[0]?.username || me)), name: "", kind: "phone",
                    via: methods[0] || "" };
    const [values, setValues] = useState(blank);
    const [errors, setErrors] = useState({});
    const [busy, setBusy] = useState(false);
    const [result, setResult] = useState(null);
    if (preset && people.length && !people.some((p) => p.username === preset)) people = [...people, { username: preset }];
    const fields = [
        people.length ? { key: "owner", type: "select", label: "Whose device", style: "dropdown", required: true,
                          options: people.map((p) => ({ value: p.username, label: p.name ? `${p.name} (${p.username})` : p.username })) }
            : { key: "owner", type: "text", label: "Whose device", required: true, placeholder: "their user name",
                help: "People come from the People page once accounts are set up." },
        { key: "name", type: "text", label: "Device name", required: true, placeholder: "Jim's iPhone", max_length: 63 },
        { key: "kind", type: "select", label: "Kind", style: "cards", options: ["phone", "laptop", "tv", "server", "other"]
            .map((k) => ({ value: k, label: KIND_LABEL[k], icon: KIND_ICON[k] })) },
    ];
    if (methods.length > 1) {
        fields.push({ key: "via", type: "select", label: "Connects with", style: "cards",
                      options: methods.map((m) => ({ value: m, label: METHOD[m] || m, icon: VIA[m]?.icon,
                                                     help: m === "tailscale" || m === "headscale" ? (dod ? "Administration only: not FIPS-approved." : "") : m === "ipsec" ? "FIPS-approved; for CUI." : "" })) });
    }
    const onChange = (k, v) => setValues((x) => ({ ...x, [k]: v }));
    const submit = async () => {
        const errs = validateFields(fields, values);
        setErrors(errs);
        if (Object.keys(errs).length) return;
        setBusy(true);
        try {
            const out = await ctx.api.action("remote-access", "enroll_device",
                { owner: values.owner, name: values.name.trim(), kind: values.kind, via: values.via || undefined });
            if (out.ok === false) setErrors({ name: out.message });
            else setResult(out);
        } catch (e) {
            setErrors({ name: String(e.message || e) });
        } finally {
            setBusy(false);
        }
    };
    const done = () => { onClose(); onDone && onDone(); };
    const files = result?.values?.files || [];
    const footer = result
        ? html`<${Button} variant="primary" icon="check" onClick=${done}>Done</${Button}>`
        : html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
            <${Button} variant="primary" icon="qr-code" loading=${busy} onClick=${submit} disabled=${!methods.length}>Make the code</${Button}>`;
    return html`<${Sheet} open=${!!open} onClose=${onClose} side="right" title=${result ? `Add ${values.name}` : "Add a device"}
        footer=${footer} class="q-net-sheet">
      ${!methods.length && html`<${Notice} tone="warning" title="Remote access is off">Turn it on in Setup first.</${Notice}>`}
      ${!result && methods.length > 0 && html`<p class="q-muted q-net-sheet__lead">Make a code for one phone, laptop or TV.
        It joins ${hostnameOf(ctx.status, ctx.summary)}'s private network and shows up under its person.</p>
        <${FieldList} fields=${fields} values=${values} errors=${errors} onChange=${onChange} idPrefix="dev"/>`}
      ${result && html`<div class="q-net-enrol">
        ${result.qr && html`<${QR} value=${result.qr} size=${216} label=${result.qr_label || "Scan on the device"}/>`}
        ${result.values?.expires_at && html`<p class="q-net-expiry"><${Icon} name="clock" size=${15}/>
          ${files.length ? `The profile works until ${new Date(result.values.expires_at).toLocaleDateString("en-US", { day: "numeric", month: "short", year: "numeric" })}`
                         : `The key works ${until(result.values.expires_at)}`}</p>`}
        <ol class="q-net-steps">${String(result.message || "").split(/(?<=\.)\s+(?=[A-Z])/).filter(Boolean)
            .map((line, i) => html`<li key=${i}>${line}</li>`)}</ol>
        ${result.secret && html`<${SecretReveal} value=${result.secret} label=${result.secret_label || "One-time key"}
            help="Shown once: copy it to the device now. Quorate does not keep it."/>`}
        ${files.length > 0 && html`<div class="q-net-files">
          <p class="q-field__label">Profiles for ${values.name}</p>
          ${files.map((f) => html`<${Button} key=${f.path} size="sm" variant="secondary" icon="download"
              onClick=${() => downloadFile(f.path, f.name).catch((e) => ctx.toast && ctx.toast({ title: "Download failed", body: String(e.message || e), tone: "danger" }))}>
            ${f.name}</${Button}>`)}</div>`}
      </div>`}
    </${Sheet}>`;
}

export function Page({ ctx }) {
    useNetStyle();
    const s = ctx.status || {};
    const dod = isDod(ctx.edition);
    const ra = s.modules?.["remote-access"] || {};
    const enabled = s.state?.["remote-access"] ? s.state["remote-access"].enabled !== false : (ra.methods || []).length > 0;
    const [devices, setDevices] = useState(null);
    const [methods, setMethods] = useState(ra.methods || []);
    const [people, setPeople] = useState([]);
    const [error, setError] = useState("");
    const [adding, setAdding] = useState(false);
    const [trust, setTrust] = useState(false);
    const [removing, setRemoving] = useState(null);
    const [busy, setBusy] = useState(false);

    const load = useCallback(async () => {
        try {
            const out = await ctx.api.action("remote-access", "list_devices", {});
            setDevices(out.values?.devices || []);
            if (out.values?.methods) setMethods(out.values.methods);
            setError("");
        } catch (e) {
            setDevices([]);
            setError(String(e.message || e));
        }
    }, [ctx.api]);
    useEffect(() => {
        load();
        ctx.api.action("identity", "list_people", {}).then((out) => setPeople(out.values?.people || []))
            .catch(() => setPeople([]));
        const t = setInterval(load, 30000);
        return () => clearInterval(t);
    }, []);

    const remove = async () => {
        setBusy(true);
        try {
            const out = await ctx.api.action("remote-access", "remove_device", { id: removing.id });
            ctx.toast && ctx.toast({ title: out.ok === false ? "Not removed" : `${removing.name} removed`, body: out.message,
                tone: out.ok === false ? "warning" : "success" });
        } catch (e) {
            ctx.toast && ctx.toast({ title: "Not removed", body: String(e.message || e), tone: "danger" });
        } finally {
            setBusy(false);
            setRemoving(null);
            load();
        }
    };

    const list = devices || [];
    const online = list.filter((d) => d.online).length;
    const groups = byOwner(list);
    const names = Object.fromEntries(people.map((p) => [p.username, p.name || p.username]));
    const caUrl = ra.ca_url || s.modules?.gateway?.ca_url || "";
    const overlay = ra.overlay && ra.overlay !== "none" ? ra.overlay : null;
    const how = methods.map((m) => METHOD[m] || m).join(" and ") || "Off";

    return html`<div class="q-page q-net q-devices">
      <${PageHeader} eyebrow="People" icon="smartphone" title="Devices"
        subtitle=${`Phones, laptops and TVs that reach ${hostnameOf(s, ctx.summary)} from anywhere, privately.`}
        actions=${html`<${Button} variant="secondary" icon="shield-check" onClick=${() => setTrust(true)}>Trust this server</${Button}>
          <${Button} variant="primary" icon="plus" onClick=${() => setAdding(true)} disabled=${!enabled}>Add a device</${Button}>`}/>

      ${dod && overlay && html`<${Notice} tone="warning" title=${`${overlay === "headscale" ? "Headscale" : "Tailscale"} is for administration only`}>
        WireGuard is not FIPS-approved. Devices on it reach only the Control Center and SSH, never CUI. Use IPsec for CUI.</${Notice}>`}

      <div class="q-stats">
        <${StatTile} label="Devices" icon="smartphone" tone="accent" value=${devices ? String(list.length) : "–"}
          hint=${devices ? `${plural(groups.length, "person", "people")}` : "Loading"} loading=${!devices}/>
        <${StatTile} label="Online now" icon="signal" tone=${online ? "success" : "neutral"} value=${devices ? String(online) : "–"}
          hint=${list.length ? `of ${list.length}` : "No devices yet"} progress=${list.length ? online / list.length : undefined} loading=${!devices}/>
        <${StatTile} label="Connects with" icon=${dod ? "shield-check" : "waypoints"} tone=${enabled ? "success" : "warning"}
          value=${enabled ? (methods[0] === "ipsec" ? "IPsec" : methods[0] === "headscale" ? "Headscale" : methods[0] === "tailscale" ? "Tailscale" : "–") : "Off"}
          hint=${enabled ? (methods.length > 1 ? how : METHOD_HINT[methods[0]] || how) : "Turn on remote access in Setup"}/>
        <${StatTile} label="This server" icon="server" tone=${ra.tailscale?.state === "Running" || ra.ipsec?.running || ra.headscale?.running ? "success" : "warning"}
          value=${(dod ? ra.ipsec?.public : ra.tailscale?.ips?.[0]) || "–"}
          hint=${(dod ? ra.ipsec?.name : ra.tailscale?.name || (ra.headscale?.url || "").replace("https://", "")) || "Not connected yet"}/>
      </div>

      ${error && html`<${Notice} tone="danger" title="Could not list the devices">${error}</${Notice}>`}

      ${!enabled ? html`<${Card}><${EmptyState} icon="waypoints" title="Remote access is off"
            body=${dod ? "Turn on IPsec for remote CUI access. Tailscale can be added for administration only."
                       : "Turn it on and your phone and laptop reach your apps from anywhere, without opening anything to the internet."}
            action=${html`<${Button} variant="primary" icon="sliders-horizontal" href="#/wizard/remote-access">Turn on remote access</${Button}>`}/></${Card}>`
        : devices === null ? html`<div class="q-net-people"><${Skeleton} height=${150} radius=${16}/><${Skeleton} height=${150} radius=${16}/></div>`
        : !list.length ? html`<${Card}><${EmptyState} icon="smartphone" title="No devices yet"
            body="Add the first phone or laptop: scan a code on it and it joins in a minute."
            action=${html`<${Button} variant="primary" icon="plus" onClick=${() => setAdding(true)}>Add a device</${Button}>`}/></${Card}>`
        : html`<div class="q-net-people">${groups.map(([owner, devs]) => html`<section class="q-net-person" key=${owner || "?"}>
            <header class="q-net-person__head">
              <${Avatar} name=${names[owner] || owner || "?"} size=${36}/>
              <div class="q-net-person__titles"><h3 class="q-net-person__name">${owner ? names[owner] || owner : "Not assigned"}</h3>
                <p class="q-muted">${plural(devs.length, "device", "devices")} · ${devs.filter((d) => d.online).length} online</p></div>
              ${owner && html`<${Button} size="sm" variant="ghost" icon="plus" onClick=${() => setAdding(owner)}
                  aria-label=${`Add a device for ${names[owner] || owner}`}>Add</${Button}>`}
            </header>
            <div class="q-net-devices">${devs.map((d) => html`<${DeviceCard} key=${d.id} d=${d} onRemove=${setRemoving}/>`)}</div>
          </section>`)}</div>`}

      ${adding && html`<${AddDevice} ctx=${ctx} open=${adding} onClose=${() => setAdding(false)} onDone=${load}
        people=${people} methods=${methods} dod=${dod}/>`}
      <${Trust} ctx=${ctx} open=${trust} onClose=${() => setTrust(false)} url=${caUrl}/>
      <${Modal} open=${!!removing} onClose=${() => setRemoving(null)} icon="trash" tone="danger" size="sm"
          title=${removing ? `Remove ${removing.name}?` : ""}
          description=${removing?.via === "ipsec" ? "Its certificate is revoked: it cannot connect any more." :
                        removing?.via === "headscale" ? "It leaves the private network at once." :
                        "It is forgotten here; remove it in the Tailscale admin console too."}
          footer=${html`<${Button} variant="ghost" onClick=${() => setRemoving(null)}>Keep it</${Button}>
            <${Button} variant="danger" icon="trash" loading=${busy} onClick=${remove}>Remove</${Button}>`}/>
    </div>`;
}
