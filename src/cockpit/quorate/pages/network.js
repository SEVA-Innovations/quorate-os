/* Network: this server's address, the app names in DNS, the firewall zones, router mode, the VPN service and, in
 * DOD editions, the NIST SP 800-171 evidence of the network parts. Changes go through Setup (#/wizard/<module>);
 * this page shows the state, keeps or undoes a pending change and imports a VPN file. Owner: S1. */
import { html, useState, useEffect, PageHeader, Card, StatTile, Button, Badge, Pill, Table, KeyValue, EmptyState,
    Notice, Modal, Tabs, TabPanel, Icon, isDod, hostnameOf, plural, cx } from "../ui/index.js";
import { useNetStyle, PendingChange, Chips, IconTile } from "./_netui.js";

export const id = "network";
export const title = "Network";
export const icon = "network";
export const order = 50;
export const group = "Network & security";
export const editions = "*";

const PROFILE = { home: "Home", strict: "Strict", nist: "NIST SP 800-171", basic: "Deny by default" };
const STATE = { met: { tone: "success", label: "Met" }, partial: { tone: "warning", label: "Partly" },
                not_met: { tone: "danger", label: "Not met" } };
const MODE = { keep: "As installed", dhcp: "Automatic (DHCP)", static: "Fixed" };

function addressOf(net) {
    return net?.address || net?.lan?.address || "–";
}

function zoneLabel(z) {
    if (z.target === "DROP") return { tone: "success", label: "Deny by default" };
    if (z.target === "ACCEPT") return { tone: "warning", label: "Allows all" };
    return { tone: "accent", label: "Refuses the rest" };
}

/** Every control the network parts report (firewall, remote access, network), one row per id. */
export function controlsOf(status) {
    const out = new Map();
    for (const mid of ["firewall", "remote-access", "network"]) {
        for (const c of status?.modules?.[mid]?.controls || []) {
            if (!out.has(c.id)) out.set(c.id, { ...c, module: mid });
        }
    }
    const key = (id) => id.split(".").map((n) => String(n).padStart(3, "0")).join(".");
    return [...out.values()].sort((a, b) => (key(a.id) < key(b.id) ? -1 : 1));
}

function Interfaces({ net, fw }) {
    const zoneOf = {};
    for (const z of fw?.zones || []) for (const i of z.interfaces || []) zoneOf[i] = z.name;
    const rows = (net?.interfaces || []).filter((i) => i.type !== "loopback");
    return html`<${Table} caption="Network ports" rowKey="name" dense empty="NetworkManager reports no network ports."
      columns=${[
        { key: "name", label: "Port", render: (r) => html`<span class="q-net-port"><${Icon} name=${r.type === "wifi" ? "wifi" : r.type === "wireguard" ? "lock" : "ethernet-port"} size=${15}/>
          <span class="q-mono">${r.name}</span></span>` },
        { key: "state", label: "State", render: (r) => html`<${Pill} tone=${String(r.state).startsWith("connected") ? "success" : "neutral"}>
          ${String(r.state).startsWith("connected") ? "Connected" : "Not connected"}</${Pill}>` },
        { key: "addresses", label: "Address", render: (r) => html`<${Chips} items=${r.addresses} mono empty="–"/>` },
        { key: "zone", label: "Firewall zone", render: (r) => zoneOf[r.name] ? html`<span class="q-mono q-net-dim">${zoneOf[r.name]}</span>` : html`<span class="q-muted">–</span>` },
      ]} rows=${rows}/>`;
}

function Names({ net, ctx }) {
    const dns = net?.dns || {};
    if (!dns.enabled) {
        return html`<${EmptyState} compact icon="globe" title="App names are off"
          body=${`Turn them on and every app opens as https://<app>.${net?.domain || ctx.status?.domain || "your domain"} on your devices.`}
          action=${html`<${Button} icon="sliders-horizontal" href="#/wizard/network">Turn on</${Button}>`}/>`;
    }
    const recs = dns.records || [];
    const [all, setAll] = useState(false);
    const shown = all ? recs : recs.slice(0, 8);
    const server = dns.server === "unbound" ? "unbound (OpenSSL in FIPS mode)" : "AdGuard Home";
    return html`<div class="q-net-names">
      <div class="q-net-names__head">
        <p class="q-muted">${`${plural(recs.length, "name", "names")} answered by `}<b>${server}</b>${" at "}<span class="q-mono">${dns.address || "–"}</span>.
          Devices use them when this server is their DNS.</p>
        ${dns.url && html`<${Button} size="sm" variant="ghost" iconRight="arrow-up-right" href=${dns.url} target="_blank" rel="noopener">AdGuard Home</${Button}>`}
      </div>
      <${Table} caption="DNS names" rowKey="name" dense columns=${[
        { key: "name", label: "Name", render: (r) => html`<span class="q-mono">${r.name}</span>` },
        { key: "address", label: "Points at", render: (r) => html`<span class="q-mono q-net-dim">${r.address}</span>` },
        { key: "source", label: "From", align: "end", render: (r) => html`<${Badge} tone=${r.source === "you" ? "info" : "neutral"}>${r.source === "server" ? "this server" : r.source}</${Badge}>` },
      ]} rows=${shown}/>
      ${recs.length > 8 && html`<div class="q-net-more"><${Button} size="sm" variant="ghost" icon=${all ? "chevron-up" : "chevron-down"}
          onClick=${() => setAll(!all)}>${all ? "Show fewer" : `Show all ${recs.length}`}</${Button}></div>`}</div>`;
}

function Zones({ fw, dod }) {
    if (!fw?.zones?.length) {
        return html`<${EmptyState} compact icon="shield" title="The firewall is as installed"
          body="Turn on Quorate's firewall and only what your apps need answers, from the networks you choose."
          action=${html`<${Button} icon="sliders-horizontal" href="#/wizard/firewall">Set up the firewall</${Button}>`}/>`;
    }
    return html`<div class="q-net-zones">
      ${fw.zones.map((z) => {
        const l = zoneLabel(z);
        const where = [...(z.interfaces || []), ...(z.sources || [])];
        return html`<article class="q-net-zone" key=${z.name}>
          <header class="q-net-zone__head">
            <${IconTile} icon=${z.name.includes("admin") ? "key-round" : z.name.includes("remote") || z.name.includes("vpn") ? "waypoints" : z.name.includes("wan") ? "globe" : "shield-check"} tone=${l.tone} size=${17}/>
            <div class="q-net-zone__titles"><h3 class="q-net-zone__title">${z.short || z.name}</h3>
              <p class="q-net-zone__name q-mono">${z.name}</p></div>
            <${Badge} tone=${l.tone} dot>${l.label}</${Badge}>
          </header>
          <dl class="q-net-zone__rows">
            <div><dt>From</dt><dd><${Chips} items=${where} mono empty="nothing bound"/></dd></div>
            <div><dt>Answers</dt><dd><${Chips} items=${[...(z.services || []), ...(z.ports || [])]} empty="nothing"/></dd></div>
          </dl>
        </article>`;
      })}
      ${(fw.policies || []).length > 0 && html`<div class="q-net-policies">
        <p class="q-net-policies__title">Between networks</p>
        ${fw.policies.map((p) => html`<div class="q-net-policy" key=${p.name}>
          <${Icon} name=${p.target === "ACCEPT" ? "arrow-right" : p.target === "REJECT" ? "x" : "sliders-horizontal"} size=${15}/>
          <span>${p.short}</span>
          <span class="q-mono q-net-dim">${(p.ingress || []).join(", ")} → ${(p.egress || []).join(", ")}</span></div>`)}
      </div>`}
      ${dod && html`<p class="q-net-foot">Refused connections are ${fw.log_denied && fw.log_denied !== "off" ? `logged (${fw.log_denied}) to the system journal` : "not logged"}.
        Container ports reach other machines ${fw.strict_forward_ports ? "only when firewalld forwards them (StrictForwardPorts)" : "only on loopback (DOD stacks)"}.</p>`}
      ${!dod && (fw.guard_ports || []).length > 0 && html`<p class="q-net-foot">${`${plural(fw.guard_ports.length, "app port", "app ports")} (${fw.guard_ports.join(", ")}) answer only through their https:// names.`}</p>`}
    </div>`;
}

function Controls({ status }) {
    const rows = controlsOf(status);
    const met = rows.filter((c) => c.state === "met").length;
    return html`<div class="q-net-controls">
      <p class="q-muted q-net-controls__lead">Quorate helps meet these NIST SP 800-171 (CMMC Level 2) controls and shows the
        evidence: ${met} of ${rows.length} met by the system as set up. Policies, reviews and training stay the organisation's;
        this does not make anyone CMMC certified.</p>
      <${Table} caption="NIST SP 800-171 controls" rowKey="id" columns=${[
        { key: "id", label: "Control", render: (r) => html`<span class="q-mono q-net-ctl">${r.id}</span>` },
        { key: "state", label: "State", render: (r) => html`<${Badge} tone=${STATE[r.state]?.tone || "neutral"} dot>${STATE[r.state]?.label || r.state}</${Badge}>` },
        { key: "evidence", label: "Evidence", render: (r) => html`<span class="q-net-evidence">${r.evidence}</span>` },
      ]} rows=${rows} empty="Turn on the firewall to see its evidence."/></div>`;
}

function VpnImport({ ctx, open, onClose, onDone }) {
    const [text, setText] = useState("");
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const pick = (e) => {
        const file = e.currentTarget.files && e.currentTarget.files[0];
        if (!file) return;
        const r = new FileReader();
        r.onload = () => setText(String(r.result || ""));
        r.readAsText(file);
    };
    const save = async () => {
        setBusy(true);
        setError("");
        try {
            const out = await ctx.api.action("network", "import_vpn", { config: text });
            if (out.ok === false) { setError(out.message || "That file cannot be used."); return; }
            setText("");
            ctx.toast && ctx.toast({ title: "VPN imported", body: out.message, tone: "success" });
            onDone && onDone();
            onClose();
        } catch (e) {
            setError(String(e.message || e));
        } finally {
            setBusy(false);
        }
    };
    return html`<${Modal} open=${open} onClose=${onClose} icon="lock" title="Import your VPN service's file"
        description="A WireGuard file from NordVPN, Mullvad, Proton and the like. Its keys stay on this server, readable only by root."
        footer=${html`<${Button} variant="ghost" onClick=${onClose}>Cancel</${Button}>
          <${Button} variant="primary" icon="download" loading=${busy} disabled=${!text.trim()} onClick=${save}>Import</${Button}>`}>
      <label class="q-net-file"><${Icon} name="file-text" size=${16}/><span>Choose a .conf file</span>
        <input type="file" accept=".conf,text/plain" onChange=${pick}/></label>
      <label class="q-field__label" for="net-wg">Or paste it</label>
      <textarea id="net-wg" class="q-input q-mono q-net-textarea" spellcheck="false" placeholder=${"[Interface]\nPrivateKey = …\nAddress = …\n\n[Peer]\nPublicKey = …\nEndpoint = …:51820"}
        value=${text} onInput=${(e) => setText(e.currentTarget.value)}></textarea>
      ${error && html`<p class="q-field__error" role="alert"><${Icon} name="circle-exclamation-point" size=${14}/>${error}</p>`}
    </${Modal}>`;
}

function Side({ ctx, net, fw, ra, dod, openVpn }) {
    const router = net?.router || {};
    const dhcp = net?.dhcp || {};
    const vpn = net?.vpn || {};
    const remoteVia = dod ? (ra?.ipsec?.enabled ? "IPsec (FIPS)" : "Off") : ra?.headscale?.enabled ? "Headscale" : ra?.tailscale?.state === "Running" ? "Tailscale" : "Not connected";
    return html`<aside class="q-net-side">
      <${Card} title="Routing" icon="router" subtitle=${router.enabled ? "This server is the router" : "Your router does the routing"}
        actions=${html`<${Button} size="sm" variant="ghost" href="#/wizard/network">Change</${Button}>`}>
        <${KeyValue} items=${[
          router.enabled && ["Internet side", html`<span class="q-mono">${router.wan}</span>`],
          router.enabled && ["Your devices", html`<span class="q-mono">${router.lan} · ${router.lan_address}</span>`],
          router.enabled && ["IPv6", router.ipv6 === "pass" ? "From your provider" : "Off"],
          ["DHCP server", dhcp.enabled ? html`<span>On (${dhcp.interface || "–"}) · ${plural(dhcp.leases || 0, "device", "devices")} now</span>` : "Off"],
          dhcp.enabled && ["Fixed addresses", String(dhcp.reservations || 0)],
        ]}/>
      </${Card}>
      ${!dod && vpn.available !== false && html`<${Card} title="VPN service" icon="lock"
          subtitle=${vpn.enabled ? (vpn.active ? "Connected" : "Turned on, not connected") : vpn.imported ? "Imported, not in use" : "Not set up"}
          actions=${html`<${Button} size="sm" variant="ghost" icon="download" onClick=${openVpn}>${vpn.imported ? "Replace" : "Import"}</${Button}>`}>
        ${vpn.imported || vpn.endpoint ? html`<${KeyValue} items=${[
            ["Server", html`<span class="q-mono">${String(vpn.endpoint || "–").replace(/:\d+$/, "")}</span>`],
            ["Goes through it", { server: "This server", devices: `${plural((vpn.devices || []).length, "device", "devices")}`, both: `This server and ${plural((vpn.devices || []).length, "device", "devices")}` }[vpn.route] || "–"],
            ["Kill switch", vpn.kill_switch ? "On: no internet when the VPN is down" : "Off"],
          ]}/>` : html`<p class="q-muted">Send this server's downloads, or chosen devices, through a VPN service you already pay for.</p>`}
      </${Card}>`}
      <${Card} title="Remote access" icon="waypoints" subtitle=${remoteVia} interactive href="#/devices">
        <p class="q-muted">${ra?.devices ? `${plural(ra.devices, "device", "devices")} enrolled.` : "No devices yet."} Open Devices to add a phone or laptop.</p>
      </${Card}>
      ${dod && html`<${Notice} tone="info" title="Not for classified information">Quorate is not accredited for classified
        information. Use it for UNCLASSIFIED and CUI only.</${Notice}>`}
    </aside>`;
}

export function Page({ ctx }) {
    useNetStyle();
    const s = ctx.status || {};
    const dod = isDod(ctx.edition);
    const net = s.modules?.network || {};
    const fw = s.modules?.firewall || {};
    const ra = s.modules?.["remote-access"] || {};
    const state = s.state || {};
    const [tab, setTab] = useState("names");
    const [vpnOpen, setVpnOpen] = useState(false);
    const pendings = net.pendings || [net.pending, fw.pending].filter(Boolean);
    const pending = pendings[0];
    const fwOn = state.firewall ? state.firewall.enabled !== false : !!(fw.zones && fw.zones.length);
    const records = (net.dns?.records || []).length;
    const zones = (fw.zones || []).length;
    const controls = controlsOf(s);
    const met = controls.filter((c) => c.state === "met").length;
    const tabs = [
        { id: "names", label: "App names", icon: "globe", badge: net.dns?.enabled ? records : undefined },
        { id: "firewall", label: "Firewall", icon: "shield", badge: fwOn ? zones : undefined },
        { id: "ports", label: "Network ports", icon: "ethernet-port" },
    ];
    if (dod) tabs.push({ id: "controls", label: "NIST SP 800-171", icon: "clipboard-check", badge: controls.length ? `${met}/${controls.length}` : undefined });
    const host = hostnameOf(s, ctx.summary);

    return html`<div class="q-page q-net">
      <${PageHeader} eyebrow="Network & security" icon="network" title="Network"
        subtitle=${`${host} at ${addressOf(net)}${net.lan?.network ? ` on ${net.lan.network}` : ""}`}
        actions=${html`<${Button} variant="secondary" icon="shield" href="#/wizard/firewall">Firewall</${Button}>
          <${Button} variant="primary" icon="sliders-horizontal" href="#/wizard/network">Change</${Button}>`}/>

      ${pending && html`<${PendingChange} ctx=${ctx} pending=${pending} onDone=${() => ctx.refresh && ctx.refresh()}/>`}

      <div class="q-stats">
        <${StatTile} label="Address" icon="ethernet-port" tone="accent" value=${addressOf(net)}
          hint=${`${MODE[net.mode] || "As installed"}${net.gateway ? ` · router ${net.gateway}` : ""}`}/>
        <${StatTile} label="App names" icon="globe" tone=${net.dns?.enabled ? (net.dns.running === false ? "warning" : "success") : "neutral"}
          value=${net.dns?.enabled ? String(records) : "Off"} unit=${net.dns?.enabled ? (records === 1 ? "name" : "names") : undefined}
          hint=${net.dns?.enabled ? `under ${net.domain || s.domain}` : "Devices use your router's DNS"}/>
        <${StatTile} label="Firewall" icon="shield-check" tone=${fwOn ? "success" : "warning"}
          value=${fwOn ? PROFILE[fw.profile] || "On" : "As installed"}
          hint=${fwOn ? `${plural(zones, "zone", "zones")}${fw.management === "subnet" ? " · admin networks only" : ""}${fw.log_denied && fw.log_denied !== "off" ? " · logged" : ""}` : "firewalld's own zones"}/>
        ${dod ? html`<${StatTile} label="Controls" icon="clipboard-check" tone=${controls.length && met === controls.length ? "success" : "warning"}
              value=${controls.length ? String(met) : "–"} unit=${controls.length ? `of ${controls.length}` : undefined}
              hint="network controls met" progress=${controls.length ? met / controls.length : undefined}/>`
            : html`<${StatTile} label="Internet" icon=${net.vpn?.enabled ? "lock" : "globe"} tone=${net.vpn?.enabled ? (net.vpn.active ? "success" : "warning") : "accent"}
              value=${net.router?.enabled ? "Router" : net.vpn?.enabled ? "VPN" : "Direct"}
              hint=${net.vpn?.enabled ? (net.vpn.active ? `through ${String(net.vpn.endpoint || "").split(":")[0]}` : "VPN not connected") : net.router?.enabled ? "this server routes your devices" : "through your router"}/>`}
      </div>

      <div class="q-net-grid">
        <div class="q-net-main">
          <${Card} flush class="q-net-tabs">
            <${Tabs} tabs=${tabs} active=${tab} onChange=${setTab} label="Network"/>
            <${TabPanel} id="names" active=${tab}><div class="q-net-pad"><${Names} net=${net} ctx=${ctx}/></div></${TabPanel}>
            <${TabPanel} id="firewall" active=${tab}><div class="q-net-pad"><${Zones} fw=${fw} dod=${dod}/></div></${TabPanel}>
            <${TabPanel} id="ports" active=${tab}><div class="q-net-pad"><${Interfaces} net=${net} fw=${fw}/></div></${TabPanel}>
            ${dod && html`<${TabPanel} id="controls" active=${tab}><div class="q-net-pad"><${Controls} status=${s}/></div></${TabPanel}>`}
          </${Card}>
        </div>
        <${Side} ctx=${ctx} net=${net} fw=${fw} ra=${ra} dod=${dod} openVpn=${() => setVpnOpen(true)}/>
      </div>
      ${!dod && html`<${VpnImport} ctx=${ctx} open=${vpnOpen} onClose=${() => setVpnOpen(false)} onDone=${() => ctx.refresh && ctx.refresh()}/>`}
    </div>`;
}
