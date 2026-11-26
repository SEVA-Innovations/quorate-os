/* Files (S4, every edition): the group folders, who may open them, where to find them (browser, WebDAV for Dolphin /
 * Windows / phones, SMB), file passwords, usage. On consumer editions the media drives stay where they were: the
 * File share (\\server\media) and Filebrowser. */
import { html, useState, useEffect, PageHeader, Card, Button, Badge, Pill, StatTile, Notice, Table, Section,
    EmptyState, Modal, SecretReveal, Avatar, Icon, formatBytes, copyText, cx } from "../ui/index.js";

export const id = "files";
export const title = "Files";
export const icon = "folder-open";
export const order = 30;
export const group = "Files & storage";
export const editions = "*";

let cssDone = false;
function useCss() {
    useEffect(() => {
        if (cssDone || typeof document === "undefined") return;
        cssDone = true;
        const link = document.createElement("link");
        link.rel = "stylesheet";
        link.href = new URL("./files.css", import.meta.url).href;
        document.head.appendChild(link);
    }, []);
}

function CopyRow({ icon: ic, label, value, help, href }) {
    const [done, setDone] = useState(false);
    const copy = async () => { if (await copyText(value)) { setDone(true); setTimeout(() => setDone(false), 1600); } };
    return html`<div class="q-files__addr">
      <span class="q-files__addr-icon"><${Icon} name=${ic} size=${17}/></span>
      <div class="q-files__addr-text"><span class="q-files__addr-label">${label}</span>
        <code class="q-files__addr-value">${value}</code>${help && html`<span class="q-files__addr-help">${help}</span>`}</div>
      <div class="q-files__addr-actions">
        ${href && html`<${Button} size="sm" variant="ghost" icon="external-link" href=${href} target="_blank" rel="noopener">Open</${Button}>`}
        <${Button} size="sm" variant="ghost" icon=${done ? "check" : "copy"} onClick=${copy}
          aria-label=${`Copy ${label}`}>${done ? "Copied" : "Copy"}</${Button}></div>
    </div>`;
}

function Members({ names }) {
    if (!names || !names.length) return html`<span class="q-muted">No members yet</span>`;
    const shown = names.slice(0, 4);
    return html`<span class="q-files__members" title=${names.join(", ")}>
      ${shown.map((n) => html`<${Avatar} key=${n} name=${n} size=${26}/>`)}
      <span class="q-files__members-text">${names.length <= 2 ? names.join(", ") : `${shown.slice(0, 2).join(", ")} +${names.length - 2}`}</span></span>`;
}

export function Page({ ctx }) {
    useCss();
    const s = (ctx.status && ctx.status.modules && ctx.status.modules.files) || {};
    const dod = !!ctx.isDod;
    const enabled = s.enabled !== false && (s.enabled || (s.shares && s.shares.length));
    const [usage, setUsage] = useState({});
    const [secret, setSecret] = useState(null);
    const [busy, setBusy] = useState("");
    const toast = ctx.toast || (() => {});
    useEffect(() => {
        if (!enabled) return undefined;
        let live = true;
        ctx.api.action("files", "usage", {}).then((r) => live && setUsage((r.values || {}).usage || {})).catch(() => {});
        return () => { live = false; };
    }, [enabled]);

    const makePassword = async (username) => {
        setBusy(username);
        try {
            const r = await ctx.api.action("files", "file_password", { username });
            setSecret({ username, value: r.secret, message: r.message });
            ctx.refresh && ctx.refresh();
        } catch (e) {
            toast({ title: "No file password made", body: e.message || String(e), tone: "danger" });
        } finally {
            setBusy("");
        }
    };

    if (!enabled) {
        return html`<div class="q-page q-files">
          <${PageHeader} eyebrow="Files & storage" icon="folder-open" title="Files" subtitle="A folder for each group and person: in the browser, over WebDAV and as shares."/>
          <${Card}><${EmptyState} icon="folder-open" title="Files are not set up yet"
            body=${dod ? "Group folders for CUI, opened only by their group, with every file operation recorded."
                       : "Shared folders for the family and each person, next to the media drives."}
            action=${html`<${Button} variant="primary" icon="wand-sparkles" href="#/wizard/files">Set up Files</${Button}>`}/></${Card}>
          ${!dod && s.media_share !== undefined && html`<${MediaCard} s=${s}/>`}
        </div>`;
    }
    const shares = s.shares || [];
    const urls = s.urls || {};
    const vol = s.volume || {};
    const people = [...new Set([...shares.flatMap((x) => x.members || []), ...(s.file_passwords || [])])].sort();
    const rows = shares.map((x) => ({ ...x, bytes: usage[x.group] }));
    const columns = [
        { key: "group", label: "Folder", render: (r) => html`<span class="q-files__folder"><${Icon} name="folder" size=${17}/><b>${r.group}</b></span>` },
        { key: "members", label: "Who can open it", render: (r) => html`<${Members} names=${r.members}/>` },
        { key: "where", label: "Where", render: (r) => html`<div class="q-files__where">
            <span>Browser and WebDAV: <code>${r.web}</code></span>${r.smb ? html`<span>SMB: <code>${r.smb}</code></span>` : ""}</div>` },
        { key: "bytes", label: "Used", align: "right", render: (r) => (typeof r.bytes === "number" ? formatBytes(r.bytes) : "–") },
    ];
    const passwordRows = people.map((u) => ({ id: u, has: (s.file_passwords || []).includes(u) }));
    return html`<div class="q-page q-files">
      <${PageHeader} eyebrow="Files & storage" icon="folder-open" title="Files"
        subtitle=${dod ? "Group folders for CUI: in the browser, over WebDAV and (domain members) SMB 3."
                       : "Group folders in the browser, over WebDAV and as Windows and Mac shares."}
        actions=${html`<${Button} variant="secondary" icon="settings" href="#/wizard/files">Change</${Button}>
          ${urls.files && html`<${Button} variant="primary" icon="external-link" href=${urls.files} target="_blank" rel="noopener">Open Files</${Button}>`}`}/>

      <div class="q-stats">
        <${StatTile} label="Group folders" icon="folder" tone="accent" value=${`${shares.length}`} hint=${shares.map((x) => x.group).join(", ") || "None chosen"}/>
        <${StatTile} label="People" icon="users-round" tone="accent" value=${`${people.length}`}
          hint=${`${(s.file_passwords || []).length} with a file password`}/>
        <${StatTile} label="Space" icon="hard-drive" tone="accent" value=${vol.total ? formatBytes(vol.used).split(" ")[0] : "–"}
          unit=${vol.total ? `${formatBytes(vol.used).split(" ")[1]} used` : ""} hint=${vol.total ? `of ${formatBytes(vol.total)}` : ""}
          progress=${vol.total ? vol.used / vol.total : undefined}/>
        <${StatTile} label="Web and WebDAV" icon="globe" tone=${s.web ? (s.web_running ? "success" : "warning") : "neutral"}
          value=${s.web ? (s.web_running ? "Running" : "Starting") : "Off"} hint=${s.smb === "on" ? (s.smb_running ? "SMB shares on" : "SMB not running") : "SMB shares off"}/>
      </div>

      ${dod && html`<${Notice} tone="info" title="Every file operation is recorded" class="q-files__mt">
          Uploads, downloads, renames and deletes are logged with the person and their address, and changes under /srv/files are
          in the audit log (NIST SP 800-171 3.3.1). Files travel only over TLS${s.smb === "on" ? " or encrypted SMB 3.1.1" : ""}.</${Notice}>`}

      <div class="q-files__two q-files__mt-lg">
        <${Card} title="Where to find them" icon="link" subtitle="Sign in with your Quorate account, or with a file password.">
          <div class="q-files__addrs">
            ${urls.files && html`<${CopyRow} icon="globe" label="In the browser" value=${urls.files} href=${urls.files}/>`}
            ${urls.files_webdav && html`<${CopyRow} icon="folder-open" label="WebDAV (Dolphin, Windows, macOS, phones)" value=${urls.files_webdav}
              help=${`Windows: map a network drive to ${urls.files_webdav.replace(/^webdavs:/, "https:")}.${dod ? " The DOD Desktop's file manager lists it already." : ""}`}/>`}
            ${urls.files_smb ? html`<${CopyRow} icon="network" label="SMB shares" value=${urls.files_smb}/>`
              : html`<div class="q-files__addr q-files__addr--off"><span class="q-files__addr-icon"><${Icon} name="network" size=${17}/></span>
                <div class="q-files__addr-text"><span class="q-files__addr-label">SMB shares</span>
                <span class="q-files__addr-help">${dod ? "Off. In FIPS mode SMB needs this server to be a domain member (Kerberos); the browser and WebDAV work without it."
                                                      : "Off. Turn them on in Change."}</span></div></div>`}
          </div>
        </${Card}>
        <${Card} title="File passwords" icon="key-round" subtitle="For WebDAV and SMB apps that cannot use single sign-on. Shown once.">
          ${passwordRows.length ? html`<ul class="q-files__people">${passwordRows.map((p) => html`<li key=${p.id}>
              <${Avatar} name=${p.id} size=${28}/><span class="q-files__person">${p.id}</span>
              ${p.has ? html`<${Badge} tone="success" icon="check">Has one</${Badge}>` : html`<${Badge}>None</${Badge}>`}
              <${Button} size="sm" variant=${p.has ? "ghost" : "secondary"} icon="key-round" loading=${busy === p.id}
                onClick=${() => makePassword(p.id)}>${p.has ? "New one" : "Make one"}</${Button}></li>`)}</ul>`
            : html`<p class="q-muted">Add people to the folders' groups in People first.</p>`}
        </${Card}>
      </div>

      <${Section} title="Group folders" description="Each folder opens only for its group's members (and the administrators).">
        <${Card} flush><${Table} columns=${columns} rows=${rows} rowKey="group" caption="Group folders"
          empty="No group folders yet: choose groups in Change."/></${Card}>
      </${Section}>

      ${!dod && html`<${MediaCard} s=${s}/>`}

      <${Modal} open=${!!secret} title=${secret ? `File password for ${secret.username}` : ""} size="sm" onClose=${() => setSecret(null)}
        description=${secret && secret.message}
        footer=${html`<${Button} variant="ghost" onClick=${() => setSecret(null)}>Close</${Button}>`}>
        ${secret && html`<${SecretReveal} value=${secret.value} label="File password" onSaved=${() => setSecret(null)}/>`}
      </${Modal}>
    </div>`;
}

function MediaCard({ s }) {
    return html`<${Section} title="Media drives" description="Quorate 1's sharing keeps working next to the group folders.">
      <div class="q-files__two">
        <${Card} title="File share" icon="hard-drive" subtitle="\\\\server\\media for Windows and Mac"
          actions=${html`<${Button} size="sm" variant="ghost" href="#/wizard/share">Change</${Button}>`}>
          <${Pill} tone=${s.media_share ? "success" : "neutral"}>${s.media_share ? "On" : "Off"}</${Pill}>
          <p class="q-muted q-files__mt">The media drives, with their own password (Setup > Storage > File share).</p>
        </${Card}>
        <${Card} title="Filebrowser" icon="files" subtitle="The media drives in the browser"
          actions=${html`<${Button} size="sm" variant="ghost" href="#/home">Apps</${Button}>`}>
          <${Pill} tone=${s.filebrowser ? "success" : "neutral"}>${s.filebrowser ? "Installed" : "Not installed"}</${Pill}>
          <p class="q-muted q-files__mt">Move and rename files on the media drives (the monitoring apps).</p>
        </${Card}>
      </div>
    </${Section}>`;
}

export default { id, title, icon, order, group, editions, Page };
