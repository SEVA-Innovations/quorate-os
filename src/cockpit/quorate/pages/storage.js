/* Storage (U4): drives, mounts and usage (module storage), shares (modules share and files), media folders, and an
 * "add a drive" flow that never formats: it only offers drives that already have a filesystem and mounts them
 * (formatting is Cockpit > Storage's job, where erasing a drive is explicit). Deep link: #/storage/add. */
import { html, useState, useEffect, useMemo, PageHeader, Button, IconButton, Icon, Badge, Modal, Toggle, EmptyState, Notice,
    hostnameOf, isDod, formatBytes, plural, copyText } from "../ui/index.js";
import { drivesOf, storageTotals, splitBytes, sharesOf, mediaName, moduleOf, enabledOf, machineOf, FS_LABEL, LINUX_FS } from "../ui/dash-data.js";
import { SegBar, Meter, DHead, useFixes } from "../ui/dash-ui.js";
import { useDf, useLive, hostOf } from "../ui/host.js";

export const id = "storage";
export const title = "Storage";
export const icon = "hard-drive";
export const order = 34;
export const group = "Files & storage";
export const editions = "*";

const HUES = { apps: 188, mounted: 222, free: 220 };
const MEDIA_HUES = [258, 212, 284, 236, 300];
const hueOf = (d, i) => (d.role === "media" ? MEDIA_HUES[i % MEDIA_HUES.length] : HUES[d.role] || 220);
const ROLE_BADGE = { apps: ["info", "Apps and settings"], media: ["accent", "Media"], mounted: ["neutral", "Mounted"], free: ["neutral", "Not used"] };

function setHue(h) {
    return (el) => el && el.style.setProperty("--q-hue", h);
}

/* ------------------------------------------------------------------------------------------------ summary */
function Summary({ drives }) {
    const t = storageTotals(drives);
    const managed = drives.filter((d) => (d.role === "apps" || d.role === "media") && d.size);
    const used = managed.length ? managed : drives.filter((d) => d.role === "mounted" && d.size);
    if (!t.size) {
        return html`<section class="q-dcard"><${EmptyState} compact icon="hard-drive" title="No drives in use yet"
          body="Apps keep their settings on the system disk until you choose a drive for them in Setup."/></section>`;
    }
    const [v, u] = splitBytes(t.used);
    return html`<section class="q-dcard q-sto-sum" aria-label="Space">
      <div><p class="q-sto-sum__big q-num">${v}<small>${u} used</small></p>
        <p class="q-sto-sum__label">${formatBytes(t.free)} free of ${formatBytes(t.size)} on ${plural(t.count, "drive")}</p></div>
      <div class="q-sto-sum__bar">
        <${SegBar} total=${t.size} label=${`${Math.round((t.pct || 0) * 100)} % used`}
          parts=${used.map((d, i) => ({ value: d.used || 0, hue: hueOf(d, i), label: `${d.name}: ${formatBytes(d.used)}` }))}/>
        <ul class="q-legend">${used.map((d, i) => html`<li key=${d.id}><span class="q-legend__sw" ref=${setHue(hueOf(d, i))}></span>
          <b>${d.name}</b> ${formatBytes(d.used)} of ${formatBytes(d.size)}</li>`)}</ul>
      </div>
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ drives */
function DriveCard({ drive, index, onUse, dod }) {
    const d = drive;
    const [tone, label] = ROLE_BADGE[d.role];
    const fs = FS_LABEL[d.fstype] || d.fstype.toUpperCase();
    return html`<article class=${`q-dcard q-drive is-${d.role}`} aria-label=${d.name}>
      <div class="q-drive__head">
        <span class="q-drive__icon" ref=${setHue(hueOf(d, index))}><${Icon} name=${d.usb ? "usb" : "hard-drive"} size=${19}/></span>
        <div class="q-drive__titles">
          <p class="q-drive__name">${d.role === "media" || d.role === "apps" ? d.name : d.label || d.name}
            <${Badge} tone=${tone}>${label}</${Badge}></p>
          <p class="q-drive__model">${[d.model, d.path].filter(Boolean).join(" · ") || d.label}</p>
        </div>
      </div>
      ${d.size !== null && d.used !== null && d.mounted ? html`<div>
          <${Meter} value=${d.pct} label=${`${d.name} used`}/>
          <div class="q-drive__nums q-gap-top-sm"><span><b>${formatBytes(d.used)}</b> used</span><span>${formatBytes(d.avail)} free of ${formatBytes(d.size)}</span></div>
        </div>` : html`<p class="q-muted q-small">${d.size ? formatBytes(d.size) : ""}${d.role === "free" ? " · Quorate has not touched it" : ""}</p>`}
      <div class="q-drive__meta">
        ${fs && html`<${Badge}>${fs}</${Badge}>`}
        ${d.usb && html`<${Badge} icon="usb">USB</${Badge}>`}
        ${d.mount && html`<span class="q-drive__path">${d.mount}</span>`}
      </div>
      ${d.role === "free" && !dod && html`<div><${Button} size="sm" icon="folder-plus" onClick=${() => onUse(d)}>Use it for media</${Button}></div>`}
    </article>`;
}

/* ------------------------------------------------------------------------------------------------ folders */
function Folders({ drives, dod, status }) {
    const media = drives.filter((d) => d.role === "media");
    const apps = drives.find((d) => d.role === "apps");
    const machine = machineOf(status);
    const ram = !dod && machine.memory ? Math.max(1, Math.min(24, Math.floor(machine.memory * 0.4))) : null;
    const row = (icon, name, about, server, inApps) => html`<li class="q-folder" key=${server}>
      <span class="q-folder__icon"><${Icon} name=${icon} size=${16}/></span>
      <div><p class="q-folder__name">${name}</p><p class="q-folder__about">${about}</p></div>
      <div class="q-folder__paths">
        <span class="q-path"><span class="q-path__k">Server</span><code>${server}</code></span>
        ${inApps && html`<span class="q-path"><span class="q-path__k">In apps</span><code>${inApps}</code></span>`}
      </div></li>`;
    return html`<section class="q-dcard" aria-labelledby="sto-fold-h">
      <${DHead} icon="folder-tree" title="Folders" id="sto-fold-h" subtitle="Where things live, and the names the apps use"/>
      <ul class="q-folders">
        ${media.map((d) => row("film", d.name, `Media drive · ${formatBytes(d.size)}`, d.mount, `/data/${d.name}`))}
        ${row("boxes", "App settings", apps ? `On ${apps.label || apps.name} (${formatBytes(apps.size)})` : "On the system disk", "/srv/appdata", null)}
        ${row("container", "App stacks", "Each app's compose file; edit them in Dockge", "/srv/stacks", null)}
        ${row("archive", "Backups", "Duplicati keeps the apps' settings here", "/srv/backups", null)}
        ${ram && row("memory-stick", "Transcoding", `In memory, up to ${ram} GB; empty after a restart`, "/mnt/ramcache", "/transcode")}
      </ul>
      ${!dod && !media.length && html`<p class="q-muted q-small q-gap-top">No media drives yet: add one and it shows up in every app as <code>/data/${"<name>"}</code>.</p>`}
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ shares */
function ShareCard({ ctx, share, fixes, host }) {
    const [copied, setCopied] = useState(false);
    const unc = share.path || `\\\\${host}\\${share.name}`;
    const smb = `smb://${unc.replace(/^\\\\/, "").replace(/\\/g, "/")}`;
    const toggle = (v) => {
        if (v && !share.user) { ctx.navigate("#/wizard/share"); return; }       // the first time it needs a password
        fixes.runApply("share", { enabled: v }, v ? "Turning the file share on" : "Turning the file share off");
    };
    const copy = async () => { if (await copyText(unc)) { setCopied(true); setTimeout(() => setCopied(false), 1600); } };
    return html`<section class="q-dcard q-share" aria-labelledby="sto-share-h">
      <${DHead} icon="share-2" title="File share" id="sto-share-h" subtitle=${share.about}
        right=${share.module === "share" && html`<${Toggle} checked=${!!share.on} aria-label="File share" onChange=${toggle}/>`}/>
      <div class="q-share__unc"><${Icon} name="folder-open" size=${16}/><code>${unc}</code>
        <${IconButton} icon=${copied ? "check" : "copy"} size="sm" label=${copied ? "Copied" : "Copy the address"} onClick=${copy}/></div>
      ${share.on ? html`<div class="q-share__how">
          <div><b>Windows</b>File Explorer › This PC › Map network drive, then <code>${unc}</code></div>
          <div><b>Mac</b>Finder › Go › Connect to Server, then <code>${smb}</code></div>
        </div>
        <p class="q-muted q-small">Sign in as <b>${share.user || "the administrator"}</b> with the share's own password (not your login).
          <a href="#/wizard/share"> Change it</a></p>`
        : html`<p class="q-muted q-small">Off: turn it on to reach the media drives from Windows and Mac computers on your network.</p>`}
    </section>`;
}

function FilesCard({ shares }) {
    return html`<section class="q-dcard" aria-labelledby="sto-files-h">
      <${DHead} icon="folder-open" title="File services" id="sto-files-h" subtitle="Shared folders for the people in your groups"
        right=${html`<a class="q-linkbtn" href="#/files">Manage<${Icon} name="arrow-right" size=${14}/></a>`}/>
      <ul class="q-folders">${shares.map((s) => html`<li class="q-folder" key=${s.id}>
        <span class="q-folder__icon"><${Icon} name="folder-open" size=${16}/></span>
        <div><p class="q-folder__name">${s.name}</p><p class="q-folder__about">${s.protocol}${s.user ? ` · ${s.user}` : ""}</p></div>
        <div class="q-folder__paths"><span class="q-path"><code>${s.path}</code></span></div></li>`)}</ul>
    </section>`;
}

/* ------------------------------------------------------------------------------------------------ add a drive */
function AddDrive({ ctx, drives, open, onClose, preset, fixes }) {
    const [step, setStep] = useState(0);
    const [pick, setPick] = useState(null);
    const [name, setName] = useState("");
    const [error, setError] = useState("");
    const status = ctx.status || {};
    const st = moduleOf(status, "storage") || {};
    const candidates = [...drives.filter((d) => d.role === "free"), ...drives.filter((d) => d.role === "mounted")];
    const taken = new Set(drives.filter((d) => d.role === "media").map((d) => d.name));
    useEffect(() => {
        if (!open) return;
        const first = preset || (candidates.length === 1 ? candidates[0] : null);
        setStep(0); setError("");
        setPick(first ? first.id : null);
        setName(first ? mediaName(first.label || first.name) : "");
    }, [open, preset && preset.id]);
    const chosen = candidates.find((d) => d.id === pick);
    const choose = (d) => { setPick(d.id); setName(mediaName(d.label || d.name) || `disk${taken.size + 1}`); };
    const next = () => {
        if (step === 0 && !chosen) { setError("Choose a drive."); return; }
        if (step === 1) {
            const n = mediaName(name);
            if (!n) { setError("Give it a name: lower-case letters, digits, - and _."); return; }
            if (taken.has(n)) { setError(`There is already a media drive called ${n}.`); return; }
            setName(n);
        }
        setError("");
        setStep(step + 1);
    };
    const add = () => {
        const current = Array.isArray(st.media) && st.media.length ? st.media
            : drives.filter((d) => d.role === "media" && d.uuid).map((d) => ({ uuid: d.uuid, name: d.name }));
        const appsDisk = st.apps_disk !== undefined ? st.apps_disk : (drives.find((d) => d.role === "apps") || {}).uuid || "";
        onClose();
        fixes.runApply("storage", { apps_disk: appsDisk, media: [...current.map((m) => ({ uuid: m.uuid, name: m.name })), { uuid: chosen.uuid, name }] },
            `Adding ${name}`);
    };
    const steps = ["Choose the drive", "Name it", "Check and add"];
    const footer = candidates.length ? html`
        ${step > 0 && html`<${Button} variant="ghost" icon="arrow-left" onClick=${() => { setError(""); setStep(step - 1); }}>Back</${Button}>`}
        <span class="q-grow"></span>
        ${step < 2 ? html`<${Button} variant="primary" iconRight="arrow-right" onClick=${next}>Continue</${Button}>`
            : html`<${Button} variant="primary" icon="hard-drive-upload" onClick=${add}>Add the drive</${Button}>`}`
        : html`<${Button} onClick=${() => hostOf(ctx).jump("/storage")} icon="external-link">Cockpit › Storage</${Button}>
               <${Button} variant="primary" icon="refresh-cw" onClick=${() => ctx.refresh && ctx.refresh()}>Look again</${Button}>`;
    return html`<${Modal} open=${open} onClose=${onClose} size="lg" icon="hard-drive-upload" title="Add a drive"
        description=${candidates.length ? steps[step] : "Plug the drive in first."} footer=${footer} class="q-add">
      ${candidates.length > 0 && html`<div class="q-add__steps" aria-hidden="true">${steps.map((s, i) => html`<span key=${s} class=${`q-add__step${i <= step ? " is-on" : ""}`}></span>`)}</div>`}
      ${!candidates.length ? html`<${EmptyState} compact icon="usb" title="No new drive found"
          body="Plug it in and press Look again. A brand-new drive has to be formatted first, in Cockpit › Storage: that erases it, so Quorate never does it by itself."/>`
      : step === 0 ? html`<div class="q-pick" role="radiogroup" aria-label="Drives">${candidates.map((d) => html`<button type="button" role="radio" key=${d.id}
            aria-checked=${pick === d.id ? "true" : "false"} class=${`q-pick__item${pick === d.id ? " is-on" : ""}`} onClick=${() => choose(d)}>
            <span class="q-drive__icon" ref=${setHue(220)}><${Icon} name=${d.usb ? "usb" : "hard-drive"} size=${18}/></span>
            <span class="q-pick__text"><span class="q-pick__title">${d.label || d.name} · ${formatBytes(d.size)}</span>
              <span class="q-pick__sub">${[d.model, FS_LABEL[d.fstype] || d.fstype, d.usb && "USB", d.used ? `${formatBytes(d.used)} already on it` : ""].filter(Boolean).join(" · ")}</span></span>
            ${pick === d.id && html`<${Icon} name="circle-check" size=${18}/>`}</button>`)}</div>
          <p class="q-muted q-small q-gap-top">Only drives that already have files or a filesystem are shown. Nothing on them is erased.</p>`
      : step === 1 ? html`<div class="q-field">
          <label class="q-field__label" for="q-add-name">Name</label>
          <input id="q-add-name" class="q-input" value=${name} maxlength="32" autocomplete="off" spellcheck="false" data-autofocus
            aria-invalid=${error ? "true" : undefined} onInput=${(e) => setName(e.target.value)}/>
          <p class="q-field__help">Lower-case letters, digits, - and _. It becomes <code>/mnt/media/${mediaName(name) || "name"}</code> on the server and
            <code>/data/${mediaName(name) || "name"}</code> in every app.</p></div>`
      : html`<div class="q-review-drive">
          <p><b>${chosen.label || chosen.name}</b> (${formatBytes(chosen.size)}, ${FS_LABEL[chosen.fstype] || chosen.fstype}) becomes the media drive
            <b>${name}</b>.</p>
          <ul class="q-promise">
            <li><${Icon} name="check" size=${15}/>Nothing on it is erased, formatted or moved.</li>
            <li><${Icon} name="check" size=${15}/>Mounted at <code>/mnt/media/${name}</code>; the apps see it as <code>/data/${name}</code>.</li>
            <li><${Icon} name="check" size=${15}/>If it is unplugged, the server still starts, and Quorate Heal mounts it again when it is back.</li>
            ${!LINUX_FS.has(chosen.fstype) && html`<li><${Icon} name="check" size=${15}/>${FS_LABEL[chosen.fstype] || chosen.fstype} works for media; apps' own settings stay on a Linux disk.</li>`}
          </ul></div>`}
      ${error && html`<p class="q-field__error q-gap-top" role="alert"><${Icon} name="circle-exclamation-point" size=${15}/>${error}</p>`}
    </${Modal}>`;
}

/* ------------------------------------------------------------------------------------------------ page */
export function Page({ ctx }) {
    const s = ctx.status || {};
    const dod = isDod(ctx.edition);
    useLive(ctx, { statusMs: 120000 });
    const df = useDf(ctx);
    const fixes = useFixes(ctx);
    const drives = useMemo(() => drivesOf(s, df), [s, df]);
    const shares = sharesOf(s);
    const host = hostnameOf(s, ctx.summary);
    const adding = ctx.route && ctx.route.rest && ctx.route.rest[0] === "add";
    const [preset, setPreset] = useState(null);
    const openAdd = (d) => { setPreset(d || null); ctx.navigate("#/storage/add"); };
    const closeAdd = () => { setPreset(null); ctx.navigate("#/storage"); };
    const smb = shares.find((x) => x.module === "share");
    const files = shares.filter((x) => x.module === "files");
    const nofiles = moduleOf(s, "files");
    return html`<div class=${`q-page q-storage${dod ? " is-dod" : ""}`}>
      <${PageHeader} eyebrow="Files & storage" icon="hard-drive" title="Storage"
        subtitle="Where the apps keep their settings, your media, and the shared folders. Quorate never formats a drive."
        actions=${html`${!dod && html`<${Button} variant="primary" icon="hard-drive-upload" onClick=${() => openAdd(null)}>Add a drive</${Button}>`}
          <${Button} variant=${dod ? "secondary" : "ghost"} icon="external-link" onClick=${() => hostOf(ctx).jump("/storage")}>Cockpit › Storage</${Button}>`}/>
      <${Summary} drives=${drives}/>
      <div class="q-section__head q-gap-top-lg"><div><h2 class="q-section__title">Drives</h2>
        <p class="q-section__desc">${drives.length ? `${plural(drives.length, "drive")} Quorate can use. The system disk is not listed.` : "No drives found besides the system disk."}</p></div></div>
      ${drives.length ? html`<div class="q-drives">${drives.map((d, i) => html`<${DriveCard} key=${d.id} drive=${d} index=${i} onUse=${openAdd} dod=${dod}/>`)}</div>`
        : html`<section class="q-dcard"><${EmptyState} compact icon="hard-drive" title="Only the system disk"
            body="Plug in a drive, or add one inside the machine; format a brand-new one in Cockpit › Storage first."/></section>`}
      ${dod && html`<${Notice} tone="info" class="q-gap-top" title="Drives in the DOD editions">Quorate keeps the apps and CIPHER's recordings on the apps disk
          (mounted nodev, nosuid). Encrypt and mount other drives in Cockpit › Storage; the file services decide who can reach them.</${Notice}>`}
      <div class="q-dgrid q-gap-top-lg">
        <${Folders} drives=${drives} dod=${dod} status=${s}/>
        <div class="q-dstack">
          ${smb && html`<${ShareCard} ctx=${ctx} share=${smb} fixes=${fixes} host=${host}/>`}
          ${files.length > 0 && html`<${FilesCard} shares=${files}/>`}
          ${!smb && !files.length && html`<section class="q-dcard"><${DHead} icon="share-2" title="Shares"
              subtitle=${nofiles ? "No shared folders yet" : "Not part of this setup"}/>
            <p class="q-muted">${dod ? "Shared folders for groups (SMB with Kerberos) are set up under Files." : "Turn the file share on in Setup to reach the media drives from other computers."}</p>
            <div class="q-row-actions"><${Button} size="sm" icon="wand-sparkles" href=${dod ? "#/files" : "#/wizard/share"}>${dod ? "Open Files" : "Set it up"}</${Button}></div></section>`}
        </div>
      </div>
      <${AddDrive} ctx=${ctx} drives=${drives} open=${adding && !dod} onClose=${closeAdd} preset=${preset} fixes=${fixes}/>
      ${fixes.dialogs}
    </div>`;
}
